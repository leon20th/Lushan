#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘表格宿主 mixin: 自选「+」哨兵行等宿主钩子（组件本体见 Lushan.ui.stock_table）。"""

from Lushan.ui.stock_table import StockTableMixin
from Lushan.data.live_config import PROB_MODE_COND
from Lushan.app.live.common import (
	_ADD_ROW_SENTINEL, _normalize_code, actionable_prob_rows, build_live_rows)


class LiveTableMixin(StockTableMixin):
	"""实盘页表格宿主：渲染/交互/列筛选组件在 Lushan.ui.stock_table.StockTableMixin。"""

	def _populate_treeview(self, restore_page: bool = False):
		"""构建并展示实盘股票列表行（数据口径 = common.build_live_rows）。"""
		if not self._current_model_key or not self.store.has_model(self._record_key()):
			self._master_rows = []
			self._table_rows = []
			self._all_rows = []
			self._page = 0
			self._draw_rows()
			self.status_var.set("无数据，请从「菜单 ▾ → 更新实盘」首次生成")
			self._refresh_filter_status()
			return

		stocks = self.store.stock_records(self._record_key())
		rows = build_live_rows(
			self.store, self._record_key(), self.data,
			code_filter={self._stock_filter_code} if self._stock_filter_code else None,
			sort_column=self._sort_column if self._sort_column in self._col_ids else None,
			sort_reverse=self._sort_reverse,
			c1430=bool(self.store.model_meta(self._record_key()).get("c1430")))
		if getattr(self, "_prob_mode", "") == PROB_MODE_COND:
			rows = actionable_prob_rows(rows)
		# 数据日期 / 股票数已由下方快照统计条（_snap_var / _stats_var）显示，顶栏不重复。
		self.status_var.set("")

		rows_before_filter = rows  # sorted, before any filters applied
		# Cache master (unfiltered) rows for category switching.
		self._master_rows = rows_before_filter
		# Apply category filter (全市场 / 自选 / 涨停 / 跌停).
		cat_codes = self._get_category_codes()
		if cat_codes is not None:
			rows_before_filter = [
				r for r in rows_before_filter
				if _normalize_code(r.get("code", "")) in cat_codes
			]
		rows = self._apply_column_filters(rows_before_filter)
		# Cache category-filtered rows so column-filter changes can skip data reload.
		self._all_rows = rows_before_filter
		self._table_rows = rows
		self._append_add_row_if_needed()
		if restore_page and self._saved_table_state:
			self._page = self._saved_table_state.get("page", 0)
			self._selected_rows = set(self._saved_table_state.get("selected_rows", []))
		else:
			self._page = 0
			self._selected_rows.clear()
		self._draw_rows()
		if restore_page and self._saved_table_state:
			saved_yview = self._saved_table_state.get("yview")
			if saved_yview is not None:
				self._restore_scroll_offset(saved_yview)
			self._saved_table_state = None
		self._draw_header()
		self._refresh_sidebar_categories()
		self._refresh_filter_status()

	def _is_custom_watchlist_active(self) -> bool:
		"""Return True if the active category is a user-defined watchlist."""
		return self._active_category not in ("__all__", "__up__", "__down__")

	def _append_add_row_if_needed(self):
		"""Append a '+' sentinel row when viewing a custom watchlist."""
		if self._is_custom_watchlist_active():
			self._table_rows = [*self._table_rows, _ADD_ROW_SENTINEL]
