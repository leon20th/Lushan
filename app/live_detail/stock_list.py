#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘详情-股票列表 mixin: list panel / sort / filter / selection."""

from tkinter import BOTH, LEFT, RIGHT, Y
import customtkinter as ctk
from typing import Optional


from Lushan.ui.theme import CTkColors, FONT_FAMILY, ThemedCanvas, c
from Lushan.ui.dialogs import show_alert
from Lushan.ui.stock_picker import open_stock_picker_dialog
from Lushan.ui.helpers import bind_resize_redraw, bind_wheel, wheel_units, daily_change_display
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live_detail.stock_list")


class StockListMixin:
	"""左侧股票列表：数据填充、排序、筛选、点击选择。"""

	def _build_stock_list_panel(self):
		left = ctk.CTkFrame(self._paned, fg_color=CTkColors.CARD_BG)
		self._paned.add(left, width=300, minsize=240)

		self._daily_list_caption = ctk.CTkLabel(left, text="股票 / 当日涨幅", text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 11))
		self._daily_list_caption.pack(fill="x", padx=10, pady=(6, 4))
		# Canvas-based stock list.
		list_frame = ctk.CTkFrame(left, fg_color=CTkColors.CARD_BG)
		list_frame.pack(fill=BOTH, expand=True)

		self._stock_canvas = ThemedCanvas(
			list_frame, theme_key="CARD_BG")
		self._stock_scroll = ctk.CTkScrollbar(
			list_frame, orientation="vertical", command=self._stock_canvas.yview)
		self._stock_canvas.configure(yscrollcommand=self._stock_scroll.set)
		self._stock_canvas.pack(side=LEFT, fill=BOTH, expand=True)
		self._stock_scroll.pack(side=RIGHT, fill=Y)

		self._stock_canvas.bind("<Button-1>", self._on_stock_click)
		self._stock_canvas.bind("<Button-3>", self._on_stock_right_click)
		self._stock_canvas.bind("<Control-a>", self._select_all_stocks)
		self._stock_canvas.bind("<Motion>", self._on_stock_hover)
		self._stock_canvas.bind("<Leave>", self._on_stock_leave)
		from Lushan.ui.hover_kline import StockHoverKline
		self._price_preview = StockHoverKline(self.parent, self._stock_canvas, self.store, lambda: self.model_key)
		self._hover_idx = -1
		bind_wheel(self._stock_canvas, self._on_stock_scroll)
		bind_resize_redraw(self._stock_canvas, self._draw_stock_list)

	def _populate_stock_list(self):
		stocks = self.store.stock_records(self.model_key)
		self._daily_list_caption.configure(text=f"当日涨幅 · {self._last_date}" +
			(" · 14:30" if self._c1430 and self.data.is_intraday_date(self._last_date) else " · 收盘"))

		# Build a lookup: pure code → store record for quick access.
		code_to_rec: dict[str, dict] = {}
		for code, rec in stocks.items():
			code_to_rec[code] = rec

		# Determine the order: use filtered_stock_codes from outer table if provided.
		if self._filtered_stock_codes is not None:
			ordered_codes = [c for c in self._filtered_stock_codes if c in code_to_rec]
		else:
			ordered_codes = list(code_to_rec.keys())

		self._stock_list_rows = []
		for code in ordered_codes:
			rec = code_to_rec[code]
			terminal_ret = float(rec.get("terminal_return", 0.0))
			if terminal_ret == 0.0:
				terminal_ret = self._calc_return_from_history(rec.get("history", []))

			probs = rec.get("last_action_probs", {})
			self._stock_list_rows.append({
				"code": code,
				"name": self.data.stock_code_to_name(code) or rec.get("name", "") or "",
				"terminal_return": terminal_ret,
				"day_change": self.data.get_day_change(code, self._last_date, c1430=self._c1430),
				"nav": float(rec.get("nav", 1.0)),
				"trade_count": int(rec.get("trade_count", 0)),
				"last_action": rec.get("last_action", "observe"),
				"prob_buy": probs.get("buy", 0.0),
				"prob_sell": probs.get("sell", 0.0),
				"prob_hold": probs.get("hold", 0.0),
				"prob_observe": probs.get("observe", 0.0),
			})

		self._multi_stock_codes.intersection_update(ordered_codes)
		# Sync the sort dropdown to match the inherited outer sort.
		self._sync_sort_dropdown()

		self._selected_idx = 0
		self._draw_stock_list()
		if self._stock_list_rows:
			# Auto-select initial_code if provided, otherwise first stock.
			target_code = self._initial_code
			self._initial_code = None  # one-shot
			if target_code:
				for idx, r in enumerate(self._stock_list_rows):
					if r["code"] == target_code:
						self._selected_idx = idx
						break
			self._draw_stock_list(center_selected=True)
			self._select_stock(self._stock_list_rows[self._selected_idx]["code"])

	@staticmethod
	def _calc_return_from_history(history: list) -> float:
		if not history:
			return 0.0
		navs = [float(h.get("nav", 1.0)) for h in history]
		return navs[-1] - 1.0 if navs else 0.0

	def refresh_stock_list(self, model_key: Optional[str] = None):
		"""Re-read stock data from the store and rebuild the stock list.

		Called by LiveTab after a live data update so the detail view
		stays in sync without a full reload (K-line cache is preserved).
		"""
		if model_key and model_key != self.model_key:
			return
		prev_code = self._selected_code
		self._populate_stock_list()
		# Restore previous selection if the stock still exists.
		if prev_code and prev_code in [r["code"] for r in self._stock_list_rows]:
			self._selected_code = prev_code
			for idx, r in enumerate(self._stock_list_rows):
				if r["code"] == prev_code:
					self._selected_idx = idx
					break
			self._draw_stock_list()
			self._select_stock(prev_code)

	def _sync_sort_dropdown(self):
		"""Sync the sort dropdown text to match the current sort column/direction."""
		if getattr(self, "_preserve_list_order", False):
			self._sort_var.set(self._list_order_label)
			return
		reverse_map = {
			("terminal_return", True): "总收益率↓", ("terminal_return", False): "总收益率↑",
			("nav", True): "净值↓", ("nav", False): "净值↑",
			("trade_count", True): "交易次数↓", ("trade_count", False): "交易次数↑",
			("prob_buy", True): "π买↓", ("prob_buy", False): "π买↑",
			("prob_sell", True): "π卖↓", ("prob_sell", False): "π卖↑",
			("prob_hold", True): "π持↓", ("prob_hold", False): "π持↑",
			("prob_observe", True): "π观↓", ("prob_observe", False): "π观↑",
			("code", False): "代码↑",
		}
		label = reverse_map.get((self._sort_column, self._sort_reverse), "总收益率↓")
		self._sort_var.set(label)

	def _apply_sort_to_stock_list(self):
		sort_map = {
			"总收益率↓": ("terminal_return", True), "总收益率↑": ("terminal_return", False),
			"净值↓": ("nav", True), "净值↑": ("nav", False),
			"交易次数↓": ("trade_count", True), "交易次数↑": ("trade_count", False),
			"π买↓": ("prob_buy", True), "π买↑": ("prob_buy", False),
			"π卖↓": ("prob_sell", True), "π卖↑": ("prob_sell", False),
			"π持↓": ("prob_hold", True), "π持↑": ("prob_hold", False),
			"π观↓": ("prob_observe", True), "π观↑": ("prob_observe", False),
			"代码↑": ("code", False),
		}
		key, reverse = sort_map.get(self._sort_var.get(), ("terminal_return", True))
		self._stock_list_rows.sort(key=lambda r: r.get(key, ""), reverse=reverse)
		self._sort_column = key
		self._sort_reverse = reverse

	def _on_sort_changed(self, _value=None):
		if getattr(self, "_preserve_list_order", False):
			return
		self._apply_sort_to_stock_list()
		self._draw_stock_list()

	def _get_filtered_rows(self) -> list[dict]:
		if self._stock_filter_code:
			return [r for r in self._stock_list_rows if r["code"] == self._stock_filter_code]
		return self._stock_list_rows

	def _draw_stock_list(self, center_selected: bool = False):
		# 延迟重绘（after 20ms）可能晚于视图销毁：控件不在则放弃。
		if not self._stock_canvas.winfo_exists():
			return
		self._stock_canvas.delete("all")
		rows = self._get_filtered_rows()
		self._stock_count_var.set(f"{len(rows)}只 · 已选 {len(self._selected_stock_codes())}只")
		if not rows:
			self._stock_canvas.configure(scrollregion=(0, 0, 0, 0))
			return

		row_h = 44
		total_h = len(rows) * row_h
		self._stock_canvas.configure(scrollregion=(0, 0, 280, total_h))
		if center_selected:
			self._ensure_selected_row_visible(rows, row_h, total_h, center_selected=True)

		try:
			scroll_top = int(self._stock_canvas.canvasy(0))
		except Exception:
			scroll_top = 0
		canvas_h = self._stock_canvas.winfo_height() or 600
		first_visible = max(0, scroll_top // row_h)
		last_visible = min(len(rows), (scroll_top + canvas_h + row_h - 1) // row_h)

		for idx in range(first_visible, last_visible):
			row = rows[idx]
			y = idx * row_h
			bg = c(("#dceefa", "#193b58")) if row["code"] in self._multi_stock_codes else (
				c(CTkColors.ROW_HOVER) if idx == self._hover_idx else (
					c(CTkColors.CARD_ALT_BG) if idx % 2 == 0 else c(CTkColors.CARD_BG))
			)
			self._stock_canvas.create_rectangle(0, y, 280, y + row_h, fill=bg,
				outline=c(CTkColors.ACCENT_TEXT) if row["code"] == self._selected_code else "", width=1)

			code = row["code"]
			name = row["name"]
			ret_text, ret_color = daily_change_display(row.get("day_change"))
			ret_fg = c(ret_color)
			if idx == self._selected_idx:
				name_fg = c(CTkColors.TEXT)
				code_fg = c(CTkColors.MUTED)
			else:
				name_fg = c(CTkColors.TEXT)
				code_fg = c(CTkColors.MUTED)

			self._stock_canvas.create_text(12, y + 20, text="☑" if code in self._multi_stock_codes else "☐",
				fill=c(CTkColors.ACCENT_TEXT), font=(FONT_FAMILY, 13))
			self._stock_canvas.create_text(
				30, y + 12, anchor="w", text=name,
				fill=name_fg, font=(FONT_FAMILY, 11, "bold"))
			self._stock_canvas.create_text(
				30, y + 28, anchor="w", text=code,
				fill=code_fg, font=(FONT_FAMILY, 8))
			self._stock_canvas.create_text(
				270, y + 18, anchor="e", text=ret_text,
				tags=("day_change", code, name or code) if row.get("day_change") is not None else (),
				fill=ret_fg, font=(FONT_FAMILY, 11, "bold"))
			self._stock_canvas.create_line(0, y + row_h, 280, y + row_h, fill=c(CTkColors.BORDER_SOFT))

	def _on_stock_click(self, event):
		self._stock_canvas.focus_set()
		rows = self._get_filtered_rows()
		idx = int(self._stock_canvas.canvasy(event.y) // 44)
		if not 0 <= idx < len(rows):
			return
		code = rows[idx]['code']
		shift, toggle = bool(event.state & 1), bool(event.state & 4) or event.x < 26
		if shift and self._stock_select_anchor in [r['code'] for r in rows]:
			anchor = next(i for i, r in enumerate(rows) if r['code'] == self._stock_select_anchor)
			self._multi_stock_codes.update(r['code'] for r in rows[min(anchor, idx):max(anchor, idx)+1])
		elif toggle:
			if code in self._multi_stock_codes:
				self._multi_stock_codes.remove(code)
			else:
				self._multi_stock_codes.add(code)
		else:
			self._multi_stock_codes = {code}
			self._selected_idx = idx
			self._select_stock(code)
		if not shift:
			self._stock_select_anchor = code
		self._draw_stock_list()

	def _selected_stock_codes(self):
		return [row['code'] for row in self._get_filtered_rows() if row['code'] in self._multi_stock_codes]

	def _select_all_stocks(self, _event=None):
		codes = {row['code'] for row in self._get_filtered_rows()}
		self._multi_stock_codes = set() if self._multi_stock_codes == codes else codes
		self._draw_stock_list()
		return "break"

	def _on_stock_right_click(self, event):
		rows = self._get_filtered_rows()
		idx = int(self._stock_canvas.canvasy(event.y) // 44)
		if not 0 <= idx < len(rows):
			return
		code = rows[idx]['code']
		if code not in self._multi_stock_codes:
			self._multi_stock_codes = {code}
			self._stock_select_anchor = code
		self._draw_stock_list()
		codes = self._selected_stock_codes()
		from Lushan.ui.stock_actions import show_stock_actions
		live = getattr(self.app, "live_tab", None)
		show_stock_actions(self._stock_canvas, event, app=self.app, codes=codes,
			open_view=self.show_stock_view, generate=lambda selected, force, kind="opportunity": self.start_stock_reports(selected, force=force, stock_kind=kind),
			model_key=self.model_key, market_parent=self.parent,
			select_all=lambda: self.set_stock_selection(True), clear_selection=lambda: self.set_stock_selection(False),
			watch_changed=getattr(live, "_watchlists_changed", None))

	def set_stock_selection(self, selected):
		self._multi_stock_codes = {row['code'] for row in self._get_filtered_rows()} if selected else set()
		self._stock_select_anchor = None
		self._draw_stock_list()

	def _on_stock_hover(self, event):
		"""行悬停高亮：只在进入新行时重绘。"""
		idx = int(self._stock_canvas.canvasy(event.y) // 44)
		if not (0 <= idx < len(self._get_filtered_rows())):
			idx = -1
		if idx == self._hover_idx:
			return
		self._hover_idx = idx
		self._draw_stock_list()

	def _on_stock_leave(self, _event):
		if self._hover_idx == -1:
			return
		self._hover_idx = -1
		self._draw_stock_list()

	def _ensure_selected_row_visible(self, rows: list[dict], row_h: int, total_h: int, center_selected: bool = False):
		self._stock_canvas.update_idletasks()
		canvas_h = self._stock_canvas.winfo_height() or 600
		if canvas_h <= row_h:
			# Canvas layout not ready yet; defer until later.
			self._stock_canvas.after(20, lambda: self._draw_stock_list(center_selected=center_selected))
			return

		row_top = self._selected_idx * row_h
		row_bottom = row_top + row_h
		current_top = self._stock_canvas.canvasy(0)
		current_bottom = current_top + canvas_h

		if center_selected:
			target_top = row_top - (canvas_h - row_h) // 2
		else:
			if row_top < current_top:
				target_top = row_top
			elif row_bottom > current_bottom:
				target_top = row_bottom - canvas_h
			else:
				return

		target_top = max(0, min(target_top, total_h - canvas_h))
		self._stock_canvas.yview_moveto(target_top / max(1, total_h))

	def _on_stock_scroll(self, event, horizontal: bool = False):
		units = wheel_units(event, win_step=3)
		if units == 0:
			return
		# Shift+滚轮 / macOS 双指横扫 = 横向滑动（面板收窄时可见右侧内容）。
		if horizontal or (event.state & 0x0001):
			self._stock_canvas.xview_scroll(units, "units")
			return
		top, bottom = self._stock_canvas.yview()
		if units < 0:
			if top <= 0.0:
				return
		elif bottom >= 1.0:
			return
		self._stock_canvas.yview_scroll(units, "units")
		self._stock_canvas.after_idle(self._draw_stock_list)

	def _open_stock_filter(self):
		"""Open the common stock picker dialog to filter the stock list."""
		stocks = self.store.stock_records(self.model_key)
		all_codes = list(stocks.keys())
		if not all_codes:
			show_alert(self.app.root, "无数据", "当前没有股票数据。", level="warn")
			return
		stock_records = self.data.list_stock_search_records(all_codes)
		result = open_stock_picker_dialog(
			self.app.root, stock_records,
			initial_code=self._stock_filter_code,
			allow_all_market=True,
			clear_applies=True,
			title="筛选股票")
		if result is None:
			return
		self._stock_filter_code = result
		if result:
			name = self.data.stock_code_to_name(result) or ""
			self._filter_label_var.set(f"{result} {name}")
		else:
			self._filter_label_var.set("")
		self._draw_stock_list()
