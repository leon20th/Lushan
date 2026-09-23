#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only access to 开盘啦涨停事件索引 (AshareData kpl_events.parquet)。

数据源: AshareData/dataset/built_data/kpl_events.parquet —
scrap_kaipanla.py（开盘啦题材榜）→ build_kpl_features() 增量构建。
提供每只股票最近一次「可分类」涨停（剔除 zscode=0「其他」）。
按 mtime 缓存，parquet 重建后自动重载。
"""

from __future__ import annotations

import os
from typing import Any

import pandas as pd

from AshareData.paths import BUILT_DATA_DIR

KPL_EVENTS_PARQUET = f"{BUILT_DATA_DIR}/kpl_events.parquet"

_EMPTY_TOKENS = {"", "无", "nan", "None"}


class KplHitStore:
	"""每只股票最近一次可分类涨停。

	latest_hits() → {6位代码: {date, zs_name, segment, board_txt, boards}}。
	zs_name 为开盘啦题材名（历史数据偶有多题材逗号串，取首个）；
	segment 为细分（"无" 归一为空串）。
	"""

	def __init__(self, *, parquet_path: str | None = None):
		self.parquet_path = parquet_path or KPL_EVENTS_PARQUET
		self._mtime: float | None = None
		self._hits: dict[str, dict[str, Any]] = {}

	def latest_hits(self) -> dict[str, dict[str, Any]]:
		self._load()
		return self._hits

	def _load(self):
		if not os.path.exists(self.parquet_path):
			self._mtime = None
			self._hits = {}
			return
		mtime = os.path.getmtime(self.parquet_path)
		if self._mtime == mtime:
			return
		self._mtime = mtime
		try:
			df = pd.read_parquet(self.parquet_path, columns=[
				"date", "code", "zscode", "zs_name", "segment", "board_txt", "boards"])
		except Exception:
			self._hits = {}
			return
		df = df[(df["zscode"].astype(str) != "0")
				& df["zs_name"].notna()
				& ~df["zs_name"].isin(["其他", ""])]
		df = df.sort_values("date")  # 后出现者覆盖 = 最近一次
		hits: dict[str, dict[str, Any]] = {}
		for d, c, zs, seg, bt, bd in zip(df["date"], df["code"], df["zs_name"],
										 df["segment"], df["board_txt"], df["boards"]):
			code = str(c).strip().split(".")[-1].zfill(6)
			segment = str(seg).strip()
			board_txt = str(bt).strip()
			hits[code] = {
				"date": str(d),
				"zs_name": str(zs).split(",")[0].strip(),
				"segment": "" if segment in _EMPTY_TOKENS else segment,
				"board_txt": "" if board_txt in _EMPTY_TOKENS else board_txt,
				"boards": int(bd),
			}
		self._hits = hits
