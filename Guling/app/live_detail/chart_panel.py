#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘详情-K线面板 mixin: on-demand loading / viewport / clicks."""

import threading
from tkinter import BOTH, LEFT, RIGHT, X, Y, StringVar
import customtkinter as ctk
from typing import Dict, Optional

import pandas as pd
from matplotlib.figure import Figure
from matplotlib.patches import FancyBboxPatch, Rectangle
from matplotlib.transforms import IdentityTransform

from Guling.ui.chart import ChartRenderer
from Guling.ui.theme import CHART_THEMES, CTkColors, FONT_FAMILY, ThemedCanvas, ThemedFigureCanvas
from Guling.app.live_detail.limit_panel import LimitReasonPanel, load_limit_events
from Guling.ui.helpers import bind_wheel, wheel_units
from AshareData.utils.log_util import get_logger

logger = get_logger("Guling.live_detail.chart_panel")


class ChartPanelMixin:
	"""右侧K线图表：按需加载、视口平移缩放、点击事件。"""

	_single_stock_cache: Dict[str, pd.DataFrame] = {}
	# 悬浮卡片像素尺寸/布局常量（mpl 显示坐标 y 向上，定位 O(1)）
	_CARD_W, _CARD_H = 236, 128
	_BAR_H, _ROW_STEP = 12, 20

	def _build_chart_panel(self):
		# K线保持手工 Canvas 布局，原因和报告分别放入独立标签页。
		from Guling.ui.detail_tabs import DetailTabs
		self._detail_tabs = DetailTabs(self._paned, command=self._detail_tab_changed)
		self._paned.add(self._detail_tabs, minsize=600)
		for title in ("K线", "涨跌停原因", "报告"):
			self._detail_tabs.add(title)
		outer = self._detail_tabs.tab("K线")
		vcanvas = ThemedCanvas(outer, theme_key="CHART_WRAP_BG", highlightthickness=0)
		scroll = ctk.CTkScrollbar(outer, orientation="vertical", command=vcanvas.yview)
		vcanvas.configure(yscrollcommand=scroll.set)
		scroll.pack(side=RIGHT, fill=Y)
		vcanvas.pack(side=LEFT, fill=BOTH, expand=True)
		right = ctk.CTkFrame(outer, fg_color=CTkColors.CHART_WRAP_BG)
		win = vcanvas.create_window((0, 0), window=right, anchor="nw")
		right.bind("<Configure>", lambda e: vcanvas.configure(scrollregion=vcanvas.bbox("all")))
		vcanvas.bind("<Configure>", self._on_right_view_resize)
		self._right_canvas = vcanvas
		self._right_win = win
		self._right_outer = outer
		# 顶层滚轮绑定：控件级处理器（K 线 Shift 平移 / 长文区滚文本）先截断，
		# 其余位置滚轮 = 右栏整页下滑。
		for _seq in ("<MouseWheel>", "<Button-4>", "<Button-5>", "<Shift-MouseWheel>"):
			self.app.root.bind(_seq, self._on_page_wheel, add="+")

		# Info bar.
		info_bar = ctk.CTkFrame(right, fg_color=CTkColors.CHART_WRAP_BG, height=36)
		info_bar.pack(fill=X, pady=(6, 2))
		info_bar.pack_propagate(False)

		self._chart_stock_var = StringVar(value="请选择股票")
		ctk.CTkLabel(
			info_bar, textvariable=self._chart_stock_var,
			fg_color=CTkColors.CHART_WRAP_BG, text_color=CTkColors.TEXT,
			font=(FONT_FAMILY, 13, "bold")).pack(side=LEFT)

		self._chart_stats_var = StringVar(value="")
		readout = ctk.CTkLabel(
			info_bar, textvariable=self._chart_stats_var,
			fg_color=CTkColors.CHART_WRAP_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11))
		readout.pack(side=LEFT, padx=(16, 8))
		from Guling.ui.hover_kline import ChartReadout
		self._chart_readout = ChartReadout(readout, self._chart_stats_var, self._price_preview,
			lambda day: dict(code=self._selected_code, name=self._chart_stock_name, day=day),
			lambda: self._chart_stats_text)

		# Subchart metric selector.
		self._subchart_var = StringVar(value="成交量")
		subchart_combo = ctk.CTkComboBox(
			info_bar, variable=self._subchart_var, state="readonly", font=(FONT_FAMILY, 11), width=90,
			values=["成交量", "换手率"], command=self._on_subchart_changed)
		subchart_combo.pack(side=RIGHT)

		ctk.CTkLabel(
			info_bar, text="副图:", fg_color=CTkColors.CHART_WRAP_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 9)).pack(side=RIGHT)

		# Chart area.
		chart_card = ctk.CTkFrame(
			right, fg_color=CTkColors.CHART_WRAP_BG,
			border_width=1, border_color=CTkColors.BORDER_SOFT)
		# Chart area：高度动态吃满可视区（_on_right_view_resize）。
		self._chart_card = chart_card
		chart_card.pack(fill=X, pady=(0, 6))
		chart_card.pack_propagate(False)
		chart_card.configure(height=600)

		chart_theme = CHART_THEMES.get(self.chart_theme_key, CHART_THEMES["dark"])
		self.figure = Figure(figsize=(12, 5.9), dpi=100, facecolor=chart_theme["figure_bg"])
		gs = self.figure.add_gridspec(3, 1, height_ratios=[7, 2.2, 2.2], hspace=0.05)
		self.ax_price = self.figure.add_subplot(gs[0])
		self.ax_volume = self.figure.add_subplot(gs[1], sharex=self.ax_price)
		self.ax_macd = self.figure.add_subplot(gs[2], sharex=self.ax_price)
		self.figure.subplots_adjust(left=0.035, right=0.965, top=0.955, bottom=0.12, hspace=0.07)
		for ax in (self.ax_price, self.ax_volume, self.ax_macd):
			ax.set_facecolor(chart_theme["axes_bg"])

		self.canvas = ThemedFigureCanvas(
			self.figure, master=chart_card,
			get_bg=lambda: CHART_THEMES.get(self.chart_theme_key, CHART_THEMES["dark"]).get("figure_bg", "#000000"),
			on_theme_change=lambda: self._draw_chart_viewport())
		self.canvas.widget.pack(fill=BOTH, expand=True)
		self.chart_renderer = ChartRenderer(self.figure, self.ax_price, self.ax_volume, self.ax_macd, self.canvas)
		self.chart_renderer.on_hover = self._on_kline_hover
		self.chart_renderer.on_hover_bar = self._on_hover_bar
		self._hover_hist = {}
		self._hover_card_arts = []
		self._chart_stats_text = ""
		self.canvas.mpl_connect("button_press_event", self._on_chart_click)

		# Bind chart interaction events.
		tk_widget = self.canvas.get_tk_widget()
		tk_widget.bind("<ButtonPress-1>", self._on_chart_press)
		tk_widget.bind("<B1-Motion>", self._on_chart_drag)
		tk_widget.bind("<ButtonRelease-1>", self._on_chart_release)
		bind_wheel(tk_widget, self._on_chart_scroll)
		tk_widget.bind("<Left>", lambda e: self._pan_chart(-3))
		tk_widget.bind("<Right>", lambda e: self._pan_chart(3))
		tk_widget.bind("<Shift-Left>", lambda e: self._pan_chart(-20))
		tk_widget.bind("<Shift-Right>", lambda e: self._pan_chart(20))
		tk_widget.configure(takefocus=True)
		tk_widget.bind("<FocusIn>", lambda e: None)  # allow focus

		# Bottom stats.
		self._stats_frame = ctk.CTkFrame(chart_card, fg_color=CTkColors.CHART_WRAP_BG, height=28)
		self._stats_frame.pack(fill=X, pady=(2, 4))

		# 涨跌停原因独立标签页，空记录时显示状态提示。
		reasons = ctk.CTkScrollableFrame(self._detail_tabs.tab("涨跌停原因"))
		reasons.pack(fill=BOTH, expand=True)
		self._limit_status = ctk.CTkLabel(reasons, text="请选择股票", text_color=CTkColors.MUTED)
		self._limit_status.pack(anchor="w", padx=12, pady=12)
		self._limit_panel = LimitReasonPanel(reasons)

	def _select_stock(self, code: str):
		self._selected_code = code
		self._detail_tab_changed()
		self._limit_panel.set_events([])
		self._limit_status.configure(text=f"{code} · 正在加载涨跌停原因…")
		self._hide_hover_card()
		stocks = self.store.stock_records(self.model_key)
		rec = stocks.get(code, {})
		name = rec.get("name", "") or self.data.stock_code_to_name(code) or ""
		self._chart_stock_name = name
		self._chart_readout.reset()
		self._chart_stock_var.set(f"{name}  {code}")
		self._fetch_limit_events(code)

		# Try per-stock cache first.
		# key 含 _last_date：数据日期更新后旧缓存自动失效（2026-12-09 修复：原来只按
		# code 缓存，bucket 更新到新日期后仍命中旧 K 线，需手动刷新才重载）。
		cache_key = (f"{code}#1430#{self._last_date}" if getattr(self, "_c1430", False)
					 else f"{code}#{self._last_date}")
		ohlc_df = self._single_stock_cache.get(cache_key)
		if ohlc_df is not None:
			self._on_stock_kline_loaded(code, ohlc_df, rec)
			return

		# Load from parquet on demand.
		self._chart_stats_text = "加载K线中…"
		self._chart_stats_var.set(self._chart_stats_text)
		self._full_df = None
		self._full_markers = []

		def _post(fn):
			# 窗口/应用可能在加载期间被销毁：after 失败时静默放弃回调。
			try:
				self.app.root.after(0, fn)
			except Exception:
				pass

		def _worker():
			try:
				from Guling.pipelines.data import load_stock_kline
				df = load_stock_kline(
					code, seq_len=self._seq_len, last_date=self._last_date,
					c1430=getattr(self, "_c1430", False))
				_post(lambda: self._on_stock_kline_loaded(code, df, rec))
			except Exception as exc:
				logger.warning("load kline failed for %s: %s", code, exc)
				_post(lambda: self._on_stock_kline_loaded(code, None, rec))

		threading.Thread(target=_worker, daemon=True).start()

	def _on_stock_kline_loaded(self, code: str, ohlc_df: Optional[pd.DataFrame], rec: dict):
		# 异步回调可能晚于视图销毁（如加载中点了“返回”）：控件不在则直接放弃。
		if not self.canvas.get_tk_widget().winfo_exists():
			return
		# Cache the result.
		if ohlc_df is not None:
			_ck = (f"{code}#1430#{self._last_date}" if getattr(self, "_c1430", False)
				   else f"{code}#{self._last_date}")
			self._single_stock_cache[_ck] = ohlc_df

		if ohlc_df is None or ohlc_df.empty:
			self._chart_stats_text = "无K线数据（该股票可能不在预测集中）"
			self._chart_stats_var.set(self._chart_stats_text)
			self._full_df = None
			self._full_markers = []
			return

		# Build markers from store history (already in "YYYY-MM-DD" format).
		history = self.store.stock_history(self.model_key, code)
		self._hover_hist = {str(h.get("date", ""))[:10]: h for h in history}
		markers = []
		for h in history:
			action = str(h.get("action", "")).lower()
			if action not in ("buy", "sell"):
				continue
			date_str = str(h.get("date", ""))[:10]
			if date_str and date_str != "0000-00-00":
				markers.append({"date": date_str, "action": action})

		# Store full data for viewport scrolling.
		self._full_df = ohlc_df
		self._full_markers = markers
		# Default: show the most recent _view_window bars.
		total = len(ohlc_df)
		self._view_start = max(0, total - self._view_window)

		self._draw_chart_viewport()

		# Update stats.
		n_buy = sum(1 for m in markers if m["action"] == "buy")
		n_sell = sum(1 for m in markers if m["action"] == "sell")
		trade_count = int(rec.get("trade_count", 0))
		nav = float(rec.get("nav", 1.0))
		terminal_ret = float(rec.get("terminal_return", 0.0))
		if terminal_ret == 0.0:
			terminal_ret = self._calc_return_from_history(history)
		probs = rec.get("last_action_probs", {})
		p_buy = probs.get("buy", 0.0)
		p_sell = probs.get("sell", 0.0)
		p_hold = probs.get("hold", 0.0)
		p_observe = probs.get("observe", 0.0)

		# 成交配对统计（买入→卖出）：胜率与平均持有天数。
		open_nav = None
		open_idx = 0
		wins = losses = 0
		holds: list = []
		for idx, h in enumerate(history):
			action_h = str(h.get("action", "")).lower()
			nav_h = float(h.get("nav", 1.0) or 1.0)
			if action_h == "buy":
				open_nav, open_idx = nav_h, idx
			elif action_h == "sell" and open_nav is not None:
				if nav_h > open_nav:
					wins += 1
				else:
					losses += 1
				holds.append(idx - open_idx)
				open_nav = None
		paired = wins + losses
		trade_stats_txt = f"胜率:{wins}/{paired}  " if paired else "胜率:—  "
		if holds:
			trade_stats_txt += f"均持:{sum(holds) / len(holds):.1f}天  "

		self._chart_stats_text = (
			f"买:{n_buy}  卖:{n_sell}  交易:{trade_count}次  "
			f"{trade_stats_txt}"
			f"净值:{nav:.4f}  收益:{terminal_ret * 100:+.2f}%  "
			f"π买:{p_buy:.3f}  π卖:{p_sell:.3f}  π持:{p_hold:.3f}  π观:{p_observe:.3f}"
		)
		self._chart_stats_var.set(self._chart_stats_text)

	def _draw_chart_viewport(self):
		"""Draw the current viewport slice of the K-line chart."""
		if self._full_df is None or self._full_df.empty:
			return
		self._hide_hover_card()
		total = len(self._full_df)
		self._view_start = max(0, min(self._view_start, total - self._view_window))
		end = min(self._view_start + self._view_window, total)
		df_slice = self._full_df.iloc[self._view_start:end].copy()

		# Filter markers to only those within the visible date range.
		visible_markers = []
		if not df_slice.empty:
			min_date = df_slice["date"].iloc[0]
			max_date = df_slice["date"].iloc[-1]
			for m in self._full_markers:
				try:
					d = pd.Timestamp(m["date"])
					if min_date <= d <= max_date:
						visible_markers.append(m)
				except Exception:
					pass

		chart_theme = CHART_THEMES.get(self.chart_theme_key, CHART_THEMES["dark"])
		try:
			self.chart_renderer.draw_with_markers(
				df_slice, chart_theme, visible_markers,
				chart_theme_key=self.chart_theme_key,
				subchart_metric_key=self._subchart_metric_key)
		except Exception as exc:
			logger.warning("chart draw failed: %s", exc)

	def _draw_chart_viewport_fast(self):
		"""Redraw the current viewport in-place for smoother drag/scroll/pan."""
		if self._full_df is None or self._full_df.empty:
			return
		self._hide_hover_card()
		total = len(self._full_df)
		self._view_start = max(0, min(self._view_start, total - self._view_window))
		end = min(self._view_start + self._view_window, total)
		df_slice = self._full_df.iloc[self._view_start:end]
		if df_slice.empty:
			return

		min_date = df_slice["date"].iloc[0]
		max_date = df_slice["date"].iloc[-1]
		visible_markers = [
			m for m in self._full_markers
			if min_date <= pd.Timestamp(m["date"]) <= max_date
		]

		chart_theme = CHART_THEMES.get(self.chart_theme_key, CHART_THEMES["dark"])
		try:
			self.chart_renderer.quick_draw(
				df_slice, chart_theme, visible_markers,
				chart_theme_key=self.chart_theme_key,
				subchart_metric_key=self._subchart_metric_key)
		except Exception as exc:
			logger.warning("fast chart draw failed: %s", exc)

	def _pan_chart(self, delta: int):
		"""Pan the chart by *delta* bars (negative = left/older)."""
		if self._full_df is None:
			return
		total = len(self._full_df)
		self._view_start = max(0, min(self._view_start + delta, total - self._view_window))
		self._draw_chart_viewport_fast()

	def _on_chart_press(self, event):
		self._drag_start_x = event.x
		self._drag_start_view = self._view_start
		self._was_dragging = False
		self.canvas.get_tk_widget().focus_set()

	def _on_chart_drag(self, event):
		if self._drag_start_x is None or self._full_df is None:
			return
		try:
			fig_w = self.figure.get_size_inches()[0] * self.figure.dpi
		except Exception:
			fig_w = 800
		pixels_per_bar = max(1.0, fig_w / self._view_window)
		dx = event.x - self._drag_start_x
		bar_delta = int(-dx / pixels_per_bar)
		new_start = max(0, min(
			self._drag_start_view + bar_delta,
			len(self._full_df) - self._view_window))
		if new_start != self._view_start:
			self._was_dragging = True
			self._view_start = new_start
			self._draw_chart_viewport_fast()

	def _on_chart_release(self, event):
		self._drag_start_x = None

	def _on_right_view_resize(self, event):
		"""右栏可视区变化：内层宽度跟随；K 线吃满可视高（恢复原布局观感）。"""
		self._right_canvas.itemconfigure(self._right_win, width=event.width)
		if getattr(self, "_chart_card", None) is not None:
			self._chart_card.configure(height=max(420, event.height - 50))

	def _on_page_wheel(self, event, horizontal: bool = False):
		"""顶层滚轮：事件落在右栏内才整页下滑（其它区域各有自己的滚轮）。"""
		canvas = getattr(self, "_right_canvas", None)
		if canvas is None or not canvas.winfo_exists():
			return
		w = getattr(event, "widget", None)
		outer = getattr(self, "_right_outer", None)
		while w is not None:
			if w is outer:
				canvas.yview_scroll(wheel_units(event), "units")
				return
			w = getattr(w, "master", None)

	def _on_chart_scroll(self, event, horizontal: bool = False):
		"""Shift+滚轮 = 平移 K 线（截断）；普通滚轮放行 → 右栏整页下滑。"""
		if not horizontal and not (getattr(event, "state", 0) & 0x0001):
			return
		if self._full_df is None:
			return "break"
		bars = wheel_units(event, win_step=5)
		if bars:
			self._pan_chart(bars)
		return "break"

	def _on_subchart_changed(self, value=None):
		# command= 会把选中的文本传进来；不依赖 CTk 的 variable 同步。
		label = value or self._subchart_var.get()
		self._subchart_metric_key = "turnover" if label == "换手率" else "volume"
		if self._full_df is not None:
			self._draw_chart_viewport()

	def _on_chart_click(self, event):
		"""Handle matplotlib click: check for limit-hit regions.
		Ignores clicks that were actually drag gestures."""
		if getattr(event, "button", None) != 1:
			return
		if self._was_dragging:
			return
		hit = self.chart_renderer.find_limit_hit(event.xdata, event.ydata, event.inaxes)
		if hit:
			self.app.root.after_idle(self._focus_limit_event, dict(hit))

	def _focus_limit_event(self, hit: dict):
		"""点 K 线涨跌停标记 → 原因面板跳到该日事件（弹窗退役）。"""
		self._detail_tabs.set("涨跌停原因")
		self._limit_panel.show_date(str(hit.get("date_key", "")))

	def _fetch_limit_events(self, code: str):
		"""后台加载该股涨跌停事件 → 原因面板（与 K 线加载并行）。"""
		def _post(fn):
			try:
				self.app.root.after(0, fn)
			except Exception:
				pass

		def _worker():
			try:
				evs = load_limit_events(code)
			except Exception as exc:
				logger.warning("load limit events failed for %s: %s", code, exc)
				evs = []
			_post(lambda: self._on_limit_events_loaded(code, evs))

		threading.Thread(target=_worker, daemon=True).start()

	def _on_limit_events_loaded(self, code: str, events: list):
		if code != self._selected_code:
			return
		try:
			if not self.canvas.get_tk_widget().winfo_exists():
				return
		except Exception:
			return
		self._limit_status.configure(text=f"{code} · 涨跌停原因" if events else f"{code} · 暂无涨跌停原因记录")
		self._limit_panel.set_events(events)

	def _on_kline_hover(self, text):
		"""悬停K线 → K线框上面信息栏展示该K线信息；移出恢复交易统计。"""
		self._chart_readout.update(text)

	# ---------- K线悬浮窗（mpl 图层半透明玻璃卡：操作徽标 + 逐日概率条） ----------
	def _on_hover_bar(self, date_label, event):
		"""悬停蜡烛 → 半透明玻璃卡展示当日操作+概率（mpl 图层，无 Tk 控件）；移出隐藏。"""
		if not date_label or event is None or getattr(self, "figure", None) is None:
			self._hide_hover_card()
			return
		h = (getattr(self, "_hover_hist", None) or {}).get(str(date_label)[:10]) or {}
		self._show_hover_card(float(event.x), float(event.y), str(h.get("action", "") or ""),
						  h.get("probs") or {}, str(date_label)[:10])

	def _show_hover_card(self, cx, cy, action, probs, date_label):
		"""在图表显示层叠画玻璃卡：阴影 + 半透明圆角底 + 日期徽标 + 4 条粗概率条。"""
		self._hide_hover_card()
		fig = self.figure
		fw, fh = fig.bbox.width, fig.bbox.height
		W, H = self._CARD_W, self._CARD_H
		pad = 18.0
		x0 = cx + pad
		yb = cy - pad - H           # mpl 显示坐标 y 向上：卡片落光标右下
		if x0 + W > fw - 4:
			x0 = cx - pad - W        # 右侧放不下 → 翻左边
		if yb < 4:
			yb = cy + pad            # 下侧放不下 → 翻上方
		x0 = max(2.0, min(x0, fw - W - 2))
		yb = max(2.0, min(yb, fh - H - 2))
		yt = yb + H
		bg, border, txt, title = self._glass_colors()
		arts = []

		def _p(patch):
			# 图形 patch 必须挂到 figure 且显式 IdentityTransform（显示像素坐标）；
			# transform=None 会退化成 figure 比例坐标，patch 位置全错。
			patch.set_transform(IdentityTransform())
			fig.add_artist(patch)
			arts.append(patch)
			return patch

		add = arts.append
		# 阴影 + 半透明玻璃底（真 alpha：蜡烛透出，卡片有浮感）
		_p(FancyBboxPatch((x0 + 2, yb - 3), W, H, boxstyle="round,pad=0,rounding_size=14",
					  facecolor="#000000", alpha=0.24, edgecolor="none", zorder=20))
		_p(FancyBboxPatch((x0, yb), W, H, boxstyle="round,pad=0,rounding_size=14",
					  facecolor=bg, alpha=0.76, edgecolor=border, linewidth=1.0, zorder=21))
		# 日期 + 操作徽标（胶囊）
		add(fig.text(x0 + 14, yt - 20, date_label, color=title, fontsize=11,
					 fontweight="bold", ha="left", va="center",
					 transform=IdentityTransform(), zorder=23))
		act_cn = {"buy": "买入", "sell": "卖出", "hold": "持有", "observe": "观察"}.get(action, "")
		badge = act_cn or "—"
		bw = 14 + 13 * len(badge)
		bcx, bcy = x0 + W - 12 - bw / 2, yt - 20
		badge_fill = self._action_color(action) if act_cn else border
		_p(FancyBboxPatch((bcx - bw / 2, bcy - 11), bw, 22,
					  boxstyle="round,pad=0,rounding_size=11",
					  facecolor=badge_fill, alpha=0.92, edgecolor="none", zorder=22))
		add(fig.text(bcx, bcy, badge, fontsize=10, fontweight="bold",
					 color=CHART_THEMES.get(self.chart_theme_key, CHART_THEMES["dark"]).get("price_box_text", "#ffffff"),
					 ha="center", va="center", transform=IdentityTransform(), zorder=23))
		# 分隔线
		_p(Rectangle((x0 + 12, yt - 38), W - 24, 1.0, facecolor=border, alpha=0.55,
					 edgecolor="none", zorder=22))
		# 4 条粗概率条（12px 胶囊，行距 20px）
		for i, key in enumerate(("buy", "sell", "hold", "observe")):
			label = {"buy": "买入", "sell": "卖出", "hold": "持有", "observe": "观察"}[key]
			v = max(0.0, min(1.0, float(probs.get(key, 0.0) or 0.0)))
			yc = yt - 56 - i * self._ROW_STEP
			add(fig.text(x0 + 14, yc, label, color=txt, fontsize=10, alpha=0.92,
						 ha="left", va="center", transform=IdentityTransform(), zorder=23))
			bx1, bwid, bh = x0 + 56, 112.0, float(self._BAR_H)
			_p(FancyBboxPatch((bx1, yc - bh / 2), bwid, bh,
						  boxstyle=f"round,pad=0,rounding_size={bh / 2:g}",
						  facecolor=border, alpha=0.45, edgecolor="none", zorder=22))
			if v > 0.004:
				_p(FancyBboxPatch((bx1, yc - bh / 2), max(3.0, bwid * v), bh,
							  boxstyle=f"round,pad=0,rounding_size={bh / 2:g}",
							  facecolor=self._action_color(key), alpha=0.95,
							  edgecolor="none", zorder=23))
			add(fig.text(x0 + W - 14, yc, f"{v * 100:.0f}%", color=title, fontsize=10,
						 fontweight="bold", ha="right", va="center",
						 transform=IdentityTransform(), zorder=23))
		self._hover_card_arts = arts

	def _hide_hover_card(self):
		for a in (getattr(self, "_hover_card_arts", None) or []):
			try:
				a.remove()
			except Exception:
				pass   # 图表重绘(ax.clear)后残留引用：移除失败无害
		self._hover_card_arts = []

	def _action_color(self, key):
		th = CHART_THEMES.get(self.chart_theme_key, CHART_THEMES["dark"])
		return {"buy": th["up"], "sell": th["down"], "hold": th["ma10"]}.get(
			key, th.get("tick", "#8899b0"))

	def _glass_colors(self):
		th = CHART_THEMES.get(self.chart_theme_key, CHART_THEMES["dark"])
		if self.chart_theme_key == "dark":
			return "#182233", "#2c3c58", th.get("text", "#c0ccdf"), th.get("title_text", "#f0f4fa")
		return "#ffffff", "#d8dee9", th.get("text", "#1f2937"), th.get("title_text", "#111827")
