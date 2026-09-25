#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Persistent store for live trading predictions per model version.

Each model version's latest prediction snapshot is stored in a JSON file,
keyed by stock code.  The store also tracks which dataset date the
predictions correspond to so incremental updates can detect staleness.
"""

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import orjson                      # 大记录加载/写入加速（276MB 加载 ~4.3s → ~1s）
except ImportError:                    # 可选依赖：缺失时回退标准库
    orjson = None

from env_setting import ROOT
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live_store")

LIVE_STORE_DIR = Path(ROOT) / "Lushan" / ".user_data"
LIVE_STORE_FILE = LIVE_STORE_DIR / "live_trading.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class LiveTradingStore:
    """JSON-backed store for live trading predictions.

    Top-level structure::

        {
          "<model_key>": {
            "meta": {
              "dataset_latest_date": "2026-07-29",
              "updated_at": "...",
              "stock_count": 5183
            },
            "stocks": {
              "sh.600000": {
                "name": "浦发银行",
                "position": 0,          # 0=空仓, 1=持仓
                "terminal_return": 0.05, # PPO terminal return
                "nav": 1.05,
                "trade_count": 3,
                "last_trade_return": 0.02,
                "last_action": "observe",
                "last_action_probs": {"buy": 0.1, "sell": 0.1, "hold": 0.3, "observe": 0.5},
                "last_step_return": 0.001
              }
            }
          }
        }
    """

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or LIVE_STORE_FILE)
        self.data: Dict[str, Any] = self._load()

    # ---- IO ----
    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            raw = self.path.read_bytes()
        except Exception:
            return {}
        try:
            data = orjson.loads(raw) if orjson is not None else json.loads(raw.decode("utf-8"))
        except Exception:
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                return {}
        return data if isinstance(data, dict) else {}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if orjson is not None:
            data = orjson.dumps(self.data, option=orjson.OPT_INDENT_2)
        else:
            data = json.dumps(self.data, ensure_ascii=False, indent=2).encode("utf-8")
        self.path.write_bytes(data)

    # ---- Query ----
    def model_keys(self) -> List[str]:
        return sorted(self.data.keys())

    def has_model(self, model_key: str) -> bool:
        return model_key in self.data

    def dataset_latest_date(self, model_key: str) -> Optional[str]:
        entry = self.data.get(model_key)
        if not entry:
            return None
        return entry.get("meta", {}).get("dataset_latest_date")

    def model_meta(self, model_key: str) -> dict:
        """模型桶 meta（含 mode/portfolio 等扩展字段）。"""
        entry = self.data.get(model_key)
        return dict(entry.get("meta") or {}) if entry else {}

    def stock_records(self, model_key: str) -> Dict[str, dict]:
        entry = self.data.get(model_key)
        if not entry:
            return {}
        return entry.get("stocks", {})

    def stock_count(self, model_key: str) -> int:
        return len(self.stock_records(model_key))

    def carry_states_for_codes(self, model_key: str, codes: List[str]) -> List[Optional[dict]]:
        """Return carry_state list aligned to *codes*.  Missing stocks → None."""
        stocks = self.stock_records(model_key)
        return [stocks.get(code, {}).get("carry_state") for code in codes]

    # ---- Update ----
    def update_model(
        self,
        model_key: str,
        dataset_latest_date: str,
        stock_records: Dict[str, dict],
        seq_len: int = 0,
        extra_meta: Optional[dict] = None,
    ):
        """Replace all stock records for *model_key*（extra_meta 合并进 meta）。"""
        meta = {
            "dataset_latest_date": dataset_latest_date,
            "updated_at": _now_iso(),
            "stock_count": len(stock_records),
            "seq_len": seq_len,
        }
        if extra_meta:
            meta.update(extra_meta)
        self.data[model_key] = {
            "meta": meta,
            "stocks": stock_records,
        }
        self.save()
        logger.info(
            "live store updated: model=%s date=%s stocks=%d",
            model_key, dataset_latest_date, len(stock_records),
        )

    # ---- Clear ----
    def clear_model(self, model_key: str) -> bool:
        """删除单个模型版本桶（<series>:<ckpt>）并落盘；不存在返回 False。"""
        if model_key not in self.data:
            return False
        self.data.pop(model_key, None)
        self.save()
        logger.info("live store cleared: model=%s", model_key)
        return True

    def clear_series(self, series: str) -> int:
        """删除某系列全部版本桶（<series>:*）并落盘；返回删除的桶数。"""
        keys = [k for k in self.data if str(k).partition(":")[0] == series]
        for k in keys:
            self.data.pop(k, None)
        if keys:
            self.save()
            logger.info("live store cleared: series=%s buckets=%d", series, len(keys))
        return len(keys)

    def has_series(self, series: str) -> bool:
        return any(str(k).partition(":")[0] == series for k in self.data)
