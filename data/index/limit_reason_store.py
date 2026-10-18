#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only access to 涨跌停原因索引 (AshareData updown_limit.parquet)。

数据源: AshareData/dataset/built_data/updown_limit.parquet —
由 build_updown_limit_feature() 从 scrap_data/{zhangtingban,dietingban}/*.xlsx 增量构建
(run.sh → build_all_feature.py 的一环)，列含 date/code/is_limit_up/reason。
按 mtime 缓存，parquet 重建后自动重载。
"""

from __future__ import annotations

import os
import re
import threading
from typing import Any

import pandas as pd

from AshareData.paths import BUILT_DATA_DIR


UPDOWN_PARQUET = f"{BUILT_DATA_DIR}/misc/updown_limit.parquet"

_REASON_SPLIT_RE = re.compile(r"\s*(?:\+|；|;|\|\|)\s*")

_LOAD_LOCK = threading.RLock()   # 后台预热与前台首用串行化


def _serialized(fn):
	def wrapper(*args, **kwargs):
		with _LOAD_LOCK:
			return fn(*args, **kwargs)
	return wrapper


class LimitReasonStore:
	"""Load prebuilt limit-reason data on demand with mtime caching."""

	def __init__(self, *, parquet_path: str | None = None):
		self.parquet_path = parquet_path or UPDOWN_PARQUET
		self._mtime: float | None = None
		# direction -> date_key -> code -> payload
		self._data: dict[str, dict[str, dict[str, Any]]] = {"up": {}, "down": {}}

	def get_reason(self, code: str, trade_date: object, direction: str) -> dict[str, object] | None:
		kind = self._normalize_direction(direction)
		date_key = self._normalize_date_key(trade_date)
		code_key = self._normalize_code(str(code or ""))
		if not date_key or not code_key:
			return None
		return self._load().get(kind, {}).get(date_key, {}).get(code_key)

	def codes_by_date(self, direction: str, date_key: str) -> set[str]:
		"""全部在 date_key (YYYYMMDD) 涨/跌停的股票代码（6位）。"""
		kind = self._normalize_direction(direction)
		return set(self._load().get(kind, {}).get(self._normalize_date_key(date_key), {}))

	def latest_date(self, direction: str) -> str:
		kind = self._normalize_direction(direction)
		dates = self._load().get(kind, {})
		return max(dates) if dates else ""

	def latest_hits(self, direction: str) -> dict[str, tuple[str, dict[str, object]]]:
		"""每只股票最后一次涨/跌停: {code: (date_key, payload)}。"""
		kind = self._normalize_direction(direction)
		data = self._load().get(kind, {})
		out: dict[str, tuple[str, dict[str, object]]] = {}
		for date_key in sorted(data):
			for code, payload in data[date_key].items():
				out[code] = (date_key, payload)
		return out

	def warm(self):
		"""后台预热：触发一次完整加载（幂等；按 mtime 缓存）。"""
		self._load()

	@_serialized
	def _load(self) -> dict[str, dict[str, dict[str, Any]]]:
		if not os.path.exists(self.parquet_path):
			self._mtime = None
			self._data = {"up": {}, "down": {}}
			return self._data

		mtime = os.path.getmtime(self.parquet_path)
		if self._mtime == mtime:
			return self._data

		try:
			df = pd.read_parquet(self.parquet_path,
			                     columns=["date", "code", "is_limit_up", "reason"])
		except Exception:
			self._mtime = mtime
			return self._data

		data: dict[str, dict[str, dict[str, Any]]] = {"up": {}, "down": {}}
		for d, c, up, r in zip(df["date"], df["code"], df["is_limit_up"], df["reason"]):
			date_key = self._normalize_date_key(d)
			code_key = self._normalize_code(c)
			if not date_key or not code_key:
				continue
			kind = "up" if int(up) == 1 else "down"
			data[kind].setdefault(date_key, {})[code_key] = self._normalize_payload(r)

		self._mtime = mtime
		self._data = data
		return self._data

	@staticmethod
	def _normalize_direction(direction: str) -> str:
		text = str(direction or "").strip().lower()
		if text in {"up", "uplimit", "zt", "涨停"}:
			return "up"
		if text in {"down", "downlimit", "dt", "跌停"}:
			return "down"
		raise ValueError(f"unsupported limit direction: {direction}")

	@staticmethod
	def _normalize_date_key(value: object) -> str:
		if value is None:
			return ""
		if hasattr(value, "strftime"):
			try:
				return value.strftime("%Y%m%d")
			except Exception:
				pass
		text = str(value).strip()
		if not text:
			return ""
		digits = "".join(ch for ch in text if ch.isdigit())
		return digits[:8] if len(digits) >= 8 else ""

	@staticmethod
	def _normalize_code(raw: str) -> str:
		code = str(raw).strip()
		if "." in code:
			code = code.split(".")[-1]
		if code.isdigit():
			code = code.zfill(6)
		return code

	@staticmethod
	def _normalize_payload(reason: object) -> dict[str, object]:
		reason_text = str(reason or "").strip()
		if reason_text.lower() == "nan":
			reason_text = ""
		return {
			"reason_text": reason_text,
			"reason_tags": LimitReasonStore._split_reason_tags(reason_text),
		}

	@staticmethod
	def _split_reason_tags(reason_text: str) -> list[str]:
		text = str(reason_text or "").strip()
		if not text:
			return []
		return [part.strip() for part in _REASON_SPLIT_RE.split(text) if part.strip()]
