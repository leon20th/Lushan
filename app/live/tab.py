#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘 tab: live trading model predictions display (assembled from mixins)."""

import queue
import threading
import tkinter as tk
from tkinter import BOTH, LEFT, RIGHT, TOP, X, StringVar
import customtkinter as ctk
from typing import Any, Dict, Optional

from Lushan.data.manager import DataManager
from Lushan.ui.theme import CTkColors, FONT_FAMILY, c
from Lushan.ui.dialogs import (
	show_alert)
from Lushan.ui.task_runner import TaskRunner
from AshareData.utils.log_util import get_logger

from Lushan.app.live.common import compute_snapshot_stats
from Lushan.app.live.filters import LiveFiltersMixin
from Lushan.app.live.predict import LivePredictMixin
from Lushan.app.live.sidebar import LiveSidebarMixin
from Lushan.app.live.sync import LiveSyncMixin
from Lushan.app.live.table import LiveTableMixin
from Lushan.app.live.table_menu import LiveTableMenuMixin
from Lushan.app.live.terminal import LiveTerminalMixin
from Lushan.pipelines.predict import (
	available_machine_model_keys, available_machine_versions,
	available_machine_baseline_keys, available_machine_scanned_keys)

logger = get_logger("Lushan.live.tab")


class LiveTab(LiveSidebarMixin, LiveTableMixin, LiveFiltersMixin, LiveTableMenuMixin, LiveTerminalMixin, LiveSyncMixin, LivePredictMixin):
	"""实盘 tab: shows model live trading predictions."""

	def __init__(self, parent: tk.Frame, app):
		self.parent = parent
		self.app = app
		self.data = DataManager()
		self.store = self.data.store  # shortcut for existing code
		self._current_model_key: Optional[str] = None
		self._sort_column = "terminal_return"
		self._sort_reverse = True
		# Stock filter state.
		self._stock_filter_code: str = ""
		# Table column filters state.
		self._col_filter_states: Dict[str, Dict[str, Any]] = {}
		# Pagination state.
		self._page = 0
		self._page_size = 100
		self._page_sizes = [50, 100, 200, 500]
		# Saved table view state for restoring after detail view.
		self._saved_table_state: Optional[Dict[str, Any]] = None
		# Multi-select state: set of global row indices.
		self._selected_rows: set = set()
		self._last_clicked_row: int = -1  # anchor for Shift range select
		# Sidebar state.
		self._sidebar_visible = True
		self._sidebar_width = 210
		self._active_category: str = "__all__"  # "__all__" = 全市场
		self._watchlist = self.data.get_watchlist_store()
		self.live_config = self.data.get_live_config()
		self._cat_buttons: Dict[str, dict] = {}  # cat_id -> {frame, label, del_btn}
		# 模型来源 tab：「全部」=扫描目录 /「基线」=baseline_models（记住上次选择）。
		self._model_source: str = self.live_config.last_source() if self.live_config is not None else "全部"
		self._build_ui()
		# Task runner（菜单化工具栏后无按钮锚点；进度走状态栏 + 终端面板）。
		self._market_runner = TaskRunner(
			button_text="更新行情数据",
			term_panel=self, status_var=self.status_var, root=self.app.root)
		# Prediction state (managed independently of TaskRunner).
		self._prediction_running = False
		self._prediction_cancel: Optional[threading.Event] = None
		self._prediction_queue: queue.Queue = queue.Queue()
		self._load_default_model()

	def _build_ui(self):
		toolbar = ctk.CTkFrame(self.parent, fg_color=CTkColors.TOPBAR_BG, height=52)
		toolbar.pack(side=TOP, fill=X, pady=(8, 6))
		toolbar.pack_propagate(False)

		# 模型来源切换：「全部」= models/ 扫描目录 ·「基线」= baseline_models 档案。
		self.source_seg = ctk.CTkSegmentedButton(
			toolbar, values=["全部", "基线"],
			font=(FONT_FAMILY, 11, "bold"), height=30,
			selected_color=CTkColors.BTN_PRIMARY_BG,
			selected_hover_color=CTkColors.BTN_PRIMARY_HOVER,
			unselected_color=CTkColors.CARD_ALT_BG,
			unselected_hover_color=CTkColors.CARD_BG,
			text_color=CTkColors.TEXT,
			border_width=0, bg_color=CTkColors.TOPBAR_BG,
			corner_radius=8, command=self._on_source_changed)
		self.source_seg.pack(side=LEFT, padx=(16, 6))
		self.source_seg.set(self._model_source)

		ctk.CTkLabel(
			toolbar, text="系列", fg_color=CTkColors.TOPBAR_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(16, 6))

		# CTkComboBox 不触发 <<ComboboxSelected>>，统一走 command=。
		self.series_var = StringVar(value="")
		self.series_combo = ctk.CTkComboBox(
			toolbar, variable=self.series_var,
			state="readonly",
			font=(FONT_FAMILY, 12, "bold"), width=110,
			command=self._on_series_selected)
		self.series_combo.pack(side=LEFT)

		ctk.CTkLabel(
			toolbar, text="版本", fg_color=CTkColors.TOPBAR_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(10, 6))

		self.version_var = StringVar(value="")
		self.version_combo = ctk.CTkComboBox(
			toolbar, variable=self.version_var,
			state="readonly",
			font=(FONT_FAMILY, 12, "bold"), width=90,
			command=self._on_version_selected)
		self.version_combo.pack(side=LEFT)

		# Stock filter button.
		self.btn_filter = ctk.CTkButton(
			toolbar, text="筛选股票",
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 11, "bold"), height=32,
			corner_radius=8, cursor="hand2", command=self._open_stock_filter)
		self.btn_filter.pack(side=LEFT, padx=(16, 0))

		self._filter_status_var = StringVar(value="")
		ctk.CTkLabel(
			toolbar, textvariable=self._filter_status_var,
			fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.ACCENT_TEXT,
			font=(FONT_FAMILY, 11, "bold")).pack(side=LEFT, padx=(8, 0))

		self.status_var = StringVar(value="")
		ctk.CTkLabel(
			toolbar, textvariable=self.status_var,
			fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(16, 0))

		# 右侧单菜单按钮：更新实盘 / 更新行情数据 / 刷新 / 详细配置 / 清空实盘记录。
		self.btn_menu = ctk.CTkButton(
			toolbar, text="菜单 ▾",
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 11, "bold"), height=32,
			corner_radius=8, cursor="hand2", command=self._open_toolbar_menu)
		self.btn_menu.pack(side=RIGHT, padx=(0, 0))

		# 快照统计条：模型级实盘统计（切换模型 / 更新实盘后刷新）。
		stats_bar = ctk.CTkFrame(self.parent, fg_color=CTkColors.SHELL_BG, height=22)
		stats_bar.pack(side=TOP, fill=X, padx=(16, 16), pady=(0, 2))
		stats_bar.pack_propagate(False)
		self._stats_var = StringVar(value="")
		ctk.CTkLabel(
			stats_bar, textvariable=self._stats_var,
			fg_color=CTkColors.SHELL_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11)).pack(side=LEFT)

		# Main content area: sidebar (left) + table (right).
		main_area = ctk.CTkFrame(self.parent, fg_color=CTkColors.SHELL_BG)
		main_area.pack(fill=BOTH, expand=True, pady=(0, 10))

		self._build_sidebar(main_area)
		self._build_table(main_area)
		self._build_terminal_panel()

	def _open_toolbar_menu(self):
		"""右侧菜单按钮：所有操作作为子项（运行中对应项变为终止）。"""
		menu = self._build_toolbar_menu()
		try:
			menu.tk_popup(self.btn_menu.winfo_rootx(),
						  self.btn_menu.winfo_rooty() + self.btn_menu.winfo_height())
		finally:
			menu.grab_release()

	def _build_toolbar_menu(self) -> tk.Menu:
		menu = tk.Menu(
			self.app.root, tearoff=0,
			bg=c(CTkColors.CARD_BG), fg=c(CTkColors.TEXT),
			activebackground=c(CTkColors.ACCENT),
			activeforeground=c(CTkColors.BTN_PRIMARY_TEXT),
			font=(FONT_FAMILY, 12), relief="flat")
		if self._prediction_running:
			menu.add_command(label="终止更新实盘", command=self._on_update_clicked)
		else:
			menu.add_command(label="更新实盘", command=self._on_update_clicked)
		if self._market_runner.running:
			menu.add_command(label="终止行情更新", command=self._on_update_market_data_clicked)
		else:
			menu.add_command(label="更新行情数据", command=self._on_update_market_data_clicked)
		menu.add_command(label="刷新", command=self._on_refresh_clicked)
		menu.add_separator()
		menu.add_command(label="详细配置", command=self._open_live_config)
		menu.add_separator()
		menu.add_command(label="清空实盘记录", command=self._on_clear_records_clicked)
		return menu

	def _load_default_model(self, restore_page: bool = False):
		self._refresh_model_list()
		self._populate_treeview(restore_page=restore_page)
		self._refresh_stats_strip()

	def _refresh_model_list(self):
		"""刷新系列/版本下拉框（系列=配置可见列表∩当前来源注册表；版本=目录内 best/latest/epN）。

		默认优先恢复最近一次选择的系列:版本（刷新/切换/重开均生效），
		其次机器账号绑定版本，最后可见列表首项 + best。
		"""
		registered = sorted({key.partition(":")[0] for key in self._source_keys()})
		visible = [s for s in self.live_config.visible_series() if s in registered]
		if not visible:
			# 基线 tab：档案系列不在可见名单属常态 → 全部列出；「全部」tab 保持首项兑底。
			visible = registered if self._model_source == "基线" else registered[:1] or ["(无)"]
		self.series_combo.configure(values=visible)
		last = self.live_config.last_model()
		current = self.series_var.get()
		if last and last[0] in visible:
			target = last[0]                      # 最近选择优先
		elif current in visible:
			target = current
		else:
			default_series = (self.app.machine.model_key or "").partition(":")[0]
			target = default_series if default_series in visible else visible[0]
		if target != current:
			self.series_var.set(target)
			if not (last and target == last[0]):
				self.version_var.set("")          # 系列变更→版本重解析；最近选择时保留其版本
		self._refresh_version_list()

	def _refresh_version_list(self):
		series = self.series_var.get()
		try:
			versions = available_machine_versions(series, self._model_source) if series and series != "(无)" else ["best"]
		except Exception:
			versions = ["best"]
		self.version_combo.configure(values=versions)
		if self.version_var.get() not in versions:
			last = self.live_config.last_model()
			machine_series, _, machine_ckpt = (self.app.machine.model_key or "").partition(":")
			if last and last[0] == series and last[1] in versions:
				self.version_var.set(last[1])
			elif machine_series == series and machine_ckpt in versions:
				self.version_var.set(machine_ckpt)
			else:
				self.version_var.set("best" if "best" in versions else versions[0])
		self._current_model_key = self._selected_model_key()

	def _source_keys(self) -> list[str]:
		"""当前来源 tab 的完整模型 key 列表（与档案同键合并，两 tab 名称一致不重复）。"""
		if self._model_source == "基线":
			return available_machine_baseline_keys()
		return available_machine_model_keys()

	def _on_source_changed(self, value: str):
		"""切换模型来源 tab：记住选择、重置系列/版本并重载默认模型。"""
		if value == self._model_source:
			return
		self._model_source = value
		self.live_config.set_last_source(value)
		self.live_config.save()
		self.series_var.set("")
		self.version_var.set("")
		self._load_default_model()

	def _persist_model_selection(self):
		"""记住当前系列:版本（落盘）；下次刷新/重开默认恢复。"""
		series, version = self.series_var.get(), self.version_var.get()
		if series and version and series != "(无)":
			self.live_config.set_last_model(series, version)
			self.live_config.save()

	def _selected_model_key(self) -> str:
		series = self.series_var.get() or (self.app.machine.model_key or "").partition(":")[0]
		version = self.version_var.get() or "best"
		return f"{series}:{version}"

	def _on_series_selected(self, _value=None):
		self.version_var.set("")   # 换系列 → 版本回默认（best 或机器账号绑定版本）
		self._refresh_version_list()
		self._on_model_changed()

	def _on_version_selected(self, _value=None):
		self._on_model_changed()

	def _on_model_changed(self):
		self._current_model_key = self._selected_model_key()
		self._persist_model_selection()
		self._populate_treeview()
		self._refresh_stats_strip()

	def _refresh_stats_strip(self):
		"""更新快照统计条：资金池口径显示组合账本统计，单票资金显示逐票快照统计。"""
		key = self._current_model_key
		if not key or not self.store.has_model(key):
			self._stats_var.set("尚无实盘数据 — 点击右上角「更新实盘」用当前模型生成。")
			return
		stats = compute_snapshot_stats(self.store.stock_records(key))
		if not stats["n"]:
			self._stats_var.set("尚无实盘数据。")
			return
		meta = self.store.model_meta(key)
		if str(meta.get("mode") or "") == "portfolio":
			p = meta.get("portfolio") or {}

			def _f(v, d=0.0):
				return float(v) if isinstance(v, (int, float)) else d

			self._stats_var.set(
				f"资金池 N={meta.get('n_slots', '-')} · 净值 {_f(p.get('port_final_nav'), 1.0):.4f} "
				f"({_f(p.get('port_total_return')) * 100:+.2f}%) · 超额 {_f(p.get('port_excess_ret')) * 100:+.2f}% · "
				f"回撤 {_f(p.get('port_max_dd')) * 100:.1f}% · 现金 {_f(p.get('port_cash_frac')) * 100:.0f}% · "
				f"买 {_f(p.get('port_buys')):.0f} / 卖 {_f(p.get('port_sells')):.0f} · "
				f"参与 {stats.get('traded', 0)} 只 / 全市场 {stats['n']} 只 · 持仓 {stats['held']}"
			)
			return
		self._stats_var.set(
			f"快照 {stats['latest']} · 股票 {stats['n']} · 持仓 {stats['held']} · "
			f"最新日买 {stats['buys']} / 卖 {stats['sells']} · "
			f"均收益 {stats['mean_ret'] * 100:+.2f}% · 正收益 {stats['pos_ratio'] * 100:.0f}% · "
			f"均交易 {stats['mean_trades']:.1f} 次"
		)

	def _open_live_config(self):
		"""打开「详细配置」：更多可选模型 + 每系列实盘口径。"""
		from Lushan.app.live.config_dialog import (
			open_live_config_dialog)
		all_series = sorted({key.partition(":")[0] for key in available_machine_model_keys()})
		baseline_series = sorted({key.partition(":")[0] for key in available_machine_baseline_keys()})
		open_live_config_dialog(self.app.root, self.live_config, all_series,
								baseline_series=baseline_series,
								on_saved=self._on_live_config_saved,
								store=self.store,
								current_series=self.series_var.get())

	def _on_live_config_saved(self):
		self._refresh_model_list()
		self._populate_treeview()
		self._refresh_stats_strip()

	def _on_refresh_clicked(self):
		"""Reload all data caches and refresh the table."""
		self.status_var.set("正在刷新数据…")
		self.parent.update_idletasks()

		def _do_reload():
			self.data.reload_all()
			self.parent.after(0, self._on_refresh_done)

		threading.Thread(target=_do_reload, daemon=True).start()

	def _on_refresh_done(self):
		self._load_default_model(restore_page=True)
		self.status_var.set("✓ 刷新完成")

	def _get_current_filtered_stock_codes(self) -> list[str]:
		"""Return stock codes currently visible after live tab filtering."""
		return [row["code"] for row in self._table_rows
				if isinstance(row, dict) and "code" in row]

	def _open_detail_for_stock(self, code: str):
		"""Open detail view and select a specific stock."""
		if not self._current_model_key or not self.store.has_model(self._current_model_key):
			show_alert(self.app.root, "无数据", "当前没有实盘数据，请先更新实盘。", level="warn")
			return

		self._save_table_view_state()
		from Lushan.ui.theme import current_chart_theme_key
		from Lushan.app.live_detail import LiveDetailView

		detail = LiveDetailView(
			self.parent, self.app,
			store=self.store,
			model_key=self._current_model_key,
			chart_theme_key=current_chart_theme_key(),
			on_back=self._on_detail_back,
			initial_code=code,
			filtered_stock_codes=self._get_current_filtered_stock_codes(),
			outer_sort_column=self._sort_column,
			outer_sort_reverse=self._sort_reverse)
		self._detail_view = detail

	def _on_detail_back(self):
		self._detail_view = None
		# LiveDetailView._back() already destroyed all widgets in parent.
		# Rebuild UI (fast — just tkinter widget creation, no data loading).
		saved_rows = self._table_rows
		saved_all_rows = self._all_rows
		saved_master_rows = self._master_rows
		saved_widths = self._col_widths
		saved_page = self._page
		saved_selected = self._selected_rows

		self._build_ui()

		# Restore table data that _build_table() cleared.
		self._table_rows = saved_rows
		self._all_rows = saved_all_rows
		self._master_rows = saved_master_rows
		self._col_widths = saved_widths
		self._page = saved_page
		self._selected_rows = saved_selected

		# Restore model combo selection (series/version are rebuilt empty).
		series, _, version = (self._current_model_key or "").partition(":")
		if series:
			self.series_var.set(series)
		if version:
			self.version_var.set(version)
		self._refresh_model_list()
		self._refresh_stats_strip()

		# Restore pagination / scroll position from saved state.
		if self._saved_table_state:
			self._page = self._saved_table_state.get("page", self._page)
			self._selected_rows = set(self._saved_table_state.get("selected_rows", []))

		# Redraw with existing data — no store reload, no width recompute.
		self._draw_rows()
		if self._saved_table_state:
			saved_yview = self._saved_table_state.get("yview")
			if saved_yview is not None:
				self._restore_scroll_offset(saved_yview)
			self._saved_table_state = None
		self._draw_header()
		self._refresh_filter_status()
