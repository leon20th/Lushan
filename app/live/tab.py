#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘 tab: live trading model predictions display (assembled from mixins)."""

import queue
import threading
import tkinter as tk
from tkinter import BOTH, LEFT, RIGHT, TOP, X, StringVar
import customtkinter as ctk
from typing import Any, Dict, Optional

from Lushan.data.live_config import (
	LIVE_MODE_CONT, LIVE_MODE_FLAT, PROB_MODE_COND, PROB_MODE_RAW, profile_tag)
from Lushan.data.manager import DataManager
from Lushan.ui.theme import CTkColors, FONT_FAMILY
from Lushan.ui.helpers import make_hpaned
from Lushan.ui.stock_table import DEFAULT_COLS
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
from Lushan.services.tasks import tasks_for
from Lushan.pipelines.predict import (
	available_machine_model_keys, available_machine_versions,
	available_machine_baseline_keys, available_machine_scanned_keys)

logger = get_logger("Lushan.live.tab")


class LiveTab(LiveSidebarMixin, LiveTableMixin, LiveFiltersMixin, LiveTableMenuMixin, LiveSyncMixin, LivePredictMixin):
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
		# 实盘模式：「连续实盘」=账户跨日连续（默认）/「空仓模式」=每天空仓起始、收益不计。
		self._live_mode: str = self.live_config.last_live_mode() if self.live_config is not None else LIVE_MODE_CONT
		# 概率展示口径：「原始概率」（默认）⇄「可操作概率」（空仓→买/观归一、持仓→卖/持归一）。
		self._prob_mode: str = self.live_config.last_prob_mode() if self.live_config is not None else PROB_MODE_RAW
		self._menu_popup: Optional[ctk.CTkFrame] = None   # 工具栏「菜单」窗口内浮层
		self._menu_click_bind: Optional[str] = None
		self._menu_esc_bind: Optional[str] = None
		self._select_panel: Optional[ctk.CTkFrame] = None  # 「选择模型」浮层选项卡
		self._select_open = False                          # 浮层当前是否展开
		self._select_bound = False                         # 全局点击/Esc 绑定只挂一次
		self._build_ui()
		self._tasks = tasks_for(self.app)
		self._market_runner = TaskRunner(self._tasks, self.app.root, self.status_var)
		# Prediction state (managed independently of TaskRunner).
		self._prediction_running = False
		self._prediction_cancel: Optional[threading.Event] = None
		self._prediction_queue: queue.Queue = queue.Queue()
		self._load_default_model()

	def _build_ui(self):
		self._close_toolbar_menu()
		self._close_select_panel()
		toolbar = ctk.CTkFrame(self.parent, fg_color=CTkColors.TOPBAR_BG, height=52)
		toolbar.pack(side=TOP, fill=X, pady=(8, 6))
		toolbar.pack_propagate(False)

		# 「选择模型」单按钮：模型来源（全部/基线）· 实盘模式（连续实盘⇄空仓）· 系列 · 版本
		# 四项选择合并进一个按钮的浮层选项卡（原「连续实盘」按钮位置）。
		self.btn_select = ctk.CTkButton(
			toolbar, text="选择模型", width=88, height=30, corner_radius=8,
			border_width=0, font=(FONT_FAMILY, 11, "bold"),
			command=self._toggle_select_panel)
		self.btn_select.pack(side=LEFT, padx=(16, 6))
		self._build_select_panel()

		# Stock filter button.
		self.btn_filter = ctk.CTkButton(
			toolbar, text="筛选股票",
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 11, "bold"), height=32,
			corner_radius=8, cursor="hand2", command=self._open_stock_filter)
		self.btn_filter.pack(side=LEFT, padx=(16, 0))

		# 当前模型名（series:version）：紧跟筛选按钮，切模型/刷新后同步。
		self._model_name_var = StringVar(value="")
		ctk.CTkLabel(
			toolbar, textvariable=self._model_name_var,
			fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(8, 0))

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

		# 右侧单菜单按钮：刷新 / 更新实盘 / 更新行情数据 / 选择其他模型 / 清空实盘记录。
		self.btn_menu = ctk.CTkButton(
			toolbar, text="菜单 ▾",
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 11, "bold"), height=32,
			corner_radius=8, cursor="hand2", command=self._open_toolbar_menu)
		self.btn_menu.pack(side=RIGHT, padx=(0, 0))

		# 视图切换按钮：股票列表 ⇄ 题材子页（题材池融合在本 tab 内）。
		self.btn_theme = ctk.CTkButton(
			toolbar, text="题材池",
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 11, "bold"), height=32,
			corner_radius=8, cursor="hand2", command=self._toggle_theme_view)
		self.btn_theme.pack(side=RIGHT, padx=(8, 0))

		# 快照统计条：模型级实盘统计（切换模型 / 更新实盘后刷新）。
		stats_bar = ctk.CTkFrame(self.parent, fg_color=CTkColors.SHELL_BG, height=22)
		stats_bar.pack(side=TOP, fill=X, padx=(16, 16), pady=(0, 2))
		stats_bar.pack_propagate(False)
		self._snap_var = StringVar(value="")
		ctk.CTkLabel(
			stats_bar, textvariable=self._snap_var,
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.ACCENT_TEXT,
			font=(FONT_FAMILY, 11, "bold")).pack(side=LEFT)
		self._stats_var = StringVar(value="")
		ctk.CTkLabel(
			stats_bar, textvariable=self._stats_var,
			fg_color=CTkColors.SHELL_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11)).pack(side=LEFT)

		# Main content area: sidebar (left) + table (right)，分栏可拖。
		self._main_paned = make_hpaned(self.parent)
		main_area = self._main_paned
		main_area.pack(fill=BOTH, expand=True, pady=(0, 10))

		self._build_sidebar(main_area)
		self._build_table(main_area, col_defs=[("__select__", "选择", 64)] + DEFAULT_COLS)

		from Lushan.ui.hover_kline import StockHoverKline
		self._price_preview = StockHoverKline(self.parent, self._data_canvas, self.store, self._record_key)

		# 题材池子页面（融合进实盘页）：默认隐藏，点顶部「题材池」按钮切换。
		# 懒建（2026-12-13）：首次切到题材池才构建 ThemePoolTab——它的构造 + 后台
		# 基础数据加载/画图会拖慢启动，且启动后主线程还要替隐藏页收尾（折返卡顿）。
		self._subview = "table"
		self._theme_container = ctk.CTkFrame(self.parent, fg_color=CTkColors.SHELL_BG)
		self._theme_view = None

	def set_subview(self, name: str):
		"""实盘页子页面切换：table=股票列表 / theme=题材池（自动跟随本页模型设置）。"""
		if name == self._subview:
			return
		from Lushan.ui.navigation import dismiss_action_menu
		dismiss_action_menu(self.parent)
		self._close_toolbar_menu()
		self._close_select_panel()
		self._subview = name
		on = name == "theme"
		self.btn_theme.configure(
			text="股票列表" if on else "题材池",
			fg_color=CTkColors.BTN_PRIMARY_BG if on else CTkColors.CARD_ALT_BG,
			text_color=CTkColors.BTN_PRIMARY_TEXT if on else CTkColors.TEXT,
			hover_color=CTkColors.BTN_PRIMARY_HOVER if on else CTkColors.CARD_BG)
		if on:
			self._main_paned.pack_forget()
			self._theme_container.pack(fill=BOTH, expand=True)
			if self._theme_view is None:
				from Lushan.app.theme_pool.tab import ThemePoolTab
				self._theme_view = ThemePoolTab(self._theme_container, self.app)
			self._theme_view.on_model_changed()
		else:
			self._theme_container.pack_forget()
			self._main_paned.pack(fill=BOTH, expand=True, pady=(0, 10))

	def _toggle_theme_view(self):
		"""「题材池」按钮：股票列表 ⇄ 题材子页。"""
		self.set_subview("theme" if self._subview == "table" else "table")

	def _open_toolbar_menu(self):
		"""右侧菜单：画在窗口内的浮层。

		不用 tk.Menu 原生弹出——X11/WSLg 下它是独立窗口，切到别的窗口后不跟随、
		残留在桌面上；窗口内浮层随窗口一起隐藏，不存在该问题。
		"""
		if self._menu_popup is not None:
			self._close_toolbar_menu()
			return

		self._close_select_panel()   # 两浮层互斥
		pop = ctk.CTkFrame(self.parent, fg_color=CTkColors.CARD_BG, corner_radius=8,
						   border_width=1, border_color=CTkColors.BORDER, width=150)
		for label, command in self._toolbar_menu_items():
			if label is None:   # 分隔线
				ctk.CTkFrame(pop, fg_color=CTkColors.BORDER_SOFT, height=1) \
					.pack(fill=X, padx=10, pady=4)
				continue
			ctk.CTkButton(
				pop, text=label, anchor="w", height=28, corner_radius=6,
				fg_color="transparent", hover_color=CTkColors.CARD_ALT_BG,
				text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12),
				command=lambda c=command: self._run_menu_command(c)) \
				.pack(fill=X, padx=6, pady=1)

		# 先量实际尺寸，再贴着「菜单」按钮右下角定位（窗口内浮层，右对齐）。
		# 注意 CTk 不允许在 place() 里传 width/height，尺寸只能在构造/configure 时给。
		pop.update_idletasks()
		width = max(150, pop.winfo_reqwidth())
		height = pop.winfo_reqheight()
		pop.configure(width=width, height=height)
		x = (self.btn_menu.winfo_rootx() - self.parent.winfo_rootx()
			 + self.btn_menu.winfo_width() - width)
		y = (self.btn_menu.winfo_rooty() - self.parent.winfo_rooty()
			 + self.btn_menu.winfo_height() + 4)
		x = max(0, min(x, max(0, self.parent.winfo_width() - width)))
		y = max(0, min(y, max(0, self.parent.winfo_height() - height)))
		pop.place(x=x, y=y)
		pop.lift()
		self._menu_popup = pop
		self._menu_click_bind = self.app.root.bind_all(
			"<Button-1>", self._on_menu_global_click, add="+")
		self._menu_esc_bind = self.app.root.bind_all(
			"<Escape>", lambda _e: self._close_toolbar_menu(), add="+")

	def _toolbar_menu_items(self) -> list:
		"""菜单项（None=分隔线）；运行中对应项变成「终止…」。"""
		return [
			("任务进度总览", lambda: self._tasks.show(self.app.root)),
			(None, None),
			("刷新", self._on_refresh_clicked),
			("终止更新实盘" if self._prediction_running else "更新实盘",
			 self._on_update_clicked),
			("终止行情更新" if self._market_runner.running else "更新行情数据",
			 self._on_update_market_data_clicked),
			("选择其他模型", self._open_live_config),
			("其他配置", self._open_other_config),
			(None, None),
			("清空实盘记录", self._on_clear_records_clicked),
		]

	def _run_menu_command(self, command):
		self._close_toolbar_menu()
		command()

	def _on_menu_global_click(self, event):
		w = getattr(event, "widget", None)
		while w is not None:
			if w is self._menu_popup or w is self.btn_menu:
				return   # 点菜单项 / 再点一次「菜单」按钮 → 交给按钮自己处理（切换）
			w = getattr(w, "master", None)
		self._close_toolbar_menu()

	def _close_toolbar_menu(self):
		if self._menu_popup is not None:
			try:
				self._menu_popup.destroy()
			except Exception:
				pass
			self._menu_popup = None
		if self._menu_click_bind is not None:
			try:
				self.app.root.unbind_all(self._menu_click_bind)
			except Exception:
				pass
			self._menu_click_bind = None
		if self._menu_esc_bind is not None:
			try:
				self.app.root.unbind_all(self._menu_esc_bind)
			except Exception:
				pass
			self._menu_esc_bind = None

	def _build_select_panel(self):
		"""「选择模型」浮层选项卡内容：来源（全部/基线）· 实盘模式（连续实盘⇄空仓）· 系列 · 版本。
		控件常驻构建（显隐只走 place/place_forget），_refresh_model_list 等随时可刷新。"""
		pop = ctk.CTkFrame(self.parent, fg_color=CTkColors.CARD_BG, corner_radius=8,
						   border_width=1, border_color=CTkColors.BORDER)

		def _row(title):
			row = ctk.CTkFrame(pop, fg_color=CTkColors.CARD_BG)
			row.pack(fill=X, padx=18, pady=(14, 0))
			ctk.CTkLabel(row, text=title, width=52, anchor="w",
						 fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED,
						 font=(FONT_FAMILY, 13)).pack(side=LEFT)
			return row

		# 模型来源：「全部」= models/ 扫描目录 ·「基线」= baseline_models 档案。
		# 用两枚独立胶囊而非 CTkSegmentedButton：后者用 fg_color 填段间圆角，默认值是
		# 灰色 → 两段接缝处露出深灰三角缺口（很丑），且底边多一条灰线。
		self._sel_row_source = _row("来源")
		self.source_seg = ctk.CTkFrame(self._sel_row_source, fg_color=CTkColors.CARD_BG)
		self.source_seg.pack(side=LEFT)
		self._source_btns: Dict[str, ctk.CTkButton] = {}
		for _name in ("全部", "基线"):
			_btn = ctk.CTkButton(
				self.source_seg, text=_name, width=88, height=34, corner_radius=8,
				border_width=0, font=(FONT_FAMILY, 13, "bold"),
				command=lambda v=_name: self._on_source_changed(v))
			_btn.pack(side=LEFT, padx=(0, 8))
			self._source_btns[_name] = _btn
		self._sync_source_buttons()

		# 实盘模式：单按钮循环切换（连续实盘 ⇄ 空仓模式）：点击即切模式换 store 桶重载展示；
		# 空仓模式用主色高亮提醒非默认状态（每天空仓起始，收益/净值不计）。
		self._sel_row_mode = _row("模式")
		self.btn_mode = ctk.CTkButton(
			self._sel_row_mode, text=self._live_mode, width=128, height=34, corner_radius=8,
			border_width=0, font=(FONT_FAMILY, 13, "bold"),
			command=self._on_mode_toggled)
		self.btn_mode.pack(side=LEFT)
		self._sync_mode_button()

		# 概率口径：单按钮切换「原始概率 ⇄ 可操作概率」——空仓→π买/π观归一、
		# 持仓→π卖/π持归一；只做仓位态归一，不做涨跌停 mask。
		self._sel_row_prob = _row("概率")
		self.btn_prob = ctk.CTkButton(
			self._sel_row_prob, text=self._prob_mode, width=128, height=34, corner_radius=8,
			border_width=0, font=(FONT_FAMILY, 13, "bold"),
			command=self._on_prob_mode_toggled)
		self.btn_prob.pack(side=LEFT)
		self._sync_prob_button()

		# 系列 / 版本：CTkComboBox 不触发 <<ComboboxSelected>>，统一走 command=。
		self.series_var = StringVar(value="")
		self.series_combo = ctk.CTkComboBox(
			_row("系列"), variable=self.series_var,
			state="readonly",
			font=(FONT_FAMILY, 14, "bold"), width=380, height=34,
			corner_radius=8, border_width=0,
			fg_color=CTkColors.CARD_ALT_BG, border_color=CTkColors.CARD_ALT_BG,
			button_color=CTkColors.CARD_ALT_BG, button_hover_color=CTkColors.BORDER_SOFT,
			text_color=CTkColors.TEXT,
			dropdown_fg_color=CTkColors.CARD_BG,
			dropdown_hover_color=CTkColors.CARD_ALT_BG,
			dropdown_text_color=CTkColors.TEXT,
			dropdown_font=(FONT_FAMILY, 14),
			command=self._on_series_selected)
		self.series_combo.pack(side=LEFT)

		self.version_var = StringVar(value="")
		self.version_combo = ctk.CTkComboBox(
			_row("版本"), variable=self.version_var,
			state="readonly",
			font=(FONT_FAMILY, 14, "bold"), width=180, height=34,
			corner_radius=8, border_width=0,
			fg_color=CTkColors.CARD_ALT_BG, border_color=CTkColors.CARD_ALT_BG,
			button_color=CTkColors.CARD_ALT_BG, button_hover_color=CTkColors.BORDER_SOFT,
			text_color=CTkColors.TEXT,
			dropdown_fg_color=CTkColors.CARD_BG,
			dropdown_hover_color=CTkColors.CARD_ALT_BG,
			dropdown_text_color=CTkColors.TEXT,
			dropdown_font=(FONT_FAMILY, 14),
			command=self._on_version_selected)
		self.version_combo.pack(side=LEFT)

		ctk.CTkFrame(pop, fg_color=CTkColors.CARD_BG, height=12).pack(fill=X, padx=10, pady=(0, 2))
		# 注意：该 spacer 不能贴边——不透明子控件盖在最底端会遮住画布上画的
		# 下边框线与底部圆角（2026-12-13 用户截图实测：下边框 0px、左右竖线缺底部 15px）。
		# padx=10 让开圆角（8）+边框（1），pady=(0,2) 让开下边框线，颜色与面板同色故无缝。
		self._select_panel = pop
		self._select_open = False
		# 全局点击/Esc 只绑一次（add="+" 重复绑定会叠加），由 _select_open 短路。
		if not self._select_bound:
			self.app.root.bind_all("<Button-1>", self._on_select_global_click, add="+")
			self.app.root.bind_all("<Escape>", self._on_select_global_escape, add="+")
			self._select_bound = True

	def _toggle_select_panel(self):
		"""「选择模型」浮层开合：贴按钮下方展开，点外部 / Esc / 再点按钮收起。"""
		if self._select_open:
			self._close_select_panel()
			return
		self._close_toolbar_menu()   # 两浮层互斥
		pop = self._select_panel
		pop.update_idletasks()
		width = max(480, pop.winfo_reqwidth())
		height = pop.winfo_reqheight()
		x = self.btn_select.winfo_rootx() - self.parent.winfo_rootx()
		y = (self.btn_select.winfo_rooty() - self.parent.winfo_rooty()
			 + self.btn_select.winfo_height() + 4)
		x = max(0, min(x, max(0, self.parent.winfo_width() - width)))
		y = max(0, min(y, max(0, self.parent.winfo_height() - height)))
		pop.place(x=x, y=y)
		pop.lift()
		self._select_open = True

	def _close_select_panel(self):
		self._select_open = False
		if self._select_panel is not None:
			try:
				self._select_panel.place_forget()
			except Exception:
				pass

	def _on_select_global_click(self, event):
		"""点浮层外收起「选择模型」浮层（未展开时立即返回，零开销）。"""
		if not self._select_open:
			return
		w = getattr(event, "widget", None)
		while w is not None:
			if w is self._select_panel or w is self.btn_select:
				return   # 点浮层内（含组合框下拉）或按钮 → 不收起
			w = getattr(w, "master", None)
		self._close_select_panel()

	def _on_select_global_escape(self, _event):
		if self._select_open:
			self._close_select_panel()

	def _load_default_model(self, restore_page: bool = False):
		self._refresh_model_list()
		self._migrate_legacy_buckets()
		self._populate_treeview(restore_page=restore_page)
		self._refresh_stats_strip()
		# 题材池子页面自动跟随实盘模型/设置。
		if getattr(self, "_theme_view", None) is not None:
			self._theme_view.on_model_changed()

	def _refresh_model_list(self):
		"""刷新系列/版本下拉框（系列=配置可见列表∩当前来源注册表；版本=目录内 best/latest/epN）。

		默认优先恢复最近一次选择的系列:版本（刷新/切换/重开均生效），
		其次机器账号绑定版本，最后可见列表首项 + best。
		"""
		registered = sorted({key.partition(":")[0] for key in self._source_keys()})
		visible = [s for s in self.live_config.visible_series(self._model_source)
				   if s in registered]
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
		self._sync_model_name()

	def _sync_model_name(self):
		"""工具栏显示当前模型名（series:version）；过长中间省略保尾部版本号。"""
		if not hasattr(self, "_model_name_var"):
			return
		key = str(self._current_model_key or "")
		if len(key) > 64:
			key = f"{key[:40]}…{key[-20:]}"
		self._model_name_var.set(key)

	def _source_keys(self) -> list[str]:
		"""当前来源 tab 的完整模型 key 列表（与档案同键合并，两 tab 名称一致不重复）。"""
		if self._model_source == "基线":
			return available_machine_baseline_keys()
		return available_machine_model_keys()

	def _sync_source_buttons(self):
		"""来源切换配色：选中=主色实心（深色字），未选=中性底色（灰字）。"""
		for name, btn in self._source_btns.items():
			on = name == self._model_source
			btn.configure(
				fg_color=CTkColors.BTN_PRIMARY_BG if on else CTkColors.CARD_ALT_BG,
				hover_color=CTkColors.BTN_PRIMARY_HOVER if on else CTkColors.CARD_BG,
				text_color=CTkColors.BTN_PRIMARY_TEXT if on else CTkColors.MUTED)

	def _on_source_changed(self, value: str):
		"""切换模型来源 tab：记住选择、重置系列/版本并重载默认模型。"""
		if value == self._model_source:
			return
		self._model_source = value
		self.live_config.set_last_source(value)
		self.live_config.save()
		self._sync_source_buttons()
		self.series_var.set("")
		self.version_var.set("")
		self._load_default_model()

	def _on_mode_toggled(self):
		"""切换实盘模式（连续实盘 ⇄ 空仓模式）：换 store 桶重载数据展示。

		两模式数据完全独立（各自历史/桶 ::flat）；更新实盘按当前模式落对应桶。"""
		if self._prediction_running:
			show_alert(self.app.root, "预测运行中", "请先终止/等待实盘更新完成后再切换模式。", level="warn")
			return
		self._live_mode = LIVE_MODE_FLAT if self._live_mode == LIVE_MODE_CONT else LIVE_MODE_CONT
		self.live_config.set_last_live_mode(self._live_mode)
		self.live_config.save()
		self._sync_mode_button()
		self._load_default_model()

	def _sync_mode_button(self):
		"""模式按钮：文本=当前模式；空仓模式高亮主色提醒收益不计。"""
		flat = self._live_mode == LIVE_MODE_FLAT
		self.btn_mode.configure(
			text=self._live_mode,
			fg_color=CTkColors.BTN_PRIMARY_BG if flat else CTkColors.CARD_ALT_BG,
			hover_color=CTkColors.BTN_PRIMARY_HOVER if flat else CTkColors.CARD_BG,
			text_color=CTkColors.BTN_PRIMARY_TEXT if flat else CTkColors.TEXT)

	def _on_prob_mode_toggled(self):
		"""切换概率展示口径（原始 ⇄ 可操作）：只改展示，重灌当前表（保留页码/选中）。"""
		self._prob_mode = (PROB_MODE_COND if self._prob_mode == PROB_MODE_RAW
						   else PROB_MODE_RAW)
		if self.live_config is not None:
			self.live_config.set_last_prob_mode(self._prob_mode)
			self.live_config.save()
		self._sync_prob_button()
		self._save_table_view_state()
		self._populate_treeview(restore_page=True)

	def _sync_prob_button(self):
		"""概率按钮：文本=当前口径；可操作模式高亮主色（非默认）。"""
		cond = self._prob_mode == PROB_MODE_COND
		self.btn_prob.configure(
			text=self._prob_mode,
			fg_color=CTkColors.BTN_PRIMARY_BG if cond else CTkColors.CARD_ALT_BG,
			hover_color=CTkColors.BTN_PRIMARY_HOVER if cond else CTkColors.CARD_BG,
			text_color=CTkColors.BTN_PRIMARY_TEXT if cond else CTkColors.TEXT)

	def _record_key(self, model_key: str = None) -> str:
		"""当前模式/口径的 store 桶键：空仓模式独立桶（::flat）、口径独立桶（::p指纹），
		模式与口径各自的记录互不覆盖（换口径不清空，切回旧口径仍见旧记录）。"""
		key = model_key or self._current_model_key or self.app.machine.model_key or ""
		if self._live_mode == LIVE_MODE_FLAT:
			key = f"{key}::flat"
		if key:
			key = f"{key}::p{profile_tag(self.live_config.profile(key))}"
		return key

	def _migrate_legacy_buckets(self):
		"""旧无口径后缀的记录桶 → 当前口径桶（一次性改名，记录全保留、不清空）。"""
		if getattr(self, "_skip_migrate", False):
			return   # 配置尚未定型不迁移
		key = self._current_model_key or self.app.machine.model_key or ""
		if not key:
			return
		tag = profile_tag(self.live_config.profile(key))
		for suffix in ("", "::flat"):
			self.store.rename_model(f"{key}{suffix}", f"{key}{suffix}::p{tag}")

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
		self._migrate_legacy_buckets()
		self._persist_model_selection()
		self._populate_treeview()
		self._refresh_stats_strip()

	def _refresh_stats_strip(self):
		"""更新快照统计条：空仓模式只报记录侧计数（账户信息隐藏）；
		资金池口径显示组合账本统计，单票资金显示逐票快照统计。"""
		key = self._record_key()
		mark = "(1430)" if self.store.model_meta(key).get("c1430") else ""
		self._snap_var.set("")
		if not key or not self.store.has_model(key):
			self._stats_var.set("尚无实盘数据 — 点击右上角「更新实盘」用当前模型生成。")
			return
		stats = compute_snapshot_stats(self.store.stock_records(key))
		if not stats["n"]:
			self._stats_var.set("尚无实盘数据。")
			return
		self._snap_var.set(f"快照 {stats['latest']}{mark}")
		if self._live_mode == LIVE_MODE_FLAT:
			# 空仓模式：收益/净值不计（置0/空），账户信息隐藏，只报记录侧计数。
			self._stats_var.set(
				f"空仓模式（每天空仓起始，收益不计）· 股票 {stats['n']} · "
				f"持仓 {stats['held']} · 最新日买 {stats['buys']} / 卖 {stats['sells']}")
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
			f"股票 {stats['n']} · 持仓 {stats['held']} · "
			f"最新日买 {stats['buys']} / 卖 {stats['sells']} · "
			f"均收益 {stats['mean_ret'] * 100:+.2f}% · 正收益 {stats['pos_ratio'] * 100:.0f}% · "
			f"均交易 {stats['mean_trades']:.1f} 次"
		)

	def _open_live_config(self):
		"""打开「选择其他模型」：更多可选模型（单列可滚动 + 搜索）。"""
		from Lushan.app.live.config_dialog import (
			open_live_config_dialog)
		all_series = sorted({key.partition(":")[0] for key in available_machine_model_keys()})
		baseline_series = sorted({key.partition(":")[0] for key in available_machine_baseline_keys()})
		open_live_config_dialog(self.app.root, self.live_config, all_series,
								baseline_series=baseline_series,
								on_saved=self._on_live_config_saved)

	def _on_live_config_saved(self):
		self._refresh_model_list()
		self._populate_treeview()
		self._refresh_stats_strip()

	def _open_other_config(self):
		"""应用级「其他配置」：选择任务使用的 GPU（更新实盘 / 更新行情数据等）。"""
		if getattr(self, "_prediction_running", False) or self._market_runner.running:
			show_alert(self.app.root, "任务进行中",
					   "请等待更新实盘 / 行情更新结束后再修改其他配置。", level="warn")
			return
		from Lushan.app.live.other_config_dialog import open_other_config_dialog
		open_other_config_dialog(self.app.root, on_saved=self._on_other_config_saved)

	def _on_other_config_saved(self, choice):
		from Lushan.data.other_config import describe_choice, resolve_inference_device
		dev = self.app.machine.set_device(resolve_inference_device(choice))
		logger.info("其他配置已保存：GPU=%s → %s", choice, dev)
		self.status_var.set(f"GPU 已切换：{describe_choice(choice)}（当前 {dev}）")

	def _on_refresh_clicked(self):
		"""Reload all data caches and refresh the table."""
		self.status_var.set("正在刷新数据…")
		self.parent.update_idletasks()

		job = self._tasks.start("刷新本地数据")
		def _do_reload():
			try:
				self.data.reload_all()
				self.parent.after(0, self._on_refresh_done, job)
			except Exception as exc:
				job.finish("失败", str(exc))
				self.parent.after(0, self.status_var.set, f"刷新失败 {exc}")

		threading.Thread(target=_do_reload, daemon=True).start()

	def _on_refresh_done(self, job):
		try:
			self._load_default_model(restore_page=True)
			self.status_var.set("✓ 刷新完成")
			job.finish()
		except Exception as exc:
			job.finish("失败", str(exc))
			self.status_var.set(f"刷新失败 {exc}")

	def _get_current_filtered_stock_codes(self) -> list[str]:
		"""Return stock codes currently visible after live tab filtering."""
		return [row["code"] for row in self._table_rows
				if isinstance(row, dict) and "code" in row]

	def _open_limit_review(self):
		from Lushan.app.live.limit_review import LimitReview
		self._close_toolbar_menu()
		self._close_select_panel()
		self._review_page = LimitReview(self)

	def _open_detail_for_stock(self, code: str, *, selected_codes=None):
		"""Open detail view and select a specific stock."""
		if not self._current_model_key or not self.store.has_model(self._record_key()):
			show_alert(self.app.root, "无数据", "当前没有实盘数据，请先更新实盘。", level="warn")
			return

		self._save_table_view_state()
		from Lushan.ui.theme import current_chart_theme_key
		from Lushan.app.live_detail import LiveDetailView

		detail = LiveDetailView(
			self.parent, self.app,
			store=self.store,
			model_key=self._record_key(),
			chart_theme_key=current_chart_theme_key(),
			on_back=self._on_detail_back,
			back_label="涨停复盘" if getattr(self, "_review_page", None) else "实盘列表",
			initial_code=code,
			filtered_stock_codes=selected_codes if selected_codes is not None else self._get_current_filtered_stock_codes(),
			preserve_list_order=selected_codes is not None, list_order_label="所选股票顺序",
			outer_sort_column=self._sort_column,
			outer_sort_reverse=self._sort_reverse)
		self._detail_view = detail

	def _on_detail_back(self):
		"""来源页面原位保留，返回只释放详情引用。"""
		self._detail_view = None
		if self._saved_table_state:
			self._populate_treeview(restore_page=True)
		self._saved_table_state = None
