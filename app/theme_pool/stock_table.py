#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""个股小表（实盘列表风格）：自绘 ThemedCanvas 表头+行，滚动，换主题自动重绘。

行 dict 键：code / name / state（状态文本）/ boards（连板文本）/ mark（标记文本，
如 新加入/★龙头）。
"""
import tkinter as tk

import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, ThemedCanvas, get_current_colors
from Lushan.ui.helpers import bind_wheel, wheel_units

COLS = [("代码", "code", 104, "w"), ("名称", "name", 136, "w"),
		("状态", "state", 92, "w"), ("板", "boards", 56, "e"),
		("标记", "mark", 180, "w")]
ROW_H = 32


class StockTable:
	"""左侧对齐列的个股列表（实盘表观感：表头 + 斑马行）。"""

	def __init__(self, parent, on_double_click=None):
		self.on_double_click = on_double_click
		self.canvas = ThemedCanvas(parent, theme_key="CARD_BG", highlightthickness=0,
								  height=260)   # 自带高度请求：父容器才能分到空间
		self.scroll = ctk.CTkScrollbar(parent, orientation="vertical",
									   command=self.canvas.yview)
		self.canvas.configure(yscrollcommand=self.scroll.set)
		self.canvas.pack(side="left", fill="both", expand=True)
		self.scroll.pack(side="right", fill="y")
		bind_wheel(self.canvas, self._on_wheel)
		self.canvas.bind("<Double-1>", self._on_double)
		self.rows = []

	def _on_double(self, event):
		"""双击行 → 回调 on_double_click(code)（进详情页）。"""
		if not self.on_double_click:
			return
		idx = int((self.canvas.canvasy(event.y) - ROW_H) // ROW_H)
		if 0 <= idx < len(self.rows):
			self.on_double_click(str(self.rows[idx].get("code", "")))

	def _on_wheel(self, event, horizontal: bool = False):
		if not horizontal:
			self.canvas.yview_scroll(wheel_units(event), "units")

	def set_rows(self, rows):
		self.rows = list(rows)
		self.redraw()

	def redraw(self):
		cv = self.canvas
		cv.delete("all")
		tc = get_current_colors()
		total_w = sum(w for _, _, w, _ in COLS) + 24
		# 表头
		x = 12
		for title, _, w, _ in COLS:
			cv.create_text(x, ROW_H // 2 + 2, anchor="w", text=title,
						   fill=tc.get("MUTED", "#888"), font=(FONT_FAMILY, 13, "bold"))
			x += w
		cv.create_line(0, ROW_H, total_w, ROW_H, fill=tc.get("BORDER_SOFT", "#444"))
		# 行（斑马纹）
		y = ROW_H
		for i, row in enumerate(self.rows):
			y0, y1 = y, y + ROW_H
			if i % 2 == 1:
				cv.create_rectangle(0, y0, total_w, y1,
									fill=tc.get("CARD_ALT_BG", "#222"), outline="")
			x = 12
			for (_title, key, w, anchor) in COLS:
				cv.create_text(x if anchor == "w" else x + w - 6, (y0 + y1) // 2 + 1,
							   anchor=anchor, text=str(row.get(key, "")),
							   fill=tc.get("TEXT", "#ddd"), font=(FONT_FAMILY, 14))
				x += w
			y = y1
		cv.configure(scrollregion=(0, 0, total_w, max(y, 1)))
