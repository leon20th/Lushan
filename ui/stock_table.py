#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘股票列表独立组件：表头排序/列筛选、斑马行、hover、选中、虚拟滚动、分页、键盘导航。

实盘页（Lushan.app.live.table.LiveTableMixin）与题材池（StockTable）共用；
宿主钩子：_open_detail_for_stock / _on_table_right_click / _open_add_to_watchlist_picker
/ _refresh_filter_status / _append_add_row_if_needed。
"""

import tkinter as tk
from tkinter import BOTH, LEFT, RIGHT, X, Y, StringVar
import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, ThemedCanvas, c
from Lushan.ui.helpers import (
	bind_resize_redraw, bind_wheel, wheel_units,
	create_entry, create_pinyin_entry)
from Lushan.ui.dialogs import create_styled_dialog, finalize_styled_dialog
from Lushan.ui.tooltip import ToolTip
from AshareData.utils.log_util import get_logger

# 列筛选类型：数字列用 min/max 区间，文本列用匹配方式。
FILTER_COLUMN_TYPES = {
	"code": "text",
	"name": "text",
	"day_status": "text",
	"kpl_theme": "text",
	"leader": "number",
	"leader30": "number",
	"gain5": "number",
	"day_change": "number",
	"position": "text",
	"terminal_return": "number",
	"last_trade_return": "number",
	"fundamental_grade": "text",
	"last_action": "text",
	"prob_buy": "number",
	"prob_sell": "number",
	"prob_hold": "number",
	"prob_observe": "number",
	"trade_count": "number",
	"nav": "number",
}

# 展示单位为百分数的列：筛选框按 % 输入（×100），状态仍存原始小数。
FILTER_COLUMN_UNITS = {
	"terminal_return": "%",
	"last_trade_return": "%",
	"gain5": "%",
	"day_change": "%",
}

# 枚举列：筛选框用下拉选择（值从当前数据动态取）。
FILTER_COLUMN_ENUMS = {
	"day_status": ("涨停", "跌停", "停牌", "正常"),
	"position": ("持仓", "空仓"),
	"last_action": ("买入", "卖出", "持股", "观望", "ST强平"),
}

logger = get_logger("Lushan.ui.stock_table")

# 实盘股票列表默认列（实盘页/题材池同款表头）。
DEFAULT_COLS = [
	("code", "代码", 100), ("name", "名称", 130), ("day_status", "当天状态", 90),
	("kpl_theme", "KPL题材", 180), ("leader", "龙头值排名", 110),
	("leader30", "30日最高龙头排名", 150),
	("gain5", "5日涨幅", 90),
	("day_change", "当天涨幅", 90),
	("position", "持仓", 80),
	("terminal_return", "总收益率", 130), ("last_trade_return", "末笔收益率", 130),
	("fundamental_grade", "基本面评级", 110),
	("last_action", "最后操作", 100),
	("prob_buy", "π买", 80), ("prob_sell", "π卖", 80),
	("prob_hold", "π持股", 80), ("prob_observe", "π观望", 80),
	("trade_count", "交易次数", 90), ("nav", "净值", 100),
]

# 表头悬停提示（列含义）。
_COL_TIPS = {
	"code": "股票代码（双击行打开个股详情）",
	"name": "股票名称",
	"day_status": "当天涨跌停 / 停牌状态",
	"kpl_theme": "开盘啦涨停题材归类（板数仅当天涨停时显示）",
	"leader": "龙头值排名：vp15 龙头度当日截面名次（1 = 最龙头，越大越靠后；-- = 未参排/停牌/次新/ST）",
	"leader30": "30日最高龙头排名：近 30 个交易日（含当日）内 vp15 最好名次（1 = 最龙头；-- = 窗口内未参排）",
	"gain5": "最近 5 个交易日累计涨幅",
	"day_change": "当天涨幅（c1430 实盘=14:30 口径）",
	"position": "当前持仓状态",
	"terminal_return": "总收益率：实盘仿真账户累计收益率",
	"last_trade_return": "末笔收益率：最近一笔买入 → 当前/卖出的收益率",
	"fundamental_grade": "基本面评级：最新基本面报告的最终评级（S、A、B、C、D、E）",
	"last_action": "模型最后一次操作",
	"prob_buy": "π买：模型预测的买入概率",
	"prob_sell": "π卖：模型预测的卖出概率",
	"prob_hold": "π持股：模型预测的继续持有概率",
	"prob_observe": "π观望：模型预测的观望概率",
	"trade_count": "累计交易次数",
	"nav": "账户净值（初始 1.0000）",
	"state": "当日事件通道：涨停 / 跌停 / 高换手",
	"boards": "连板数（当日涨停时显示）",
	"mark": "标记：新加入 / ★龙头",
}


class StockTableMixin:
	"""股票列表组件核心：表头 / 虚拟滚动 / 分页 / 列筛选 / 排序 / 选择 / 交互。"""

	@staticmethod
	def _measure_text_width(text: str, family: str = FONT_FAMILY,
							size: int = 13, weight: str = "normal") -> int:
		"""Measure text width in pixels using tkinter font (with caching)."""
		cache_key = (family, size, weight)
		if not hasattr(StockTableMixin, "_font_cache"):
			StockTableMixin._font_cache = {}
		if cache_key not in StockTableMixin._font_cache:
			StockTableMixin._font_cache[cache_key] = tk.font.Font(
				family=family, size=size, weight=weight)
		f = StockTableMixin._font_cache[cache_key]
		return f.measure(str(text or ""))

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

	def _build_table(self, parent: tk.Frame = None, col_defs=None, row_height: int = 56):
		"""Build a Canvas-based table with per-cell coloring.

		col_defs=[(col_id, label, fallback_width), ...] 可复用给其它宿主（如题材池个股表）。
		"""
		if parent is None:
			parent = self.parent
		container = ctk.CTkFrame(parent, fg_color=CTkColors.SHELL_BG)
		if isinstance(parent, tk.PanedWindow):
			parent.add(container, minsize=520, width=1500, sticky="nsew")
		else:
			container.pack(fill=BOTH, expand=True)
		self._table_container = container

		self._col_defs = list(col_defs) if col_defs else list(DEFAULT_COLS)
		self._col_ids = [c[0] for c in self._col_defs]
		self._col_ids = [c[0] for c in self._col_defs]
		self._col_labels = [c[1] for c in self._col_defs]
		self._row_height = row_height
		self._header_height = 64
		self._table_rows = []  # list of dicts for each row (filtered)
		self._all_rows = []    # category-filtered rows, cached for column-filter refresh
		self._master_rows = [] # ALL rows (no category/column filter), for category switching
		self._selected_rows.clear()

		# Fixed column widths based on header text (computed once).
		self._col_widths = self._compute_adaptive_widths()
		self._min_col_widths = list(self._col_widths)
		self._hover_row = -1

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
		self._data_canvas.configure(yscrollcommand=self._scrollbar.set, xscrollcommand=self._sync_header_x)
		self._data_canvas.pack(side=LEFT, fill=BOTH, expand=True)
		self._scrollbar.pack(side=RIGHT, fill=Y)
		# 表头占位条宽度 = 滚动条宽度（横滑对齐）。
		self._header_pad.configure(width=self._scrollbar.cget("width"))

		bind_resize_redraw(self._data_canvas, self._on_table_resized)
		bind_wheel(self._data_canvas, self._on_table_scroll)
		self._data_canvas.bind("<Button-1>", self._on_table_click)
		self._data_canvas.bind("<Double-Button-1>", self._on_table_double_click)
		self._data_canvas.bind("<Button-3>", self._on_table_right_click)
		self._data_canvas.bind("<Motion>", self._on_table_hover)
		self._data_canvas.bind("<Leave>", self._on_table_leave)
		self._data_canvas.bind("<Key>", self._on_table_key)
		self._data_canvas.configure(takefocus=True)
		self._header_tip = ToolTip(self._header_canvas, self._header_tip_text)
		self._cell_tip = ToolTip(self._data_canvas, self._cell_tip_from_event)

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
		HEADER_FONT = (FONT_FAMILY, 13, "bold")
		LEFT_PAD = 12
		RIGHT_PAD = 10
		GAP = 6
		x = 0
		for i, label in enumerate(self._col_labels):
			col_id = self._col_ids[i]
			w = self._col_widths[i]
			if col_id == "__select__":
				self._header_canvas.create_text(x + w // 2, self._header_height // 2,
					text="全选", fill=c(CTkColors.ACCENT_TEXT), font=HEADER_FONT, tags=("select_all",))
				self._header_canvas.tag_bind("select_all", "<Button-1>", self._toggle_research_selection)
				x += w
				continue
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

			# 筛选图标（右对齐）：漏斗三横线 + 24×24 点击热区；启用时高亮底。
			active = bool(self._col_filter_states.get(col_id, {}).get("enabled"))
			icon_y = self._header_height // 2
			self._header_canvas.create_rectangle(
				icon_x - 12, icon_y - 12, icon_x + 12, icon_y + 12,
				fill=c(CTkColors.TOPBAR_BG), outline="",
				tags=(f"filter_{i}",))
			if active:
				self._header_canvas.create_oval(
					icon_x - 10, icon_y - 10, icon_x + 10, icon_y + 10,
					fill=c(CTkColors.BTN_PRIMARY_BG), outline="",
					tags=(f"filter_{i}",))
			fc = c(CTkColors.TEXT) if active else c(CTkColors.MUTED)
			for dy, half in ((-5, 6), (0, 3.5), (5, 1.5)):
				self._header_canvas.create_line(
					icon_x - half, icon_y + dy, icon_x + half, icon_y + dy,
					fill=fc, width=2, capstyle="round",
					tags=(f"filter_{i}",))

			self._header_canvas.tag_bind(f"col_{i}", "<Button-1>", lambda _e=None, c=col_id: self._sort_by_column(c))
			self._header_canvas.tag_bind(f"col_{i}", "<Enter>", lambda _e=None: self._header_canvas.configure(cursor="hand2"))
			self._header_canvas.tag_bind(f"col_{i}", "<Leave>", lambda _e=None: self._header_canvas.configure(cursor=""))
			self._header_canvas.tag_bind(f"filter_{i}", "<Button-1>", lambda _e=None, c=col_id: self._open_column_filter_dialog(c))
			self._header_canvas.tag_bind(f"filter_{i}", "<Enter>", lambda _e=None: self._header_canvas.configure(cursor="hand2"))
			self._header_canvas.tag_bind(f"filter_{i}", "<Leave>", lambda _e=None: self._header_canvas.configure(cursor=""))

			x += w

		# x 包含全选列，必须与内容区的完整列宽一致。
		self._header_canvas.configure(scrollregion=(0, 0, x, self._header_height))
		self._sync_header_x(*self._data_canvas.xview())

	def _sync_header_x(self, first, _last):
		self._header_canvas.xview_moveto(float(first))

	def _cell_color(self, col_id: str, row: dict):
		"""单元格文字配色扩展点（复用表格的宿主可覆写）；返回 None 走默认链。"""
		return None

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
			elif sel_global == self._hover_row:
				bg = c(CTkColors.ROW_HOVER)

			self._data_canvas.create_rectangle(0, y, total_w, y + self._row_height, fill=bg, outline="")

			x = 0
			for col_idx, col_id in enumerate(self._col_ids):
				w = self._col_widths[col_idx]
				value = row.get(col_id, "")
				if col_id == "__select__":
					value = "☑" if is_selected else "☐"
				# Determine fg color: red/green columns keep their color even when selected.
				custom_fg = self._cell_color(col_id, row)
				if col_id == "day_change":
					from Lushan.ui.helpers import daily_change_display
					value, color = daily_change_display(row.get("_day_change"))
					fg = c(color)
				elif col_id == "fundamental_grade":
					from Lushan.ui.grade_colors import GRADE_COLORS
					fg = c(GRADE_COLORS.get(value, CTkColors.MUTED))
				elif custom_fg is not None:
					fg = custom_fg
				elif col_id == "terminal_return":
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
					tags=(col_id, row["code"], row.get("name") or row["code"])
					if col_id in ("day_change", "gain5") and row.get("_" + col_id) is not None else (),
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
		self._data_canvas.focus_set()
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
		ctrl = bool(event.state & 0x0004) or self._is_selection_cell(event)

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

	def _on_table_resized(self):
		"""窗口尺寸变化：列宽随表格宽度伸缩后整体重绘。"""
		self._fit_col_widths(self._data_canvas.winfo_width())
		self._draw_header()
		self._draw_rows()

	def _fit_col_widths(self, total_w: int):
		"""宽于最小列宽和 → 富余按列宽比例摊分（宽窗不留大空白）；窄 → 回落最小宽横滑。"""
		mins = self._min_col_widths
		total_min = sum(mins)
		if total_w <= total_min:
			self._col_widths = list(mins)
			return
		extra = total_w - total_min
		weights = [max(w, 60) for w in mins]
		wsum = sum(weights)
		self._col_widths = [w + int(extra * wt / wsum) for w, wt in zip(mins, weights)]

	def _on_table_hover(self, event):
		"""行悬停高亮：只在进入新行时重绘（虚拟滚动只画可见行，代价小）。"""
		y = self._data_canvas.canvasy(event.y)
		row_in_page = int(y // self._row_height)
		page_start = self._page * self._page_size
		page_end = min(page_start + self._page_size, len(self._table_rows))
		row = page_start + row_in_page if 0 <= row_in_page < page_end - page_start else -1
		if row == self._hover_row:
			return
		self._hover_row = row
		self._draw_rows()

	def _on_table_leave(self, _event):
		if self._hover_row == -1:
			return
		self._hover_row = -1
		self._draw_rows()

	def _on_table_key(self, event):
		"""键盘导航：↑↓ 逐行 / PgUp PgDn 翻视口 / Home End 首末行。"""
		total_rows = len(self._table_rows)
		if total_rows == 0:
			return
		cur = self._last_clicked_row if 0 <= self._last_clicked_row < total_rows else -1
		step = max(1, self._data_canvas.winfo_height() // self._row_height)
		key = event.keysym
		if key == "Home":
			target = 0
		elif key == "End":
			target = total_rows - 1
		elif key in ("Up", "Down", "Prior", "Next"):
			delta = {"Up": -1, "Down": 1, "Prior": -step, "Next": step}[key]
			target = 0 if cur < 0 else max(0, min(total_rows - 1, cur + delta))
		else:
			return
		self._selected_rows = {target}
		self._last_clicked_row = target
		self._page = target // self._page_size
		self._data_canvas.yview_moveto(0)
		self._scroll_row_into_view(target)
		self._draw_rows()

	def _scroll_row_into_view(self, target: int):
		page_start = self._page * self._page_size
		page_end = min(page_start + self._page_size, len(self._table_rows))
		full_h = max(1, (page_end - page_start) * self._row_height)
		h = max(1, self._data_canvas.winfo_height())
		y = (target - page_start) * self._row_height
		top = self._data_canvas.canvasy(0)
		if y < top:
			self._data_canvas.yview_moveto(y / full_h)
		elif y + self._row_height > top + h:
			self._data_canvas.yview_moveto((y + self._row_height - h) / full_h)

	def _header_tip_text(self, event) -> str:
		x = self._header_canvas.canvasx(event.x)
		total = 0
		for i, w in enumerate(self._col_widths):
			total += w
			if x < total:
				col_id = self._col_ids[i]
				tip = _COL_TIPS.get(col_id, "")
				desc = self._filter_desc(col_id)
				return f"{tip}\n当前筛选：{desc}" if desc else tip
		return ""

	def _filter_desc(self, col_id: str) -> str:
		"""列当前筛选条件的可读描述（无启用筛选 → ''）。"""
		state = self._col_filter_states.get(col_id)
		if not state or not state.get("enabled"):
			return ""
		if state.get("filter_type") == "number":
			unit = FILTER_COLUMN_UNITS.get(col_id, "")
			scale = 100.0 if unit == "%" else 1.0
			parts = []
			try:
				if str(state.get("min", "")).strip():
					parts.append(f"≥{float(state['min']) * scale:g}{unit}")
				if str(state.get("max", "")).strip():
					parts.append(f"≤{float(state['max']) * scale:g}{unit}")
			except (TypeError, ValueError):
				return str(state.get("min", "")) + " " + str(state.get("max", ""))
			return " ".join(parts)
		return str(state.get("text", ""))

	def _cell_tip_from_event(self, event) -> str:
		"""ToolTip 文本回调：按悬停坐标取行/列，KPL题材列返回涨停详细原因。"""
		y = self._data_canvas.canvasy(event.y)
		row_idx = self._page * self._page_size + int(y // self._row_height)
		if not (0 <= row_idx < len(self._table_rows)):
			return ""
		x = self._data_canvas.canvasx(event.x)
		total, col_id = 0, ""
		for i, w in enumerate(self._col_widths):
			total += w
			if x < total:
				col_id = self._col_ids[i]
				break
		row = self._table_rows[row_idx]
		if not isinstance(row, dict):
			return ""
		return self._cell_tip_text(row, col_id)

	def _cell_tip_text(self, row: dict, col_id: str) -> str:
		"""单元格悬停提示扩展点；KPL题材列 = 涨停详细原因（特征表直读）。"""
		if col_id == "kpl_theme":
			from Lushan.app.live.common import limit_reason_tip
			return limit_reason_tip(str(row.get("code", "")))
		return ""

	def _is_selection_cell(self, event):
		return (self._col_ids[0] == "__select__" and
			0 <= self._data_canvas.canvasx(event.x) < self._col_widths[0])

	def set_stock_selection(self, selected):
		self._selected_rows = {i for i, row in enumerate(self._table_rows) if row.get("code") and not row.get("__add_row__")} if selected else set()
		self._last_clicked_row = -1
		self._draw_rows()

	def _toggle_research_selection(self, _event=None):
		rows = {i for i, row in enumerate(self._table_rows) if not row.get("__add_row__")}
		self._selected_rows = set() if self._selected_rows == rows else rows
		self._draw_rows()

	def _on_table_double_click(self, event):
		"""Double-click a row to open the detail view for that stock."""
		if self._is_selection_cell(event):
			return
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
			# 排名列升序=最优在前（1 = 最龙头），其余列默认降序。
			self._sort_reverse = col not in ("leader", "leader30")
		if self._table_rows:
			key_map = {
				"terminal_return": "_terminal_ret",
				"last_trade_return": "_last_trade_ret",
				"nav": "_nav",
				"fundamental_grade": "_fundamental_grade",
				"trade_count": "_trade_count",
				"gain5": "_gain5",
				"day_change": "_day_change",
				"leader": "_vp15_rank",
				"leader30": "_vp15_best30",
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
			self.rows = list(self._table_rows)   # 同步对外行快照（详情页顺序）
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

	def _append_add_row_if_needed(self):
		"""宿主钩子：自选分类视图下追加「+ 加自选」哨兵行（默认无；实盘页覆写）。"""
		pass

	# ---------- 列筛选（表头 F 图标） ----------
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
						"day_change": "_day_change",
						"fundamental_grade": "_fundamental_grade",
						"leader": "_vp15_rank",
						"leader30": "_vp15_best30",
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
			self.rows = list(self._table_rows)   # 同步对外行快照（详情页顺序）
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
				"day_change": "_day_change",
				"fundamental_grade": "_fundamental_grade",
				"leader": "_vp15_rank",
				"leader30": "_vp15_best30",
			}
			internal_key = key_map.get(self._sort_column, self._sort_column)
			rev = self._sort_reverse
			self._all_rows.sort(
				key=lambda r, k=internal_key: self._none_last(r.get(k), reverse=rev),
				reverse=rev)
		filtered = self._apply_column_filters(self._all_rows)
		self._table_rows = filtered
		self._append_add_row_if_needed()
		self.rows = list(self._table_rows)   # 同步对外行快照（详情页顺序）
		self._page = 0
		self._selected_rows.clear()
		self._data_canvas.yview_moveto(0)
		self._draw_rows()
		self._draw_header()
		self._refresh_filter_status()

	def _open_column_filter_dialog(self, col_id: str):
		# 单实例：已开着的筛选窗先关掉；点同一列图标 = 收起。
		prev = getattr(self, "_filter_dialog", None)
		prev_col = getattr(self, "_filter_dialog_col", None)
		if prev is not None:
			self._filter_dialog = self._filter_dialog_col = None
			prev.destroy()
			if prev_col == col_id:
				return
		col_label = self._col_labels[self._col_ids.index(col_id)]
		state = dict(self._col_filter_states.get(col_id, {}))
		filter_type = FILTER_COLUMN_TYPES.get(col_id, "text")
		unit = FILTER_COLUMN_UNITS.get(col_id, "")
		scale = 100.0 if unit == "%" else 1.0
		parent = self._data_canvas.winfo_toplevel()

		dialog, card = create_styled_dialog(
			parent, title=f"筛选 · {col_label}", width=560, height=300,
			dismiss_on_outside=True)
		self._filter_dialog = dialog
		self._filter_dialog_col = col_id

		row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		row.pack(fill=X, pady=(14, 8))
		LABEL_CFG = dict(
			fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT,
			font=(FONT_FAMILY, 13, "bold"))
		hint = ctk.CTkLabel(
			card, text="", fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, 12), anchor="w", justify="left", wraplength=500)
		hint.pack(fill=X, pady=(0, 2))
		preview = ctk.CTkLabel(
			card, text="", fg_color=CTkColors.CARD_BG, text_color=CTkColors.ACCENT_TEXT,
			font=(FONT_FAMILY, 12, "bold"), anchor="w")
		preview.pack(fill=X, pady=(0, 2))
		err_lbl = ctk.CTkLabel(
			card, text="", fg_color=CTkColors.CARD_BG, text_color=CTkColors.DANGER,
			font=(FONT_FAMILY, 12, "bold"), anchor="w")
		err_lbl.pack(fill=X)

		def _disp(raw) -> str:
			"""状态(原始值) → 界面显示值（百分数列 ×100）。"""
			if str(raw if raw is not None else "").strip() == "":
				return ""
			try:
				return f"{float(raw) * scale:g}"
			except (TypeError, ValueError):
				return str(raw)

		def _num(text: str):
			text = str(text).strip().rstrip("%").strip()
			return float(text) if text else None

		enum_var = match_var = text_entry = None
		if filter_type == "number":
			min_value = StringVar(value=_disp(state.get("min")))
			max_value = StringVar(value=_disp(state.get("max")))
			ctk.CTkLabel(row, text="最小值 ≥", **LABEL_CFG).pack(side=LEFT)
			min_entry = create_entry(
				row, textvariable=min_value, width=110, placeholder_text="不限")
			min_entry.pack(side=LEFT, padx=(8, 4))
			if unit:
				ctk.CTkLabel(row, text=unit, fg_color=CTkColors.CARD_BG,
							 text_color=CTkColors.MUTED,
							 font=(FONT_FAMILY, 12)).pack(side=LEFT)
			ctk.CTkLabel(row, text="最大值 ≤", **LABEL_CFG).pack(side=LEFT, padx=(24, 0))
			max_entry = create_entry(
				row, textvariable=max_value, width=110, placeholder_text="不限")
			max_entry.pack(side=LEFT, padx=(8, 4))
			if unit:
				ctk.CTkLabel(row, text=unit, fg_color=CTkColors.CARD_BG,
							 text_color=CTkColors.MUTED,
							 font=(FONT_FAMILY, 12)).pack(side=LEFT)
			hint.configure(text=(f"按数值区间筛选，单位 {unit}（输入 5 表示 5%）；"
								 "两栏可只填一个，留空 = 不限。" if unit else
								 "按数值区间筛选；两栏可只填一个，留空 = 不限。"))

			def _preview(*_a):
				try:
					lo, hi = _num(min_value.get()), _num(max_value.get())
				except ValueError:
					preview.configure(text="输入无效")
					return
				lo = lo / scale if lo is not None else None
				hi = hi / scale if hi is not None else None
				fmt = (lambda v: f"{v * scale:g}{unit}")
				if lo is None and hi is None:
					preview.configure(text="未设置条件（不筛选）")
				elif lo is not None and hi is not None:
					preview.configure(text=f"保留：{fmt(lo)} ≤ 值 ≤ {fmt(hi)}")
				elif lo is not None:
					preview.configure(text=f"保留：值 ≥ {fmt(lo)}")
				else:
					preview.configure(text=f"保留：值 ≤ {fmt(hi)}")
			min_value.trace_add("write", _preview)
			max_value.trace_add("write", _preview)
			_preview()
		elif col_id in FILTER_COLUMN_ENUMS:
			rows_now = self._all_rows or self._table_rows or []
			present = {str(r.get(col_id, "")) for r in rows_now
					   if isinstance(r, dict) and not r.get("__add_row__")}
			vals = [v for v in FILTER_COLUMN_ENUMS[col_id] if not present or v in present]
			cur = str(state.get("text", ""))
			if cur and cur not in vals:
				vals.append(cur)
			enum_var = StringVar(value=cur or "（不限）")
			ctk.CTkLabel(row, text="选择值", **LABEL_CFG).pack(side=LEFT)
			ctk.CTkComboBox(
				row, variable=enum_var, state="readonly",
				values=["（不限）"] + vals, width=200,
				font=(FONT_FAMILY, 13)).pack(side=LEFT, padx=(8, 0))
			hint.configure(text="选择某一项后只显示该值；选「（不限）」= 清除筛选。")
		else:
			match_var = StringVar(value=state.get("match_type", "contains"))
			ctk.CTkLabel(row, text="匹配方式", **LABEL_CFG).pack(side=LEFT)
			ctk.CTkComboBox(
				row, variable=match_var, state="readonly",
				values=["contains", "exact", "startswith", "endswith"],
				width=130, font=(FONT_FAMILY, 13)).pack(side=LEFT, padx=(8, 24))
			ctk.CTkLabel(row, text="关键词", **LABEL_CFG).pack(side=LEFT)
			text_entry = create_pinyin_entry(row, font=(FONT_FAMILY, 13))
			text_entry.pack(side=LEFT, padx=(8, 0))
			text_entry.set_text(state.get("text", ""))
			hint.configure(text="包含 / 精确 / 开头 / 结尾匹配；留空 = 清除筛选。")

		button_row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		button_row.pack(fill=X, pady=(14, 0))

		def _set_err(msg: str):
			err_lbl.configure(text=msg)

		def apply_filter():
			# 筛选与排序解耦：只改筛选状态，不动当前排序。
			if filter_type == "number":
				try:
					lo, hi = _num(min_value.get()), _num(max_value.get())
				except ValueError:
					_set_err("请输入数字（可带 % 号，如 5 或 5%）")
					return
				lo = lo / scale if lo is not None else None   # 输入按展示单位 → 原始值
				hi = hi / scale if hi is not None else None
				if lo is not None and hi is not None and lo > hi:
					_set_err("最小值不能大于最大值")
					return
				if lo is None and hi is None:
					self._col_filter_states.pop(col_id, None)
				else:
					self._col_filter_states[col_id] = dict(
						filter_type="number", enabled=True, text="",
						min=lo if lo is not None else "", max=hi if hi is not None else "")
			elif enum_var is not None:
				v = enum_var.get()
				if not v or v == "（不限）":
					self._col_filter_states.pop(col_id, None)
				else:
					self._col_filter_states[col_id] = dict(
						filter_type="text", enabled=True, text=v, match_type="exact")
			else:
				t = text_entry.get().strip()
				if not t:
					self._col_filter_states.pop(col_id, None)
				else:
					self._col_filter_states[col_id] = dict(
						filter_type="text", enabled=True, text=t,
						match_type=match_var.get())
			dialog.destroy()
			self._refresh_column_filter()

		def clear_filter():
			self._col_filter_states.pop(col_id, None)
			dialog.destroy()
			self._refresh_column_filter()

		clear_btn = ctk.CTkButton(button_row, text="清除筛选", command=clear_filter, fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12, "bold"))
		clear_btn.pack(side=LEFT)
		apply_btn = ctk.CTkButton(button_row, text="应用", command=apply_filter, fg_color=CTkColors.BTN_PRIMARY_BG, text_color=CTkColors.BTN_PRIMARY_TEXT, font=(FONT_FAMILY, 12, "bold"))
		apply_btn.pack(side=RIGHT)
		cancel_btn = ctk.CTkButton(button_row, text="取消", command=dialog.destroy, fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12, "bold"))
		cancel_btn.pack(side=RIGHT, padx=(0, 8))
		# 焦点落在「应用」而非输入框：避免开窗后直接敲字误填进最小值。
		finalize_styled_dialog(parent, dialog, 560, 300, focus_widget=apply_btn)
		dialog.bind("<Return>", lambda _event: apply_filter())
		dialog.wait_window()
		if self._filter_dialog is dialog:
			self._filter_dialog = self._filter_dialog_col = None


class StockTable(StockTableMixin):
	"""独立组件入口：实盘页同款股票列表（同表头/同数据/同 UI）。

	用法：``StockTable(parent)`` 构建；``set_rows(rows)`` 换数据源（行 dict 由
	``Lushan.app.live.common.build_live_rows`` 构建）；双击/右键/加自选走构造回调。
	"""

	def __init__(self, parent, col_defs=None, row_height: int = 56,
				 on_double_click=None, on_right_click=None, on_add_row=None, selection_column=False):
		self.on_double_click = on_double_click
		self.on_right_click = on_right_click
		self.on_add_row = on_add_row
		self.rows = []
		self._saved_table_state = None
		# _build_table 依赖的宿主状态（实盘页在 LiveTab.__init__ 初始化）。
		self._selected_rows = set()
		self._last_clicked_row = -1
		self._sort_column = None
		self._sort_reverse = False
		self._col_filter_states = {}
		self._page = 0
		self._page_size = 100
		self._page_sizes = [50, 100, 200, 500]
		columns = list(col_defs or DEFAULT_COLS)
		if selection_column:
			columns.insert(0, ("__select__", "选择", 64))
		self._build_table(parent, col_defs=columns, row_height=row_height)

	def set_rows(self, rows):
		"""换数据源：走列筛选/排序管线（_refresh_column_filter），筛选跨刷新保留。"""
		self._all_rows = list(rows)
		self._last_clicked_row = -1
		self._refresh_column_filter()
		self.rows = list(self._table_rows)

	# ---- 宿主钩子 ----
	def _open_detail_for_stock(self, code):
		if self.on_double_click and code:
			self.on_double_click(str(code))

	def _on_table_right_click(self, event):
		# 右键选中该行（不在已选集则独选），再交宿主弹菜单（与实盘页同语义）。
		y = self._data_canvas.canvasy(event.y)
		row_in_page = int(y // self._row_height)
		page_start = self._page * self._page_size
		page_end = min(page_start + self._page_size, len(self._table_rows))
		if 0 <= row_in_page < page_end - page_start:
			clicked = page_start + row_in_page
			if not (isinstance(self._table_rows[clicked], dict)
					and self._table_rows[clicked].get("__add_row__")):
				if clicked not in self._selected_rows:
					self._selected_rows = {clicked}
					self._last_clicked_row = clicked
					self._draw_rows()
		if self.on_right_click:
			self.on_right_click(event)

	def selected_codes(self) -> list:
		"""当前选中行的股票代码（右键菜单等宿主场景用）。"""
		codes = [self._table_rows[i].get("code", "")
				 for i in sorted(self._selected_rows)
				 if 0 <= i < len(self._table_rows)]
		return [c for c in codes if c]

	def _open_add_to_watchlist_picker(self):
		if self.on_add_row:
			self.on_add_row()

	def _refresh_filter_status(self):
		pass
