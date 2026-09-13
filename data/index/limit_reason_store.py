#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read-only access to prebuilt涨跌停原因索引."""

from __future__ import annotations

import json
import os
import re
from typing import Any

from RegimeFramework.datautils.dataloaders.data_process.constants import (
	DIETINGBAN_REASON_INDEX_PATH,
	ZHANGTING_REASON_INDEX_PATH,
	_normalize_stock_code,
)


_REASON_SPLIT_RE = re.compile(r"\s*(?:\+|；|;|\|\|)\s*")


class LimitReasonStore:
	"""Load prebuilt limit-reason indexes on demand with mtime caching."""

	def __init__(self, *, up_path: str | None = None, down_path: str | None = None):
		self.up_path = up_path or ZHANGTING_REASON_INDEX_PATH
		self.down_path = down_path or DIETINGBAN_REASON_INDEX_PATH
		self._cache: dict[str, dict[str, Any]] = {
			"up": {"path": self.up_path, "mtime": None, "data": {}},
			"down": {"path": self.down_path, "mtime": None, "data": {}},
		}

	def get_reason(self, code: str, trade_date: object, direction: str) -> dict[str, object] | None:
		kind = self._normalize_direction(direction)
		date_key = self._normalize_date_key(trade_date)
		code_key = _normalize_stock_code(str(code or ""))
		if not date_key or not code_key:
			return None

		day_map = self._load(kind).get(date_key)
		if not isinstance(day_map, dict):
			return None

		payload = day_map.get(code_key)
		if payload is None:
			return None
		return self._normalize_payload(payload)

	def _load(self, kind: str) -> dict[str, dict[str, dict[str, object]]]:
		entry = self._cache[kind]
		path = entry["path"]
		if not path or not os.path.exists(path):
			entry["mtime"] = None
			entry["data"] = {}
			return entry["data"]

		mtime = os.path.getmtime(path)
		if entry["mtime"] == mtime:
			return entry["data"]

		try:
			with open(path, "r", encoding="utf-8") as f:
				raw = json.load(f)
		except Exception:
			entry["mtime"] = mtime
			entry["data"] = {}
			return entry["data"]

		normalized: dict[str, dict[str, dict[str, object]]] = {}
		if isinstance(raw, dict):
			for raw_date, raw_day_map in raw.items():
				date_key = self._normalize_date_key(raw_date)
				if not date_key:
					continue
				day_map: dict[str, dict[str, object]] = {}
				if isinstance(raw_day_map, dict):
					for raw_code, raw_payload in raw_day_map.items():
						code_key = _normalize_stock_code(str(raw_code or ""))
						if not code_key:
							continue
						day_map[code_key] = self._normalize_payload(raw_payload)
				normalized[date_key] = day_map

		entry["mtime"] = mtime
		entry["data"] = normalized
		return entry["data"]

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

	@classmethod
	def _normalize_payload(cls, payload: object) -> dict[str, object]:
		if isinstance(payload, dict):
			reason_text = str(payload.get("reason_text", "") or "").strip()
			raw_tags = payload.get("reason_tags", [])
			if isinstance(raw_tags, list):
				reason_tags = [str(tag).strip() for tag in raw_tags if str(tag).strip()]
			else:
				reason_tags = cls._split_reason_tags(reason_text)
		else:
			reason_text = str(payload or "").strip()
			reason_tags = cls._split_reason_tags(reason_text)
		if reason_text.lower() == "nan":
			reason_text = ""
		return {
			"reason_text": reason_text,
			"reason_tags": reason_tags,
		}

	@staticmethod
	def _split_reason_tags(reason_text: str) -> list[str]:
		text = str(reason_text or "").strip()
		if not text:
			return []
		return [part.strip() for part in _REASON_SPLIT_RE.split(text) if part.strip()]
