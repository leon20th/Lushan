#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材池 tab：左侧只列「今天有波」的题材（今天=状态数据最新交易日；今天没波的题材
不展示，如文化传媒），一股可在多池。右侧 = 当前波
生命周期（**只展示当天所在的波，历史波一个都不画**）：波强度曲线（三角傅里叶拟合）
+ 4×4 状态热力条带 + 每日新加入池标注 + 悬浮股票列表与该时点状态信息。
波的口径 = **最后特征处理口径（零加工）**：波 = theme_state_causal 的 w_idx 段（build_causal_state
落表，家数归零断波、再起=新波），波状态用特征原值 w_age/w_peak/w_ratio/w_decay/w_retain/
w_newshare——与训练特征 F 链同源。工具栏支持选模型 + 详细配置（fee 等）、筛选池子、筛选股票。"""
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
import tkinter as tk
from tkinter import BOTH, LEFT, RIGHT, X, Y
import customtkinter as ctk

from Guling.ui.theme import (
	CTkColors, FONT_FAMILY, ThemedCanvas, get_current_colors,
	register_theme_callback)
from Guling.ui.helpers import bind_wheel, make_hpaned, wheel_units
from Guling.app.live.common import build_live_rows
from Guling.app.theme_pool.data import ThemePoolData, MCOLS, NON_POOL
from AshareData.utils.exchanges_utils.stock_utils import stock_code_to_name
from Guling.app.theme_pool.chart import PoolCycleChart, LeaderChart
from Guling.app.theme_pool.news import pool_news
from Guling.app.theme_pool.research import ThemeResearchMixin
from Guling.ui.stock_table import StockTable


def wave_phase(age, ratio, decay, prev_ratio):
	"""波内单点的生命周期阶段（信息框展示标注，输入均为特征字段值）。"""
	if age <= 2:
		return "诞生"
	if decay >= 2:
		return "衰竭"
	if ratio >= 0.8:
		return "高峰"
	if prev_ratio is not None and ratio > prev_ratio:
		return "上升"
	return "回落"

ROW_H = 42

# 龙头面板三色 / 波状态 HUD 字段（标签+值对齐分组，2026-12-11 文字 UI 整理）
LEADER_COLORS = ["#22d3ee", "#a855f7", "#ef4444"]
INFO_CAPS = {"date": "日期", "wave": "波", "phase": "阶段", "age": "波龄",
			 "rel": "峰值", "decay": "衰竭", "life": "生命周期", "strength": "波强度",
			 "nnow": "当日家数", "peak": "峰值家数", "pool": "池", "retain": "留存",
			 "newshare": "新血", "comp": "成分", "gap": "静默", "reason": "存续"}
INFO_ROW1 = ("date", "wave", "phase", "age", "gap", "reason", "life")
INFO_ROW2 = ("strength", "nnow", "peak", "pool", "retain", "newshare", "comp")


def _round_rect(cv, x0, y0, x1, y1, r=10, **kw):
	"""Canvas 圆角矩形（平滑多边形近似），现代卡片行用。"""
	return cv.create_polygon(
		x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
		x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
		smooth=True, **kw)


class ThemePoolTab(ThemeResearchMixin):
	"""题材池 tab。数据层 ThemePoolData + 周期图 PoolCycleChart。"""

	def __init__(self, parent, app):
		self.parent = parent
		self.app = app
		self.data = ThemePoolData()
		# 题材池 = 实盘页子页面（2026-12-04 用户定）：模型/设置全自动跟随实盘页，
		# 不自带模型 UI，数据挂在实盘当前模型下（live_tab._record_key）。
		self._model_source = "基线"
		self._pools = []
		self._named = {}
		self._visible = []
		self._selected_pool = None
		self._state_df = None
		self._wave_df = None
		self._active = {}
		self._latest = None
		self._cur_wave_no = 0
		self._load_gen = 0
		self._build_ui()
		self._start_base_load()

	# ==================== UI ====================
	def _build_ui(self):
		main_area = make_hpaned(self.parent)
		self._main_paned = main_area
		main_area.pack(fill=BOTH, expand=True, pady=(0, 10))

		self._build_sidebar(main_area)

		right = ctk.CTkFrame(main_area, fg_color=CTkColors.SHELL_BG)
		main_area.add(right, minsize=560, width=1500, sticky="nsew")

		# 顶部：三视图胶囊 tab（股票列表 / 曲线波形 / 快讯）
		tab_bar = ctk.CTkFrame(right, fg_color=CTkColors.SHELL_BG)
		tab_bar.pack(fill=X, padx=6, pady=(6, 0))
		self._tab_btns = {}
		for key, label in (("list", "股票列表"), ("wave", "曲线波形"), ("leader", "龙头"), ("news", "快讯"), ("report", "分析报告")):
			btn = ctk.CTkButton(
				tab_bar, text=label, width=96, height=32, corner_radius=16,
				border_width=0, font=(FONT_FAMILY, 13, "bold"),
				command=lambda k=key: self._switch_view(k))
			btn.pack(side=LEFT, padx=(0, 8))
			self._tab_btns[key] = btn

		# 三个面板（同一容器内切换）
		self._panel_list = ctk.CTkFrame(right, fg_color=CTkColors.CARD_BG)
		self._panel_wave = ctk.CTkFrame(right, fg_color=CTkColors.CHART_WRAP_BG)
		self._panel_leader = ctk.CTkFrame(right, fg_color=CTkColors.CARD_BG)
		self._panel_news = ctk.CTkFrame(right, fg_color=CTkColors.CARD_BG)
		self._panel_report = ctk.CTkFrame(right, fg_color=CTkColors.CARD_BG)

		# 波形面板：波状态 HUD（标签+值对齐分组）+ 周期图（占满）
		info_frame = ctk.CTkFrame(self._panel_wave, fg_color=CTkColors.CARD_BG, height=58)
		info_frame.pack(fill=X, padx=6, pady=(6, 4))
		info_frame.pack_propagate(False)
		self._info_frame = info_frame
		self._hud = {}
		self._hud_rows = []
		for row_keys in (INFO_ROW1, INFO_ROW2):
			row = ctk.CTkFrame(info_frame, fg_color=CTkColors.CARD_BG)
			for key in row_keys:
				ctk.CTkLabel(row, text=INFO_CAPS[key], fg_color=CTkColors.CARD_BG,
							 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(
					side=LEFT, padx=(10, 3))
				val = ctk.CTkLabel(row, text="—", fg_color=CTkColors.CARD_BG,
								   text_color=CTkColors.TEXT, font=(FONT_FAMILY, 13, "bold"))
				val.pack(side=LEFT, padx=(0, 12))
				self._hud[key] = val
			self._hud_rows.append(row)
		self._info_msg = ctk.CTkLabel(info_frame, text="", fg_color=CTkColors.CARD_BG,
									 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 13))
		self._set_info("点左侧题材池查看当前波 · 悬浮曲线看当日波状态")
		self._last_shown_tdi = None
		self.chart_wrap = ctk.CTkFrame(self._panel_wave, fg_color=CTkColors.CHART_WRAP_BG)
		self.chart_wrap.pack(fill=BOTH, expand=True, padx=4, pady=(0, 6))
		self.chart_wrap.pack_propagate(False)   # 不吃 matplotlib 画布的请求高
		self.chart = PoolCycleChart(self.chart_wrap, on_hover=self._show_tdi)

		# 股票列表面板（实盘表风格：右键菜单/双击详情）
		research_bar = ctk.CTkFrame(self._panel_list, fg_color="transparent")
		research_bar.pack(fill=X, padx=12, pady=8)
		ctk.CTkLabel(research_bar, text="勾选 / Ctrl / Shift 多选 · 右键生成交易机会 / 更新基本面",
			font=(FONT_FAMILY, 12), text_color=CTkColors.MUTED).pack(side=LEFT, padx=12)
		self._stock_table = StockTable(self._panel_list, on_double_click=self._open_stock_detail,
			on_right_click=self._on_stock_right_click, selection_column=True)

		from Guling.ui.hover_kline import StockHoverKline
		live = getattr(self.app, "live_tab", None)
		if live:
			self._price_preview = StockHoverKline(self.parent, self._stock_table._data_canvas,
				live.store, live._record_key)

		# 快讯面板（池级整体催化流）
		self._build_news_panel(self._panel_news)
		self._build_report_panel(self._panel_report)

		# 龙头面板：当日 top3 龙头（vp15）+ 60 日龙头值波形
		lhead = ctk.CTkFrame(self._panel_leader, fg_color=CTkColors.CARD_BG)
		lhead.pack(fill=X, padx=12, pady=(10, 2))
		ctk.CTkLabel(lhead, text="当日龙头 top3", fg_color=CTkColors.CARD_BG,
							 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 19, "bold")).pack(side=LEFT)
		self._leader_sub = ctk.CTkLabel(lhead, text="", fg_color=CTkColors.CARD_BG,
										 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 14))
		self._leader_sub.pack(side=LEFT, padx=(12, 0))
		from Guling.app.theme_pool.leader_card import LeaderCard
		cards = ctk.CTkFrame(self._panel_leader, fg_color="transparent")
		cards.pack(fill=X, padx=8, pady=(8, 2))
		self._leader_cards, self._leader_codes = [], []
		self._leader_rating_signature = None
		for i in range(3):
			cards.grid_columnconfigure(i, weight=1, uniform="leader")
			card = LeaderCard(cards, i, LEADER_COLORS[i], lambda index=i: self._open_leader_detail(index))
			if live:
				self._price_preview.bind_value(card.change, lambda tile=card: tile.preview_target)
			card.grid(row=0, column=i, sticky="nsew", padx=4)
			self._leader_cards.append(card)
		self._leader_hint = ctk.CTkLabel(self._panel_leader, text="",
										  fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED,
										  font=(FONT_FAMILY, 14))
		self._leader_hint.pack(anchor="w", padx=16, pady=(4, 0))
		lwrap = ctk.CTkFrame(self._panel_leader, fg_color=CTkColors.CHART_WRAP_BG)
		lwrap.pack(fill=BOTH, expand=True, padx=4, pady=(0, 6))
		lwrap.pack_propagate(False)
		self.leader_chart = LeaderChart(lwrap)

		self._switch_view(getattr(self, "_view", "list"))
		self._set_live_rows()

	def _build_sidebar(self, parent):
		"""左侧池子列表（自绘 Canvas 行，600+ 池不卡）。"""
		self._sidebar_w = 236
		frame = ctk.CTkFrame(parent, fg_color=CTkColors.TOPBAR_BG, width=self._sidebar_w)
		parent.add(frame, width=self._sidebar_w, minsize=180, sticky="nsew")
		header = ctk.CTkFrame(frame, fg_color="transparent")
		header.pack(fill=X, padx=10, pady=(8, 2))
		ctk.CTkLabel(header, text="题材池 · 前三平均名次 / 评级", text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11)).pack(side=LEFT)
		self._pool_grades = {}
		self._grade_cache = {}
		self._grade_poll_at = 0
		self._pool_canvas = ThemedCanvas(frame, theme_key="TOPBAR_BG", highlightthickness=0)
		scroll = ctk.CTkScrollbar(frame, orientation="vertical",
								  command=self._pool_canvas.yview)
		self._pool_canvas.configure(yscrollcommand=scroll.set)
		self._pool_canvas.pack(side=LEFT, fill=BOTH, expand=True)
		scroll.pack(side=RIGHT, fill=Y)
		bind_wheel(self._pool_canvas, self._on_wheel)
		self._pool_canvas.bind("<Button-1>", self._on_pool_click)
		self._pool_canvas.bind("<Button-3>", self._open_report_operations)
		self._pool_canvas.bind("<Motion>", self._on_pool_hover)
		self._pool_canvas.bind("<Leave>", self._on_pool_leave)
		self._hover_pool_key = None
		self._rows = []
		register_theme_callback(self._redraw_pool_list)

	def _open_report_operations(self, event=None):
		self._switch_view("report")
		self._research_panel._open_menu()

	def _refresh_pool_grades(self):
		if time.monotonic() < self._grade_poll_at:
			return
		self._grade_poll_at = time.monotonic() + 4
		from Guling.app.theme_pool.report_content import diagnostic_summary
		archive = self._research_panel.archive
		model = self._research_context(False)["model_key"]
		grades, seen = {}, set()
		for entry in archive.list(kind="theme", model_key=model):
			key = entry["pool_key"]
			if key in seen:
				continue
			seen.add(key)
			path = entry["json_path"]
			if path not in self._grade_cache:
				report = archive.read(entry) or {}
				self._grade_cache[path] = diagnostic_summary(report.get("body") or "")["grade"]
			grade = self._grade_cache[path]
			if grade in ("S", "A", "B", "C", "D", "E"):
				grades[key] = grade
		if grades != self._pool_grades:
			self._pool_grades = grades
			self._redraw_pool_list()
		self._refresh_leader_ratings()

	def _on_wheel(self, event, horizontal: bool = False):
		if not horizontal:
			self._pool_canvas.yview_scroll(wheel_units(event), "units")

	# ==================== 池子列表 ====================
	def _apply_filters(self):
		"""池列表 = 全部池（不筛选）。"""
		if not self._named:
			return
		self._visible = [(k, name, len(self._named.get(k, [])), len(self._named.get(k, [])))
							 for k, name, _ in self._pools]
		self._redraw_pool_list()

	def _redraw_pool_list(self):
		cv = self._pool_canvas
		cv.delete("all")
		tc = get_current_colors()
		w = self._sidebar_w - 14
		self._rows = []
		y = 4
		for key, name, n_total, n_match in self._visible:
			y0, y1 = y, y + ROW_H
			selected = (key == self._selected_pool)
			if selected:
				_round_rect(cv, 6, y0 + 3, w, y1 - 3, 12,
							fill=("#193b58" if ctk.get_appearance_mode() == "Dark" else "#dceefa"), outline="")
			elif key == self._hover_pool_key:
				_round_rect(cv, 6, y0 + 3, w, y1 - 3, 12,
							fill=tc.get("ROW_HOVER", "#2a3852"), outline="")
			dark = ctk.get_appearance_mode() == "Dark"
			name_fill = ("#e6f4ff" if dark else "#123d60") if selected else tc.get("TEXT", "#ddd")
			cv.create_text(18, (y0 + y1) // 2, anchor="w", text=name if len(name) <= 6 else name[:5] + "…",
						   fill=name_fill,
						   font=(FONT_FAMILY, 13, "bold" if selected else "normal"))
			heat = self._active.get(key, {}).get("heat")
			cnt = "—" if heat is None else f"{heat:.1f}"
			heat_color = (("#ffb36b" if dark else "#a64c12") if heat is not None and heat <= 10 else
				("#66d6c4" if dark else "#087968") if heat is not None and heat <= 100 else
				("#9eb2c9" if dark else "#536a82"))
			grade = self._pool_grades.get(str(key), "")
			cv.create_text(w - 40, (y0 + y1) // 2, anchor="e", text=cnt,
				fill=heat_color, font=(FONT_FAMILY, 12, "bold"))
			if grade:
				from Guling.app.theme_pool.report_reader import GRADE_COLORS
				colors = GRADE_COLORS[grade]
				cv.create_text(w - 19, (y0 + y1) // 2, text=grade,
					fill=colors[1 if dark else 0], font=(FONT_FAMILY, 14, "bold"))
			self._rows.append((y0, y1, key))
			y = y1 + 4
		cv.configure(scrollregion=(0, 0, w + 14, max(y, 1)))

	def _on_pool_click(self, event):
		y = self._pool_canvas.canvasy(event.y)
		for y0, y1, key in self._rows:
			if y0 <= y < y1:
				self._select_pool(key)
				return

	def _on_pool_hover(self, event):
		"""行悬停高亮：只在进入新行时重绘。"""
		y = self._pool_canvas.canvasy(event.y)
		key = next((k for y0, y1, k in self._rows if y0 <= y < y1), None)
		if key == self._hover_pool_key:
			return
		self._hover_pool_key = key
		self._redraw_pool_list()

	def _on_pool_leave(self, _event):
		if self._hover_pool_key is None:
			return
		self._hover_pool_key = None
		self._redraw_pool_list()

	def _on_pool_resize(self):
		"""窗口伸缩：图表自适应（ThemedFigureCanvas 随容器缩放），无需手动高。"""
		return

	# ==================== 池选择 / 加载 ====================
	def _start_base_load(self):
		def work():
			self.data.ensure_base()
			st_all = self.data.state_all()
			latest = self.data.latest_tdi()
			# 「今天有波」= 当前波覆盖到数据最新交易日；今天没波的题材不展示（如文化传媒）。
			# ★ 波口径 = 最后特征处理口径（theme_state_causal 的 w_idx 段，零加工）：
			# 当前波 = 最新行所在的 w_idx 段；只保留该波的行——历史波一个都不展示。
			active = {}
			disp = self.data.display_pools(latest)   # 展示口径：跌停续池 + 容忍2 零日
			for e, g in st_all.groupby("entity_id"):
				if int(e) not in disp:
					continue
				g = g.sort_values("tdi").reset_index(drop=True)
				cur_w = int(g.w_idx.iloc[-1])
				# 图/信息框窗口 = 展示波（跌停续池+容忍2，2026-12-09 用户定）：
				# 跨特征波段取行画曲线，w_* 数值仍为特征原值（训练口径不动）。
				state_view = g[g.tdi >= disp[e]].reset_index(drop=True)
				_n = state_view.w_ratio * state_view.w_peak   # 当日家数（跨段可比）
				peak_row = state_view.loc[_n.idxmax()]
				wd = dict(t0=int(disp[e]), tp=int(peak_row.tdi),
						  t1=int(latest),
						  peak=float(state_view.w_peak.iloc[-1]))
				n_today = int(round(float(state_view.w_ratio.iloc[-1])
									* float(state_view.w_peak.iloc[-1])))
				active[int(e)] = dict(state=state_view, wave=wd,
									  wave_no=cur_w + 1, n_today=n_today)
			for _e2, _a2 in active.items():
				if int(_a2["state"].tdi.iloc[-1]) != latest:
					_a2["n_today"] = 0   # 容忍存活日无事件：当日家数 0，排序垫底
			pools = sorted(((e, self.data.pool_name(e), a["n_today"])
							for e, a in active.items()), key=lambda x: -x[2])
			named = {}
			for e, _, _ in pools:
				# 成分口径（2026-12-09 用户定）= 展示波内池（跌停续池+容忍2）：本波起
				# 进过池的票（进池不退、关池整池清零，build_causal_state
				# 因果红线③同源）。不再用全量归属 pool_stocks——历史挂票
				# （如润建股份 2023-08-29 一次归属）会混进“今天的池”。
				t0 = disp[e]
				named[e] = [(c, stock_code_to_name(c) or c)
				                    for c, _ in self.data.wave_pool(e, t0, latest)]
			from Guling.app.theme_pool.data import B
			from AshareData.datautils.dataloaders.leader_rank import market_ranks, top_rank_mean
			leaders = market_ranks(pd.read_parquet(f"{B}/vp15_rank.parquet",
				columns=["code", "trade_date_idx", "vp15_score", "vp15_rank"],
				filters=[("trade_date_idx", "=", int(latest))]))
			values = {str(r.code).split(".")[-1].zfill(6): float(r.market_rank)
				for r in leaders.itertuples() if pd.notna(r.market_rank)}
			for e, members in named.items():
				ranks = [values[c] for c, _ in members if c in values]
				active[e]["heat"] = top_rank_mean(ranks)
				active[e]["leader_count"] = min(3, len(ranks))
			pools.sort(key=lambda item: (active[item[0]]["heat"] is None,
				active[item[0]]["heat"] if active[item[0]]["heat"] is not None else float("inf"), item[1]))

			return pools, named, active, latest

		result, err = {}, {}

		def run():
			try:
				result["r"] = work()
			except Exception as e:      # 后台加载失败必须显式报出，不能静默
				err["e"] = e

		th = threading.Thread(target=run, daemon=True)
		th.start()
		self._poll_base(th, result, err)

	def _poll_base(self, th, result, err):
		if th.is_alive():
			self.parent.after(150, lambda: self._poll_base(th, result, err))
			return
		if "e" in err:
			self._set_info(f"题材池数据加载失败: {err['e']}")
			return
		self._pools, self._named, self._active, self._latest = result["r"]
		self._apply_filters()
		if self._visible:
			self._select_pool(self._visible[0][0])

	def _select_pool(self, key):
		self._selected_pool = key
		self._redraw_pool_list()
		self._set_live_rows()
		self._refresh_news()
		self._refresh_report()
		gen = self._load_gen = self._load_gen + 1
		result, err = {}, {}

		def run():
			try:
				pos = self.data.theme_pos(key)
				if key == NON_POOL:
					result["r"] = (None, self._pos_view(pos))
					return
				a = self._active[key]
				pos = pos[(pos.tdi >= a["wave"]["t0"]) & (pos.tdi <= a["wave"]["t1"])]
				result["r"] = (a, self._pos_view(pos))
			except Exception as e:
				err["e"] = e

		th = threading.Thread(target=run, daemon=True)
		th.start()
		self._poll_pool(th, gen, key, result, err)

	def _poll_pool(self, th, gen, key, result, err):
		if gen != self._load_gen:
			return                       # 用户已切到别的池，丢弃本次结果
		if th.is_alive():
			self.parent.after(150, lambda: self._poll_pool(th, gen, key, result, err))
			return
		if "e" in err:
			self._set_info(f"池数据加载失败: {err['e']}")
			return
		a, wv = result["r"]
		if a is None:                    # 非池子题材：无波状态
			self._state_df, self._wave_df = None, wv
			self.chart.plot(None, wv, self.data, title="非池子题材")
			self._show_tdi(None)
			return
		self._state_df = a["state"]
		self._wave_df = wv
		self._cur_wave_no = a["wave_no"]
		name = self._pool_name(key)
		wd = a["wave"]
		self.chart.plot(self._state_df, self._wave_df, self.data, title=str(name),
						amt_df=self.data.amt_share(key, wd["t0"], wd["t1"]))
		self._show_tdi(int(self._state_df.tdi.iloc[-1]))

	def _pool_name(self, key):
		for k, name, _ in self._pools:
			if k == key:
				return name
		return str(key)

	# ==================== 悬浮信息 ====================
	def _pos_view(self, pos):
		"""stock_theme_pos → 标注/列表视图（ch 由通道标志还原；turn 特征表不记）。"""
		if not len(pos):
			return pd.DataFrame(columns=["tdi", "code", "ch", "boards", "turn",
										 "is_new_entry", "is_leader", "in_pool"])
		ch = np.where(pos.p_lu.to_numpy() > 0, 0,
					  np.where(pos.p_ld.to_numpy() > 0, 1,
							   np.where(pos.p_br.to_numpy() > 0, 2, 3)))
		return pd.DataFrame({
			"tdi": pos.tdi.to_numpy(), "code": pos.code.to_numpy(),
			"ch": ch, "boards": pos.p_board.to_numpy(float),
			"turn": np.full(len(pos), np.nan),
			"is_new_entry": pos.p_is_new.to_numpy(int),
			"is_leader": pos.p_is_leader.to_numpy(int),
			"in_pool": pos.p_in_pool.to_numpy(int),
		})

	def _switch_view(self, key):
		"""右栏三视图切换：股票列表 / 曲线波形 / 快讯（胶囊 tab 高亮）。"""
		self._view = key
		panels = {"list": self._panel_list, "wave": self._panel_wave,
						  "leader": self._panel_leader, "news": self._panel_news,
						  "report": self._panel_report}
		if key == "report":
			self._refresh_report()
		if key == "leader":
			self._refresh_leader()
		for k, p in panels.items():
			if k == key:
				p.pack(fill=BOTH, expand=True, padx=6, pady=(6, 0))
			else:
				p.pack_forget()
		for k, btn in self._tab_btns.items():
			on = (k == key)
			btn.configure(
				fg_color=(CTkColors.ACCENT if on else CTkColors.TAB_BG),
				text_color=(CTkColors.BTN_PRIMARY_TEXT if on else CTkColors.TEXT),
				hover_color=(CTkColors.ACCENT_HOVER if on else CTkColors.TAB_INACTIVE_HOVER))
	def _open_leader_detail(self, index):
		if index < len(self._leader_codes):
			self._open_stock_detail(self._leader_codes[index], leader_codes=list(self._leader_codes))

	def _refresh_leader(self):
		"""龙头面板：池内当日全市场名次前三 + 60 日名次波形。"""
		named = self._named.get(self._selected_pool, []) if self._selected_pool is not None else []
		codes = [c for c, _ in named]
		nm = {c: n for c, n in named}
		rows, ser, dates, sup, sdn = [], {}, [], {}, {}
		if codes and self._latest is not None:
			rows, ser, dates, sup, sdn = self.data.leader_top(codes, int(self._latest), n=3)
		self._leader_codes = [row[0] for row in rows]
		self._leader_sub.configure(text=f"全市场名次 · 前 {len(rows)} 只均值 {sum(r[2] for r in rows) / len(rows):.1f} · 点击股票查看详情" if rows else "")
		self._leader_hint.configure(
			text="" if rows else "点左侧题材池查看当日龙头（top3 按全市场名次）")
		market_rows = {str(row['code']).split('.')[-1]: row for row in self._stock_table.rows}
		for i, card in enumerate(self._leader_cards):
			if i < len(rows):
				card.grid()
				code, sc, rank = rows[i]
				market = market_rows.get(code, {})
				card.preview_target = (dict(code=market["code"], name=nm.get(code, code))
					if market.get("_day_change") is not None else None)
				up, down = sup.get(code, []), sdn.get(code, [])
				card.set_stock(code, nm.get(code, code), rank, market.get('_day_change'), market.get('day_status'),
					up[-1] if len(up) else None, down[-1] if len(down) else None)
			else:
				card.grid_remove()
		self._leader_rating_signature = None
		self._refresh_leader_ratings()
		from Guling.data.manager import DataManager
		dm = DataManager()
		model = self._research_context(False)['model_key']
		date = dm.store.dataset_latest_date(model) or self.data.date_of(self._latest) if self._latest is not None else ''
		intraday = bool(dm.store.model_meta(model).get('c1430')) and dm.is_intraday_date(date)
		self._leader_hint.configure(text=f"行情 {date} · {'14:30' if intraday else '收盘'} · 评级取当前模型的个股报告；名次 {self.data.date_of(self._latest)} 日线" if rows else '暂无有效龙头')
		curves = [(f"{nm.get(c, c)} 第{rk:.0f}名", ser.get(c), LEADER_COLORS[i % 3])
						  for i, (c, sc, rk) in enumerate(rows) if len(ser.get(c, []))]
		self.leader_chart.plot(curves, dates or [])

	def _refresh_leader_ratings(self):
		if self._view != "leader" or not getattr(self, '_leader_codes', None):
			return
		from datetime import datetime
		from Guling.data.theme_report import CN_TZ
		from Guling.app.theme_pool.report_content import diagnostic_summary
		model = self._research_context(False)['model_key']
		pool = str(self._selected_pool)
		entries = self._research_panel.archive.list(kind='opportunity', model_key=model)
		today = datetime.now(CN_TZ).date().isoformat()
		from Guling.data.fundamental_research import latest_fundamental
		basics = [latest_fundamental(self._research_panel.archive, code, today) for code in self._leader_codes]
		picked = []
		for code in self._leader_codes:
			candidates = [e for e in entries if e['stock_code'] == code and e['report_date'] <= today]
			entry = next((e for e in candidates if e['pool_key'] == pool), None)
			entry = entry or next((e for e in candidates if e['pool_key'] == 'stock'), None)
			picked.append(entry)
		signature = (model, pool, tuple(self._leader_codes), tuple(e['json_path'] if e else None for e in picked), tuple((r or {}).get('archive_path') for r in basics))
		if signature == self._leader_rating_signature:
			return
		self._leader_rating_signature = signature
		for card, entry, basic in zip(self._leader_cards, picked, basics):
			card.set_fundamental_rating(diagnostic_summary(basic.get("body", ""))["grade"] if basic else None, str((basic or {}).get("generated_at", ""))[:10])
			if entry:
				report = self._research_panel.archive.read(entry) or {}
				grade = diagnostic_summary(report.get('body') or '')['grade']
				card.set_rating(grade, entry['report_date'], entry['pool_key'] == 'stock')
			else:
				card.set_rating()

	def _build_news_panel(self, parent):
		"""池级快讯面板：近 7 日快讯按题材词聚合（政策/产业/盘面整体催化流）。"""
		head = ctk.CTkFrame(parent, fg_color=CTkColors.CARD_BG)
		head.pack(fill=X, padx=12, pady=(10, 2))
		ctk.CTkLabel(head, text="题材快讯", fg_color=CTkColors.CARD_BG,
					 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 19, "bold")).pack(side=LEFT)
		self._news_sub = ctk.CTkLabel(head, text="", fg_color=CTkColors.CARD_BG,
									  text_color=CTkColors.MUTED, font=(FONT_FAMILY, 15))
		self._news_sub.pack(side=LEFT, padx=(12, 0))
		self._news_box = ctk.CTkScrollableFrame(parent, fg_color=CTkColors.CARD_BG)
		self._news_box.pack(fill=BOTH, expand=True, padx=6, pady=(4, 8))

	def _refresh_news(self):
		"""选池后刷新快讯（后台读快讯库；标签命中优先、其次正文，同文去重）。"""
		key = self._selected_pool
		kws = self.data.pool_keywords(key) if key is not None else []
		gen = self._news_gen = getattr(self, "_news_gen", 0) + 1
		result = {}

		def run():
			result["r"] = pool_news(kws)

		threading.Thread(target=run, daemon=True).start()

		def poll():
			if gen != self._news_gen:
				return
			if "r" not in result:
				self.parent.after(120, poll)
				return
			self._render_news(result["r"], kws)

		self.parent.after(120, poll)

	def _render_news(self, items, kws):
		for w in self._news_box.winfo_children():
			w.destroy()
		self._news_sub.configure(
			text=(f"近 7 日 · {len(items)} 条 · 关键词 {' / '.join(kws[:4])}" if kws else ""))
		if not kws:
			ctk.CTkLabel(self._news_box, text="该池无可用题材词", fg_color=CTkColors.CARD_BG,
						 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 16)).pack(anchor="w", padx=10, pady=12)
			return
		if not items:
			ctk.CTkLabel(self._news_box, text="近 7 日无相关快讯", fg_color=CTkColors.CARD_BG,
						 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 16)).pack(anchor="w", padx=10, pady=12)
			return
		for it in items:
			card = ctk.CTkFrame(self._news_box, fg_color=CTkColors.CARD_ALT_BG, corner_radius=10)
			card.pack(fill=X, padx=8, pady=4)
			top = ctk.CTkFrame(card, fg_color=CTkColors.CARD_ALT_BG)
			top.pack(fill=X, padx=12, pady=(8, 2))
			ctk.CTkLabel(top, text=it["date"][5:], width=62, corner_radius=8,
						 fg_color=CTkColors.ACCENT, text_color=CTkColors.BTN_PRIMARY_TEXT,
						 font=(FONT_FAMILY, 14, "bold")).pack(side=LEFT)
			ev = it.get("event") or {}
			if ev.get("confidence", 0) >= .60 and ev["kind"] != "一般":
				tone = ev["tone"]
				color = {"偏负面": CTkColors.DANGER, "偏正面": CTkColors.SUCCESS}.get(tone, CTkColors.MUTED)
				ctk.CTkLabel(top, text=f"{ev['kind']} · {tone}", text_color=color,
							 font=(FONT_FAMILY, 14, "bold")).pack(side=LEFT, padx=(10, 0))
			tag_txt = " · ".join(t for t in it["tags"] if t) or ("正文命中" if it["hit"] == "text" else "")
			if tag_txt:
				ctk.CTkLabel(top, text=tag_txt[:44], fg_color=CTkColors.CARD_ALT_BG,
							 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 14)).pack(side=LEFT, padx=(10, 0))
			ctk.CTkLabel(card, text=it["text"], fg_color=CTkColors.CARD_ALT_BG,
						 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 16),
						 wraplength=820, justify="left", anchor="w").pack(fill=X, padx=12, pady=(2, 10))

	def _set_hud(self, values):
		"""波状态 HUD：标签+值对齐分组（两行十四字段，隐藏消息行）。"""
		self._info_msg.pack_forget()
		for row in self._hud_rows:
			row.pack(fill=X, padx=2, pady=1)
		for k, lab in self._hud.items():
			lab.configure(text=str(values.get(k, "—")))

	def _set_info(self, text):
		"""错误/空态消息：隐藏 HUD 行，显示单行文本。"""
		for row in self._hud_rows:
			row.pack_forget()
		self._info_msg.configure(text=text)
		self._info_msg.pack(fill=X, padx=10, pady=8)

	def _open_stock_detail(self, code, *, leader_codes=None, selected_codes=None):
		"""双击个股 → 复用实盘详情页（LiveDetailView，与实盘 tab 同组件）。"""
		from Guling.ui.dialogs import show_alert
		from Guling.data.manager import DataManager
		store = DataManager().store
		live = getattr(self.app, "live_tab", None)
		# 与实盘同口径：详情页用 _record_key()（空仓模式含 ::flat 桶）。
		record_key = live._record_key() if live else ""
		if not record_key or not store.has_model(record_key):
			show_alert(self.app.root, "无数据",
					   "当前没有该模型的实盘数据，详情页需要实盘记录。", level="warn")
			return
		pure_code = str(code).split(".")[-1].zfill(6)
		code = next((key for key in store.stock_records(record_key)
			if str(key).split(".")[-1].zfill(6) == pure_code), None)
		if code is None:
			show_alert(self.app.root, "无数据", "当前模型没有该股票的实盘记录，暂无法打开详情。", level="warn")
			return
		from Guling.ui.theme import current_chart_theme_key
		from Guling.app.live_detail import LiveDetailView
		if selected_codes is not None:
			filtered_codes = list(selected_codes)
		elif leader_codes is not None:
			code_map = {str(key).split(".")[-1].zfill(6): key for key in store.stock_records(record_key)}
			filtered_codes = [code_map[c] for c in leader_codes if c in code_map]
		else:
			filtered_codes = [str(s["code"]) for s in self._stock_table.rows]
		if code not in filtered_codes:
			filtered_codes.append(code)
		self._detail_view = LiveDetailView(
			self.parent, self.app, store=store, model_key=record_key,
			chart_theme_key=current_chart_theme_key(),
			on_back=self._on_detail_back, initial_code=code,
			back_label={"leader": "龙头列表", "list": "题材股票列表", "report": "题材报告"}.get(self._view, "题材池"),
			research_pool_key=self._selected_pool if self._selected_pool != NON_POOL else None,
			filtered_stock_codes=filtered_codes,
			preserve_list_order=leader_codes is not None or selected_codes is not None,
			list_order_label="所选股票顺序" if selected_codes is not None else "龙头列表顺序",
			outer_sort_column=self._stock_table._sort_column or "terminal_return",
			outer_sort_reverse=(True if not self._stock_table._sort_column
								else bool(self._stock_table._sort_reverse)))

	def _on_detail_back(self):
		"""保留题材、子标签、过滤、多选、滚动和报告版本。"""
		self._detail_view = None

	def _on_stock_right_click(self, event):
		"""个股表右键菜单（复用实盘页样式）：查看详情 / 加入自选。"""
		from Guling.ui.theme import c
		codes = self._stock_table.selected_codes()
		if not codes:
			return
		from Guling.ui.stock_actions import show_stock_actions
		show_stock_actions(self._stock_table._data_canvas, event, app=self.app, codes=codes,
			open_view=self._open_selected_stock_view, generate=self._start_stock_research,
			model_key=self.app.live_tab._record_key(), market_parent=self.parent,
			select_all=lambda: self._stock_table.set_stock_selection(True),
			clear_selection=lambda: self._stock_table.set_stock_selection(False),
			watch_changed=self._refresh_sidebar_categories)

	def _open_selected_stock_view(self, codes, tab):
		if not codes:
			return
		self._open_stock_detail(codes[0], selected_codes=codes if len(codes) > 1 else None)
		detail = getattr(self, "_detail_view", None)
		if detail:
			detail.show_stock_view(codes, tab)

	def _ctx_add_watchlist(self, codes):
		"""复用实盘页「加入自选」对话框（LiveTableMenuMixin，本类补齐其宿主接口）。"""
		from Guling.app.live.table_menu import LiveTableMenuMixin
		from Guling.data.manager import DataManager
		self._watchlist = DataManager().get_watchlist_store()
		LiveTableMenuMixin._ctx_add_to_watchlist(self, codes)

	def _refresh_sidebar_categories(self):
		"""自选分类变更 → 通知实盘页侧栏刷新（本 tab 侧栏是池列表，无需动）。"""
		live = getattr(self.app, "live_tab", None)
		if live is not None:
			live._watchlists_changed()

	def _set_live_rows(self):
		"""表数据 = 实盘记录按当前选中池过滤（点池子 → 股票列表随之变化）。"""
		from Guling.data.manager import DataManager
		live = getattr(self.app, "live_tab", None)
		record_key = live._record_key() if live else ""
		dm = DataManager()
		rows = build_live_rows(dm.store, record_key, dm,
							   c1430=bool(dm.store.model_meta(record_key).get("c1430")))
		if self._selected_pool is not None:
			pool_codes = {c for c, _ in self._named.get(self._selected_pool, ())}
			rows = [r for r in rows if str(r.get("code", "")).split(".")[-1] in pool_codes]
		self._stock_table.set_rows(rows)
		if self._view == "leader":
			self._refresh_leader()

	def on_model_changed(self):
		"""实盘页模型/设置变化 → 直接跟随刷新表数据。"""
		self._set_live_rows()
		self._refresh_report()

	def _show_tdi(self, tdi):
		"""悬浮看指日、静止/移出看当天（build 最后交易日）：波状态信息框（表格不随 tdi 变）。"""
		if self._selected_pool is None:
			return
		if tdi is None:
			tdi = self._latest
		if tdi is None:
			return
		self._last_shown_tdi = tdi
		if self._selected_pool == NON_POOL:
			self._set_info(f"[非池子题材 {len(self._named.get(NON_POOL, []))} 只 · 无波状态]")
			return
		if self._state_df is None or self._wave_df is None:
			return
		rows = self._state_df[self._state_df.tdi == tdi]
		if rows.empty:
			self._set_info(f"{self.data.date_of(tdi)}：该日无状态行")
			return
		r = rows.iloc[0]
		tdi = int(tdi)
		# 特征口径波状态（字段直读，零加工）：阶段 / 全程 / w_age / 峰值前后 / w_decay
		a = self._active.get(self._selected_pool)
		if a is None:
			return
		wd = a["wave"]
		pos = int(np.flatnonzero(self._state_df.tdi.to_numpy() == tdi)[0])
		prev_ratio = float(self._state_df.w_ratio.iloc[pos - 1]) if pos else None
		phase = wave_phase(int(r["w_age"]), float(r["w_ratio"]),
						   int(r["w_decay"]), prev_ratio)
		rel = tdi - wd["tp"]
		n_wave = len(self._named.get(self._selected_pool, ()))
		n_full = len(self.data.pool_stocks(self._selected_pool))
		self._set_hud({
			"date": self.data.date_of(tdi),
			"wave": f"#{int(r['w_idx']) + 1}（当前）",
			"phase": phase,
			"gap": f"{int(r.get('w_gap', 0))} 天",
			"reason": {"event": "归因事件", "limit_down": "跌停续池", "quiet": "容忍期"}.get(r.get("continuation"), "—"),
			"age": f"{int(r['w_age'])} 天",
			"rel": f"{'后' if rel >= 0 else '前'} {abs(rel)} 天",
			"decay": str(int(r["w_decay"])),
			"life": (f"{self.data.date_of(wd['t0'])[5:]}→{self.data.date_of(wd['t1'])[5:]}"
					 f" · {wd['t1'] - wd['t0'] + 1} 天"),
			"strength": f"{r['w_ratio']:.2f}",
			"nnow": f"{int(round(float(r['w_ratio']) * float(r['w_peak'])))} 家",
			"peak": f"{int(r['w_peak'])} 家",
			"pool": str(int(r["w_pool"])),
			"retain": f"{r['w_retain']:.2f}",
			"newshare": f"{r['w_newshare']:.2f}",
			"comp": f"{n_wave} 只（隐藏 {max(0, n_full - n_wave)}）",
		})
