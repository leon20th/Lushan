#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JSON-backed store for user-defined stock watchlists (自选分类)."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import List, Optional

from AshareData.utils.exchanges_utils.stock_utils import extract_bare_stock_code
from env_setting import ROOT
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.watchlist_store")

WATCHLIST_FILE = (
    Path(ROOT) / "Lushan"
    / ".user_data" / "watchlists.json"
)


def _unique_codes(codes, existing=()):
    seen = {extract_bare_stock_code(c) for c in existing}
    for code in codes:
        key = extract_bare_stock_code(code)
        if key and key not in seen:
            seen.add(key)
            yield code.strip()


class WatchlistStore:
    """Persists named lists of stock codes.

    Schema::

        {
          "watchlists": [
            {"id": "wl_xxx", "name": "自选1", "codes": ["sh.600000", "sz.000001"]}
          ]
        }
    """

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or WATCHLIST_FILE)
        self.data: dict = self._load()

    # ---- IO ----
    def _load(self) -> dict:
        if not self.path.exists():
            return {"watchlists": []}
        try:
            with self.path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data.get("watchlists"), list):
                data["watchlists"] = []
            return data
        except Exception:
            return {"watchlists": []}

    def reload(self):
        self.data = self._load()

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    # ---- Query ----
    def list_all(self) -> List[dict]:
        """Return all watchlists as [{"id", "name", "codes"}, ...]."""
        return list(self.data.get("watchlists", []))

    def get(self, wl_id: str) -> Optional[dict]:
        for wl in self.data.get("watchlists", []):
            if wl.get("id") == wl_id:
                return wl
        return None

    # ---- Mutate ----
    def create(self, name: str, codes: Optional[List[str]] = None) -> dict:
        """Create a new watchlist.  Returns the new entry."""
        wl = {
            "id": f"wl_{uuid.uuid4().hex[:8]}",
            "name": name.strip(),
            "codes": list(_unique_codes(codes or [])),
        }
        self.data.setdefault("watchlists", []).append(wl)
        self.save()
        logger.info("watchlist created: %s (%d codes)", wl["name"], len(wl["codes"]))
        return dict(wl)

    def rename(self, wl_id: str, new_name: str):
        wl = self.get(wl_id)
        if wl:
            wl["name"] = new_name.strip()
            self.save()

    def delete(self, wl_id: str):
        before = len(self.data.get("watchlists", []))
        self.data["watchlists"] = [
            w for w in self.data.get("watchlists", []) if w.get("id") != wl_id
        ]
        if len(self.data["watchlists"]) < before:
            self.save()
            logger.info("watchlist deleted: %s", wl_id)

    def set_codes(self, wl_id: str, codes: List[str]):
        """Replace all codes in a watchlist."""
        wl = self.get(wl_id)
        if wl:
            wl["codes"] = list(_unique_codes(codes))
            self.save()

    def add_codes(self, wl_id: str, codes: List[str]) -> int:
        """Return the number of new stocks, preserving input order."""
        wl = self.get(wl_id)
        if not wl:
            return 0
        new_codes = list(_unique_codes(codes, wl.get("codes", [])))
        if new_codes:
            wl.setdefault("codes", []).extend(new_codes)
            self.save()
        return len(new_codes)

    def remove_codes(self, wl_id: str, codes: List[str]):
        """Remove specific codes from a watchlist."""
        wl = self.get(wl_id)
        if wl:
            remove_set = {extract_bare_stock_code(c) for c in codes}
            wl["codes"] = [c for c in wl.get("codes", []) if extract_bare_stock_code(c) not in remove_set]
            self.save()
