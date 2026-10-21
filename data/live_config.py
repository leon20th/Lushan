#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘页内置默认配置（对用户默认不可见）。

- DEFAULT_VISIBLE_SERIES：实盘页「系列」下拉**默认只显示这些系列**；
  其余注册模型默认隐藏，需在「详细配置」面板里手动勾选后才出现。
- last_model：实盘页**最近一次选择的系列:版本**（刷新/切换/重开后默认恢复）。
- BUILTIN_PROFILES：每个系列的**内置实盘口径**（默认不展示、不可见）：
    g13dual10f = 单票资金 + 双边费用（与训练口径一致）；
    g14dualh60_plp2（PL v2）= 资金池 N8 + 双边费用（镜像训练口径）；
    g13dual10f_armA_all = 资金池 N8 + 双边费用（与十档评估口径一致）；
    其余系列走 DEFAULT_PROFILE（无费 perstock 信号视图）。
- 用户在「详细配置」里的改动持久化到 .user_data/live_config.json（覆盖内置默认）。

口径 mode 语义：
    perstock  — 单票资金：每票独立账户逐日回放（LoaderPPO.rollout；无共享资金池/名额，
                可选双边费用：每笔交易按费率扣减该票净值）
    portfolio — 资金池：组合模拟（run_eval_portfolio 同一账本：N 名额 + 共享现金池 + 双边费用）
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from env_setting import ROOT

LIVE_CONFIG_FILE = (
    Path(ROOT) / "Lushan" / ".user_data" / "live_config.json"
)

# 默认可见系列（其余隐藏；详细配置面板可修改）
DEFAULT_VISIBLE_SERIES: List[str] = ["g13dual10f", "g14dualh60_plp2", "g13dual10f_armA_all", "g13dual10f_armA_heads_e6"]

# 内置实盘口径（用户不可见；详细配置里可覆盖）
# g13（v18b 带摩擦，训练无名额）= 单票资金双边费（与 params.json 训练口径一致）。
# g14dualh60_plp2（PL v2：名额采样 pl_select + 摩擦训练）= 资金池 N8 双边费（镜像 params.json）。
BUILTIN_PROFILES: Dict[str, dict] = {
    "g13dual10f": {
        "mode": "perstock", "fee_buy_bps": 2.5, "fee_sell_bps": 12.5,
    },
    "g14dualh60_plp2": {
        "mode": "portfolio", "n_slots": 8,
        "fee_buy_bps": 2.5, "fee_sell_bps": 12.5,
        "sizing_mode": "cash_over_rem",
    },
    # g13dual10f_armA_all（armA 编码器 + 全参微调）= 资金池 N8 双边费（与十档评估口径一致）。
    "g13dual10f_armA_all": {
        "mode": "portfolio", "n_slots": 8,
        "fee_buy_bps": 2.5, "fee_sell_bps": 12.5,
        "sizing_mode": "cash_over_rem",
    },
    # g13dual10f_armA_heads_e6（E1 配方 H=6 极端回合实验，2026-09-24）= 资金池 N8 双边费
    # （镜像 e6 的 93 步评估口径，实盘行为可与 E 系对照数字直接互看）。
    "g13dual10f_armA_heads_e6": {
        "mode": "portfolio", "n_slots": 8,
        "fee_buy_bps": 2.5, "fee_sell_bps": 12.5,
        "sizing_mode": "cash_over_rem",
    },
}

DEFAULT_PROFILE: dict = {"mode": "perstock", "fee_buy_bps": 0.0, "fee_sell_bps": 0.0}

VALID_MODES = ("perstock", "portfolio")
_PROFILE_KEYS = ("mode", "n_slots", "fee_buy_bps", "fee_sell_bps", "sizing_mode")


def default_profile(series: str) -> dict:
    """内置默认口径（g13dual10f=单票资金双边费；g14dualh60_plp2=资金池 N8 双边费；其他=无费 perstock）。"""
    base = dict(DEFAULT_PROFILE)
    base.update(BUILTIN_PROFILES.get(str(series).partition(":")[0], {}))
    return base


def training_profile(series: str) -> Optional[dict]:
    """系列模型目录 params.json（训练配置）→ 实盘口径；模型缺失/无 params 时返回 None。

    规则：port_select_slots 非空 ⇒ 资金池（N=首个名额），否则单票资金；
    费用取 params 的 fee_buy_bps/fee_sell_bps（缺省 0）；sizing_mode 原样带出。
    """
    short = str(series).partition(":")[0]
    try:
        from PPOFramework.kline_model.predict_registry import (  # noqa: E501
            resolve_ppo_spec)
        model_dir = Path(resolve_ppo_spec(f"{short}:best")["model_dir"])
        params = json.loads((model_dir / "params.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    # 与 runner.py 同一解析：逗号分隔名额列表，首个 N 生效；格式非法直接抛，不静默降级。
    slots = [int(x) for x in str(params.get("port_select_slots") or "").split(",") if x.strip()]
    if slots:
        return {"mode": "portfolio", "n_slots": slots[0],
                "fee_buy_bps": float(params.get("fee_buy_bps") or 0.0),
                "fee_sell_bps": float(params.get("fee_sell_bps") or 0.0),
                "sizing_mode": str(params.get("sizing_mode") or "cash_over_rem")}
    return {"mode": "perstock",
            "fee_buy_bps": float(params.get("fee_buy_bps") or 0.0),
            "fee_sell_bps": float(params.get("fee_sell_bps") or 0.0)}


def _effective_default(series: str) -> dict:
    """系列默认口径：内置表优先；无内置的系列跟随模型训练配置（params.json）。

    否则新实验臂（如 pr-dm-s0）在详细配置里会显示 0 费用，且实盘真的按 0 费记账——
    与「默认跟模型配置」的口径不一致。
    """
    short = str(series).partition(":")[0]
    if short in BUILTIN_PROFILES:
        return default_profile(short)
    return training_profile(short) or default_profile(short)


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
    def visible_series(self, source: str = "全部") -> List[str]:
        """当前来源下实盘页可见的系列（两个来源各存各的，互不影响）。

        source=「基线」读 visible_series_baseline；旧配置没有这个键时回落到
        共用的 visible_series（升级后两边先保持同一份，用户可再分开勾）。
        """
        key = "visible_series_baseline" if source == "基线" else "visible_series"
        raw = self.data.get(key)
        if raw is None:
            raw = self.data.get("visible_series")
        if raw is None:
            return list(DEFAULT_VISIBLE_SERIES)
        # 去重保序：历史配置可能因两池合并写入重复项 → 下拉框会出现同名两条。
        return list(dict.fromkeys(str(s) for s in raw))

    def set_visible_series(self, series: List[str], source: str = "全部"):
        key = "visible_series_baseline" if source == "基线" else "visible_series"
        self.data[key] = list(dict.fromkeys(str(s) for s in series))

    # ---- 最近选择的模型/版本 ----
    def last_model(self) -> Optional[tuple]:
        """最近一次选择的 (系列, 版本)；无记录返回 None。"""
        raw = self.data.get("last_model")
        if isinstance(raw, str) and ":" in raw:
            s, _, v = raw.partition(":")
            if s and v:
                return (s, v)
        return None

    def set_last_model(self, series: str, version: str):
        """记住实盘页当前选择。不落盘，调用方 save()。"""
        self.data["last_model"] = f"{series}:{version}"

    def last_source(self) -> str:
        """实盘页最近一次的模型来源 tab（「全部」/「基线」）。"""
        raw = str(self.data.get("last_source") or "")
        return raw if raw in ("全部", "基线") else "全部"

    def set_last_source(self, source: str):
        """记住模型来源 tab。不落盘，调用方 save()。"""
        self.data["last_source"] = source

    # ---- 实盘口径 ----
    def profile(self, series: str) -> dict:
        short = str(series).partition(":")[0]
        prof = _effective_default(short)
        override = (self.data.get("profiles") or {}).get(short)
        if isinstance(override, dict):
            prof.update({k: v for k, v in override.items() if k in _PROFILE_KEYS})
        if prof.get("mode") not in VALID_MODES:
            prof["mode"] = "perstock"
        return prof

    def set_profile(self, series: str, profile: dict):
        """写覆盖；与默认口径相同则删除覆盖（保持隐藏默认语义）。不落盘，调用方 save()。"""
        short = str(series).partition(":")[0]
        cur = self.profile(short)
        for k in _PROFILE_KEYS:
            if k in profile:
                cur[k] = profile[k]
        if cur.get("mode") != "portfolio":
            # 名额/资金分配只属于资金池口径，切回单票资金时清除旧值。
            cur.pop("n_slots", None)
            cur.pop("sizing_mode", None)
        profiles = self.data.setdefault("profiles", {})
        if cur == _effective_default(short):
            profiles.pop(short, None)
        else:
            profiles[short] = cur

    def reset_profile(self, series: str):
        """恢复内置默认。不落盘，调用方 save()。"""
        self.data.setdefault("profiles", {}).pop(str(series).partition(":")[0], None)
