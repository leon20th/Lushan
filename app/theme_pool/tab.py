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
from pathlib import Path

import numpy as np
import pandas as pd
import tkinter as tk
from tkinter import BOTH, LEFT, RIGHT, X, Y
import customtkinter as ctk

from env_setting import ROOT
from AshareData.utils.exchanges_utils.stock_utils import stock_code_to_name
from Lushan.ui.theme import (
	CTkColors, FONT_FAMILY, ThemedCanvas, get_current_colors,
	register_theme_callback)
from Lushan.ui.helpers import bind_wheel, wheel_units
from Lushan.data.live_config import LiveConfigStore
from Lushan.pipelines.predict import (
	available_machine_baseline_keys, available_machine_model_keys,
	available_machine_versions)
from Lushan.app.theme_pool.data import ThemePoolData, CH_LABEL, MCOLS, NON_POOL
from Lushan.app.theme_pool.chart import PoolCycleChart
from Lushan.app.theme_pool.stock_table import StockTable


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

THEME_POOL_CONFIG_FILE = Path(ROOT) / "Lushan" / ".user_data" / "live_config_theme_pool.json"
ROW_H = 26
LIST_MAX = 80          # 悬浮列表「在池」最多显示行数


class ThemePoolTab:
	"""题材池 tab。数据层 ThemePoolData + 周期图 PoolCycleChart。"""

	def __init__(self, parent, app):
		self.parent = parent
		self.app = app
		self.data = ThemePoolData()
		self.live_config = LiveConfigStore(THEME_POOL_CONFIG_FILE)
		# 模型来源锁死「基线」（baseline_models 档案）——2026-11-09 用户定：
		# 本 tab 模型只用 baseline_models；详细配置「基线」勾选池置空、不参与过滤；
		# 配置走本 tab 私有 live_config_theme_pool.json，不与实盘 tab 共享防污染。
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
		toolbar = ctk.CTkFrame(self.parent, fg_color=CTkColors.TOPBAR_BG, height=52)
		toolbar.pack(side="top", fill=X, pady=(8, 6))
		toolbar.pack_propagate(False)

		ctk.CTkLabel(
			toolbar, text="系列", fg_color=CTkColors.TOPBAR_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(16, 6))
		self.series_var = tk.StringVar(value="")
		self.series_combo = ctk.CTkComboBox(
			toolbar, variable=self.series_var, state="readonly",
			font=(FONT_FAMILY, 12, "bold"), width=110, height=30,
			corner_radius=8, border_width=0,
			fg_color=CTkColors.CARD_ALT_BG, border_color=CTkColors.CARD_ALT_BG,
			button_color=CTkColors.CARD_ALT_BG, button_hover_color=CTkColors.BORDER_SOFT,
			text_color=CTkColors.TEXT, dropdown_fg_color=CTkColors.CARD_BG,
			dropdown_hover_color=CTkColors.CARD_ALT_BG,
			dropdown_text_color=CTkColors.TEXT, dropdown_font=(FONT_FAMILY, 12),
			command=self._on_series_selected)
		self.series_combo.pack(side=LEFT)

		ctk.CTkLabel(
			toolbar, text="版本", fg_color=CTkColors.TOPBAR_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(10, 6))
		self.version_var = tk.StringVar(value="")
		self.version_combo = ctk.CTkComboBox(
			toolbar, variable=self.version_var, state="readonly",
			font=(FONT_FAMILY, 12, "bold"), width=90, height=30,
			corner_radius=8, border_width=0,
			fg_color=CTkColors.CARD_ALT_BG, border_color=CTkColors.CARD_ALT_BG,
			button_color=CTkColors.CARD_ALT_BG, button_hover_color=CTkColors.BORDER_SOFT,
			text_color=CTkColors.TEXT, dropdown_fg_color=CTkColors.CARD_BG,
			dropdown_hover_color=CTkColors.CARD_ALT_BG,
			dropdown_text_color=CTkColors.TEXT, dropdown_font=(FONT_FAMILY, 12),
			command=self._on_version_selected)
		self.version_combo.pack(side=LEFT)

		ctk.CTkButton(
			toolbar, text="更新实盘",
			fg_color=CTkColors.BTN_PRIMARY_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.BTN_PRIMARY_HOVER, font=(FONT_FAMILY, 11, "bold"),
			height=32, corner_radius=8, cursor="hand2",
			command=self._on_update_live).pack(side=LEFT, padx=(12, 0))

		ctk.CTkButton(
			toolbar, text="详细配置",
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG, font=(FONT_FAMILY, 11, "bold"),
			height=32, corner_radius=8, cursor="hand2",
			command=self._open_config).pack(side=LEFT, padx=(12, 0))

		# 筛选池子 / 筛选股票（筛选后只展示对应的池子和股票）
		self._pool_q_var = tk.StringVar(value="")
		self._stock_q_var = tk.StringVar(value="")
		for label, var, width in (("筛选池子", self._pool_q_var, 130),
								  ("筛选股票", self._stock_q_var, 150)):
			ctk.CTkLabel(
				toolbar, text=label, fg_color=CTkColors.TOPBAR_BG,
				text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(14, 4))
			entry = ctk.CTkEntry(
				toolbar, textvariable=var, width=width, height=30,
				corner_radius=8, border_width=1, border_color=CTkColors.BORDER_SOFT,
				fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
				placeholder_text="名称/代码", font=(FONT_FAMILY, 12))
			entry.pack(side=LEFT)
		self._pool_q_var.trace_add("write", lambda *_: self._apply_filters())
		self._stock_q_var.trace_add("write", lambda *_: self._apply_filters())

		self._status_var = tk.StringVar(value="")
		ctk.CTkLabel(
			toolbar, textvariable=self._status_var, fg_color=CTkColors.TOPBAR_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(16, 0))

		# 统计条：当前模型 / fee 等配置 / 当前池
		stats_bar = ctk.CTkFrame(self.parent, fg_color=CTkColors.SHELL_BG, height=22)
		stats_bar.pack(side="top", fill=X, padx=(16, 16), pady=(0, 2))
		stats_bar.pack_propagate(False)
		self._stats_var = tk.StringVar(value="")
		ctk.CTkLabel(
			stats_bar, textvariable=self._stats_var, fg_color=CTkColors.SHELL_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side=LEFT)

		main_area = ctk.CTkFrame(self.parent, fg_color=CTkColors.SHELL_BG)
		main_area.pack(fill=BOTH, expand=True, pady=(0, 10))

		self._build_sidebar(main_area)

		right = ctk.CTkFrame(main_area, fg_color=CTkColors.SHELL_BG)
		right.pack(side=LEFT, fill=BOTH, expand=True)
		self.chart_wrap = ctk.CTkFrame(right, fg_color=CTkColors.CHART_WRAP_BG, height=340)
		self.chart_wrap.pack(fill=X, pady=(6, 0))
		# 关键：不吃 matplotlib 画布的请求高（随 DPI 可达 ~700px+），否则 pack 超额会把
		# 后面的 info/table 挤成 0×0 不显示。固定 340 高 + 表格吃剩余空间，且图可折叠。
		self.chart_wrap.pack_propagate(False)
		self._chart_collapsed = False
		self.chart = PoolCycleChart(self.chart_wrap, on_hover=self._show_tdi)

		# 底部：信息框 + 「当日/全部在池」切换 + 个股列表（实盘表风格）
		info_frame = ctk.CTkFrame(right, fg_color=CTkColors.CARD_BG, height=58)
		info_frame.pack(fill=X, pady=(6, 0))
		info_frame.pack_propagate(False)
		self._info_frame = info_frame
		self._info_box = ctk.CTkTextbox(
			info_frame, fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT,
			font=(FONT_FAMILY, 13), wrap="none", height=52)
		self._info_box.pack(side=LEFT, fill=BOTH, expand=True, padx=(8, 4), pady=5)
		self._info_box.insert("end", "悬浮周期曲线看指日个股；静止显示当天（build 最后交易日）")
		self._info_box.configure(state="disabled")
		self._pool_mode = "当日"
		self._last_shown_tdi = None
		self._mode_btns = {}
		for _name in ("当日", "全部在池"):
			_btn = ctk.CTkButton(
				info_frame, text=_name, width=76, height=28, corner_radius=8,
				border_width=0, font=(FONT_FAMILY, 11, "bold"),
				command=lambda v=_name: self._on_pool_mode(v))
			_btn.pack(side=RIGHT, padx=(0, 8))
			self._mode_btns[_name] = _btn
		self._chart_toggle_btn = ctk.CTkButton(
			info_frame, text="收起图", width=76, height=28, corner_radius=8,
			border_width=0, font=(FONT_FAMILY, 11, "bold"),
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.MUTED,
			hover_color=CTkColors.CARD_BG, command=self._toggle_chart)
		self._chart_toggle_btn.pack(side=RIGHT, padx=(0, 8))
		self._sync_mode_buttons()
		table_frame = ctk.CTkFrame(right, fg_color=CTkColors.CARD_BG)
		table_frame.pack(fill=BOTH, expand=True, pady=(4, 0))
		self._stock_table = StockTable(table_frame, on_double_click=self._open_stock_detail)

	def _build_sidebar(self, parent):
		"""左侧池子列表（自绘 Canvas 行，600+ 池不卡）。"""
		self._sidebar_w = 236
		frame = ctk.CTkFrame(parent, fg_color=CTkColors.TOPBAR_BG, width=self._sidebar_w)
		frame.pack(side=LEFT, fill=Y)
		frame.pack_propagate(False)
		ctk.CTkLabel(
			frame, text="题材池", fg_color=CTkColors.TOPBAR_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(anchor="w", padx=12, pady=(8, 2))
		self._pool_canvas = ThemedCanvas(frame, theme_key="TOPBAR_BG", highlightthickness=0)
		scroll = ctk.CTkScrollbar(frame, orientation="vertical",
								  command=self._pool_canvas.yview)
		self._pool_canvas.configure(yscrollcommand=scroll.set)
		self._pool_canvas.pack(side=LEFT, fill=BOTH, expand=True)
		scroll.pack(side=RIGHT, fill=Y)
		bind_wheel(self._pool_canvas, self._on_wheel)
		self._pool_canvas.bind("<Button-1>", self._on_pool_click)
		register_theme_callback(self._redraw_pool_list)

	def _on_wheel(self, event, horizontal: bool = False):
		if not horizontal:
			self._pool_canvas.yview_scroll(wheel_units(event), "units")

	# ==================== 池子列表 ====================
	def _apply_filters(self):
		if not self._named:
			return
		pq = self._pool_q_var.get().strip()
		sq = self._stock_q_var.get().strip().lower()
		items = [(k, name, self._named.get(k, [])) for k, name, _ in self._pools]
		out = []
		for key, name, stocks in items:
			if pq and pq not in name:
				continue
			if sq:
				matches = [s for s in stocks if sq in s[0].lower() or sq in s[1].lower()]
				if not matches:
					continue
				out.append((key, name, len(stocks), len(matches)))
			else:
				out.append((key, name, len(stocks), len(stocks)))
		self._visible = out
		self._redraw_pool_list()

	def _redraw_pool_list(self):
		cv = self._pool_canvas
		cv.delete("all")
		tc = get_current_colors()
		w = self._sidebar_w - 16
		self._rows = []
		y = 0
		for key, name, n_total, n_match in self._visible:
			y0, y1 = y, y + ROW_H
			selected = (key == self._selected_pool)
			if selected:
				cv.create_rectangle(4, y0, w, y1,
									fill=tc.get("BTN_PRIMARY_BG", "#2563eb"), outline="")
			cv.create_text(12, (y0 + y1) // 2, anchor="w", text=name[:14],
						   fill=tc.get("BTN_PRIMARY_TEXT", "#fff") if selected
						   else tc.get("TEXT", "#ddd"),
						   font=(FONT_FAMILY, 12, "bold" if selected else "normal"))
			if n_match != n_total:
				cnt = f"{n_match}/{n_total}"
			else:
				_a = self._active.get(key)      # 无筛选：显示当日家数（与排序一致）
				cnt = str(_a["n_today"]) if _a else str(n_total)
			cv.create_text(w - 10, (y0 + y1) // 2, anchor="e", text=cnt,
						   fill=tc.get("MUTED", "#888"), font=(FONT_FAMILY, 10))
			self._rows.append((y0, y1, key))
			y = y1
		cv.configure(scrollregion=(0, 0, w, max(y, 1)))

	def _on_pool_click(self, event):
		y = self._pool_canvas.canvasy(event.y)
		for y0, y1, key in self._rows:
			if y0 <= y < y1:
				self._select_pool(key)
				return

	# ==================== 池选择 / 加载 ====================
	def _start_base_load(self):
		self._status_var.set("正在加载题材池数据…")

		def work():
			self.data.ensure_base()
			st_all = self.data.state_all()
			latest = self.data.latest_tdi()
			# 「今天有波」= 当前波覆盖到数据最新交易日；今天没波的题材不展示（如文化传媒）。
			# ★ 波口径 = 最后特征处理口径（theme_state_causal 的 w_idx 段，零加工）：
			# 当前波 = 最新行所在的 w_idx 段；只保留该波的行——历史波一个都不展示。
			active = {}
			for e, g in st_all.groupby("entity_id"):
				if int(g.tdi.max()) != latest:
					continue
				g = g.sort_values("tdi").reset_index(drop=True)
				cur_w = int(g.w_idx.iloc[-1])
				state_view = g[g.w_idx == cur_w].reset_index(drop=True)
				peak_row = state_view.loc[state_view.w_ratio.idxmax()]
				wd = dict(t0=int(state_view.tdi.iloc[0]), tp=int(peak_row.tdi),
						  t1=int(state_view.tdi.iloc[-1]),
						  peak=float(state_view.w_peak.iloc[-1]))
				n_today = int(round(float(state_view.w_ratio.iloc[-1])
									* float(state_view.w_peak.iloc[-1])))
				active[int(e)] = dict(state=state_view, wave=wd,
									  wave_no=cur_w + 1, n_today=n_today)
			pools = sorted(((e, self.data.pool_name(e), a["n_today"])
							for e, a in active.items()), key=lambda x: -x[2])
			named = {e: self.data.pool_stocks(e) for e, _, _ in pools}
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
			self._status_var.set(f"题材池数据加载失败: {err['e']}")
			return
		self._pools, self._named, self._active, self._latest = result["r"]
		self._status_var.set(
			f"当天=build 最后交易日 {self.data.date_of(self._latest)}（非系统时间）· "
			f"今日在波题材 {len(self._pools)} 个")
		self._apply_filters()
		self._refresh_model_list()
		if self._visible:
			self._select_pool(self._visible[0][0])

	def _select_pool(self, key):
		self._selected_pool = key
		self._redraw_pool_list()
		self._refresh_stats()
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

	def _set_info(self, text):
		self._info_box.configure(state="normal")
		self._info_box.delete("1.0", "end")
		self._info_box.insert("end", text)
		self._info_box.configure(state="disabled")

	def _toggle_chart(self):
		"""折叠/展开周期图；折叠后表格吃满剩余空间。"""
		if self._chart_collapsed:
			self.chart_wrap.pack(fill=X, pady=(6, 0), before=self._info_frame)
			self._chart_collapsed = False
			self._chart_toggle_btn.configure(text="收起图")
		else:
			self.chart_wrap.pack_forget()
			self._chart_collapsed = True
			self._chart_toggle_btn.configure(text="展开图")

	def _open_stock_detail(self, code):
		"""双击个股 → 复用实盘详情页（LiveDetailView，与实盘 tab 同组件）。"""
		from Lushan.ui.dialogs import show_alert
		from Lushan.data.manager import DataManager
		store = DataManager().store
		series, version = self.series_var.get(), self.version_var.get()
		model_key = f"{series}:{version}" if series and series != "(无)" and version else ""
		if not model_key or not store.has_model(model_key):
			show_alert(self.app.root, "无数据",
					   "当前没有该模型的实盘数据，详情页需要实盘记录。", level="warn")
			return
		self._detail_saved = (self._selected_pool, self._pool_q_var.get(),
							  self._stock_q_var.get(), self._pool_mode)
		from Lushan.ui.theme import current_chart_theme_key
		from Lushan.app.live_detail import LiveDetailView
		self._detail_view = LiveDetailView(
			self.parent, self.app, store=store, model_key=model_key,
			chart_theme_key=current_chart_theme_key(),
			on_back=self._on_detail_back, initial_code=code,
			filtered_stock_codes=[str(s["code"]) for s in self._stock_table.rows])

	def _on_detail_back(self):
		"""详情页返回：LiveDetailView 已清空 parent，重建本 tab 并恢复状态。"""
		self._detail_view = None
		saved_key, pq, sq, mode = self._detail_saved
		self._build_ui()
		self._pool_mode = mode
		self._sync_mode_buttons()
		self._pool_q_var.set(pq)
		self._stock_q_var.set(sq)
		self._apply_filters()
		self._refresh_model_list()
		if saved_key in self._active:
			self._select_pool(saved_key)
		elif self._visible:
			self._select_pool(self._visible[0][0])

	def _on_pool_mode(self, name):
		if name == self._pool_mode:
			return
		self._pool_mode = name
		self._sync_mode_buttons()
		self._show_tdi(self._last_shown_tdi)

	def _sync_mode_buttons(self):
		for name, btn in self._mode_btns.items():
			on = name == self._pool_mode
			btn.configure(
				fg_color=CTkColors.BTN_PRIMARY_BG if on else CTkColors.CARD_ALT_BG,
				hover_color=CTkColors.BTN_PRIMARY_HOVER if on else CTkColors.CARD_BG,
				text_color=CTkColors.BTN_PRIMARY_TEXT if on else CTkColors.MUTED)

	def _table_row(self, s, code, name, new=False):
		mark = []
		if new:
			mark.append("新加入")
		if s is not None and int(s.get("is_leader", 0) or 0):
			mark.append("★龙头")
		if s is not None:
			state = CH_LABEL.get(int(s["ch"]), "?")
			b = s["boards"]
			boards = f"{int(b)}板" if pd.notna(b) and int(b) > 0 else ""
		else:
			state, boards = "其他", ""
		return dict(code=code, name=name, state=state, boards=boards,
					mark=" ".join(mark))

	def _fill_stock_table(self, tdi):
		"""个股列表：「当日」=该日在池·当日有事件；「全部在池」=波内截至该日累积池全体。"""
		day = self._wave_df[(self._wave_df.tdi == tdi) & (self._wave_df.in_pool > 0)]
		by_code = {str(s["code"]): s for _, s in day.iterrows()}
		out = []
		if self._pool_mode == "全部在池":
			a = self._active[self._selected_pool]
			for code, first_tdi in self.data.wave_pool(
					self._selected_pool, a["wave"]["t0"], tdi):
				name = stock_code_to_name(code) or code
				if not self._stock_ok(code, name):
					continue
				out.append(self._table_row(by_code.get(code), code, name,
										   new=(first_tdi == tdi)))
		else:
			for _, s in day.iterrows():
				code = str(s["code"])
				name = stock_code_to_name(code) or code
				if not self._stock_ok(code, name):
					continue
				out.append(self._table_row(s, code, name,
										   new=int(s["is_new_entry"]) > 0))
		self._stock_table.set_rows(out[:LIST_MAX])

	def _stock_ok(self, code: str, name: str) -> bool:
		q = self._stock_q_var.get().strip().lower()
		return (not q) or q in code.lower() or q in name.lower()

	def _show_tdi(self, tdi):
		"""悬浮看指日、静止/移出看当天（build 最后交易日）：信息框 + 个股列表。"""
		if self._selected_pool is None:
			return
		if tdi is None:
			tdi = self._latest
		if tdi is None:
			return
		self._last_shown_tdi = tdi
		if self._selected_pool == NON_POOL:
			self._set_info(f"[非池子题材 {len(self._named.get(NON_POOL, []))} 只 · 无波状态]")
			self._stock_table.set_rows([
				dict(code=c, name=n, state="-", boards="", mark="")
				for c, n in self._named.get(NON_POOL, [])[:LIST_MAX]
				if self._stock_ok(c, n)])
			return
		if self._state_df is None or self._wave_df is None:
			return
		rows = self._state_df[self._state_df.tdi == tdi]
		if rows.empty:
			self._set_info(f"{self.data.date_of(tdi)}：该日无状态行")
			self._stock_table.set_rows([])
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
		head = (f"{self.data.date_of(tdi)} · tdi {tdi} · 波#{int(r['w_idx']) + 1}（当前波）· "
				f"阶段【{phase}】· 生命周期 {self.data.date_of(wd['t0'])}→{self.data.date_of(wd['t1'])}"
				f"（{wd['t1'] - wd['t0'] + 1} 天 · 峰值日 {self.data.date_of(wd['tp'])}）· "
				f"波龄 {int(r['w_age'])} 天 · {'峰值后' if rel >= 0 else '峰值前'} {abs(rel)} 天 · "
				f"衰竭计数 {int(r['w_decay'])}")
		head2 = (f"波强度 {r['w_ratio']:.2f}（当日 {int(round(float(r['w_ratio']) * float(r['w_peak'])))} 家 / "
				 f"本波峰值 {int(r['w_peak'])} 家）· 池 {int(r['w_pool'])} · "
				 f"留存 {r['w_retain']:.2f} · 新血 {r['w_newshare']:.2f} · 个股【{self._pool_mode}】")
		self._set_info(head + "\n" + head2)
		self._fill_stock_table(tdi)

	# ==================== 模型 / 配置 ====================
	def _refresh_model_list(self):
		registered = sorted({k.partition(":")[0] for k in available_machine_baseline_keys()})
		visible = registered or ["(无)"]
		self.series_combo.configure(values=visible)
		last = self.live_config.last_model()
		current = self.series_var.get()
		if last and last[0] in visible:
			target = last[0]
		elif current in visible:
			target = current
		else:
			target = visible[0]
		if target != current:
			self.series_var.set(target)
			if not (last and target == last[0]):
				self.version_var.set("")
		self._refresh_version_list()

	def _refresh_version_list(self):
		series = self.series_var.get()
		try:
			versions = (available_machine_versions(series, self._model_source)
						if series and series != "(无)" else ["best"])
		except Exception:
			versions = ["best"]
		self.version_combo.configure(values=versions)
		if self.version_var.get() not in versions:
			last = self.live_config.last_model()
			if last and last[0] == series and last[1] in versions:
				self.version_var.set(last[1])
			else:
				self.version_var.set("best" if "best" in versions else versions[0])
		self._persist_model()
		self._refresh_stats()

	def _on_series_selected(self, value):
		self.version_var.set("")
		self._refresh_version_list()

	def _on_version_selected(self, value):
		self._persist_model()
		self._refresh_stats()

	def _persist_model(self):
		s, v = self.series_var.get(), self.version_var.get()
		if s and s != "(无)" and v:
			self.live_config.set_last_model(s, v)
			self.live_config.save()

	def _refresh_stats(self):
		s = self.series_var.get()
		prof = self.live_config.profile(s) if s and s != "(无)" else {}
		fb = prof.get("fee_buy_bps", 2.5)
		fs = prof.get("fee_sell_bps", 12.5)
		mode = "单票资金" if prof.get("mode", "perstock") == "perstock" else "资金池"
		pool_txt = ""
		if self._selected_pool is not None:
			pool_txt = " · 当前池 " + (self._pool_name(self._selected_pool)
									  if self._selected_pool != NON_POOL else "非池子题材")
		self._stats_var.set(
			f"模型 {s}:{self.version_var.get()} · {mode} 名额 {prof.get('n_slots', 5)} · "
			f"fee 买 {fb}bp / 卖 {fs}bp{pool_txt}")

	def _open_config(self):
		from Lushan.app.live.config_dialog import open_live_config_dialog
		# 模型选择 = 基线系列（与下拉框同源）；勾选默认置空、不参与过滤（2026-11-09 用户定）
		baseline = sorted({k.partition(":")[0] for k in available_machine_baseline_keys()})
		open_live_config_dialog(self.app.root, self.live_config, [],
		                                title="题材池详细配置",
		                                on_saved=self._refresh_stats,
		                                store=None,
		                                baseline_series=baseline,
		                                current_series=self.series_var.get())

	def _on_update_live(self):
		"""跑实盘：委托实盘 tab 的 LivePredictMixin 同一管线（进度在实盘 tab 终端显示），
		模型/配置/来源用本 tab 的（来源=基线，配置=live_config_theme_pool.json）。"""
		from Lushan.ui.dialogs import show_alert
		series, version = self.series_var.get(), self.version_var.get()
		if not series or series == "(无)" or not version:
			show_alert(self.app.root, "未选模型", "请先选择系列与版本。", level="warn")
			return
		self.app.live_tab._on_update_clicked(
			model_key=f"{series}:{version}",
			live_config=self.live_config,
			model_source="基线")
