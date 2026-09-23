#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘表格列筛选 mixin: 列筛选 / 股票筛选 / 筛选状态."""

import tkinter as tk
from tkinter import LEFT, RIGHT, X
import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY
from Lushan.ui.helpers import create_entry, create_pinyin_entry
from Lushan.ui.dialogs import (
	show_alert, create_styled_dialog, finalize_styled_dialog)
from Lushan.ui.stock_picker import open_stock_picker_dialog
from AshareData.utils.log_util import get_logger
from Lushan.app.live.common import (
	FILTER_COLUMN_TYPES)

logger = get_logger("Lushan.live.filters")


class LiveFiltersMixin:
	"""列筛选与排序：筛选对话框 / 条件应用 / 股票筛选。"""

	def _filter_column_text(self, text: str, pattern: str, match_type: str) -> bool:
		text = str(text or "").lower()
		pattern = str(pattern or "").strip().lower()
		if pattern == "":
			return True
		if match_type == "exact":
			return text == pattern
		if match_type == "startswith":
			return text.startswith(pattern)
		if match_type == "endswith":
			return text.endswith(pattern)
		return pattern in text

	def _apply_column_filters(self, rows):
		active_filters = [s for s in self._col_filter_states.values() if s.get("enabled")]
		if not active_filters:
			return rows

		filtered = []
		for row in rows:
			# Always keep the '+' add-row sentinel.
			if isinstance(row, dict) and row.get("__add_row__"):
				filtered.append(row)
				continue
			keep = True
			for col_id, state in self._col_filter_states.items():
				if not state.get("enabled"):
					continue
				filter_type = state.get("filter_type", "text")
				if filter_type == "number":
					raw_key = {
						"terminal_return": "_terminal_ret",
						"last_trade_return": "_last_trade_ret",
						"nav": "_nav",
						"prob_buy": "_prob_buy",
						"prob_sell": "_prob_sell",
						"prob_hold": "_prob_hold",
						"prob_observe": "_prob_observe",
						"trade_count": "_trade_count",
						"gain5": "_gain5",
					}.get(col_id, col_id)
					raw_value = row.get(raw_key)
					if raw_value is None:
						keep = False
						break
					min_text = str(state.get("min", "")).strip()
					max_text = str(state.get("max", "")).strip()
					try:
						if min_text:
							min_val = float(min_text)
							if raw_value < min_val:
								keep = False
								break
						if max_text:
							max_val = float(max_text)
							if raw_value > max_val:
								keep = False
								break
					except ValueError:
						keep = False
						break
				else:
					pattern = state.get("text", "")
					if not self._filter_column_text(row.get(col_id, ""), pattern, state.get("match_type", "contains")):
						keep = False
						break
			if keep:
				filtered.append(row)
		return filtered

	def _refresh_column_filter(self):
		"""Re-apply column filters + sort to cached rows (no store reload)."""
		if not self._all_rows:
			self._table_rows = []
			self._append_add_row_if_needed()
			self._page = 0
			self._selected_rows.clear()
			self._data_canvas.yview_moveto(0)
			self._draw_rows()
			self._draw_header()
			self._refresh_filter_status()
			return
		# Re-sort cached rows by current sort column/direction.
		if self._sort_column in self._col_ids:
			key_map = {
				"terminal_return": "_terminal_ret",
				"last_trade_return": "_last_trade_ret",
				"nav": "_nav",
				"prob_buy": "_prob_buy",
				"prob_sell": "_prob_sell",
				"prob_hold": "_prob_hold",
				"prob_observe": "_prob_observe",
				"trade_count": "_trade_count",
				"gain5": "_gain5",
			}
			internal_key = key_map.get(self._sort_column, self._sort_column)
			rev = self._sort_reverse
			self._all_rows.sort(
				key=lambda r, k=internal_key: self._none_last(r.get(k), reverse=rev),
				reverse=rev)
		filtered = self._apply_column_filters(self._all_rows)
		self._table_rows = filtered
		self._append_add_row_if_needed()
		self._page = 0
		self._selected_rows.clear()
		self._data_canvas.yview_moveto(0)
		self._draw_rows()
		self._draw_header()
		self._refresh_filter_status()

	def _open_column_filter_dialog(self, col_id: str):
		col_index = self._col_ids.index(col_id)
		col_label = self._col_labels[col_index]
		state = dict(self._col_filter_states.get(col_id, {}))
		sort_reverse = tk.BooleanVar(value=state.get("sort_reverse", self._sort_reverse))
		filter_type = FILTER_COLUMN_TYPES.get(col_id, "text")
		min_value = tk.StringVar(value=state.get("min", ""))
		max_value = tk.StringVar(value=state.get("max", ""))
		match_type = tk.StringVar(value=state.get("match_type", "contains"))

		dialog, card = create_styled_dialog(self.app.root, title=f"{col_label} 列筛选", width=620, height=340)

		head = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		head.pack(fill=X, pady=(18, 12))
		ctk.CTkLabel(
			head, text=f"{col_label} 筛选与排序", fg_color=CTkColors.CARD_BG,
			text_color=CTkColors.TEXT, font=(FONT_FAMILY, 16, "bold")).pack(anchor="w")

		sort_frame = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		sort_frame.pack(fill=X, pady=(0, 12))
		ctk.CTkLabel(
			sort_frame, text="排序方向", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT,
			font=(FONT_FAMILY, 13, "bold")).pack(side=LEFT)
		radio_asc = ctk.CTkRadioButton(
			sort_frame, text="升序", variable=sort_reverse, value=False,
			fg_color=CTkColors.CARD_BG, border_color=CTkColors.BORDER,
			hover_color=CTkColors.ACCENT, text_color=CTkColors.TEXT,
			font=(FONT_FAMILY, 13))
		radio_desc = ctk.CTkRadioButton(
			sort_frame, text="降序", variable=sort_reverse, value=True,
			fg_color=CTkColors.CARD_BG, border_color=CTkColors.BORDER,
			hover_color=CTkColors.ACCENT, text_color=CTkColors.TEXT,
			font=(FONT_FAMILY, 13))
		radio_asc.pack(side=LEFT, padx=(18, 0))
		radio_desc.pack(side=LEFT, padx=(18, 0))

		conditions_frame = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		conditions_frame.pack(fill=X, pady=(0, 8))
		if filter_type == "number":
			min_label = ctk.CTkLabel(conditions_frame, text="最小值", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 13, "bold"))
			min_label.grid(row=0, column=0, sticky="w")
			min_entry = create_entry(conditions_frame, textvariable=min_value, width=14)
			min_entry.grid(row=0, column=1, padx=(8, 24), sticky="w")
			max_label = ctk.CTkLabel(conditions_frame, text="最大值", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 13, "bold"))
			max_label.grid(row=0, column=2, sticky="w")
			max_entry = create_entry(conditions_frame, textvariable=max_value, width=14)
			max_entry.grid(row=0, column=3, padx=(8, 0), sticky="w")

			def _has_filter_content():
				return bool(min_value.get().strip() or max_value.get().strip())
		else:
			match_label = ctk.CTkLabel(conditions_frame, text="匹配方式", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 13, "bold"))
			match_label.grid(row=0, column=0, sticky="w")
			match_menu = ctk.CTkComboBox(conditions_frame, variable=match_type, state="readonly", values=["contains", "exact", "startswith", "endswith"], width=180)
			match_menu.grid(row=0, column=1, padx=(8, 24), sticky="w")
			text_label = ctk.CTkLabel(conditions_frame, text="文本", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 13, "bold"))
			text_label.grid(row=0, column=2, sticky="w")
			text_entry = create_pinyin_entry(conditions_frame, font=(FONT_FAMILY, 13))
			text_entry.grid(row=0, column=3, padx=(8, 0), sticky="w")
			text_entry.set_text(state.get("text", ""))

			def _has_filter_content():
				return bool(text_entry.get().strip())

		button_row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		button_row.pack(fill=X, pady=(18, 0))

		def apply_filter():
			# Auto-enable when filter content is non-empty; disable when empty.
			has_content = _has_filter_content()
			state["enabled"] = has_content
			state["sort_reverse"] = sort_reverse.get()
			state["filter_type"] = filter_type
			state["min"] = min_value.get().strip()
			state["max"] = max_value.get().strip()
			state["match_type"] = match_type.get()
			if filter_type == "number":
				state["text"] = ""
			else:
				state["text"] = text_entry.get().strip()
			if not has_content:
				self._col_filter_states.pop(col_id, None)
			else:
				self._col_filter_states[col_id] = state
			self._sort_column = col_id
			self._sort_reverse = sort_reverse.get()
			dialog.destroy()
			self._refresh_column_filter()

		def clear_filter():
			min_value.set("")
			max_value.set("")
			match_type.set("contains")
			if filter_type != "number":
				text_entry.set_text("")
			state.clear()
			self._col_filter_states.pop(col_id, None)
			self._sort_column = col_id
			self._sort_reverse = sort_reverse.get()
			dialog.destroy()
			self._refresh_column_filter()

		clear_btn = ctk.CTkButton(button_row, text="清除筛选", command=clear_filter, fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12, "bold"))
		clear_btn.pack(side=LEFT)
		apply_btn = ctk.CTkButton(button_row, text="应用", command=apply_filter, fg_color=CTkColors.BTN_PRIMARY_BG, text_color=CTkColors.BTN_PRIMARY_TEXT, font=(FONT_FAMILY, 12, "bold"))
		apply_btn.pack(side=RIGHT)
		finalize_styled_dialog(self.app.root, dialog, 520, 320, focus_widget=apply_btn)
		dialog.bind("<Escape>", lambda _: dialog.destroy())
		dialog.bind("<Return>", lambda _event: apply_filter())
		dialog.wait_window()

	def _refresh_filter_status(self):
		"""Update the filter status label in the toolbar."""
		labels = []
		if self._stock_filter_code:
			name = self.data.stock_code_to_name(self._stock_filter_code)
			labels.append(f"股票: {self._stock_filter_code} {name or ''}")
		active_filters = [self._col_labels[self._col_ids.index(col_id)] for col_id, state in self._col_filter_states.items() if state.get("enabled")]
		if active_filters:
			labels.append(f"列筛选: {', '.join(active_filters)}")
		self._filter_status_var.set(" | ".join(labels) if labels else "")

	def _open_stock_filter(self):
		"""Open stock picker dialog to filter the live table."""
		# Build search records from current stock list.
		if not self._current_model_key or not self.store.has_model(self._current_model_key):
			show_alert(self.app.root, "无数据", "当前没有实盘数据，请先更新实盘。", level="warn")
			return
		stocks = self.store.stock_records(self._current_model_key)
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
