#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""训练图表视图 mixin: 图表构建 / 主题 / 重绘 / 点击."""

from tkinter import BOTH, LEFT, TOP, X
import tkinter as tk
import customtkinter as ctk

import pandas as pd

from matplotlib.figure import Figure


from Lushan.ui.theme import (
	CHART_THEMES,
	CTkColors,
	FONT_FAMILY,
	ThemedFigureCanvas,
	get_chart_theme,
	find_chart_theme_key_by_label)
from Lushan.ui.dialogs import (
	show_limit_reason)
from Lushan.ui.chart import ChartContext, ChartRenderer


class ChartViewMixin:
	"""训练图表：画布构建、主题切换、重绘与涨停原因点击。"""

	def _build_theme_selector(self, parent: tk.Widget):
		ctk.CTkLabel(
			parent, text="K线主题",
			text_color=CTkColors.MUTED, fg_color=CTkColors.TOPBAR_BG,
			font=(FONT_FAMILY, 11, "bold")).pack(side=LEFT, padx=(0, 10))
		self.theme_option = ctk.CTkComboBox(
			parent, variable=self.chart_theme_var,
			values=[theme["label"] for theme in CHART_THEMES.values()],
			state="readonly", width=90,
			font=(FONT_FAMILY, 11, "bold"), command=self._on_theme_combobox_selected)
		self.theme_option.pack(side=LEFT)

	def _build_subchart_selector(self, parent: tk.Widget):
		ctk.CTkLabel(
			parent, text="副图",
			text_color=CTkColors.MUTED, fg_color=CTkColors.TOPBAR_BG,
			font=(FONT_FAMILY, 11, "bold")).pack(side=LEFT, padx=(16, 10))
		self.subchart_option = ctk.CTkComboBox(
			parent, variable=self.subchart_metric_var,
			values=["成交量", "换手率"],
			state="readonly", width=120,
			font=(FONT_FAMILY, 11, "bold"), command=self._on_subchart_metric_selected)
		self.subchart_option.pack(side=LEFT)

	def _build_chart_area(self, parent: tk.Widget):
		self._hover_var = tk.StringVar(value="")
		hover_bar = ctk.CTkFrame(parent, fg_color=CTkColors.CHART_WRAP_BG, height=26)
		hover_bar.pack(side=TOP, fill=X)
		hover_bar.pack_propagate(False)
		readout = ctk.CTkLabel(
			hover_bar, textvariable=self._hover_var, anchor="w",
			text_color=CTkColors.TEXT, fg_color=CTkColors.CHART_WRAP_BG,
			font=(FONT_FAMILY, 11))
		readout.pack(side=LEFT, padx=6)
		from Lushan.ui.hover_kline import ChartReadout
		self._chart_readout = ChartReadout(readout, self._hover_var, self._price_preview, self._training_preview)

		chart_card = ctk.CTkFrame(parent, fg_color=CTkColors.CHART_WRAP_BG, border_width=1, border_color=CTkColors.BORDER_SOFT)
		chart_card.pack(side=TOP, fill=BOTH, expand=True)

		theme = CHART_THEMES[self.chart_theme_key]
		self.figure = Figure(figsize=(12, 5.9), dpi=100, facecolor=theme["figure_bg"])
		gs = self.figure.add_gridspec(3, 1, height_ratios=[7, 2.2, 2.2], hspace=0.05)
		self.ax_price = self.figure.add_subplot(gs[0])
		self.ax_volume = self.figure.add_subplot(gs[1], sharex=self.ax_price)
		self.ax_macd = self.figure.add_subplot(gs[2], sharex=self.ax_price)
		self.figure.subplots_adjust(left=0.035, right=0.965, top=0.955, bottom=0.12, hspace=0.07)
		for ax in (self.ax_price, self.ax_volume, self.ax_macd):
			ax.set_facecolor(theme["axes_bg"])
			ax.set_axisbelow(True)
			ax.tick_params(axis="x", colors=theme["tick"], labelbottom=False)
			ax.tick_params(axis="y", colors=theme["tick"])
			for spine in ax.spines.values():
				spine.set_color(theme["spine"])

		self.canvas = ThemedFigureCanvas(
			self.figure, master=chart_card,
			get_bg=lambda: self._current_chart_theme().get("figure_bg", "#000000"),
			on_theme_change=self._on_chart_theme_changed)
		self.canvas.widget.pack(side=TOP, fill=BOTH, expand=True)
		self.chart_renderer = ChartRenderer(self.figure, self.ax_price, self.ax_volume, self.ax_macd, self.canvas)
		self.chart_renderer.on_hover = self._on_kline_hover
		self.canvas.mpl_connect("button_press_event", self._on_chart_click)
		self._build_bottom_info(chart_card)

	def _current_chart_theme(self) -> dict:
		return get_chart_theme(self.chart_theme_key)

	def _on_theme_combobox_selected(self, _value=None):
		self.chart_theme_key = find_chart_theme_key_by_label(self.chart_theme_var.get(), self.chart_theme_key)
		self.figure.set_facecolor(self._current_chart_theme()["figure_bg"])
		self._redraw_current_chart()

	def _on_subchart_metric_selected(self, value=None):
		# command= 会把选中的文本传进来；不依赖 CTk 的 variable 同步。
		label = value or self.subchart_metric_var.get()
		self.subchart_metric_key = "turnover" if label == "换手率" else "volume"
		self._redraw_current_chart()

	def _on_chart_theme_changed(self):
		"""Called by ThemedFigureCanvas on theme toggle.  Updates figure
		colours immediately but defers the expensive redraw until the tab
		becomes visible (avoids white flash on hidden canvas)."""
		self._chart_theme_dirty = True
		theme = self._current_chart_theme()
		self.figure.set_facecolor(theme["figure_bg"])
		for ax in (self.ax_price, self.ax_volume, self.ax_macd):
			ax.set_facecolor(theme["axes_bg"])
		try:
			self.canvas.get_tk_widget().configure(bg=theme["figure_bg"])
		except Exception:
			pass

	def _redraw_current_chart(self):
		# Always sync figure/axes backgrounds with the current chart theme,
		# even when df_round is empty (e.g. after a theme toggle before any
		# round is loaded).  Canvas border is handled by ThemedFigureCanvas.
		theme = self._current_chart_theme()
		self.figure.set_facecolor(theme["figure_bg"])
		for ax in (self.ax_price, self.ax_volume, self.ax_macd):
			ax.set_facecolor(theme["axes_bg"])
		try:
			self.canvas.get_tk_widget().configure(bg=theme["figure_bg"])
		except Exception:
			pass
		self._chart_theme_dirty = False
		if self.df_round.empty:
			return
		self._draw_chart(self.df_round.copy() if self.round_finished else self.df_round.iloc[:self.reveal_idx].copy())

	def _draw_chart(self, df_vis: pd.DataFrame, action_log=None):
		ctx = ChartContext(
			theme=self._current_chart_theme(), subchart_metric_key=self.subchart_metric_key,
			action_log=self.action_log if action_log is None else action_log,
			round_finished=self.round_finished,
			human_machine_enabled=self._effective_human_machine_enabled(),
			machine_instant_reference=self._effective_machine_instant_reference(),
			machine_prediction=self.app.machine.prediction)
		self.chart_renderer.draw(df_vis, ctx)

	def _on_chart_click(self, event):
		if getattr(event, "button", None) != 1:
			return
		hit = self.chart_renderer.find_limit_hit(event.xdata, event.ydata, event.inaxes)
		if hit:
			self.app.root.after_idle(self._show_limit_reason_for_hit, dict(hit))

	def _show_limit_reason_for_hit(self, hit: dict):
		show_limit_reason(self.app.root, self.app.limit_reason_store, self.code, self.stock_name, hit)

	def _on_kline_hover(self, text):
		"""悬停K线 → K线框上面信息栏展示该K线信息。"""
		self._chart_readout.update(text)
