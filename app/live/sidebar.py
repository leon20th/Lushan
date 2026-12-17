#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘分类侧栏 mixin: 全市场 / 自选分类 / 今日涨跌停."""

import tkinter as tk
from tkinter import BOTH, BOTTOM, LEFT, RIGHT, TOP, X, Y
import customtkinter as ctk
from typing import Optional

from Lushan.ui.theme import CTkColors, FONT_FAMILY, ThemedCanvas, get_current_colors, register_theme_callback, c
from Lushan.ui.dialogs import (
	show_alert)
from Lushan.ui.stock_picker import open_stock_picker_dialog
from Lushan.ui.helpers import bind_wheel, wheel_units
from AshareData.utils.log_util import get_logger
from Lushan.app.live.common import (
	_normalize_code)

logger = get_logger("Lushan.live.sidebar")


class LiveSidebarMixin:
	"""分类侧栏：自选分类管理 / 涨跌停筛选 / 分类切换。"""

	def _build_sidebar(self, parent: tk.Frame):
		"""Collapsible left sidebar with 3-section layout.

		Top:    全市场
		Middle: user custom categories (scrollable when overflow) + add button
		Bottom: 涨停复盘 / 涨跌停筛选 (pinned at bottom)
		"""
		# Outer frame.
		self._sidebar_frame = ctk.CTkFrame(
			parent, fg_color=CTkColors.TOPBAR_BG, width=self._sidebar_width)
		parent.add(self._sidebar_frame, width=self._sidebar_width, minsize=170, sticky="nsew")

		# Collapse toggle bar (right edge).
		toggle_bar = ctk.CTkFrame(
			self._sidebar_frame, fg_color=CTkColors.BORDER, width=6)
		toggle_bar.pack(side=RIGHT, fill=Y)
		toggle_bar.bind("<Button-1>", lambda e: self._toggle_sidebar())
		self._toggle_btn = ctk.CTkLabel(
			toggle_bar, text="<", fg_color=CTkColors.BORDER,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 8))
		self._toggle_btn.place(relx=0.5, rely=0.5, anchor="center")
		self._toggle_btn.bind("<Button-1>", lambda e: self._toggle_sidebar())

		# Inner container (everything except the toggle bar).
		inner = ctk.CTkFrame(self._sidebar_frame, fg_color=CTkColors.TOPBAR_BG)
		inner.pack(side=LEFT, fill=BOTH, expand=True)

		# --- BOTTOM section (pack FIRST with side=BOTTOM to pin it) ---
		self._sidebar_bottom = ctk.CTkFrame(inner, fg_color=CTkColors.TOPBAR_BG)
		self._sidebar_bottom.pack(side=BOTTOM, fill=X, pady=(0, 10))
		ctk.CTkButton(
			self._sidebar_bottom, text="涨停复盘   ›", height=40,
			font=(FONT_FAMILY, 15, "bold"), fg_color=CTkColors.BTN_PRIMARY_BG,
			text_color=CTkColors.BTN_PRIMARY_TEXT, hover_color=CTkColors.BTN_PRIMARY_HOVER,
			command=self._open_limit_review).pack(fill=X, padx=8, pady=(8, 6))
		quick = ctk.CTkFrame(self._sidebar_bottom, fg_color="transparent")
		quick.pack(fill=X, padx=4)
		for key, label in (("__up__", "涨停"), ("__down__", "跌停")):
			cell = ctk.CTkFrame(quick, fg_color="transparent")
			cell.pack(side=LEFT, fill=X, expand=True)
			self._make_cat_button_in(cell, key, label, (FONT_FAMILY, 13),
				(FONT_FAMILY, 13, "bold"), 60, deletable=False)

		# --- TOP section ---
		self._sidebar_top = ctk.CTkFrame(inner, fg_color=CTkColors.TOPBAR_BG)
		self._sidebar_top.pack(side=TOP, fill=X, pady=(10, 0))

		# --- MIDDLE section (expandable, scrollable) ---
		self._sidebar_mid = ctk.CTkFrame(inner, fg_color=CTkColors.TOPBAR_BG)
		self._sidebar_mid.pack(side=TOP, fill=BOTH, expand=True, pady=(6, 0))

		# Fixed label above the scrollable area.
		ctk.CTkLabel(
			self._sidebar_mid, text="自选", fg_color=CTkColors.TOPBAR_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(anchor="w", padx=12, pady=(4, 2))

		# Canvas + scrollbar for the middle section.
		self._cat_canvas = ThemedCanvas(
			self._sidebar_mid, theme_key="TOPBAR_BG")
		self._cat_scroll = ctk.CTkScrollbar(
			self._sidebar_mid, orientation="vertical", command=self._cat_canvas.yview)
		self._cat_canvas.configure(yscrollcommand=self._cat_scroll.set)
		self._cat_canvas.pack(side=LEFT, fill=BOTH, expand=True)
		self._cat_scroll.pack(side=RIGHT, fill=Y)

		# Persistent inner frame inside canvas.
		self._cat_inner = ctk.CTkFrame(
			self._cat_canvas, fg_color=CTkColors.TOPBAR_BG,
			bg_color=CTkColors.TOPBAR_BG, corner_radius=0)
		self._cat_inner_id = self._cat_canvas.create_window(
			(0, 0), window=self._cat_inner, anchor="nw", tags="cat_inner")
		self._cat_inner.bind("<Configure>", lambda e: self._update_cat_scrollregion())
		self._cat_canvas.bind("<Configure>", self._on_cat_canvas_resize)

		register_theme_callback(self._update_canvases_theme)
		self._refresh_sidebar_categories()

	def _on_cat_canvas_resize(self, event):
		"""Keep the inner frame width matched to the canvas."""
		self._cat_canvas.itemconfigure(self._cat_inner_id, width=event.width)

	def _update_cat_scrollregion(self):
		"""Update canvas scrollregion to fit inner frame content."""
		self._cat_canvas.update_idletasks()
		self._cat_canvas.configure(scrollregion=self._cat_canvas.bbox("all"))

	def _bind_scroll_to_tree(self, widget):
		"""Recursively bind mouse-wheel to *widget* and all its children.
		Only scrolls when canvas content overflows its visible height."""
		canvas = self._cat_canvas

		def _on_scroll(event, horizontal: bool = False):
			bbox = canvas.bbox("all")
			if bbox is None:
				return
			content_h = bbox[3] - bbox[1]
			canvas_h = canvas.winfo_height()
			if content_h <= canvas_h:
				return
			units = wheel_units(event)
			if units == 0:
				return
			# Block scroll at boundaries.
			top, bottom = canvas.yview()
			if units < 0:
				if top <= 0.0:
					return  # already at the top
			elif bottom >= 1.0:
				return      # already at the bottom
			canvas.yview_scroll(units, "units")

		def _bind(w):
			bind_wheel(w, _on_scroll)
			for ch in w.winfo_children():
				_bind(ch)

		_bind(widget)

	def _refresh_sidebar_categories(self):
		"""Rebuild all 3 sidebar sections."""
		CAT_FONT = (FONT_FAMILY, 13)
		CAT_FONT_ACTIVE = (FONT_FAMILY, 13, "bold")
		W = self._sidebar_width - 24

		# ===== Clear top + middle entries (keep bottom: __up__, __down__) =====
		for cid in list(self._cat_buttons):
			if cid not in ("__up__", "__down__"):
				del self._cat_buttons[cid]
		for w in self._sidebar_top.winfo_children():
			w.destroy()
		for w in self._cat_inner.winfo_children():
			w.destroy()

		# ===== TOP — 全市场 =====
		self._make_cat_button_in(
			self._sidebar_top, "__all__", "全市场", CAT_FONT, CAT_FONT_ACTIVE, W,
			deletable=False)

		# ===== MIDDLE — custom categories =====
		for wl in self._watchlist.list_all():
			self._make_cat_button_in(
				self._cat_inner, wl["id"], wl["name"], CAT_FONT, CAT_FONT_ACTIVE, W)

		# Spacer + add button.
		ctk.CTkFrame(self._cat_inner, fg_color=CTkColors.TOPBAR_BG, height=6).pack()
		add_btn_frame = ctk.CTkFrame(self._cat_inner, fg_color=CTkColors.TOPBAR_BG)
		add_btn_frame.pack(fill=X, padx=8, pady=(0, 4))
		add_btn = ctk.CTkButton(
			add_btn_frame, text="+", fg_color=CTkColors.CARD_ALT_BG,
			text_color=CTkColors.MUTED, hover_color=CTkColors.BTN_NEUTRAL_HOVER,
			font=(FONT_FAMILY, 16, "bold"), width=36, height=32,
			corner_radius=8, cursor="hand2", command=self._on_add_watchlist)
		add_btn.pack(side=RIGHT)

		# ===== BOTTOM — already built in _build_sidebar (fixed), skip here =====

		# Bind scroll to sections so it works regardless of cursor position.
		self._bind_scroll_to_tree(self._cat_inner)
		self._bind_scroll_to_tree(self._sidebar_top)
		# Update scrollregion after layout settles.
		self._cat_canvas.after(50, self._update_cat_scrollregion)

	def _make_cat_button_in(self, parent, cat_id: str, label: str, font, active_font, width,
						 deletable: bool = True):
		"""Create a single category button inside *parent*."""
		is_active = (self._active_category == cat_id)

		btn_frame = ctk.CTkFrame(
			parent,
			fg_color=CTkColors.ACCENT if is_active else CTkColors.CARD_BG,
			corner_radius=10,
			border_width=1,
			border_color=CTkColors.ACCENT if is_active else CTkColors.BORDER_SOFT,
		)
		btn_frame.pack(fill=X, padx=8, pady=(0, 4))

		# Inner row for label + optional delete.
		inner = ctk.CTkFrame(btn_frame, fg_color="transparent")
		inner.pack(fill=X, padx=10, pady=10)

		lbl = ctk.CTkLabel(
			inner, text=label,
			fg_color="transparent",
			text_color=CTkColors.BTN_PRIMARY_TEXT if is_active else CTkColors.TEXT,
			font=active_font if is_active else font,
			anchor="w",
		)
		lbl.pack(side=LEFT, fill=X, expand=True)
		lbl.bind("<Button-1>", lambda e=None, cid=cat_id: self._on_category_click(cid))
		btn_frame.bind("<Button-1>", lambda e=None, cid=cat_id: self._on_category_click(cid))
		inner.bind("<Button-1>", lambda e=None, cid=cat_id: self._on_category_click(cid))
		# Right-click context menu on sidebar category buttons.
		for w in (lbl, btn_frame, inner):
			w.bind("<Button-3>", lambda e=None, cid=cat_id: self._on_sidebar_right_click(e, cid) if e is not None else None)

		del_btn = None
		if deletable:
			del_btn = ctk.CTkLabel(
				inner, text="x", fg_color="transparent",
				text_color=CTkColors.MUTED,
				font=(FONT_FAMILY, 11), cursor="hand2")
			del_btn.pack(side=RIGHT, padx=(4, 0))
			del_btn.bind("<Button-1>", lambda e=None, cid=cat_id: self._on_delete_watchlist(cid))

		self._cat_buttons[cat_id] = {"frame": btn_frame, "label": lbl, "del_btn": del_btn}

	@staticmethod
	def _cat_label_for(cat_id: str, wl_name: str = "") -> str:
		if cat_id == "__all__":
			return "全市场"
		if cat_id == "__up__":
			return "今日涨停"
		if cat_id == "__down__":
			return "今日跌停"
		return wl_name or cat_id

	def _update_canvases_theme(self):
		"""Update non-CTk widgets to match the current theme.
		Canvas bg is now handled by ThemedCanvas; only sync CTk frames and redraw."""
		tc = get_current_colors()
		try:
			self._cat_inner.configure(fg_color=tc["TOPBAR_BG"])
			self._sidebar_frame.configure(fg_color=tc["TOPBAR_BG"])
			self._sidebar_top.configure(fg_color=tc["TOPBAR_BG"])
			self._sidebar_mid.configure(fg_color=tc["TOPBAR_BG"])
			self._sidebar_bottom.configure(fg_color=tc["TOPBAR_BG"])
			self._draw_header()
			self._draw_rows()
		except Exception:
			pass

	def _toggle_sidebar(self):
		if self._sidebar_visible:
			self._main_paned.forget(self._sidebar_frame)
			self._sidebar_visible = False
		else:
			# panedwindow 无 insert 子命令：恢复时重排 = 摘掉右格，再按序 add 回去。
			self._main_paned.forget(self._table_container)
			self._main_paned.add(self._sidebar_frame, width=self._sidebar_width, minsize=170, sticky="nsew")
			self._main_paned.add(self._table_container, minsize=520, width=1500, sticky="nsew")
			self._sidebar_visible = True

	def _on_category_click(self, cat_id: str):
		"""Switch active category and refresh the table."""
		if self._active_category == cat_id:
			return
		old_id = self._active_category
		self._active_category = cat_id
		self._page = 0
		self._selected_rows.clear()
		self._data_canvas.yview_moveto(0)
		# Only update colors of old and new buttons, no full rebuild.
		self._update_cat_button_style(old_id, active=False)
		self._update_cat_button_style(cat_id, active=True)
		self._apply_category_and_redraw()

	def _update_cat_button_style(self, cat_id: str, active: bool):
		"""Update a single sidebar button's visual state without rebuilding."""
		entry = self._cat_buttons.get(cat_id)
		if not entry:
			return
		frame = entry["frame"]
		lbl = entry["label"]
		try:
			frame.configure(
				fg_color=CTkColors.ACCENT if active else CTkColors.CARD_BG,
				border_color=CTkColors.ACCENT if active else CTkColors.BORDER_SOFT,
			)
			lbl.configure(
				text_color=CTkColors.BTN_PRIMARY_TEXT if active else CTkColors.TEXT,
				font=(FONT_FAMILY, 13, "bold") if active else (FONT_FAMILY, 13),
			)
		except Exception:
			pass

	def _on_add_watchlist(self):
		"""Prompt for a name and create a new watchlist."""
		from Lushan.ui.dialogs import ask_text
		name = ask_text(self.app.root, "新建自选分类", "请输入分类名称：")
		if not name or not name.strip():
			return
		self._watchlist.create(name.strip())
		self._refresh_sidebar_categories()

	def _on_delete_watchlist(self, wl_id: str):
		"""Delete a watchlist after confirmation."""
		from Lushan.ui.dialogs import ask_yes_no
		wl = self._watchlist.get(wl_id)
		label = wl["name"] if wl else wl_id
		if not ask_yes_no(self.app.root, "删除分类", f"确定删除「{label}」？"):
			return
		self._watchlist.delete(wl_id)
		if self._active_category == wl_id:
			self._active_category = "__all__"
			self._apply_category_and_redraw()
		self._refresh_sidebar_categories()

	def _on_clear_watchlist_codes(self, wl_id: str):
		"""清空指定自选板块内的股票（板块本身保留）。"""
		from Lushan.ui.dialogs import ask_yes_no
		wl = self._watchlist.get(wl_id)
		if not wl:
			return
		n_codes = len(wl.get("codes", []))
		if not n_codes:
			show_alert(self.app.root, "无需清空", f"「{wl['name']}」内没有股票。", level="info")
			return
		if not ask_yes_no(
				self.app.root, "清空板块",
				f"将清空「{wl['name']}」内的全部 {n_codes} 只股票。\n"
				f"板块本身保留，操作不可恢复。",
				ok_text="清空", cancel_text="取消"):
			return
		self._watchlist.set_codes(wl_id, [])
		if self._active_category == wl_id:
			self._apply_category_and_redraw()

	def _on_sidebar_right_click(self, event, cat_id: str):
		"""Right-click on a sidebar category button — show context menu."""
		menu = self._build_cat_menu(cat_id)
		menu.tk_popup(event.x_root, event.y_root)

	def _build_cat_menu(self, cat_id: str) -> tk.Menu:
		menu = tk.Menu(self._data_canvas, tearoff=0,
					   bg=c(CTkColors.CARD_BG), fg=c(CTkColors.TEXT),
					   activebackground=c(CTkColors.ACCENT),
					   activeforeground=c(CTkColors.BTN_PRIMARY_TEXT),
					   font=(FONT_FAMILY, 12), relief="flat")
		label = self._cat_label_for(
			cat_id,
			self._watchlist.get(cat_id).get("name", "") if cat_id not in ("__all__", "__up__", "__down__") else "")
		menu.add_command(
			label=f"同步到同花顺 — {label}",
			command=lambda cid=cat_id: self._sync_category_to_ths(cid))
		menu.add_separator()
		menu.add_command(
			label=f"导入数据 → {label}",
			command=lambda cid=cat_id: self._import_watchlist_from_file(cid))
		if cat_id not in ("__all__", "__up__", "__down__"):
			menu.add_separator()
			menu.add_command(
				label=f"清空板块内股票 — {label}",
				command=lambda cid=cat_id: self._on_clear_watchlist_codes(cid))
		return menu

	def _open_add_to_watchlist_picker(self):
		"""Open stock picker to add stocks to the currently active watchlist."""
		if not self._is_custom_watchlist_active():
			return
		wl = self._watchlist.get(self._active_category)
		if not wl:
			return

		# Build search records from ALL model stocks (not just current category).
		if not self._current_model_key or not self.store.has_model(self._record_key()):
			show_alert(self.app.root, "无数据", "当前没有实盘数据，请先更新实盘。", level="warn")
			return
		all_stocks = self.store.stock_records(self._record_key())
		all_codes = list(all_stocks.keys())
		stock_records = self.data.list_stock_search_records(all_codes)

		result = open_stock_picker_dialog(
			self.app.root, stock_records,
			initial_code="",
			allow_all_market=False,
			title=f"添加股票到「{wl['name']}」")
		if result is None or not result.strip():
			return
		code = result.strip()
		if not self._watchlist.add_codes(self._active_category, [code]):
			show_alert(self.app.root, "自选", f"{code} 已在「{wl['name']}」中", level="info")
			return
		self._apply_category_and_redraw()
		show_alert(self.app.root, "已添加",
			f"已将 {code} 添加到「{wl['name']}」", level="info")

	def _get_category_codes(self) -> Optional[set]:
		"""Return the set of stock codes for the active category, or None (=no filter)."""
		cat = self._active_category
		if cat == "__all__":
			return None  # no filter
		if cat == "__up__":
			return self._get_limit_codes("up")
		if cat == "__down__":
			return self._get_limit_codes("down")
		# Custom watchlist.
		wl = self._watchlist.get(cat)
		return {_normalize_code(c) for c in wl["codes"]} if wl else set()

	def _get_limit_codes(self, direction: str) -> set:
		"""Get stock codes that hit limit-up/down on the latest trading date.

		数据源: updown_limit.parquet（LimitReasonStore），随 run.sh 流水线自动更新。"""
		meta = self.data.get_dataset_meta()
		latest = str(meta.get("latest_date", ""))[:10].replace("-", "")
		if not latest:
			return set()
		try:
			return self.data.get_limit_reason_store().codes_by_date(direction, latest)
		except Exception:
			return set()

	def _apply_category_and_redraw(self):
		"""Re-filter and redraw after category change (no data reload)."""
		if not self._master_rows:
			self._table_rows = []
			self._all_rows = []
			self._append_add_row_if_needed()
			self._page = 0
			self._selected_rows.clear()
			self._data_canvas.yview_moveto(0)
			self._draw_rows()
			self._draw_header()
			return
		cat_codes = self._get_category_codes()
		if cat_codes is not None:
			category_filtered = [
				r for r in self._master_rows
				if _normalize_code(r.get("code", "")) in cat_codes
			]
		else:
			category_filtered = list(self._master_rows)
		# Re-apply column filters on top of category filter.
		self._all_rows = category_filtered
		self._table_rows = self._apply_column_filters(category_filtered)
		self._append_add_row_if_needed()
		self._page = 0
		self._selected_rows.clear()
		self._data_canvas.yview_moveto(0)
		self._draw_rows()
		self._draw_header()
