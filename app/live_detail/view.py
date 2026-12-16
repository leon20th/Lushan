#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘详情视图: stock list + K-line chart (assembled from mixins)."""

import tkinter as tk
from tkinter import BOTH, LEFT, RIGHT, TOP, X, StringVar
import customtkinter as ctk
from typing import Callable, Optional

import pandas as pd

from Lushan.app.live.common import compute_snapshot_stats
from Lushan.data.live_store import LiveTradingStore
from Lushan.data.manager import DataManager
from Lushan.pipelines.data import compute_seq_len
from Lushan.ui.theme import CHART_THEMES, CTkColors, FONT_FAMILY, get_current_colors, register_theme_callback, c, current_chart_theme_key
from Lushan.ui.helpers import make_hpaned
from AshareData.utils.log_util import get_logger

from Lushan.app.live_detail.chart_panel import ChartPanelMixin
from Lushan.app.live_detail.stock_list import StockListMixin

logger = get_logger("Lushan.live_detail.view")


class LiveDetailView(StockListMixin, ChartPanelMixin):
	"""实盘详情: left stock list + right K-line chart with trade markers."""

	def __init__(
		self,
		parent: tk.Widget,
		app,
		store: LiveTradingStore,
		model_key: str,
		chart_theme_key: str = "dark",
		on_back: Optional[Callable] = None,
		initial_code: Optional[str] = None,
		filtered_stock_codes: Optional[list[str]] = None,
		outer_sort_column: str = "terminal_return",
		outer_sort_reverse: bool = True,
		on_research: Optional[Callable] = None,
		research_pool_key=None,
		preserve_list_order=False, list_order_label="龙头列表顺序", back_label="股票列表"):
		from Lushan.ui.navigation import PageLayer
		self._page_layer = PageLayer(parent)
		self.parent = self._page_layer.frame
		self._back_label = back_label
		self._child_detail = None
		self.app = app
		self.store = store
		self.data = DataManager()
		self.model_key = model_key
		self._c1430 = bool(store.model_meta(model_key).get("c1430"))
		self._caliber_tag = "-1430" if self._c1430 else ""
		self._cal_date = "(1430)" if self._c1430 else ""
		self.chart_theme_key = chart_theme_key
		self._on_back = on_back
		self._on_research = on_research
		self._research_pool_key = research_pool_key
		self._preserve_list_order = preserve_list_order
		self._list_order_label = list_order_label
		self._stock_report_panel = None
		self._theme_report_page = None
		self._initial_code = initial_code
		self._selected_code: Optional[str] = None
		self._subchart_metric_key = "volume"
		self._sort_column = outer_sort_column
		self._sort_reverse = outer_sort_reverse
		self._stock_list_rows: list[dict] = []
		self._multi_stock_codes = set()
		self._stock_select_anchor = None
		self._pending_report_codes = None
		self._selected_idx = -1
		self._last_date: str = ""
		self._seq_len: int = 0
		self._filtered_stock_codes: Optional[list[str]] = filtered_stock_codes
		# Viewport state for K-line horizontal scrolling.
		self._full_df: Optional[pd.DataFrame] = None
		self._full_markers: list[dict] = []
		self._view_start: int = 0
		self._view_window: int = 80  # visible bar count
		self._drag_start_x: Optional[int] = None
		self._drag_start_view: int = 0
		self._was_dragging: bool = False
		self._stock_filter_code: str = ""

		self._build_ui()
		self._try_load()

	def _build_ui(self):
		# Top bar.
		topbar = ctk.CTkFrame(self.parent, fg_color=CTkColors.TOPBAR_BG, height=80)
		topbar.pack(side=TOP, fill=X)
		topbar.pack_propagate(False)

		self.btn_back = ctk.CTkButton(
			topbar, text=f"← 返回{self._back_label}",
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 11, "bold"), command=self._back)
		self.btn_back.pack(side=LEFT, padx=(16, 8))

		self._title_var = StringVar(value=f"实盘详情 — {self.model_key}")
		ctk.CTkLabel(
			topbar, textvariable=self._title_var,
			fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.ACCENT_TEXT,
			font=(FONT_FAMILY, 13, "bold")).pack(side=LEFT, padx=(8, 0))
		if self._c1430:
			ctk.CTkLabel(
				topbar, text=self._caliber_tag,
				fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.ACCENT_TEXT,
				font=(FONT_FAMILY, 13, "bold")).pack(side=LEFT, padx=(6, 16))
		self._detail_date_var = StringVar(value="")
		ctk.CTkLabel(
			topbar, textvariable=self._detail_date_var,
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.ACCENT_TEXT,
			font=(FONT_FAMILY, 12, "bold")).pack(side=LEFT, padx=(0, 8))

		self._detail_status_var = StringVar(value="正在加载数据…")
		ctk.CTkLabel(
			topbar, textvariable=self._detail_status_var,
			fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(0, 16))

		# Right-side controls: filter and sort.
		controls_frame = ctk.CTkFrame(topbar, fg_color=CTkColors.TOPBAR_BG)
		controls_frame.pack(side=RIGHT, padx=(0, 16))

		self.btn_stock_filter = ctk.CTkButton(
			controls_frame, text="筛选股票",
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_BG,
			font=(FONT_FAMILY, 11, "bold"), height=32,
			corner_radius=8, cursor="hand2", command=self._open_stock_filter)
		if not self._preserve_list_order:
			self.btn_stock_filter.pack(side=LEFT, padx=(0, 8))

		self._filter_label_var = StringVar(value="")
		ctk.CTkLabel(
			controls_frame, textvariable=self._filter_label_var,
			fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.ACCENT_TEXT,
			font=(FONT_FAMILY, 11, "bold")).pack(side=LEFT, padx=(0, 12))

		self._sort_var = StringVar(value="总收益率↓")
		sort_combo = self._sort_combo = ctk.CTkComboBox(
			controls_frame, variable=self._sort_var, state="readonly",
			font=(FONT_FAMILY, 11), width=140,
			values=["总收益率↓", "总收益率↑", "净值↓", "净值↑", "交易次数↓", "交易次数↑", "π买↓", "π买↑", "π卖↓", "π卖↑", "π持↓", "π持↑", "π观↓", "π观↑", "代码↑"],
			command=self._on_sort_changed)
		if self._preserve_list_order:
			sort_combo.configure(state="disabled", values=[self._list_order_label])
		sort_combo.pack(side=LEFT)

		self._stock_count_var = StringVar(value="")
		ctk.CTkLabel(
			controls_frame, textvariable=self._stock_count_var,
			fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11)).pack(side=LEFT, padx=(12, 0))

		# Main content: PanedWindow（可拖分栏，sash 样式统一）。
		self._paned = make_hpaned(self.parent)
		self._paned.pack(fill=BOTH, expand=True)
		register_theme_callback(self._update_detail_theme)
		tk.Misc.bind(self.parent, "<Destroy>", self._on_page_destroyed, add="+")

		# Left panel: stock list.
		self._build_stock_list_panel()

		# Right panel: chart.
		self._build_chart_panel()

		# Loading overlay.
		self._build_loading_overlay()

	def _on_page_destroyed(self, event):
		if event.widget is self.parent:
			from Lushan.ui.theme import unregister_theme_callback
			unregister_theme_callback(self._update_detail_theme)

	def _update_detail_theme(self):
		"""Update non-CTk widgets in the detail view to match the current theme.
		Canvas bg is now handled by ThemedCanvas."""
		tc = get_current_colors()
		try:
			self._paned.configure(bg=tc["BORDER_SOFT"])
			self._draw_stock_list()
		except Exception:
			pass
		# Sync chart theme with global appearance mode.
		new_key = current_chart_theme_key()
		if new_key != self.chart_theme_key:
			self.chart_theme_key = new_key
		chart_theme = CHART_THEMES.get(self.chart_theme_key, CHART_THEMES["dark"])
		try:
			self.figure.set_facecolor(chart_theme["figure_bg"])
			self.canvas.get_tk_widget().configure(bg=chart_theme["figure_bg"])
		except Exception:
			pass
		self._draw_chart_viewport()

	def _build_loading_overlay(self):
		self._loading_frame = ctk.CTkFrame(self.parent, fg_color=CTkColors.CARD_BG)
		self._loading_visible = False

	def _show_loading(self, message: str = "正在加载数据…"):
		self._loading_frame.place(relx=0, rely=0, relwidth=1, relheight=1)
		self._loading_frame.lift()
		for w in self._loading_frame.winfo_children():
			w.destroy()
		ctk.CTkLabel(
			self._loading_frame, text=message,
			fg_color=CTkColors.CARD_BG, text_color=CTkColors.ACCENT_TEXT,
			font=(FONT_FAMILY, 16, "bold")).place(relx=0.5, rely=0.45, anchor="center")
		self._loading_sub_var = StringVar(value="")
		ctk.CTkLabel(
			self._loading_frame, textvariable=self._loading_sub_var,
			fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 12)).place(relx=0.5, rely=0.52, anchor="center")
		self._loading_visible = True

	def _update_loading(self, message: str):
		if self._loading_visible:
			self._loading_sub_var.set(message)

	def _hide_loading(self):
		self._loading_frame.place_forget()
		self._loading_visible = False

	def _try_load(self):
		"""Try to use cached K-line data; fall back to background loading."""
		meta = self.store.model_meta(self.model_key)
		# Use dataset_latest_date (model prediction data cutoff), NOT
		# updated_at (save timestamp), so K-line and markers align.
		self._last_date = meta.get("dataset_latest_date", "")
		if not self._last_date:
			updated_at_iso = meta.get("updated_at", "")
			if updated_at_iso:
				from datetime import datetime
				updated_dt = datetime.fromisoformat(updated_at_iso.replace("Z", "+00:00"))
				self._last_date = updated_dt.strftime("%Y-%m-%d")
		if not self._last_date:
			meta2 = self.data.get_dataset_meta()
			self._last_date = str(meta2.get("latest_date", ""))[:10] if meta2 else ""

		# Compute seq_len from history dates: cover from earliest buy/sell
		# operation to last_date, so all markers fall within K-line range.
		self._seq_len = compute_seq_len(
			self.store.stock_records(self.model_key), self._last_date, self.data.get_trade_date_list())

		# No preloading — stock list comes from store (instant).
		# K-line data is loaded on-demand per stock when selected.
		self._on_ready()

	def _on_ready(self):
		"""Called when store data is available (no K-line preload needed)."""
		stats = compute_snapshot_stats(self.store.stock_records(self.model_key))
		meta = self.store.model_meta(self.model_key)
		if str(meta.get("mode") or "") == "portfolio":
			p = meta.get("portfolio") or {}

			def _f(v, d=0.0):
				return float(v) if isinstance(v, (int, float)) else d

			self._detail_date_var.set(f"日期: {self._last_date}{self._cal_date}")
			self._detail_status_var.set(
				f"组合口径 · N={meta.get('n_slots', '-')} | "
				f"净值 {_f(p.get('port_final_nav'), 1.0):.4f} ({_f(p.get('port_total_return')) * 100:+.2f}%) | "
				f"超额 {_f(p.get('port_excess_ret')) * 100:+.2f}% | 回撤 {_f(p.get('port_max_dd')) * 100:.1f}% | "
				f"买 {_f(p.get('port_buys')):.0f} / 卖 {_f(p.get('port_sells')):.0f} | "
				f"参与 {stats.get('traded', 0)} 只 / 全市场 {stats['n']} 只 | 持仓 {stats['held']}"
			)
		else:
			self._detail_date_var.set(f"日期: {self._last_date}{self._cal_date}")
			self._detail_status_var.set(
				f"seq_len: {self._seq_len} | 预测: {stats['n']}只 | "
				f"持仓 {stats['held']} | 最新日买 {stats['buys']} / 卖 {stats['sells']} | "
				f"均收益 {stats['mean_ret'] * 100:+.2f}% | 正收益 {stats['pos_ratio'] * 100:.0f}%"
			)
		self._title_var.set(f"实盘详情 — {self.model_key}")
		# 两种口径都要装填股票列表：组合桶若早退不装填 ⇒ 列表空、不自动选股 ⇒ K 线空白。
		self._populate_stock_list()
		if self._pending_report_codes:
			pending, self._pending_report_codes = self._pending_report_codes, None
			self.start_stock_reports(pending[0], force=pending[1], stock_kind=pending[2])

	def _on_data_error(self, err_msg: str):
		self._hide_loading()
		self._detail_status_var.set(f"加载失败: {err_msg}")

	def show_stock_view(self, codes, tab):
		if not codes:
			return
		if len(codes) > 1 and list(codes) != [row['code'] for row in self._get_filtered_rows()]:
			return self._open_child_detail(codes, codes[0], pool_key=self._research_pool_key,
				back_label="股票详情", order_label="所选股票顺序", tab=tab)
		self._close_theme_report()
		self._detail_tabs.set(tab)
		self._selected_idx = next((i for i, row in enumerate(self._get_filtered_rows()) if row['code'] == codes[0]), 0)
		self._select_stock(codes[0])
		self._draw_stock_list(center_selected=True)

	def start_stock_reports(self, codes, force=None, stock_kind="opportunity"):
		codes = list(dict.fromkeys(codes))
		if not codes:
			return
		if not self._stock_list_rows:
			self._pending_report_codes = (codes, force, stock_kind)
			return
		self._multi_stock_codes = set(codes)
		self._selected_idx = next((i for i, row in enumerate(self._get_filtered_rows()) if row["code"] == codes[0]), 0)
		self._draw_stock_list(center_selected=True)
		self._select_stock(codes[0])
		self._research_stock()
		self._stock_report_panel.start(codes=codes, force=force, stock_kind=stock_kind)

	def _research_stock(self):
		self._close_theme_report()
		self._detail_tabs.set("报告")
		self._detail_tab_changed()

	def _detail_tab_changed(self):
		linked = self._theme_report_page is not None and self._detail_tabs.get() == "报告"
		self.btn_back.configure(text="← 返回个股报告" if linked else f"← 返回{self._back_label}")
		if self._detail_tabs.get() != "报告" or not self._selected_code:
			return
		from Lushan.app.theme_pool.research import ResearchPanel, model_context
		if self._stock_report_panel is None:
			def context(freeze):
				if freeze:
					return model_context(self.app, self.model_key, self._research_pool_key)
				return {"model_key": self.model_key, "pool_key": self._research_pool_key}
			self._stock_report_panel = ResearchPanel(
				self._detail_tabs.tab("报告"), self.app, context,
				stock_only=True, initial_code=self._selected_code, on_open_theme=self._open_related_theme,
				on_open_leader=self._open_report_leader)
			self._stock_report_panel.pack(fill="both", expand=True)
		else:
			from Lushan.data.theme_report import stock_code
			if self._stock_report_panel.stock_code != stock_code(self._selected_code):
				self._close_theme_report()
			self._stock_report_panel.select_stock(self._selected_code)

	def _open_report_leader(self, related, selected_code):
		"""使用报告中的龙头集合与顺序，切换到同模型的个股详情。"""
		from Lushan.data.theme_report import stock_code
		from Lushan.ui.dialogs import show_alert
		code_map = {stock_code(code): code for code in self.store.stock_records(self.model_key)}
		selected = code_map.get(stock_code(selected_code))
		if selected is None:
			show_alert(self.app.root, "无数据", "当前模型没有该龙头的实盘记录，暂无法打开详情。", level="warn")
			return
		codes = []
		for item in related.get('leader_cards', []):
			try:
				code = code_map.get(stock_code(item.get('code')))
			except ValueError:
				continue
			if code and code not in codes:
				codes.append(code)
		if selected not in codes:
			return
		self._open_child_detail(codes, selected, pool_key=int(related['pool_key']),
			back_label="个股报告", order_label="龙头列表顺序")

	def _open_child_detail(self, codes, selected, *, pool_key, back_label, order_label, tab="K线"):
		def returned():
			self._child_detail = None
		self._child_detail = LiveDetailView(self.parent, self.app, store=self.store,
			model_key=self.model_key, chart_theme_key=self.chart_theme_key, on_back=returned,
			initial_code=selected, filtered_stock_codes=list(codes), preserve_list_order=True,
			research_pool_key=pool_key, list_order_label=order_label, back_label=back_label)
		self._child_detail._detail_tabs.set(tab)
		self._child_detail._detail_tab_changed()
		return self._child_detail

	def _open_related_theme(self, related):
		from Lushan.app.theme_pool.research import ResearchPanel, model_context
		self._close_theme_report()
		self._stock_report_panel.pack_forget()
		page = self._theme_report_page = ctk.CTkFrame(self._detail_tabs.tab("报告"), fg_color="transparent")
		page.pack(fill="both", expand=True)
		ctk.CTkButton(page, text="← 返回个股报告", width=140, height=30,
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.ROW_HOVER, command=self._close_theme_report).pack(anchor="w", padx=14, pady=(8, 0))
		pool = int(related['pool_key'])
		def context(freeze):
			return model_context(self.app, self.model_key, pool) if freeze else {
				"model_key": self.model_key, "pool_key": pool, "pool_name": related['name']}
		panel = ResearchPanel(page, self.app, context)
		panel.pack(fill="both", expand=True)
		entry = related.get('entry')
		panel.date_menu.set(entry['report_date'] if entry else self._stock_report_panel.date_menu.get())
		panel.refresh()
		if entry:
			version = next((name for name, item in panel._version_map.items() if item['json_path'] == entry['json_path']), None)
			if version:
				panel._menu_version(version)
		self._linked_theme_panel = panel
		self.btn_back.configure(text="← 返回个股报告")

	def _close_theme_report(self):
		if self._theme_report_page is not None:
			self._theme_report_page.destroy()
			self._theme_report_page = None
			self._linked_theme_panel = None
			self._stock_report_panel.pack(fill="both", expand=True)
			self.btn_back.configure(text=f"← 返回{self._back_label}")

	def _back(self):
		if self._page_layer.closed:
			return
		if self._theme_report_page is not None and self._detail_tabs.get() == "报告":
			self._close_theme_report()
			return
		self._page_layer.close()
		if self._on_back:
			self._on_back()
