#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘表格 mixin: canvas table — virtual scrolling, filters, paging, selection."""

import re
import tkinter as tk
from tkinter import BOTH, LEFT, RIGHT, X, Y, StringVar
import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, ThemedCanvas, c
from Lushan.ui.helpers import bind_resize_redraw, bind_wheel, wheel_units
from AshareData.utils.log_util import get_logger
from Lushan.app.live.common import (
	ACTION_DISPLAY, _ADD_ROW_SENTINEL, _normalize_code)

logger = get_logger("Lushan.live.table")

# 题材/细分中的括号注释（如 智能电网(电气设备) / 医药（基因疗法））展示时剔除，控制列宽。
_PAREN_RE = re.compile(r"[（(][^（()）]*[）)]")


class LiveTableMixin:
	"""自绘表格：表头 / 虚拟滚动 / 分页 / 列筛选 / 排序 / 选择 / 右键菜单。"""

	@staticmethod
	def _measure_text_width(text: str, family: str = "Microsoft YaHei",
							size: int = 13, weight: str = "normal") -> int:
		"""Measure text width in pixels using tkinter font (with caching)."""
		cache_key = (family, size, weight)
		if not hasattr(LiveTableMixin, "_font_cache"):
			LiveTableMixin._font_cache = {}
		if cache_key not in LiveTableMixin._font_cache:
			LiveTableMixin._font_cache[cache_key] = tk.font.Font(
				family=family, size=size, weight=weight)
		f = LiveTableMixin._font_cache[cache_key]
		return f.measure(str(text or ""))

	@staticmethod
	def _format_kpl_theme(hit: dict, status_date: str) -> str:
		"""开盘啦归类显示文本: 题材·细分（括号注释剔除）。

		板数仅当涨停就发生在当天时追加——历史涨停的连板文本不代表当前状态。"""
		if not hit:
			return ""
		parts = [_PAREN_RE.sub("", hit.get("theme") or hit.get("zs_name") or "").strip()]
		seg = _PAREN_RE.sub("", hit.get("segment") or "").strip()
		if seg and seg != parts[0]:
			parts.append(seg)
		if (str(hit.get("date") or "") == status_date
				and int(hit.get("boards") or 0) >= 2 and hit.get("board_txt")):
			parts.append(hit["board_txt"])
		return "·".join(p for p in parts if p)

	def _compute_adaptive_widths(self) -> list[int]:
		"""Compute fixed column widths based on header text length only."""
		LEFT_PAD = 12
		RIGHT_PAD = 10
		FILTER_ICON_W = 26   # ⚙ icon + oval highlight
		SORT_ARROW_W = 18    # ▼ / ▲
		GAP = 6              # gap between label / sort / icon

		widths = []
		for col_id, label, fallback in self._col_defs:
			label_w = self._measure_text_width(label, size=13, weight="bold")
			has_sort = (col_id == self._sort_column)
			header_min = LEFT_PAD + label_w + GAP
			if has_sort:
				header_min += SORT_ARROW_W + GAP
			header_min += FILTER_ICON_W + RIGHT_PAD
			widths.append(max(int(header_min), fallback))
		return widths

	def _build_table(self, parent: tk.Frame = None):
		"""Build a Canvas-based table with per-cell coloring."""
		if parent is None:
			parent = self.parent
		container = ctk.CTkFrame(parent, fg_color=CTkColors.SHELL_BG)
		container.pack(side=LEFT, fill=BOTH, expand=True)
		self._table_container = container

		self._col_defs = [
			("code", "代码", 100), ("name", "名称", 130), ("day_status", "当天状态", 90),
			("kpl_theme", "KPL题材", 180), ("gain5", "5日涨幅", 90),
			("position", "持仓", 80),
			("terminal_return", "总收益率", 130), ("last_trade_return", "末笔收益率", 130),
			("quality_score", "质量分", 90),
			("last_action", "最后操作", 100),
			("prob_buy", "π买", 80), ("prob_sell", "π卖", 80),
			("prob_hold", "π持股", 80), ("prob_observe", "π观望", 80),
			("trade_count", "交易次数", 90), ("nav", "净值", 100),
		]
		self._col_ids = [c[0] for c in self._col_defs]
		self._col_ids = [c[0] for c in self._col_defs]
		self._col_labels = [c[1] for c in self._col_defs]
		self._row_height = 56
		self._header_height = 64
		self._table_rows = []  # list of dicts for each row (filtered)
		self._all_rows = []    # category-filtered rows, cached for column-filter refresh
		self._master_rows = [] # ALL rows (no category/column filter), for category switching
		self._selected_rows.clear()

		# Fixed column widths based on header text (computed once).
		self._col_widths = self._compute_adaptive_widths()

		# Header frame（右侧留出与数据区滚动条等宽的占位，保证横滑时表头与列对齐）。
		header_row = ctk.CTkFrame(container, fg_color=CTkColors.TOPBAR_BG,
								  height=self._header_height)
		header_row.pack(fill=X)
		header_row.pack_propagate(False)
		self._header_canvas = ThemedCanvas(
			header_row, theme_key="TOPBAR_BG",
			height=self._header_height)
		self._header_canvas.pack(side=LEFT, fill=X, expand=True)
		self._header_pad = ctk.CTkFrame(
			header_row, fg_color=CTkColors.TOPBAR_BG, width=0)
		self._header_pad.pack(side=RIGHT, fill=Y)
		bind_resize_redraw(self._header_canvas, self._draw_header)

		# Data canvas with scrollbar.
		body = ctk.CTkFrame(container, fg_color=CTkColors.SHELL_BG)
		body.pack(fill=BOTH, expand=True)

		self._data_canvas = ThemedCanvas(
			body, theme_key="CARD_BG")
		self._scrollbar = ctk.CTkScrollbar(body, orientation="vertical", command=self._on_scrollbar_move)
		self._data_canvas.configure(yscrollcommand=self._scrollbar.set)
		self._data_canvas.pack(side=LEFT, fill=BOTH, expand=True)
		self._scrollbar.pack(side=RIGHT, fill=Y)
		# 表头占位条宽度 = 滚动条宽度（横滑对齐）。
		self._scrollbar.bind("<Configure>",
							 lambda e: self._header_pad.configure(width=e.width))

		bind_resize_redraw(self._data_canvas, self._draw_rows)
		bind_wheel(self._data_canvas, self._on_table_scroll)
		self._data_canvas.bind("<Button-1>", self._on_table_click)
		self._data_canvas.bind("<Double-Button-1>", self._on_table_double_click)
		self._data_canvas.bind("<Button-3>", self._on_table_right_click)
		self._data_canvas.bind("<Motion>", lambda e: self._data_canvas.configure())

		# Pagination bar.
		pager = ctk.CTkFrame(container, fg_color=CTkColors.TOPBAR_BG, height=52)
		pager.pack(fill=X, pady=(4, 0))
		pager.pack_propagate(False)

		# Left side: page info.
		pager_left = ctk.CTkFrame(pager, fg_color=CTkColors.TOPBAR_BG)
		pager_left.pack(side=LEFT, padx=(16, 0))

		self._page_info_var = StringVar(value="")
		ctk.CTkLabel(
			pager_left, textvariable=self._page_info_var,
			fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.TEXT,
			font=(FONT_FAMILY, 12, "bold")).pack(side=LEFT, padx=(0, 16))

		ctk.CTkLabel(
			pager_left, text="每页", fg_color=CTkColors.TOPBAR_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12)).pack(side=LEFT, padx=(8, 4))

		self._page_size_var = StringVar(value=str(self._page_size))
		size_combo = ctk.CTkComboBox(
			pager_left, variable=self._page_size_var,
			state="readonly", font=(FONT_FAMILY, 12), width=70,
			values=[str(s) for s in self._page_sizes],
			command=self._on_page_size_changed)
		size_combo.pack(side=LEFT)

		ctk.CTkLabel(
			pager_left, text="条", fg_color=CTkColors.TOPBAR_BG,
			text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12)).pack(side=LEFT, padx=(2, 16))

		# Right side: page navigation buttons.
		pager_right = ctk.CTkFrame(pager, fg_color=CTkColors.TOPBAR_BG)
		pager_right.pack(side=RIGHT, padx=(0, 16))

		NAV_CFG = dict(
			font=(FONT_FAMILY, 13, "bold"), corner_radius=8, cursor="hand2",
			fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT,
			hover_color=CTkColors.CARD_ALT_BG,
		)

		self._btn_first = ctk.CTkButton(
			pager_right, text="|<", width=40, height=34, command=self._page_first, **NAV_CFG)
		self._btn_first.pack(side=LEFT, padx=(0, 4))

		self._btn_prev = ctk.CTkButton(
			pager_right, text="< 上一页", width=80, height=34, command=self._page_prev, **NAV_CFG)
		self._btn_prev.pack(side=LEFT, padx=(0, 4))

		# Current page display.
		self._page_current_var = StringVar(value="")
		page_display = ctk.CTkFrame(pager_right, fg_color=CTkColors.CARD_ALT_BG, corner_radius=8, height=34)
		page_display.pack(side=LEFT, padx=4)
		page_display.pack_propagate(False)
		ctk.CTkLabel(
			page_display, textvariable=self._page_current_var,
			fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
			font=(FONT_FAMILY, 13, "bold")).pack(expand=True, padx=12)

		self._btn_next = ctk.CTkButton(
			pager_right, text="下一页 >", width=80, height=34, command=self._page_next, **NAV_CFG)
		self._btn_next.pack(side=LEFT, padx=(4, 0))

		self._btn_last = ctk.CTkButton(
			pager_right, text=">|", width=40, height=34, command=self._page_last, **NAV_CFG)
		self._btn_last.pack(side=LEFT, padx=(4, 0))

	def _draw_header(self):
		self._header_canvas.delete("all")
		HEADER_FONT = ("Microsoft YaHei", 13, "bold")
		LEFT_PAD = 12
		RIGHT_PAD = 10
		GAP = 6
		x = 0
		total_w = 0
		for i, label in enumerate(self._col_labels):
			col_id = self._col_ids[i]
			w = self._col_widths[i]
			# Column separator.
			self._header_canvas.create_line(x, 0, x, self._header_height, fill=c(CTkColors.BORDER_SOFT))

			label_x = x + LEFT_PAD
			label_w = self._measure_text_width(label, size=13, weight="bold")
			icon_x = x + w - RIGHT_PAD  # filter icon center (right-aligned)

			# Clickable label (left-aligned).
			self._header_canvas.create_text(
				label_x, self._header_height // 2,
				text=label, fill=c(CTkColors.TEXT),
				font=HEADER_FONT,
				anchor="w",
				tags=(f"col_{i}"))

			# Sort indicator: placed between label and filter icon.
			sort_arrow_x = label_x + label_w + GAP + 9  # 9 = half of sort arrow width
			if col_id == self._sort_column:
				arrow = "▼" if self._sort_reverse else "▲"
				self._header_canvas.create_text(
					sort_arrow_x, self._header_height // 2,
					text=arrow, fill=c(CTkColors.ACCENT_TEXT),
					font=(FONT_FAMILY, 9, "bold"),
					anchor="c",
					tags=(f"sort_{i}"))

			# Filter icon (right-aligned).
			filter_color = c(CTkColors.ACCENT_TEXT) if self._col_filter_states.get(col_id, {}).get("enabled") else c(CTkColors.MUTED)
			icon_y = self._header_height // 2
			if self._col_filter_states.get(col_id, {}).get("enabled"):
				self._header_canvas.create_oval(
					icon_x - 10, icon_y - 10, icon_x + 10, icon_y + 10,
					fill=c(CTkColors.BTN_PRIMARY_BG), outline="",
					tags=(f"filter_{i}"))
				self._header_canvas.create_text(
					icon_x, icon_y,
					text="F", fill=c(CTkColors.TEXT),
					font=(FONT_FAMILY, 12, "bold"),
					anchor="c",
					tags=(f"filter_{i}"))
			else:
				self._header_canvas.create_text(
					icon_x, icon_y,
					text="F", fill=filter_color,
					font=(FONT_FAMILY, 12),
					anchor="c",
					tags=(f"filter_{i}"))

			self._header_canvas.tag_bind(f"col_{i}", "<Button-1>", lambda e, c=col_id: self._sort_by_column(c))
			self._header_canvas.tag_bind(f"col_{i}", "<Enter>", lambda e: self._header_canvas.configure())
			self._header_canvas.tag_bind(f"col_{i}", "<Leave>", lambda e: self._header_canvas.configure(cursor=""))
			self._header_canvas.tag_bind(f"filter_{i}", "<Button-1>", lambda e, c=col_id: self._open_column_filter_dialog(c))
			self._header_canvas.tag_bind(f"filter_{i}", "<Enter>", lambda e: self._header_canvas.configure())
			self._header_canvas.tag_bind(f"filter_{i}", "<Leave>", lambda e: self._header_canvas.configure(cursor=""))

			x += w
			total_w += w

		self._header_canvas.configure(scrollregion=(0, 0, total_w, self._header_height))

	def _draw_rows(self):
		self._data_canvas.delete("all")
		total_rows = len(self._table_rows)
		if total_rows == 0:
			self._page_info_var.set("无数据")
			self._update_pager_buttons()
			return

		# Compute current page slice.
		total_pages = max(1, (total_rows + self._page_size - 1) // self._page_size)
		self._page = max(0, min(self._page, total_pages - 1))
		page_start = self._page * self._page_size
		page_end = min(page_start + self._page_size, total_rows)
		page_rows = self._table_rows[page_start:page_end]

		self._page_info_var.set(
			f"第 {self._page + 1}/{total_pages} 页 | "
			f"显示 {page_start + 1}-{page_end} / 共 {total_rows} 条"
		)
		self._update_pager_buttons()

		total_w = sum(self._col_widths)
		full_h = len(page_rows) * self._row_height

		# Set scrollregion to full page height.
		self._data_canvas.configure(scrollregion=(0, 0, total_w, full_h))

		# Virtual scrolling: only draw rows visible in the viewport.
		try:
			scroll_top = int(self._data_canvas.canvasy(0))
		except Exception:
			scroll_top = 0
		canvas_h = self._data_canvas.winfo_height()
		if canvas_h <= 1:
			canvas_h = 800  # fallback before window is mapped

		visible_top = max(0, scroll_top - self._row_height)
		visible_bottom = scroll_top + canvas_h + self._row_height
		first_visible = max(0, visible_top // self._row_height)
		last_visible = min(len(page_rows), (visible_bottom + self._row_height - 1) // self._row_height)

		for row_idx in range(first_visible, last_visible):
			row = page_rows[row_idx]
			y = row_idx * self._row_height

			# --- '+' add-row sentinel ---
			if row.get("__add_row__"):
				self._data_canvas.create_rectangle(
					0, y, total_w, y + self._row_height,
					fill=c(CTkColors.CARD_BG), outline="")
				self._data_canvas.create_line(
					0, y, total_w, y, fill=c(CTkColors.BORDER_SOFT),
					dash=(4, 4))
				self._data_canvas.create_text(
					total_w // 2, y + self._row_height // 2,
					text="＋  点击添加股票到当前自选分类",
					fill=c(CTkColors.ACCENT_TEXT),
					font=(FONT_FAMILY, 13, "bold"),
					tags=("add_row",))
				continue

			bg = c(CTkColors.CARD_ALT_BG) if row_idx % 2 == 0 else c(CTkColors.CARD_BG)
			# Selected row uses global index within page.
			sel_global = page_start + row_idx
			is_selected = (sel_global in self._selected_rows)
			if is_selected:
				bg = c(CTkColors.ACCENT)

			self._data_canvas.create_rectangle(0, y, total_w, y + self._row_height, fill=bg, outline="")

			x = 0
			for col_idx, col_id in enumerate(self._col_ids):
				w = self._col_widths[col_idx]
				value = row.get(col_id, "")
				# Determine fg color: red/green columns keep their color even when selected.
				if col_id == "terminal_return":
					v = row.get("_terminal_ret", 0)
					fg = c(CTkColors.DANGER) if v > 0 else (c(CTkColors.SUCCESS) if v < 0 else c(CTkColors.MUTED))
				elif col_id == "last_trade_return":
					v = row.get("_last_trade_ret")
					if v is not None:
						fg = c(CTkColors.DANGER) if v > 0 else (c(CTkColors.SUCCESS) if v < 0 else c(CTkColors.MUTED))
					else:
						fg = c(CTkColors.MUTED)
				elif col_id == "nav":
					v = row.get("_nav", 1.0)
					fg = c(CTkColors.DANGER) if v > 1.0 else (c(CTkColors.SUCCESS) if v < 1.0 else c(CTkColors.MUTED))
				elif col_id == "day_status":
					status = row.get("day_status")
					if status == "涨停":
						fg = c(CTkColors.DANGER)
					elif status == "跌停":
						fg = c(CTkColors.SUCCESS)
					elif status == "停牌":
						fg = c(CTkColors.MUTED)
					elif is_selected:
						fg = c(CTkColors.BTN_PRIMARY_TEXT)
					else:
						fg = c(CTkColors.TEXT)
				elif col_id == "gain5":
					v = row.get("_gain5")
					if v is not None:
						fg = c(CTkColors.DANGER) if v > 0 else (c(CTkColors.SUCCESS) if v < 0 else c(CTkColors.MUTED))
					else:
						fg = c(CTkColors.MUTED)
				elif is_selected:
					fg = c(CTkColors.BTN_PRIMARY_TEXT)
				else:
					fg = c(CTkColors.TEXT)

				self._data_canvas.create_text(
					x + w // 2, y + self._row_height // 2,
					text=str(value), fill=fg,
					font=(FONT_FAMILY, 13))
				self._data_canvas.create_line(x, y, x, y + self._row_height, fill=c(CTkColors.BORDER_SOFT))
				x += w

	def _update_pager_buttons(self):
		total_rows = len(self._table_rows)
		total_pages = max(1, (total_rows + self._page_size - 1) // self._page_size)
		self._btn_first.configure(state="normal" if self._page > 0 else "disabled")
		self._btn_prev.configure(state="normal" if self._page > 0 else "disabled")
		self._btn_next.configure(state="normal" if self._page < total_pages - 1 else "disabled")
		self._btn_last.configure(state="normal" if self._page < total_pages - 1 else "disabled")
		self._page_current_var.set(f"{self._page + 1} / {total_pages}")

	def _page_first(self):
		self._page = 0
		self._selected_rows.clear()
		self._data_canvas.yview_moveto(0)
		self._draw_rows()

	def _page_prev(self):
		if self._page > 0:
			self._page -= 1
			self._selected_rows.clear()
			self._data_canvas.yview_moveto(0)
			self._draw_rows()

	def _page_next(self):
		total_rows = len(self._table_rows)
		total_pages = max(1, (total_rows + self._page_size - 1) // self._page_size)
		if self._page < total_pages - 1:
			self._page += 1
			self._selected_rows.clear()
			self._data_canvas.yview_moveto(0)
			self._draw_rows()

	def _page_last(self):
		total_rows = len(self._table_rows)
		total_pages = max(1, (total_rows + self._page_size - 1) // self._page_size)
		self._page = total_pages - 1
		self._selected_rows.clear()
		self._data_canvas.yview_moveto(0)
		self._draw_rows()

	def _on_page_size_changed(self, selected_value):
		try:
			new_size = int(selected_value)
		except ValueError:
			return
		if new_size in self._page_sizes:
			# Keep roughly the same position.
			old_start = self._page * self._page_size
			self._page_size = new_size
			self._page = max(0, old_start // self._page_size)
			self._selected_rows.clear()
			self._data_canvas.yview_moveto(0)
			self._draw_rows()

	def _on_scrollbar_move(self, *args):
		"""Scrollbar drag → update canvas yview + redraw visible rows."""
		self._data_canvas.yview(*args)
		self._data_canvas.after_idle(self._draw_rows)

	def _on_table_scroll(self, event, horizontal: bool = False):
		units = wheel_units(event, win_step=3)
		if units == 0:
			return
		# Shift+滚轮 / macOS 双指横扫 = 横向滑动（表头与数据同步；上=左、下=右）。
		if horizontal or (event.state & 0x0001):
			self._data_canvas.xview_scroll(units, "units")
			self._header_canvas.xview_moveto(
				self._data_canvas.canvasx(0) / max(1, sum(self._col_widths)))
			return
		top, bottom = self._data_canvas.yview()
		if units < 0:
			if top <= 0.0:
				return  # already at the top
		elif bottom >= 1.0:
			return      # already at the bottom
		self._data_canvas.yview_scroll(units, "units")
		# Redraw visible rows after scroll (virtual scrolling).
		self._data_canvas.after_idle(self._draw_rows)

	def _on_table_click(self, event):
		y = self._data_canvas.canvasy(event.y)
		row_in_page = int(y // self._row_height)
		page_start = self._page * self._page_size
		page_end = min(page_start + self._page_size, len(self._table_rows))
		page_count = page_end - page_start
		if not (0 <= row_in_page < page_count):
			return
		clicked = page_start + row_in_page
		clicked_row = self._table_rows[clicked]

		# '+' add-row: open stock picker for current watchlist.
		if isinstance(clicked_row, dict) and clicked_row.get("__add_row__"):
			self._open_add_to_watchlist_picker()
			return

		# Detect modifier keys (Shift / Ctrl).
		shift = bool(event.state & 0x0001)
		ctrl = bool(event.state & 0x0004)

		if shift and self._last_clicked_row >= 0:
			# Range select: from anchor to clicked.
			lo = min(self._last_clicked_row, clicked)
			hi = max(self._last_clicked_row, clicked)
			self._selected_rows.update(range(lo, hi + 1))
		elif ctrl:
			# Toggle single.
			if clicked in self._selected_rows:
				self._selected_rows.discard(clicked)
			else:
				self._selected_rows.add(clicked)
		else:
			# Plain click — single select.
			self._selected_rows = {clicked}

		self._last_clicked_row = clicked
		self._draw_rows()

	def _on_table_double_click(self, event):
		"""Double-click a row to open the detail view for that stock."""
		y = self._data_canvas.canvasy(event.y)
		row_in_page = int(y // self._row_height)
		page_start = self._page * self._page_size
		page_end = min(page_start + self._page_size, len(self._table_rows))
		page_count = page_end - page_start
		if 0 <= row_in_page < page_count:
			row_idx = page_start + row_in_page
			row = self._table_rows[row_idx]
			# Skip '+' add-row.
			if isinstance(row, dict) and row.get("__add_row__"):
				return
			self._selected_rows = {row_idx}
			self._last_clicked_row = row_idx
			self._draw_rows()
			code = row.get("code", "")
			if code:
				self._open_detail_for_stock(code)

	def _populate_treeview(self, restore_page: bool = False):
		if not self._current_model_key or not self.store.has_model(self._current_model_key):
			self._table_rows = []
			self._all_rows = []
			self._page = 0
			self._draw_rows()
			self.status_var.set("无数据，请点击'更新实盘'进行首次预测")
			self._refresh_filter_status()
			return

		stocks = self.store.stock_records(self._current_model_key)
		latest_date = self.store.dataset_latest_date(self._current_model_key)

		# 开盘啦最近涨停归类（惰性索引；parquet 变更自动重载）。
		kpl_hits = self.data.get_kpl_latest_hits()

		# 当天状态数据日：与本模型记录对应的数据日期一致（当天状态 / KPL板数 /
		# 5日涨幅均截至该日）；无模型日期时才回退数据集 meta 最新日期。
		status_date = str(latest_date or "").replace("-", "")
		status_date = status_date or str(
			self.data.get_dataset_meta().get("latest_date", ""))[:10].replace("-", "")
		limit_store = self.data.get_limit_reason_store()
		up_codes = limit_store.codes_by_date("up", status_date) if status_date else set()
		down_codes = limit_store.codes_by_date("down", status_date) if status_date else set()
		suspended_codes = {c for c, since in self.data.get_suspended_stocks().items()
						   if since.replace("-", "") <= status_date} if status_date else set()

		# 末笔收益率口径：当天持股 / 当天刚卖 = 上一次买入价 → 当天收盘（价格口径，
		# 不依赖被仿真日冻结的账户净值）；其余（早先已平仓）无当前末笔 → "--"。
		model_date = str(latest_date or "").replace("-", "") or status_date
		model_date_iso = (f"{model_date[:4]}-{model_date[4:6]}-{model_date[6:]}"
						  if len(model_date) == 8 else "")

		# Apply stock filter.
		if self._stock_filter_code:
			stocks = {k: v for k, v in stocks.items() if k == self._stock_filter_code}

		self.status_var.set(f"模型: {self._current_model_key} | 数据日期: {latest_date} | 股票数: {len(stocks)}")

		rows = []
		for code, rec in stocks.items():
			pos = int(rec.get("position", 0))
			terminal_ret = float(rec.get("terminal_return", 0.0))
			hist = rec.get("history") or []
			just_sold = bool(hist) and hist[-1].get("action") == "sell" \
				and str(hist[-1].get("date")) == model_date_iso
			if pos > 0 or just_sold:
				entry_price = float((rec.get("carry_state") or {}).get("entry_price") or 0.0)
				close_now = (self.data.get_close_on(code, model_date)
							 if (entry_price > 0 and model_date) else None)
				last_trade_ret = (close_now / entry_price - 1.0) if close_now \
					else rec.get("last_trade_return")
			else:
				last_trade_ret = None
			last_action = rec.get("last_action", "observe")
			probs = rec.get("last_action_probs", {})
			trade_count = int(rec.get("trade_count", 0))
			nav = float(rec.get("nav", 1.0))

			# KPL题材: 取最近一次开盘啦涨停归类（实体化解析：复合组按 primary 实体）；
			# 板数仅当该次涨停就是当天时显示。
			pure_code = code.split(".", 1)[-1] if "." in code else code
			kpl_theme = self._format_kpl_theme(kpl_hits.get(pure_code), status_date)
			# 5日涨幅：截至当天状态数据日（close[t]/close[t-5]−1）。
			gain5 = self.data.get_gain_over(code, status_date) if status_date else None

			# 当天状态: 涨停/跌停优先，其次停牌，其余正常。
			if pure_code in up_codes:
				day_status = "涨停"
			elif pure_code in down_codes:
				day_status = "跌停"
			elif pure_code in suspended_codes:
				day_status = "停牌"
			else:
				day_status = "正常"

			rows.append({
				"_sort_key": terminal_ret,
				"_terminal_ret": terminal_ret,
				"_last_trade_ret": last_trade_ret,
				"_nav": nav,
				"_quality_score": rec.get("quality_score"),
				"_prob_buy": float(probs.get('buy', 0)),
				"_prob_sell": float(probs.get('sell', 0)),
				"_prob_hold": float(probs.get('hold', 0)),
				"_prob_observe": float(probs.get('observe', 0)),
				"_trade_count": trade_count,
				"_gain5": gain5,
				"code": code,
				"name": rec.get("name", ""),
				"day_status": day_status,
				"kpl_theme": kpl_theme,
				"gain5": f"{gain5 * 100:+.2f}%" if gain5 is not None else "--",
				"position": "持仓" if pos > 0 else "空仓",
				"terminal_return": f"{terminal_ret * 100:+.2f}%",
				"last_trade_return": f"{last_trade_ret * 100:+.2f}%" if last_trade_ret is not None else "--",
				"quality_score": f"{rec['quality_score']:+.2f}" if rec.get("quality_score") is not None else "--",
				"last_action": ACTION_DISPLAY.get(last_action, (last_action, ""))[0],
				"prob_buy": f"{probs.get('buy', 0):.3f}",
				"prob_sell": f"{probs.get('sell', 0):.3f}",
				"prob_hold": f"{probs.get('hold', 0):.3f}",
				"prob_observe": f"{probs.get('observe', 0):.3f}",
				"trade_count": str(trade_count),
				"nav": f"{nav:.4f}",
			})

		if self._sort_column and self._sort_column in self._col_ids:
			key_map = {
				"terminal_return": "_terminal_ret",
				"last_trade_return": "_last_trade_ret",
				"nav": "_nav",
				"quality_score": "_quality_score",
				"prob_buy": "_prob_buy",
				"prob_sell": "_prob_sell",
				"prob_hold": "_prob_hold",
				"prob_observe": "_prob_observe",
				"trade_count": "_trade_count",
				"gain5": "_gain5",
			}
			internal_key = key_map.get(self._sort_column, self._sort_column)
			rev = self._sort_reverse
			rows.sort(
				key=lambda r, k=internal_key: self._none_last(r.get(k), reverse=rev),
				reverse=rev)
		else:
			rev = self._sort_reverse
			rows.sort(
				key=lambda r: self._none_last(r.get("_sort_key"), reverse=rev),
				reverse=rev)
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

	def _save_table_view_state(self):
		if hasattr(self, '_data_canvas') and self._data_canvas is not None:
			try:
				yview = self._data_canvas.yview()
			except tk.TclError:
				yview = (0.0, 1.0)
		else:
			yview = (0.0, 1.0)
		self._saved_table_state = {
			"page": self._page,
			"selected_rows": list(self._selected_rows),
			"yview": yview,
		}

	def _restore_scroll_offset(self, yview):
		"""闲置时恢复滚动位置，并在移动后补画可见行。

		虚拟滚动只画当前偏移附近的行；仅 yview_moveto 而不重绘会留白
		（详情返回后表现为“空白，滚动一下才显示”）。"""
		def _restore():
			self._data_canvas.yview_moveto(yview[0])
			self._draw_rows()
		self._data_canvas.after_idle(_restore)

	@staticmethod
	def _none_last(value, reverse: bool = False):
		"""Sort key: None always sorts last, regardless of asc/desc direction.
		
		For ascending (reverse=False): None → (1, '') > (0, val) → None last.
		For descending (reverse=True): None → (-1, '') < (0, val) → None
		ends up last after the descending reversal.
		"""
		if value is None:
			return (1, "") if not reverse else (-1, "")
		return (0, value)

	def _sort_by_column(self, col: str):
		old_sort = self._sort_column
		if self._sort_column == col:
			self._sort_reverse = not self._sort_reverse
		else:
			self._sort_column = col
			self._sort_reverse = True
		if self._table_rows:
			key_map = {
				"terminal_return": "_terminal_ret",
				"last_trade_return": "_last_trade_ret",
				"nav": "_nav",
				"quality_score": "_quality_score",
				"trade_count": "_trade_count",
				"gain5": "_gain5",
			}
			internal_key = key_map.get(col, col)
			rev = self._sort_reverse
			# Separate sentinel row so it always stays at the bottom.
			add_rows = [r for r in self._table_rows
						if isinstance(r, dict) and r.get("__add_row__")]
			data_rows = [r for r in self._table_rows
						 if not (isinstance(r, dict) and r.get("__add_row__"))]
			data_rows.sort(
				key=lambda r, k=internal_key: self._none_last(r.get(k), reverse=rev),
				reverse=rev)
			self._table_rows = data_rows + add_rows
			self._selected_rows.clear()
			self._page = 0
			self._data_canvas.yview_moveto(0)
			# Only adjust sort-arrow space between old/new sort columns.
			# Data content didn't change — no need to re-measure all columns.
			if old_sort != col:
				self._shift_sort_arrow_width(old_sort, col)
			self._draw_rows()
			self._draw_header()

	def _shift_sort_arrow_width(self, old_col: str, new_col: str):
		"""Move SORT_ARROW_W + GAP from old sort column to new sort column."""
		SORT_ARROW_W = 18
		GAP = 6
		delta = SORT_ARROW_W + GAP
		if old_col in self._col_ids:
			idx = self._col_ids.index(old_col)
			fallback = self._col_defs[idx][2]
			self._col_widths[idx] = max(fallback, self._col_widths[idx] - delta)
		if new_col in self._col_ids:
			idx = self._col_ids.index(new_col)
			self._col_widths[idx] = self._col_widths[idx] + delta

	def _is_custom_watchlist_active(self) -> bool:
		"""Return True if the active category is a user-defined watchlist."""
		return self._active_category not in ("__all__", "__up__", "__down__")

	def _append_add_row_if_needed(self):
		"""Append a '+' sentinel row when viewing a custom watchlist."""
		if self._is_custom_watchlist_active():
			self._table_rows.append(_ADD_ROW_SENTINEL)
