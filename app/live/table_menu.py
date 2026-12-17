#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘表格右键菜单 mixin: selection + context menu actions."""

import tkinter as tk
from tkinter import BOTH, LEFT, RIGHT, X, StringVar
import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, c
from Lushan.ui.helpers import create_entry, make_primary_button, make_ghost_button
from Lushan.ui.dialogs import (
	show_alert, ask_yes_no, create_styled_dialog, finalize_styled_dialog)
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live.table_menu")


class LiveTableMenuMixin:
	"""表格右键菜单与多选操作。"""

	def _on_table_right_click(self, event):
		"""Right-click opens a context menu for selected stocks."""
		# If right-clicked row is not in selection, select it alone.
		y = self._data_canvas.canvasy(event.y)
		row_in_page = int(y // self._row_height)
		page_start = self._page * self._page_size
		page_end = min(page_start + self._page_size, len(self._table_rows))
		page_count = page_end - page_start
		if 0 <= row_in_page < page_count:
			clicked = page_start + row_in_page
			# Skip '+' add-row for context menu.
			if not (isinstance(self._table_rows[clicked], dict) and self._table_rows[clicked].get("__add_row__")):
				if clicked not in self._selected_rows:
					self._selected_rows = {clicked}
					self._last_clicked_row = clicked
					self._draw_rows()

		codes = self._get_selected_stock_codes()

		cat_label = self._cat_label_for(self._active_category,
			self._watchlist.get(self._active_category).get("name", "") if self._is_custom_watchlist_active() else "")

		from Lushan.ui.stock_actions import show_stock_actions
		show_stock_actions(self._data_canvas, event, app=self.app, codes=codes,
			open_view=self._ctx_open_stock_view, generate=self._ctx_generate_reports,
			model_key=self._record_key(), market_parent=self.parent,
			select_all=lambda: self.set_stock_selection(True), clear_selection=lambda: self.set_stock_selection(False),
			watch_changed=self._watchlists_changed,
			extra_actions=[(f"导出整个分类到同花顺 · {cat_label}", self._sync_current_category_to_ths)])

	def _watchlists_changed(self):
		self._refresh_sidebar_categories()
		self._apply_category_and_redraw()

	def _ctx_open_stock_view(self, codes, tab):
		if not codes:
			return
		self._open_detail_for_stock(codes[0], selected_codes=codes if len(codes) > 1 else None)
		if getattr(self, "_detail_view", None):
			self._detail_view.show_stock_view(codes, tab)

	def _ctx_generate_reports(self, codes, force=None, stock_kind="opportunity"):
		if codes:
			self._ctx_open_stock_view(codes, "报告")
			if getattr(self, "_detail_view", None):
				self._detail_view.start_stock_reports(codes, force=force, stock_kind=stock_kind)

	def _get_selected_stock_codes(self) -> list[str]:
		"""Return the stock codes of all currently selected rows."""
		codes = []
		for idx in sorted(self._selected_rows):
			if 0 <= idx < len(self._table_rows):
				codes.append(self._table_rows[idx].get("code", ""))
		return [c for c in codes if c]

	def _ctx_open_detail(self, codes: list[str]):
		"""Context menu: open detail view for the first selected stock."""
		if codes:
			self._open_detail_for_stock(codes[0])

	def _ctx_add_to_watchlist(self, codes: list[str]):
		"""Context menu: add selected stocks to a watchlist (pick or create)."""
		if not codes:
			return
		dialog, card = create_styled_dialog(
			self.app.root, title="加入自选", width=420, height=380)

		ctk.CTkLabel(
			card, text=f"将 {len(codes)} 只股票加入自选分类",
			text_color=CTkColors.TEXT, font=(FONT_FAMILY, 14, "bold"),
		).pack(anchor="w", padx=20, pady=(18, 10))

		# --- Existing watchlist list ---
		wl_frame = ctk.CTkScrollableFrame(card, height=136, fg_color=CTkColors.CARD_BG)
		wl_frame.pack(fill=BOTH, expand=True, padx=20, pady=(0, 10))

		wl_selected: list = [None]  # mutable container for closure
		wl_buttons: list = []  # [(frame, label, wl_id), ...]

		def _select_wl(wl_id: str):
			wl_selected[0] = wl_id
			new_name_var.set("")  # clear new-name entry
			for frame, lbl, _id in wl_buttons:
				is_sel = (_id == wl_id)
				frame.configure(
					fg_color=CTkColors.ACCENT if is_sel else CTkColors.CARD_ALT_BG,
				)
				lbl.configure(
					text_color=CTkColors.BTN_PRIMARY_TEXT if is_sel else CTkColors.TEXT,
				)

		for wl in self._watchlist.list_all():
			row = ctk.CTkFrame(wl_frame, fg_color=CTkColors.CARD_ALT_BG,
							   corner_radius=8, cursor="hand2")
			row.pack(fill=X, padx=8, pady=3)
			lbl = ctk.CTkLabel(
				row, text=f"{wl['name']}  ({len(wl.get('codes', []))} 只)",
				text_color=CTkColors.TEXT, font=(FONT_FAMILY, 13), anchor="w")
			lbl.pack(side=LEFT, padx=12, pady=8)
			wl_buttons.append((row, lbl, wl["id"]))
			for widget in (row, lbl):
				widget.bind("<Button-1>", lambda e=None, wid=wl["id"]: _select_wl(wid))

		# --- New category entry ---
		new_frame = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		new_frame.pack(fill=X, padx=20, pady=(4, 0))
		ctk.CTkLabel(
			new_frame, text="或新建分类：", text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 12)).pack(side=LEFT, padx=(0, 8))
		new_name_var = StringVar()
		new_entry = create_entry(new_frame, textvariable=new_name_var, width=200)
		new_entry.pack(side=LEFT)

		status_var = StringVar(value="")
		ctk.CTkLabel(
			card, textvariable=status_var, text_color=CTkColors.DANGER,
			font=(FONT_FAMILY, 11)).pack(anchor="w", padx=20, pady=(4, 0))

		def _apply():
			new_name = new_name_var.get().strip()
			if new_name:
				# Check duplicate name.
				existing_names = {wl["name"] for wl in self._watchlist.list_all()}
				if new_name in existing_names:
					status_var.set(f"分类名「{new_name}」已存在，请换一个名称。")
					return
				wl = self._watchlist.create(new_name, codes)
				dialog.destroy()
				self._refresh_sidebar_categories()
				show_alert(self.app.root, "加入自选",
					f"已创建「{new_name}」并加入 {len(wl['codes'])} 只股票", level="info")
				return
			if wl_selected[0] is None:
				status_var.set("请选择一个自选分类，或输入新分类名称。")
				return
			wl = self._watchlist.get(wl_selected[0])
			if not wl:
				status_var.set("该分类已删除，请重新打开自选列表。")
				return
			added = self._watchlist.add_codes(wl["id"], codes)
			if not added:
				status_var.set(f"所选股票已在「{wl['name']}」中。")
				return
			dialog.destroy()
			self._refresh_sidebar_categories()
			show_alert(self.app.root, "加入自选",
				f"已加入「{wl['name']}」，新增 {added} 只股票", level="info")

		btn_row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		btn_row.pack(fill=X, padx=20, pady=(10, 16))
		make_ghost_button(btn_row, text="取消", command=dialog.destroy).pack(side=LEFT)
		make_primary_button(btn_row, text="确定加入", command=_apply).pack(side=RIGHT)

		finalize_styled_dialog(self.app.root, dialog, 420, 380, focus_widget=new_entry)
		dialog.bind("<Escape>", lambda _: dialog.destroy())
		dialog.bind("<Return>", lambda _: _apply())

	def _ctx_remove_from_watchlist(self, codes: list[str]):
		"""Context menu: remove selected stocks from the active watchlist."""
		if not codes or not self._is_custom_watchlist_active():
			return
		wl = self._watchlist.get(self._active_category)
		if not wl:
			return
		wl_name = wl["name"]
		if not ask_yes_no(self.app.root, "从自选删除",
				f"确定从「{wl_name}」中删除 {len(codes)} 只股票？"):
			return
		self._watchlist.remove_codes(self._active_category, codes)
		self._apply_category_and_redraw()
		show_alert(self.app.root, "已删除",
			f"已从「{wl_name}」中删除 {len(codes)} 只股票", level="info")
