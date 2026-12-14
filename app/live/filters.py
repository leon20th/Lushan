#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘表格筛选 mixin: 股票筛选 / 筛选状态（列筛选已入 Lushan.ui.stock_table 组件）。"""

from Lushan.ui.dialogs import show_alert
from Lushan.ui.stock_picker import open_stock_picker_dialog
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live.filters")


class LiveFiltersMixin:
	"""股票筛选与筛选状态文案（列筛选在表格组件内）。"""

	def _refresh_filter_status(self):
		"""Update the filter status label in the toolbar."""
		labels = []
		if self._stock_filter_code:
			name = self.data.stock_code_to_name(self._stock_filter_code)
			labels.append(f"股票: {self._stock_filter_code} {name or ''}")
		active_filters = []
		for col_id, state in self._col_filter_states.items():
			if state.get("enabled"):
				label = self._col_labels[self._col_ids.index(col_id)]
				desc = self._filter_desc(col_id)
				active_filters.append(f"{label} {desc}".strip())
		if active_filters:
			labels.append(f"列筛选: {', '.join(active_filters)}")
		self._filter_status_var.set(" | ".join(labels) if labels else "")


	def _open_stock_filter(self):
		"""Open stock picker dialog to filter the live table."""
		# Build search records from current stock list.
		if not self._current_model_key or not self.store.has_model(self._record_key()):
			show_alert(self.app.root, "无数据", "当前没有实盘数据，请先更新实盘。", level="warn")
			return
		stocks = self.store.stock_records(self._record_key())
		all_codes = list(stocks.keys())
		stock_records = self.data.list_stock_search_records(all_codes)

		result = open_stock_picker_dialog(
			self.app.root, stock_records,
			initial_code=self._stock_filter_code,
			allow_all_market=True,
			clear_applies=True,
			title="筛选股票")
		if result is None:
			return  # User cancelled.
		self._stock_filter_code = result
		self._populate_treeview()
