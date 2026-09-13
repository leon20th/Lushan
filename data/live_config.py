#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘页内置默认配置（对用户默认不可见）。

- DEFAULT_VISIBLE_SERIES：实盘页「系列」下拉**默认只显示这些系列**；
  其余注册模型默认隐藏，需在「详细配置」面板里手动勾选后才出现。
- BUILTIN_PROFILES：每个系列的**内置实盘口径**（默认不展示、不可见）：
    g6c64   = 组合口径（共享现金池 + N 名额 + 双边费用，与评估口径一致）
    g10v18b = 无费口径（每票独立账户、不扣费，信号视图）
- 用户在「详细配置」里的改动持久化到 .user_data/live_config.json（覆盖内置默认）。

口径 mode 语义：
    perstock  — 每票独立账户逐日回放（LoaderPPO.rollout；无共享资金池、无费用）
    portfolio — 组合模拟（run_eval_portfolio 同一账本：N 名额 + 共享现金池 + 双边费用）
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from env_setting import ROOT

LIVE_CONFIG_FILE = (
    Path(ROOT) / "Lushan" / ".user_data" / "live_config.json"
)

# 默认可见系列（其余隐藏；详细配置面板可修改）
DEFAULT_VISIBLE_SERIES: List[str] = ["g6c64", "g10v18b"]

# 内置实盘口径（用户不可见；详细配置里可覆盖）
BUILTIN_PROFILES: Dict[str, dict] = {
    "g6c64": {
        "mode": "portfolio", "n_slots": 8,
        "fee_buy_bps": 2.5, "fee_sell_bps": 12.5,
        "sizing_mode": "cash_over_rem",
    },
    "g10v18b": {
        "mode": "perstock", "fee_buy_bps": 0.0, "fee_sell_bps": 0.0,
    },
}

DEFAULT_PROFILE: dict = {"mode": "perstock", "fee_buy_bps": 0.0, "fee_sell_bps": 0.0}

VALID_MODES = ("perstock", "portfolio")
_PROFILE_KEYS = ("mode", "n_slots", "fee_buy_bps", "fee_sell_bps", "sizing_mode")


def default_profile(series: str) -> dict:
    """内置默认口径（g6c64=组合 / g10v18b=无费；其他系列=无费 perstock）。"""
    base = dict(DEFAULT_PROFILE)
    base.update(BUILTIN_PROFILES.get(str(series).partition(":")[0], {}))
    return base


class LiveConfigStore:
    """实盘配置：默认值来自本模块（用户不可见），用户修改后持久化。"""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path or LIVE_CONFIG_FILE)
        self.data: Dict[str, Any] = self._load()

    # ---- IO ----
    def _load(self) -> dict:
        if not self.path.exists():
            return {}
        try:
            with self.path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)

    # ---- 可见系列 ----
    def visible_series(self) -> List[str]:
        raw = self.data.get("visible_series")
        if raw is None:
            return list(DEFAULT_VISIBLE_SERIES)
        return [str(s) for s in raw]

    def set_visible_series(self, series: List[str]):
        self.data["visible_series"] = [str(s) for s in series]

    # ---- 实盘口径 ----
    def profile(self, series: str) -> dict:
        short = str(series).partition(":")[0]
        prof = default_profile(short)
        override = (self.data.get("profiles") or {}).get(short)
        if isinstance(override, dict):
            prof.update({k: v for k, v in override.items() if k in _PROFILE_KEYS})
        if prof.get("mode") not in VALID_MODES:
            prof["mode"] = "perstock"
        return prof

    def set_profile(self, series: str, profile: dict):
        """写覆盖；与内置默认相同则删除覆盖（保持隐藏默认语义）。不落盘，调用方 save()。"""
        short = str(series).partition(":")[0]
        cur = self.profile(short)
        for k in _PROFILE_KEYS:
            if k in profile:
                cur[k] = profile[k]
        profiles = self.data.setdefault("profiles", {})
        if cur == default_profile(short):
            profiles.pop(short, None)
        else:
            profiles[short] = cur

    def reset_profile(self, series: str):
        """恢复内置默认。不落盘，调用方 save()。"""
        self.data.setdefault("profiles", {}).pop(str(series).partition(":")[0], None)
