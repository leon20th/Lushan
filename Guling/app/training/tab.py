#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""K线训练营 tab: interactive trading practice (assembled from mixins)."""

from __future__ import annotations

from tkinter import BOTH, LEFT, RIGHT, TOP, BOTTOM, X, Y, StringVar
import tkinter as tk
import customtkinter as ctk

import numpy as np
import pandas as pd


from AshareData.utils.exchanges_utils.stock_utils import list_stock_search_records, stock_code_to_name

from Guling.services.constants import (
	INITIAL_BARS,
	START_CASH,
	TOTAL_BARS)
from Guling.ui.theme import (
	CHART_THEMES,
	CTkColors,
	FONT_FAMILY,
	ThemedCanvas,
	ThemedText,
	get_current_colors,
	current_chart_theme_key,
	c)
from Guling.ui.helpers import (
	make_hpaned, sync_pnl_color, wheel_bindings, wheel_units)
from Guling.data.round_data import limit_state

from Guling.app.training.chart_view import ChartViewMixin
from Guling.app.training.dialogs import TrainingDialogsMixin
from Guling.app.training.machine_flow import MachineFlowMixin
from Guling.app.training.round_flow import RoundFlowMixin


class TrainingTab(RoundFlowMixin, MachineFlowMixin, TrainingDialogsMixin, ChartViewMixin):
	"""K线训练营 tab: builds its UI inside *parent* and uses shared services from *app*."""

	def __init__(self, parent: tk.Frame, app):
		self.parent = parent
		self.app = app  # Provides: root, history, machine, round_data, limit_reason_store, current_account, etc.

		self._init_round_state()
		self._init_trading_state()
		self._init_string_vars()
		self._build_ui()

	def _init_round_state(self):
		self.df_all = pd.DataFrame()
		self.df_round = pd.DataFrame()
		self.round_batch = None
		self._last_round_load_error = None
		self.code = ""
		self.stock_name = ""
		self.round_start_idx = 0
		self.reveal_idx = INITIAL_BARS
		self.round_finished = False
		self.session_round_history = []
		self.session_round_index = -1
		self.reviewing_previous_round = False
		self._pre_review_snapshot = None

	def _init_trading_state(self):
		self.cash = START_CASH
		self.position = 0
		self.shares = 0.0
		self.buy_price = None
		self.trade_records = []
		self.action_log = []

		self.current_price = 0.0
		self.round_start_price = 0.0
		self.round_end_price = 0.0
		self.round_start_cash = START_CASH
		self.machine_round_start_cash = START_CASH
		self.current_day_change = 0.0
		self.current_day_pct = 0.0
		self.current_turnover_rate = np.nan

		self.human_machine_enabled = False
		self.machine_instant_reference = False
		self._machine_job = None   # (round_key, thread)：后台机器预测任务（非阻塞 UI）
		self.subchart_metric_key = "volume"
		self.chart_theme_key = current_chart_theme_key()
		self._trade_button_layout_signature = None
		self._chart_theme_dirty = False
		self._last_round_stats = None
		self._last_round_machine = None
		self._review_human_machine_enabled = None
		self._review_machine_instant_reference = None

	def _init_string_vars(self):
		self.stock_title_var = StringVar(value="本期板块")
		self.info_var = StringVar(value="日期:-")
		self.info_change_var = StringVar(value="+0.00")
		self.info_pct_var = StringVar(value="+0.00%")
		self.info_turnover_var = StringVar(value="--")

		self.total_profit_var = StringVar(value="总收益: ¥0.00")
		self.round_profit_var = StringVar(value="本局收益率: 0.00%")
		self.interval_var = StringVar(value="区间涨幅: 0.00%")
		self.success_var = StringVar(value="成功率: 0.00%")

		self.history_rounds_var = StringVar(value="历史局数: 0")
		self.history_avg_ret_var = StringVar(value="历史总收益率: 0.00%")
		self.history_total_pnl_var = StringVar(value="历史累计收益: ¥0.00")
		self.history_winrate_var = StringVar(value="历史胜率: 0.00%")

		self.status_var = StringVar(value="")
		self.filter_summary_var = StringVar(value=self.app.round_data.filter_summary())
		self.subchart_metric_var = StringVar(value="成交量")
		self.chart_theme_var = StringVar(value=CHART_THEMES["dark"]["label"])

		self.metric_total_value_var = StringVar(value="¥0.00")
		self.metric_round_value_var = StringVar(value="0.00%")
		self.metric_success_value_var = StringVar(value="0.00%")
		self.metric_rounds_value_var = StringVar(value="0")
		self.metric_avg_ret_value_var = StringVar(value="0.00%")
		self.metric_total_pnl_value_var = StringVar(value="¥0.00")
		self.metric_hist_winrate_value_var = StringVar(value="0.00%")

		self.robot_metric_rounds_value_var = StringVar(value="0")
		self.robot_metric_avg_ret_value_var = StringVar(value="0.00%")
		self.robot_metric_total_pnl_value_var = StringVar(value="¥0.00")
		self.robot_metric_winrate_value_var = StringVar(value="0.00%")

		self.robot_card_subtitle_var = StringVar(value="当前模型账号: -")

	def _build_ui(self):
		self._build_top_bar()
		content = make_hpaned(self.parent)
		content.pack(side=TOP, fill=BOTH, expand=True, pady=(0, 10))
		self._build_left_panel(content)
		self._build_main_panel(content)
		self._layout_trade_buttons()
		self._refresh_history_summary()

	def _build_top_bar(self):
		top_bar = ctk.CTkFrame(self.parent, fg_color=CTkColors.TOPBAR_BG, height=52)
		top_bar.pack(side=TOP, fill=X, pady=(8, 6))
		top_bar.pack_propagate(False)

		account_top_row = ctk.CTkFrame(top_bar, fg_color=CTkColors.TOPBAR_BG)
		account_top_row.pack(side=LEFT, padx=(16, 0))

		ctk.CTkLabel(
			account_top_row, text="账户",
			text_color=CTkColors.MUTED, fg_color=CTkColors.TOPBAR_BG,
			font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(0, 8))

		self.account_option = ctk.CTkComboBox(
			account_top_row,
			variable=self.app.account_select_var,
			values=self.app.history.account_names(),
			state="readonly",
			font=(FONT_FAMILY, 12, "bold"), width=180,
			command=self.app._on_account_combobox_selected)
		self.account_option.pack(side=LEFT)

		action_row = ctk.CTkFrame(account_top_row, fg_color=CTkColors.TOPBAR_BG)
		action_row.pack(side=LEFT, padx=(10, 0))
		self.btn_create_account = self._make_toolbar_button(
			action_row, "新建", CTkColors.BTN_PRIMARY_BG, CTkColors.BTN_PRIMARY_HOVER, self.app._switch_or_create_account
		)
		self.btn_create_account.pack(side=LEFT)
		self.btn_logout_account = self._make_toolbar_button(
			action_row, "注销", CTkColors.BTN_DANGER_BG, CTkColors.BTN_DANGER_HOVER, self.app._logout_current_account
		)
		self.btn_logout_account.pack(side=LEFT, padx=(6, 0))

		filter_row = ctk.CTkFrame(account_top_row, fg_color=CTkColors.TOPBAR_BG)
		filter_row.pack(side=LEFT, padx=(14, 0))
		ctk.CTkLabel(
			filter_row, textvariable=self.filter_summary_var,
			text_color=CTkColors.MUTED, fg_color=CTkColors.TOPBAR_BG,
			font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(0, 10))
		self.btn_round_filter = self._make_toolbar_button(
			filter_row, "筛选设置", CTkColors.BTN_NEUTRAL_BG, CTkColors.BTN_NEUTRAL_HOVER, self._open_round_filter_dialog
		)
		self.btn_round_filter.pack(side=LEFT)

		theme_row = ctk.CTkFrame(top_bar, fg_color=CTkColors.TOPBAR_BG)
		theme_row.pack(side=RIGHT)
		self._build_theme_selector(theme_row)
		self._build_subchart_selector(theme_row)

	def _make_toolbar_button(self, parent, text, base, hover, command, text_color=None) -> ctk.CTkButton:
		if text_color is None:
			text_color = CTkColors.BTN_PRIMARY_TEXT if base == CTkColors.BTN_PRIMARY_BG else CTkColors.BTN_DANGER_TEXT if base == CTkColors.BTN_DANGER_BG else CTkColors.TEXT
		btn = ctk.CTkButton(
			parent, text=text, fg_color=base, text_color=text_color,
			hover_color=hover,
			font=(FONT_FAMILY, 11), height=32, corner_radius=8,
			cursor="hand2", command=command)
		return btn

	def _build_left_panel(self, parent: tk.Widget):
		left_panel = ctk.CTkFrame(
			parent, fg_color=CTkColors.PANEL_BG, width=320,
			border_width=1, border_color=CTkColors.BORDER_SOFT,
			corner_radius=12)
		parent.add(left_panel, width=320, minsize=260, padx=6, sticky="nsew")
		left_panel.pack_propagate(False)

		left_canvas = ThemedCanvas(left_panel, theme_key="PANEL_BG")
		left_canvas.pack(side=LEFT, fill=BOTH, expand=True)

		left_body = ctk.CTkFrame(
			left_canvas, fg_color=CTkColors.PANEL_BG,
			bg_color=CTkColors.PANEL_BG, corner_radius=0)
		left_canvas_window = left_canvas.create_window((0, 0), window=left_body, anchor="nw")
		left_body.bind("<Configure>", lambda _e: left_canvas.configure(scrollregion=left_canvas.bbox("all")))
		left_canvas.bind("<Configure>", lambda e: left_canvas.itemconfigure(left_canvas_window, width=e.width))
		self._bind_left_panel_wheel(left_canvas, left_panel)

		# Sync left_body fg with canvas bg in one atomic pass (avoids flicker
		# from the two updates happening in separate callback phases).
		def _sync_left_body_theme():
			tc = get_current_colors()
			try:
				left_body.configure(fg_color=tc["PANEL_BG"])
			except Exception:
				pass
		left_canvas._on_theme_change = _sync_left_body_theme

		self._build_pnl_hero_banner(left_body)
		self._build_round_stats_card(left_body)
		self._build_history_stats_card(left_body)
		self._build_model_history_card(left_body)

	def _bind_left_panel_wheel(self, left_canvas: tk.Canvas, left_panel: tk.Frame):
		def _wheel_scroll(event):
			units = wheel_units(event)
			if units == 0:
				return
			top, bottom = left_canvas.yview()
			if units < 0 and top <= 0.0:
				return
			if units > 0 and bottom >= 1.0:
				return
			left_canvas.yview_scroll(units, "units")

		def _event_in_left_panel(widget):
			while widget is not None:
				if widget == left_panel:
					return True
				widget = getattr(widget, "master", None)
			return False

		def _guard(event, horizontal: bool = False):
			if _event_in_left_panel(event.widget):
				_wheel_scroll(event)

		for wheel_event, callback in wheel_bindings(_guard):
			self.app.root.bind_all(wheel_event, callback, add="+")

	def _build_pnl_hero_banner(self, parent: tk.Widget):
		"""Hero banner at top of sidebar showing total P&L prominently."""
		banner = ctk.CTkFrame(
			parent, fg_color=CTkColors.CARD_ALT_BG,
			corner_radius=10, border_width=1, border_color=CTkColors.BORDER_SOFT)
		banner.pack(fill=X, padx=8, pady=(10, 6))

		# Gradient accent stripe
		accent_bar = ctk.CTkFrame(banner, fg_color=CTkColors.ACCENT, height=4, corner_radius=0)
		accent_bar.pack(fill=X)

		inner = ctk.CTkFrame(banner, fg_color=CTkColors.CARD_ALT_BG)
		inner.pack(fill=X, padx=14, pady=(12, 14))

		# Top label
		ctk.CTkLabel(
			inner, text="账户总资产", text_color=CTkColors.MUTED,
			fg_color=CTkColors.CARD_ALT_BG, font=(FONT_FAMILY, 11)
		).pack(anchor="w")

		# Large P&L value
		self.label_total = ctk.CTkLabel(
			inner, textvariable=self.metric_total_value_var,
			text_color=CTkColors.TEXT, fg_color=CTkColors.CARD_ALT_BG,
			font=(FONT_FAMILY, 28, "bold"), anchor="w")
		self.label_total.pack(anchor="w", pady=(2, 0))

		# Subtitle row: round return + interval return
		sub_row = ctk.CTkFrame(inner, fg_color=CTkColors.CARD_ALT_BG)
		sub_row.pack(fill=X, pady=(8, 0))

		self.label_round = ctk.CTkLabel(
			sub_row, textvariable=self.metric_round_value_var,
			text_color=CTkColors.TEXT, fg_color=CTkColors.CARD_ALT_BG,
			font=(FONT_FAMILY, 13, "bold"), anchor="w")
		self.label_round.pack(side=LEFT)

		ctk.CTkLabel(
			sub_row, text="  本局收益率",
			text_color=CTkColors.MUTED, fg_color=CTkColors.CARD_ALT_BG,
			font=(FONT_FAMILY, 11)).pack(side=LEFT)

		self.label_success = ctk.CTkLabel(
			sub_row, textvariable=self.metric_success_value_var,
			text_color=CTkColors.TEXT, fg_color=CTkColors.CARD_ALT_BG,
			font=(FONT_FAMILY, 13, "bold"))
		self.label_success.pack(side=RIGHT)

		ctk.CTkLabel(
			sub_row, text="成功率  ",
			text_color=CTkColors.MUTED, fg_color=CTkColors.CARD_ALT_BG,
			font=(FONT_FAMILY, 11)).pack(side=RIGHT)

	def _build_round_stats_card(self, parent: tk.Widget):
		"""Compact round info card (trade count, win rate bar)."""
		card = ctk.CTkFrame(
			parent, fg_color=CTkColors.CARD_BG, corner_radius=10,
			border_width=1, border_color=CTkColors.BORDER_SOFT)
		card.pack(fill=X, padx=8, pady=(0, 6))

		inner = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		inner.pack(fill=X, padx=14, pady=10)

		# Win-rate progress bar
		wr_header = ctk.CTkFrame(inner, fg_color=CTkColors.CARD_BG)
		wr_header.pack(fill=X)
		ctk.CTkLabel(
			wr_header, text="胜率", text_color=CTkColors.MUTED,
			fg_color=CTkColors.CARD_BG, font=(FONT_FAMILY, 11)).pack(side=LEFT)
		self.winrate_label = ctk.CTkLabel(
			wr_header, textvariable=self.metric_success_value_var,
			text_color=CTkColors.TEXT, fg_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 11, "bold"))
		self.winrate_label.pack(side=RIGHT)

		self.winrate_bar_bg = ctk.CTkFrame(
			inner, fg_color=CTkColors.CARD_ALT_BG, height=8, corner_radius=4)
		self.winrate_bar_bg.pack(fill=X, pady=(4, 0))
		self.winrate_bar_fill = ctk.CTkFrame(
			self.winrate_bar_bg, fg_color=CTkColors.WARN, height=8, corner_radius=4)
		self.winrate_bar_fill.place(relx=0, rely=0, relwidth=0.0, relheight=1.0)

	def _build_history_stats_card(self, parent: tk.Widget):
		"""Historical statistics with compact metric rows."""
		card = ctk.CTkFrame(
			parent, fg_color=CTkColors.CARD_BG, corner_radius=10,
			border_width=1, border_color=CTkColors.BORDER_SOFT)
		card.pack(fill=X, padx=8, pady=(0, 6))

		# Accent stripe
		ctk.CTkFrame(card, fg_color=CTkColors.WARN, height=3, corner_radius=0).pack(fill=X)

		# Title
		header = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		header.pack(fill=X, padx=14, pady=(10, 6))
		ctk.CTkLabel(
			header, text="历史统计", text_color=CTkColors.TEXT,
			fg_color=CTkColors.CARD_BG, font=(FONT_FAMILY, 13, "bold")
		).pack(side=LEFT)

		# Metric rows
		rows_frame = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		rows_frame.pack(fill=X, padx=14, pady=(0, 4))

		self.label_hist_rounds = self._make_metric_row(
			rows_frame, "局数", self.metric_rounds_value_var, accent=CTkColors.WARN)
		self.label_hist_avg_ret = self._make_metric_row(
			rows_frame, "总收益率", self.metric_avg_ret_value_var, accent=CTkColors.WARN)
		self.label_hist_total_pnl = self._make_metric_row(
			rows_frame, "累计收益", self.metric_total_pnl_value_var, accent=CTkColors.WARN)
		self.label_hist_winrate = self._make_metric_row(
			rows_frame, "历史胜率", self.metric_hist_winrate_value_var, accent=CTkColors.WARN)

		# Clear button
		clear_btn = ctk.CTkButton(
			card, text="清空历史", command=self._clear_current_account_history,
			fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.MUTED,
			hover_color=CTkColors.BTN_NEUTRAL_HOVER,
			font=(FONT_FAMILY, 11, "bold"), height=30, corner_radius=8, cursor="hand2")
		clear_btn.pack(fill=X, padx=14, pady=(4, 12))

	def _build_model_history_card(self, parent: tk.Widget):
		"""Model/AI history statistics card."""
		card = ctk.CTkFrame(
			parent, fg_color=CTkColors.CARD_BG, corner_radius=10,
			border_width=1, border_color=CTkColors.BORDER_SOFT)
		card.pack(fill=X, padx=8, pady=(0, 6))

		# Accent stripe
		ctk.CTkFrame(card, fg_color=CTkColors.WARN, height=3, corner_radius=0).pack(fill=X)

		# Title + subtitle
		header = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		header.pack(fill=X, padx=14, pady=(10, 2))
		ctk.CTkLabel(
			header, text="模型历史统计", text_color=CTkColors.TEXT,
			fg_color=CTkColors.CARD_BG, font=(FONT_FAMILY, 13, "bold")
		).pack(side=LEFT)

		ctk.CTkLabel(
			card, textvariable=self.robot_card_subtitle_var,
			text_color=CTkColors.MUTED, fg_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 10), anchor="w"
		).pack(fill=X, padx=14, pady=(0, 4))

		# Metric rows
		rows_frame = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		rows_frame.pack(fill=X, padx=14, pady=(0, 14))

		self.label_robot_rounds = self._make_metric_row(
			rows_frame, "局数", self.robot_metric_rounds_value_var, accent=CTkColors.WARN)
		self.label_robot_avg_ret = self._make_metric_row(
			rows_frame, "总收益率", self.robot_metric_avg_ret_value_var, accent=CTkColors.WARN)
		self.label_robot_total_pnl = self._make_metric_row(
			rows_frame, "累计收益", self.robot_metric_total_pnl_value_var, accent=CTkColors.WARN)
		self.label_robot_winrate = self._make_metric_row(
			rows_frame, "历史胜率", self.robot_metric_winrate_value_var, accent=CTkColors.WARN)

	def _make_metric_row(self, parent: tk.Widget, caption: str, value_var: StringVar, accent=None) -> ctk.CTkLabel:
		"""Create a single compact metric row with accent dot indicator."""
		accent_color = accent or CTkColors.ACCENT
		row = ctk.CTkFrame(parent, fg_color=CTkColors.CARD_BG)
		row.pack(fill=X, pady=3)

		# Accent dot — ThemedCanvas auto-updates bg on theme toggle
		dot = ThemedCanvas(row, theme_key="CARD_BG", width=10, height=10)
		dot.pack(side=LEFT, padx=(0, 8), pady=(4, 0))
		dot.create_oval(1, 1, 9, 9, fill=c(accent_color), outline="")

		def _sync_dot_theme():
			try:
				dot.delete("all")
				dot.create_oval(1, 1, 9, 9, fill=c(accent_color), outline="")
			except Exception:
				pass
		dot._on_theme_change = _sync_dot_theme

		# Caption
		ctk.CTkLabel(
			row, text=caption, text_color=CTkColors.MUTED,
			fg_color=CTkColors.CARD_BG, font=(FONT_FAMILY, 12), anchor="w"
		).pack(side=LEFT)

		# Value
		label = ctk.CTkLabel(
			row, textvariable=value_var, text_color=CTkColors.TEXT,
			fg_color=CTkColors.CARD_BG, font=(FONT_FAMILY, 13, "bold"), anchor="e")
		label.pack(side=RIGHT)
		return label

	def _build_main_panel(self, parent: tk.Widget):
		main_panel = ctk.CTkFrame(parent, fg_color=CTkColors.SHELL_BG)
		parent.add(main_panel, minsize=560, width=1500, sticky="nsew")
		from Guling.ui.hover_kline import HoverKline
		self._price_preview = HoverKline(self.parent)
		self._build_chart_area(main_panel)
		self._build_status_wrap(main_panel)
		self._build_action_bar(main_panel)

	def _build_bottom_info(self, parent: tk.Widget):
		bar = ctk.CTkFrame(parent, fg_color=CTkColors.CHART_WRAP_BG, height=34)
		bar.pack(fill=X)
		ctk.CTkLabel(bar, textvariable=self.info_var, text_color=CTkColors.TEXT, fg_color=CTkColors.CHART_WRAP_BG, font=(FONT_FAMILY, 11, "bold")).pack(side=LEFT, pady=(0, 8))
		self._info_static_label(bar, "涨跌", (14, 4))
		self.info_change_label = self._info_value_label(bar, self.info_change_var, CTkColors.DANGER, (0, 10))
		self._info_static_label(bar, "涨幅", (0, 4))
		self.info_pct_label = self._info_value_label(bar, self.info_pct_var, CTkColors.DANGER, (0, 10))
		self._info_static_label(bar, "换手率", (0, 4))
		self.info_turnover_label = self._info_value_label(bar, self.info_turnover_var, CTkColors.TEXT, (0, 10))
		self.interval_label = ctk.CTkLabel(bar, textvariable=self.interval_var, text_color=CTkColors.SUCCESS, fg_color=CTkColors.CHART_WRAP_BG, font=(FONT_FAMILY, 11, "bold"))
		self.interval_label.pack(side=LEFT, pady=(0, 8))
		for widget in (self.info_pct_label, self.info_change_label, self.interval_label):
			self._price_preview.bind_value(widget, self._training_preview)
		self.machine_info_label = ctk.CTkLabel(bar, textvariable=self.status_var, text_color=CTkColors.MUTED, fg_color=CTkColors.CHART_WRAP_BG, font=(FONT_FAMILY, 11))
		self.machine_info_label.pack(side=RIGHT, pady=(0, 8))

	def _info_static_label(self, parent, text, padx):
		ctk.CTkLabel(parent, text=text, text_color=CTkColors.MUTED, fg_color=CTkColors.CHART_WRAP_BG, font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=padx, pady=(0, 8))

	def _info_value_label(self, parent, var, color, padx) -> tk.Label:
		lbl = ctk.CTkLabel(parent, textvariable=var, text_color=color, fg_color=CTkColors.CHART_WRAP_BG, font=(FONT_FAMILY, 12, "bold"))
		lbl.pack(side=LEFT, padx=padx, pady=(0, 8))
		return lbl

	def _build_status_wrap(self, parent: tk.Widget):
		wrap = ctk.CTkFrame(parent, fg_color=CTkColors.CARD_BG, border_width=1, border_color=CTkColors.BORDER_SOFT, corner_radius=10)
		wrap.pack(fill=X, pady=(8, 6))
		ctk.CTkFrame(wrap, fg_color=CTkColors.ACCENT, width=4).pack(side=LEFT, fill=Y)
		self.status_text = ThemedText(
			wrap, bg_key="CARD_BG", fg_key="TEXT",
			height=6, font=(FONT_FAMILY, 13, "bold"), wrap="word",
			on_theme_change=self._apply_status_text_theme_tags)
		self.status_text.pack(fill=X, padx=18)
		self._price_preview.bind_value(self.status_text, self._training_preview, "interval_change")
		self._apply_status_text_theme_tags()
		self.status_text.configure(state=tk.DISABLED)

	def _apply_status_text_theme_tags(self):
		"""Update status_text tag colours to match the current theme."""
		tc = get_current_colors()
		try:
			self.status_text.tag_configure("normal", foreground=tc["TEXT"])
			self.status_text.tag_configure("warn", foreground=tc["WARN"])
			self.status_text.tag_configure("pos", foreground=tc["DANGER"])
			self.status_text.tag_configure("neg", foreground=tc["SUCCESS"])
		except Exception:
			pass

	def _build_action_bar(self, parent: tk.Widget):
		action_bar = ctk.CTkFrame(parent, fg_color=CTkColors.SHELL_BG)
		action_bar.pack(side=BOTTOM, fill=X, pady=(6, 4))
		self.action_bar_left = ctk.CTkFrame(action_bar, fg_color=CTkColors.SHELL_BG)
		self.action_bar_left.pack(side=LEFT)
		self.action_bar_right = ctk.CTkFrame(action_bar, fg_color=CTkColors.SHELL_BG)
		self.action_bar_right.pack(side=RIGHT)

		self.btn_previous_round = ctk.CTkButton(
			self.action_bar_left, text="上一局",
			fg_color=CTkColors.BTN_TOGGLE_OFF_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.BTN_TOGGLE_OFF_BG,
			font=(FONT_FAMILY, 13, "bold"), width=120, height=40,
			corner_radius=10, cursor="hand2", command=self._show_previous_round)
		self.btn_previous_round.pack(side=LEFT, padx=(0, 12))

		self.btn_human_machine = ctk.CTkButton(
			self.action_bar_left, text="人机共训: 关",
			fg_color=CTkColors.BTN_TOGGLE_OFF_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.BTN_TOGGLE_OFF_BG,
			font=(FONT_FAMILY, 12, "bold"), height=40,
			corner_radius=10, cursor="hand2", command=self._open_human_machine_dialog)
		self.btn_human_machine.pack(side=LEFT)

		# Buy button — RED (CN convention: red = buy/increase)
		self.btn_buy = ctk.CTkButton(
			self.action_bar_right, text="买入", command=self.action_buy,
			fg_color=CTkColors.BTN_DANGER_BG, hover_color=CTkColors.BTN_DANGER_HOVER,
			text_color=CTkColors.BTN_DANGER_TEXT,
			font=(FONT_FAMILY, 14, "bold"), width=120, height=40,
			corner_radius=10, cursor="hand2")
		self.btn_buy.pack(side=LEFT, padx=10)

		# Hold button — neutral
		hold_cfg = {"font": (FONT_FAMILY, 14, "bold"), "width": 120, "height": 40,
				   "fg_color": CTkColors.BTN_NEUTRAL_BG, "text_color": CTkColors.TEXT,
				   "hover_color": CTkColors.BTN_NEUTRAL_HOVER,
				   "corner_radius": 10, "cursor": "hand2"}
		self.btn_hold = ctk.CTkButton(self.action_bar_right, text="观望/持有", command=self.action_hold, **hold_cfg)
		self.btn_hold.pack(side=LEFT, padx=10)

		# Sell button — YELLOW accent
		self.btn_sell = ctk.CTkButton(
			self.action_bar_right, text="卖出", command=self.action_sell,
			fg_color=CTkColors.BTN_PRIMARY_BG, hover_color=CTkColors.BTN_PRIMARY_HOVER,
			text_color=CTkColors.BTN_PRIMARY_TEXT,
			font=(FONT_FAMILY, 14, "bold"), width=120, height=40,
			corner_radius=10, cursor="hand2")
		self.btn_sell.pack(side=LEFT, padx=10)

		self.btn_new_round = ctk.CTkButton(
			self.action_bar_right, text="再来一局",
			fg_color=CTkColors.BTN_TOGGLE_OFF_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.BTN_TOGGLE_OFF_BG,
			font=(FONT_FAMILY, 13, "bold"), width=120, height=40,
			corner_radius=10, cursor="hand2", command=self.start_new_round)
		self.btn_return_current_round = ctk.CTkButton(
			self.action_bar_right, text="返回当前局",
			fg_color=CTkColors.BTN_TOGGLE_OFF_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.BTN_TOGGLE_OFF_BG,
			font=(FONT_FAMILY, 13, "bold"), width=120, height=40,
			corner_radius=10, cursor="hand2", command=self._return_to_current_round)
		self.btn_previous_round.configure(state="disabled")

	def _set_status_rich(self, lines):
		self.status_text.configure(state=tk.NORMAL)
		self.status_text.delete("1.0", tk.END)
		for line_idx, chunks in enumerate(lines):
			for index, (text, tag) in enumerate(chunks):
				interval = text.startswith("区间涨幅") or (index and chunks[index-1][0].startswith("区间涨幅"))
				self.status_text.insert(tk.END, text, (tag, "interval_change") if interval else tag)
			if line_idx != len(lines) - 1:
				self.status_text.insert(tk.END, "\n", "normal")
		self.status_text.configure(state=tk.DISABLED)

	def _training_preview(self, day=None):
		from Guling.data.preview_bars import training_preview
		visible = self.df_round if self.round_finished else self.df_round.iloc[:self.reveal_idx]
		return training_preview(visible, self.action_log, finished=self.round_finished,
			code=self.code, name=self.stock_name, day=day)

	def _refresh_ui(self, action_log=None):
		self._price_preview.hide()
		self._chart_readout.reset()
		visible = self.df_round.copy() if self.round_finished else self.df_round.iloc[:self.reveal_idx].copy()
		self._refresh_price_readout(visible)

		interval_ret = self._interval_return(use_current=not self.round_finished)
		strategy_ret_live = self._strategy_return(use_current=True)
		total_profit = self._portfolio_value(self.current_price) - self.round_start_cash
		win_rate = self._win_rate()

		self.total_profit_var.set(f"总收益: ¥{total_profit:,.2f}")
		self.round_profit_var.set(f"本局收益率: {strategy_ret_live * 100:.2f}%")
		self.interval_var.set(f"{'区间涨幅' if self.round_finished else '已走区间涨幅'}: {interval_ret * 100:.2f}%")
		self.success_var.set(f"成功率: {win_rate * 100:.2f}%")
		self._update_machine_summary_text()

		self.metric_total_value_var.set(f"¥{total_profit:,.2f}")
		self.metric_round_value_var.set(f"{strategy_ret_live * 100:.2f}%")
		self.metric_success_value_var.set(f"{win_rate * 100:.2f}%")

		sync_pnl_color(self.label_total, total_profit)
		sync_pnl_color(self.label_round, strategy_ret_live)
		sync_pnl_color(self.label_success, win_rate - 0.5)
		sync_pnl_color(self.info_change_label, self.current_day_change)
		sync_pnl_color(self.info_pct_label, self.current_day_pct)
		sync_pnl_color(self.interval_label, interval_ret)

		# Update win rate progress bar
		if hasattr(self, "winrate_bar_fill"):
			bar_width = max(0.0, min(1.0, win_rate))
			try:
				self.winrate_bar_fill.place_configure(relwidth=bar_width)
				bar_color = CTkColors.SUCCESS if win_rate >= 0.5 else CTkColors.WARN if win_rate >= 0.3 else CTkColors.DANGER
				self.winrate_bar_fill.configure(fg_color=bar_color)
			except Exception:
				pass

		self._draw_chart(visible, action_log=action_log)
		self._sync_trade_button_states()
		self._sync_readonly_review_controls()

	def _refresh_price_readout(self, visible: pd.DataFrame):
		row = visible.iloc[-1]
		self.current_price = float(row["close"])
		curr_date = row["date"].strftime("%Y-%m-%d")

		if "preclose" in row and pd.notna(row["preclose"]):
			preclose = float(row["preclose"])
		elif len(visible) > 1:
			preclose = float(visible.iloc[-2]["close"])
		else:
			preclose = float(row["close"])
		chg = float(row["close"] - preclose)
		pct_chg = float(row["pctChg"]) if "pctChg" in row and pd.notna(row["pctChg"]) else (chg / preclose * 100 if preclose else 0.0)
		turnover_rate = float(row["turnoverRate"]) if "turnoverRate" in row and pd.notna(row.get("turnoverRate", np.nan)) else np.nan
		self.current_day_change = chg
		self.current_day_pct = pct_chg
		self.current_turnover_rate = turnover_rate

		if self.round_finished:
			self.info_var.set(f"{curr_date}  开:{row['open']:.2f} 高:{row['high']:.2f} 低:{row['low']:.2f} 收:{row['close']:.2f}")
		else:
			self.info_var.set(f"开:{row['open']:.2f} 高:{row['high']:.2f} 低:{row['low']:.2f} 收:{row['close']:.2f}")
			self._set_status_rich([])
		self.info_change_var.set(f"{chg:+.2f}")
		self.info_pct_var.set(f"{pct_chg:+.2f}%")
		self.info_turnover_var.set(f"{turnover_rate:.2f}%" if pd.notna(turnover_rate) else "--")

	def _sync_trade_button_states(self):
		is_over = self.reveal_idx >= TOTAL_BARS
		state = tk.DISABLED if is_over else tk.NORMAL
		buy_state = sell_state = state
		if not is_over and not self.round_finished:
			flags = limit_state(self._current_row())
			if flags["is_up_limit"] and flags["is_one_word"]:
				buy_state = tk.DISABLED
			if flags["is_down_limit"] and flags["is_one_word"]:
				sell_state = tk.DISABLED
		self._layout_trade_buttons()
		self.btn_buy.configure(state=buy_state)
		self.btn_hold.configure(state=state)
		self.btn_sell.configure(state=sell_state)

	def _layout_trade_buttons(self):
		buy_text, sell_text = "买入", "卖出"
		if not self.df_round.empty and self.reveal_idx > 0:
			state = limit_state(self._current_row())
			if state["is_up_limit"]:
				buy_text = "打板"
			if state["is_down_limit"]:
				sell_text = "逃板"
		self.btn_buy.configure(text=buy_text)
		self.btn_sell.configure(text=sell_text)
		self.btn_hold.configure(text="持股" if self.position == 1 else "观望")

		desired = (self.reviewing_previous_round, self.round_finished, self.position, bool(self._pre_review_snapshot))
		if self._trade_button_layout_signature == desired:
			return
		for btn in (self.btn_buy, self.btn_hold, self.btn_sell, self.btn_new_round, self.btn_return_current_round):
			btn.pack_forget()
		if self.reviewing_previous_round and self._pre_review_snapshot is not None:
			self.btn_return_current_round.pack(side=LEFT)
		elif self.round_finished:
			self.btn_new_round.pack(side=LEFT)
		elif self.position == 1:
			self.btn_hold.pack(side=LEFT, padx=10)
			self.btn_sell.pack(side=RIGHT, padx=10)
		else:
			self.btn_buy.pack(side=LEFT, padx=10)
			self.btn_hold.pack(side=RIGHT, padx=10)
		self._trade_button_layout_signature = desired

	def _available_stock_search_records(self):
		cached = getattr(self, "_stock_search_records_cache", None)
		if cached is None:
			cached = list_stock_search_records(self.app.round_data.all_codes())
			self._stock_search_records_cache = cached
		return cached

	def _stock_choice_text(self, code: str | None, empty_label: str = "全市场随机抽取") -> str:
		if not code:
			return empty_label
		name = stock_code_to_name(code)
		return f"{code}  {name}" if name else str(code)
