#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘详情-K线面板 mixin: on-demand loading / viewport / minimap / clicks."""

import threading
from tkinter import BOTH, LEFT, RIGHT, X, StringVar
import customtkinter as ctk
from typing import Dict, Optional

import pandas as pd
from matplotlib.figure import Figure

from Lushan.ui.chart import ChartRenderer
from Lushan.ui.theme import CHART_THEMES, CTkColors, FONT_FAMILY, ThemedCanvas, ThemedFigureCanvas, c
from Lushan.ui.dialogs import show_limit_reason
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live_detail.chart_panel")


class ChartPanelMixin:
	"""右侧K线图表：按需加载、视口平移缩放、minimap、点击事件。"""

	_single_stock_cache: Dict[str, pd.DataFrame] = {}

	def _build_chart_panel(self):
		right = ctk.CTkFrame(self._paned, fg_color=CTkColors.CHART_WRAP_BG)
		self._paned.add(right, minsize=600)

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
		ctk.CTkLabel(
			info_bar, textvariable=self._chart_stats_var,
			fg_color=CTkColors.CHART_WRAP_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(16, 8))

		# Subchart metric selector.
		self._subchart_var = StringVar(value="成交量")
		subchart_combo = ctk.CTkComboBox(
			info_bar, variable=self._subchart_var, state="readonly", font=(FONT_FAMILY, 11), width=90,
			values=["成交量", "换手率"])
		subchart_combo.pack(side=RIGHT)
		subchart_combo.bind("<<ComboboxSelected>>", self._on_subchart_changed)

		ctk.CTkLabel(
			info_bar, text="副图:", fg_color=CTkColors.CHART_WRAP_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 9)).pack(side=RIGHT)

		# Chart area.
		chart_card = ctk.CTkFrame(
			right, fg_color=CTkColors.CHART_WRAP_BG,
			border_width=1, border_color=CTkColors.BORDER_SOFT)
		chart_card.pack(fill=BOTH, expand=True, pady=(0, 6))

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
		self.canvas.mpl_connect("button_press_event", self._on_chart_click)

		# Navigation bar.
		nav_bar = ctk.CTkFrame(chart_card, fg_color=CTkColors.CHART_WRAP_BG, height=32)
		nav_bar.pack(fill=X, pady=(4, 0))
		nav_bar.pack_propagate(False)

		self._btn_nav_left = ctk.CTkButton(
			nav_bar, text="<", fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 12, "bold"), command=lambda: self._pan_chart(-10))
		self._btn_nav_left.pack(side=LEFT, padx=(0, 4))

		self._btn_nav_right = ctk.CTkButton(
			nav_bar, text=">", fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 12, "bold"), command=lambda: self._pan_chart(10))
		self._btn_nav_right.pack(side=LEFT, padx=(0, 4))

		self._btn_nav_end = ctk.CTkButton(
			nav_bar, text="最新 >|", fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 12, "bold"), command=self._pan_to_end)
		self._btn_nav_end.pack(side=LEFT, padx=(0, 8))

		self._view_label_var = StringVar(value="")
		ctk.CTkLabel(
			nav_bar, textvariable=self._view_label_var,
			fg_color=CTkColors.CHART_WRAP_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 9)).pack(side=LEFT)

		ctk.CTkLabel(
			nav_bar, text="拖拽K线区域可左右滑动 | ←→键步进",
			fg_color=CTkColors.CHART_WRAP_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 9)).pack(side=RIGHT)

		# Minimap.
		self._minimap_canvas = ThemedCanvas(
			chart_card, theme_key="CARD_BG", height=24)
		self._minimap_canvas.pack(fill=X, pady=(2, 0))
		self._minimap_canvas.bind("<Button-1>", self._on_minimap_click)

		# Bind chart interaction events.
		tk_widget = self.canvas.get_tk_widget()
		tk_widget.bind("<ButtonPress-1>", self._on_chart_press)
		tk_widget.bind("<B1-Motion>", self._on_chart_drag)
		tk_widget.bind("<ButtonRelease-1>", self._on_chart_release)
		tk_widget.bind("<MouseWheel>", self._on_chart_scroll)
		tk_widget.bind("<Button-4>", self._on_chart_scroll)
		tk_widget.bind("<Button-5>", self._on_chart_scroll)
		tk_widget.bind("<Left>", lambda e: self._pan_chart(-3))
		tk_widget.bind("<Right>", lambda e: self._pan_chart(3))
		tk_widget.bind("<Shift-Left>", lambda e: self._pan_chart(-20))
		tk_widget.bind("<Shift-Right>", lambda e: self._pan_chart(20))
		tk_widget.configure(takefocus=True)
		tk_widget.bind("<FocusIn>", lambda e: None)  # allow focus

		# Bottom stats.
		self._stats_frame = ctk.CTkFrame(chart_card, fg_color=CTkColors.CHART_WRAP_BG, height=28)
		self._stats_frame.pack(fill=X, pady=(2, 4))

	def _select_stock(self, code: str):
		self._selected_code = code
		stocks = self.store.stock_records(self.model_key)
		rec = stocks.get(code, {})
		name = rec.get("name", "") or self.data.stock_code_to_name(code) or ""
		self._chart_stock_var.set(f"{name}  {code}")

		# Try per-stock cache first.
		ohlc_df = self._single_stock_cache.get(code)
		if ohlc_df is not None:
			self._on_stock_kline_loaded(code, ohlc_df, rec)
			return

		# Load from parquet on demand.
		self._chart_stats_var.set("加载K线中…")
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
				from Lushan.pipelines.data import load_stock_kline
				df = load_stock_kline(
					code, seq_len=self._seq_len, last_date=self._last_date)
				_post(lambda: self._on_stock_kline_loaded(code, df, rec))
			except Exception as exc:
				logger.warning("load kline failed for %s: %s", code, exc)
				_post(lambda: self._on_stock_kline_loaded(code, None, rec))

		threading.Thread(target=_worker, daemon=True).start()

	def _on_stock_kline_loaded(self, code: str, ohlc_df: Optional[pd.DataFrame], rec: dict):
		# 异步回调可能晚于视图销毁（如加载中点了“返回”）：控件不在则直接放弃。
		if not self._minimap_canvas.winfo_exists():
			return
		# Cache the result.
		if ohlc_df is not None:
			self._single_stock_cache[code] = ohlc_df

		if ohlc_df is None or ohlc_df.empty:
			self._chart_stats_var.set("无K线数据（该股票可能不在预测集中）")
			self._full_df = None
			self._full_markers = []
			return

		# Build markers from store history (already in "YYYY-MM-DD" format).
		history = rec.get("history", [])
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

		self._chart_stats_var.set(
			f"买:{n_buy}  卖:{n_sell}  交易:{trade_count}次  "
			f"{trade_stats_txt}"
			f"净值:{nav:.4f}  收益:{terminal_ret * 100:+.2f}%  "
			f"π买:{p_buy:.3f}  π卖:{p_sell:.3f}  π持:{p_hold:.3f}  π观:{p_observe:.3f}"
		)

	def _draw_chart_viewport(self):
		"""Draw the current viewport slice of the K-line chart."""
		if self._full_df is None or self._full_df.empty:
			return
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

		self._update_view_label()
		self._draw_minimap()

	def _draw_chart_viewport_fast(self):
		"""Redraw the current viewport in-place for smoother drag/scroll/pan."""
		if self._full_df is None or self._full_df.empty:
			return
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

		self._update_view_label()
		self._draw_minimap()

	def _pan_chart(self, delta: int):
		"""Pan the chart by *delta* bars (negative = left/older)."""
		if self._full_df is None:
			return
		total = len(self._full_df)
		self._view_start = max(0, min(self._view_start + delta, total - self._view_window))
		self._draw_chart_viewport_fast()

	def _pan_to_end(self):
		"""Jump to the most recent bars."""
		if self._full_df is None:
			return
		self._view_start = max(0, len(self._full_df) - self._view_window)
		self._draw_chart_viewport_fast()

	def _update_view_label(self):
		"""Update the viewport position label."""
		if self._full_df is None:
			self._view_label_var.set("")
			return
		total = len(self._full_df)
		end = min(self._view_start + self._view_window, total)
		try:
			d_start = self._full_df.iloc[self._view_start]["date"].strftime("%m-%d")
			d_end = self._full_df.iloc[end - 1]["date"].strftime("%m-%d")
		except Exception:
			d_start = d_end = ""
		self._view_label_var.set(
			f"{d_start}~{d_end}  ({self._view_start + 1}-{end}/{total})"
		)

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

	def _on_chart_scroll(self, event):
		if self._full_df is None:
			return
		if event.num == 4 or (hasattr(event, "delta") and event.delta > 0):
			self._pan_chart(-5)
		else:
			self._pan_chart(5)

	def _draw_minimap(self):
		"""Draw a small overview bar showing the viewport position."""
		cv = self._minimap_canvas
		if not cv.winfo_exists():
			return
		cv.delete("all")
		if self._full_df is None or self._full_df.empty:
			return
		cv.update_idletasks()
		w = cv.winfo_width()
		if w < 10:
			return
		total = len(self._full_df)
		bar_w = max(1.0, w / total)
		closes = self._full_df["close"].values
		c_min, c_max = float(closes.min()), float(closes.max())
		c_range = c_max - c_min if c_max > c_min else 1.0

		# Draw mini candlestick bars.
		for i in range(total):
			row = self._full_df.iloc[i]
			o, cl = float(row["open"]), float(row["close"])
			color = c(CTkColors.DANGER) if cl >= o else c(CTkColors.SUCCESS)
			x0 = i * bar_w
			y_pct = 1.0 - (cl - c_min) / c_range
			bar_h = max(1, int(20 * y_pct))
			cv.create_rectangle(x0, 22 - bar_h, x0 + bar_w, 22, fill=color, outline="")

		# Draw markers on minimap.
		date_to_idx = {}
		for i in range(total):
			date_to_idx[self._full_df.iloc[i]["date"].strftime("%Y-%m-%d")] = i
		for m in self._full_markers:
			idx = date_to_idx.get(m["date"])
			if idx is not None:
				x = idx * bar_w + bar_w / 2
				mc = "#ff2b2b" if m["action"] == "buy" else "#2f7bff"
				cv.create_text(x, 4, text="▲" if m["action"] == "buy" else "▼",
					fill=mc, font=(FONT_FAMILY, 6), anchor="n")

		# Draw viewport rectangle.
		vx0 = self._view_start * bar_w
		vx1 = min((self._view_start + self._view_window) * bar_w, w)
		cv.create_rectangle(vx0, 0, vx1, 24,
			outline=c(CTkColors.ACCENT), width=2, fill="")

	def _on_minimap_click(self, event):
		"""Jump to the clicked position on the minimap."""
		if self._full_df is None:
			return
		c = self._minimap_canvas
		w = c.winfo_width()
		if w < 10:
			return
		total = len(self._full_df)
		clicked_idx = int(event.x / w * total)
		self._view_start = max(0, min(clicked_idx - self._view_window // 2, total - self._view_window))
		self._draw_chart_viewport()

	def _on_subchart_changed(self, _event=None):
		self._subchart_metric_key = "turnover" if self._subchart_var.get() == "换手率" else "volume"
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
			self.app.root.after_idle(self._show_limit_reason, dict(hit))

	def _show_limit_reason(self, hit: dict):
		"""Show limit-up/down reason dialog for a clicked candle."""
		code = self._selected_code or ""
		name = self.data.stock_code_to_name(code) or ""
		show_limit_reason(self.app.root, self.app.limit_reason_store, code, name, hit)
