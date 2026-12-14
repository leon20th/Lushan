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

# 实盘模式（工具栏单按钮循环切换）：
#   连续实盘 = 账户跨日连续（持仓/净值承接，默认）
#   空仓模式 = 每日空仓起始、不承接前日；收益/净值类一律按 0 记
LIVE_MODE_CONT = "连续实盘"
LIVE_MODE_FLAT = "空仓模式"
LIVE_MODES = (LIVE_MODE_CONT, LIVE_MODE_FLAT)

# 概率展示口径：原始 = 模型 softmax 原值；可操作 = 按仓位态归一到本态可执行动作
# （空仓→π买/π观；持仓→π卖/π持）。只做仓位态归一，不做涨跌停 mask。
PROB_MODE_RAW = "原始概率"
PROB_MODE_COND = "可操作概率"
PROB_MODES = (PROB_MODE_RAW, PROB_MODE_COND)
_PROFILE_KEYS = ("mode", "n_slots", "fee_buy_bps", "fee_sell_bps", "sizing_mode",
                 "age_gate")


def default_profile(series: str) -> dict:
    """内置默认口径（g13dual10f=单票资金双边费；g14dualh60_plp2=资金池 N8 双边费；其他=无费 perstock）。"""
    base = dict(DEFAULT_PROFILE)
    base.update(BUILTIN_PROFILES.get(str(series).partition(":")[0], {}))
    return base


def profile_tag(profile: dict) -> str:
    """实盘口径指纹（记录桶后缀）：同口径同桶、异口径异桶，多口径记录互不覆盖。

    数值先归一（n_slots 8 与 8.0 同指纹），再取 sha1 前 8 位——键入 store 的
    model_key（形如 series:best::flat::p1a2b3c4），切回旧口径即可见旧记录。
    """
    import hashlib

    keys = ("mode", "n_slots", "fee_buy_bps", "fee_sell_bps", "sizing_mode", "age_gate")
    p = {}
    for k in keys:
        if k not in profile:
            continue
        v = profile[k]
        if k in ("mode", "sizing_mode"):
            p[k] = str(v)
        elif k in ("n_slots", "age_gate"):
            p[k] = int(v)
        else:
            p[k] = round(float(v), 6)
    return hashlib.sha1(repr(sorted(p.items())).encode("utf-8")).hexdigest()[:8]


_PARAMS_CACHE: Dict[tuple, dict] = {}


def _load_ckpt_params(model_dir: Path) -> Optional[dict]:
    """模型目录的配方：**ckpt 内嵌 params 优先**（权重才是权威），缺失才回落 params.json。

    ckpt 里的 params 与权重是同一时刻写下的；params.json 可能是后来手改/复制错的，
    所以以 ckpt 为准。按 (路径, mtime, size) 缓存，避免每次取口径都重载几十 MB。
    新机器只拉了仓库、没有 /data 模型目录时，配方从基线档案的 ckpt 里拿。
    """
    candidates = [model_dir / "best.pt", *sorted(model_dir.glob("*.pt"))]
    ckpt = next((p for p in candidates if p.exists()), None)
    if ckpt is not None:
        st = ckpt.stat()
        key = (str(ckpt), st.st_mtime_ns, st.st_size)
        if key in _PARAMS_CACHE:
            return _PARAMS_CACHE[key] or None
        try:
            import torch

            ck = torch.load(str(ckpt), map_location="cpu", weights_only=False, mmap=True)
            params = dict(ck.get("params") or {})
            _PARAMS_CACHE[key] = params
            if params:
                return params
        except Exception:
            pass
    pj = model_dir / "params.json"
    if pj.exists():
        try:
            return json.loads(pj.read_text(encoding="utf-8"))
        except Exception:
            return None
    return None


def _model_dir_for(short: str) -> Optional[Path]:
    """系列短名 → 模型目录：扫描目录（/data models）→ 基线档案（冻结副本）。

    注册表（resolve_ppo_spec）只认白名单版本，扫描目录里的新实验臂取不到 ⇒ 这里
    按目录名直查，保证「默认口径 = 模型训练配置」对所有臂成立。
    """
    try:
        from PPOFramework.kline_model.predict_registry import _BASELINE_DIR, _MODELS_DIR
    except Exception:
        return None
    for d in (Path(_MODELS_DIR) / short, Path(_BASELINE_DIR) / short):
        if d.is_dir():
            return d
    return None


def training_profile(series: str) -> Optional[dict]:
    """系列模型配方 → 实盘口径；模型缺失/无配方时返回 None。

    来源优先级：扫描目录（/data models）→ 基线档案（baseline_models 冻结副本）；
    单个目录内 **ckpt 内嵌 params 优先**，缺 ckpt 才用 params.json。新机器只有
    仓库档案时也能拿到训练口径（否则会静默回落 0 费）。
    规则：port_select_slots 非空 ⇒ 资金池（N=首个名额），否则单票资金；
    费用取 params 的 fee_buy_bps/fee_sell_bps（缺省 0）；sizing_mode 原样带出。
    """
    short = str(series).partition(":")[0]
    params = None
    try:
        from PPOFramework.kline_model.predict_registry import resolve_ppo_spec

        params = _load_ckpt_params(Path(resolve_ppo_spec(f"{short}:best")["model_dir"]))
        if not params:
            params = _load_ckpt_params(
                Path(resolve_ppo_spec(f"{short}:best", source="baseline")["model_dir"]))
    except Exception:
        params = None
    if not params:
        # 注册表只认白名单版本；扫描目录里的新实验臂直接按目录名读（否则静默回落 0 费）。
        d = _model_dir_for(short)
        params = _load_ckpt_params(d) if d else None
    if not params:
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
    """系列默认口径：内置表优先；无内置的系列跟随模型配方（params.json / ckpt 内嵌）。

    否则新实验臂（如 pr-dm-s0）在详细配置里会显示 0 费用，且实盘真的按 0 费记账——
    与「默认跟模型配置」的口径不一致。配方来源：扫描目录 → 基线档案（新机器也能取到）。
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

    def last_live_mode(self) -> str:
        """实盘页最近一次的实盘模式（「连续实盘」/「空仓模式」）。"""
        raw = str(self.data.get("last_live_mode") or "")
        return raw if raw in LIVE_MODES else LIVE_MODE_CONT

    def set_last_live_mode(self, mode: str):
        """记住实盘模式。不落盘，调用方 save()。"""
        self.data["last_live_mode"] = mode

    def last_prob_mode(self) -> str:
        """实盘页最近一次的概率展示口径（原始 / 可操作）。"""
        raw = str(self.data.get("last_prob_mode") or "")
        return raw if raw in PROB_MODES else PROB_MODE_RAW

    def set_last_prob_mode(self, mode: str):
        """记住概率展示口径。不落盘，调用方 save()。"""
        self.data["last_prob_mode"] = mode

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
