#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘详情-涨跌停原因表：最近 3 次涨跌停事件倒序，每日文字为整体去重后逐条成行。

data = AshareData 特征 limit_events.parquet（原因分解 + 天级去重键 day_key，见
AshareData/datautils/dataloaders/feature_build/limit_events.py）；
本模块**只读不加工**，仅做合并排布与渲染。无事件的股票整块自动隐藏。
"""
import os

import pandas as pd
import customtkinter as ctk
from tkinter import LEFT, X, Y

from AshareData.paths import BUILT_DATA_DIR
from Lushan.ui.theme import CTkColors, FONT_FAMILY

_PARQUET = f"{BUILT_DATA_DIR}/misc/limit_events.parquet"
TOP_N = 3          # 展示最近 N 次涨跌停事件（倒序）
FS_TITLE = 21      # 面板标题
FS_HEAD = 18       # 表头
FS_DATE = 18       # 日期列
FS_ROW_TITLE = 19  # 原因列
FS_ROW_DESC = 19   # 说明列
COL_DATE_W = 210
COL_TITLE_W = 150
DESC_WRAP = 760

_cache: dict = {}


def _as_list(v) -> list:
	"""parquet 列表列（numpy array / None）→ python str 列表。"""
	return [] if v is None else [str(x) for x in v]


def load_limit_events(code: str) -> list:
	"""该股全部涨跌停事件（新→旧）：直读特征表，零加工；按 parquet mtime 缓存。"""
	code = str(code).split(".")[-1].zfill(6)
	mt = os.path.getmtime(_PARQUET)
	if _cache.get("__mt__") != mt:
		_cache.clear()
		_cache["__mt__"] = mt
	if code in _cache:
		return _cache[code]
	df = pd.read_parquet(_PARQUET, filters=[("code", "=", code)])
	events = [dict(
		date=str(r.date),
		direction=str(r.direction),
		day_key=str(r.day_key),
		reason_titles=_as_list(r.reason_titles),
		reason_descs=_as_list(r.reason_descs),
	) for r in df.sort_values("date", ascending=False).itertuples()]
	_cache[code] = events
	return events


class LimitReasonPanel:
	"""K 线下方涨跌停原因表：最近 TOP_N 次事件倒序，每日文字整体去重后逐条成行。"""

	def __init__(self, parent):
		self.parent = parent
		self.events: list = []
		self._row_frames: list = []   # [(日期文本列表, 行frame, 常态底色)]
		self.frame = ctk.CTkFrame(
			parent, fg_color=CTkColors.CHART_WRAP_BG,
			border_width=1, border_color=CTkColors.BORDER_SOFT)
		ctk.CTkLabel(
			self.frame, text=f"涨跌停原因（最近 {TOP_N} 次）",
			fg_color=CTkColors.CHART_WRAP_BG, text_color=CTkColors.TEXT,
			font=(FONT_FAMILY, FS_TITLE, "bold")).pack(anchor="w", padx=12, pady=(10, 6))
		self._table = ctk.CTkFrame(
			self.frame, fg_color=CTkColors.CARD_BG, corner_radius=10,
			border_width=1, border_color=CTkColors.BORDER_SOFT)
		self._table.pack(fill=X, padx=12, pady=(0, 10))

	# ==================== 数据入口 ====================
	def set_events(self, events: list):
		"""设事件（新→旧）；空列表整块隐藏。"""
		self.events = events or []
		if not self.events:
			self.frame.pack_forget()
			return
		if not self.frame.winfo_ismapped():
			self.frame.pack(fill=X, pady=(0, 6))
		self._render()

	def show_date(self, date_key):
		"""K 线涨跌停标记联动：高亮该日所属的合并行。"""
		d = str(date_key).replace("-", "")
		for dates, row, bg in self._row_frames:
			hit = any(d in x.replace("-", "") for x in dates)
			row.configure(fg_color=CTkColors.BTN_NEUTRAL_HOVER if hit else bg)

	# ==================== 渲染 ====================
	def _render(self):
		for w in self._table.winfo_children():
			w.destroy()
		self._row_frames = []
		# 最近 TOP_N 次事件（倒序）：每天全部文字为整体去重（day_key）→ 同文多日
		# 合并、日期堆叠在单元首行；去重后天内条目逐条成行。
		units: dict = {}
		for ev in self.events[:TOP_N]:
			d = (f"{ev['date'][:4]}-{ev['date'][4:6]}-{ev['date'][6:]} "
				 f"{'涨停' if ev['direction'] == 'up' else '跌停'}")
			if ev["day_key"] in units:
				units[ev["day_key"]]["dates"].append(d)
			else:
				units[ev["day_key"]] = dict(
					dates=[d], titles=ev["reason_titles"], descs=ev["reason_descs"])

		head = ctk.CTkFrame(self._table, fg_color=CTkColors.CARD_ALT_BG)
		head.pack(fill=X)
		for text, cw in (("日期", COL_DATE_W), ("原因", COL_TITLE_W)):
			ctk.CTkLabel(
				head, text=text, width=cw, anchor="w",
				fg_color="transparent", text_color=CTkColors.MUTED,
				font=(FONT_FAMILY, FS_HEAD, "bold")).pack(
					side=LEFT, fill=Y, padx=(14, 6), pady=8)
		ctk.CTkLabel(
			head, text="说明", anchor="w",
			fg_color="transparent", text_color=CTkColors.MUTED,
			font=(FONT_FAMILY, FS_HEAD, "bold")).pack(
				side=LEFT, fill=X, expand=True, padx=(0, 14), pady=8)

		for unit in units.values():
			for j, (title, desc) in enumerate(zip(unit["titles"], unit["descs"])):
				bg = CTkColors.CARD_BG if len(self._row_frames) % 2 == 0 else CTkColors.CARD_ALT_BG
				row = ctk.CTkFrame(self._table, fg_color=bg)
				row.pack(fill=X)
				self._row_frames.append((unit["dates"], row, bg))
				ctk.CTkLabel(
					row, text="\n".join(unit["dates"]) if j == 0 else "",
					width=COL_DATE_W, anchor="w",
					justify="left", fg_color="transparent", text_color=CTkColors.MUTED,
					font=(FONT_FAMILY, FS_DATE)).pack(side=LEFT, fill=Y, padx=(14, 6), pady=10)
				ctk.CTkLabel(
					row, text=title, width=COL_TITLE_W, anchor="w",
					fg_color="transparent", text_color=CTkColors.ACCENT_TEXT,
					font=(FONT_FAMILY, FS_ROW_TITLE, "bold")).pack(
						side=LEFT, fill=Y, padx=(6, 6), pady=10)
				ctk.CTkLabel(
					row, text=desc, anchor="w", justify="left", wraplength=DESC_WRAP,
					fg_color="transparent", text_color=CTkColors.TEXT,
					font=(FONT_FAMILY, FS_ROW_DESC)).pack(
						side=LEFT, fill=X, expand=True, padx=(0, 14), pady=10)
