#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘预测存储（列存 + 启动 eager 入内存 + 就地重建 dict）。

旧 `live_trading.json` 单文件 2GB，启动整读解析 ~13s，其中 **93.4% 是逐股
`history` 变长交易流水**（806 万条），标量状态只占 6.6%。真实信息量 ≈80MB，
JSON 文本灌水到 943MB。

关键实测（决定存储形态）：磁盘小 ≠ 内存小——806 万条流水**重建成 Python dict**
= 40s / 5.33GB（比旧问题还糟）；但**保持列存（polars）eager 入内存** = 0.21s /
0.56GB，且取用时就地重建 dict 极快（单股 3.8ms）。故：

  * **快照** ``snapshots.parquet`` —— 每 (model, code) 一行标量状态
    （nav/收益/动作/carry_state 拍平 + history 首末条派生），eager。
  * **流水** ``history/<model>.parquet`` —— 逐日 {date_int, action, nav,
    position, di, probs}，**启动即读成 polars DataFrame（列存，紧凑）**，
    取用（详情图/predict）时才就地 `.filter().to_dicts()` 重建 dict。
  * **meta** ``meta.json`` —— 每模型 meta（可变小键）+ 动作词表。

nullable 列精确保留 ``di``（None/int 决定 历史索引）与
``carry_state`` 存在性；``probs``/``last_action_probs``（logit
分）按 4 列存、逐位无损（模型本就 float32 输出）。

公共 API 与旧 ``LiveTradingStore`` 对齐；``stock_records`` 返回**标量记录**
（``history`` 合成末条，供 ``hist[-1]``/``navs[-1]`` 快照读方），全量流水走
``stock_history``（单股）/ ``full_records``（整模型）。
"""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import polars as pl

from env_setting import ROOT
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live_store")

LIVE_STORE_DIR = Path(ROOT) / "Lushan" / ".user_data" / "live_store"
META_FILE = LIVE_STORE_DIR / "meta.json"
SNAP_FILE = LIVE_STORE_DIR / "snapshots.parquet"
HIST_DIR = LIVE_STORE_DIR / "history"
# 迁移源（旧单文件 JSON；迁移后保留 .bak 作备份）
LEGACY_FILE = Path(ROOT) / "Lushan" / ".user_data" / "live_trading.json"

# 动作词表（固定序 → uint8 码）：last_action / history.action 共用。
ACTIONS = ["observe", "hold", "buy", "sell", "st_exit"]
ACTION_CODE = {a: i for i, a in enumerate(ACTIONS)}
# probs 键（ACTION_NAMES id 序 0:observe 1:sell 2:buy 3:hold），按名重建 dict。
PROB_ACTIONS = ["observe", "sell", "buy", "hold"]

# ── 快照列 schema ──────────────────────────────────────────────
_SNAP_NONNULL = {
    "code": pl.Utf8,
    "name": pl.Utf8,
    "position": pl.Int8,
    "terminal_return": pl.Float32,
    "nav": pl.Float32,
    "trade_count": pl.Int32,
    "last_trade_return": pl.Float32,
    "last_action": pl.Int8,
    "prob_observe": pl.Float32,
    "prob_sell": pl.Float32,
    "prob_buy": pl.Float32,
    "prob_hold": pl.Float32,
    "last_step_return": pl.Float32,
    "hist_len": pl.Int32,
    "hist_first_date_int": pl.Int32,
    "hist_last_date_int": pl.Int32,
    "hist_last_action": pl.Int8,
    "hist_last_nav": pl.Float32,
    "hist_last_position": pl.Int8,
}
# 可空列（全空 ⟺ 无该子结构）
_SNAP_NULLABLE = {
    "cs_position": pl.Int8,
    "cs_nav": pl.Float32,
    "cs_peak_nav": pl.Float32,
    "cs_step_index": pl.Int32,
    "cs_entry_price": pl.Float32,
    "cs_holding_age": pl.Int32,
}
_SNAP_SCHEMA = {**_SNAP_NONNULL, **_SNAP_NULLABLE, "model_key": pl.Utf8}

# ── 流水列 schema（每模型 parquet + 内存 DF）──────────────────
_HIST_SCHEMA = {
    "code": pl.Utf8,
    "step_idx": pl.Int32,
    "date_int": pl.Int32,
    "action": pl.Int8,
    "nav": pl.Float32,
    "position": pl.Int8,
    "di": pl.Int32,          # 可空：None 保留（历史索引）
    "prob_observe": pl.Float32,
    "prob_sell": pl.Float32,
    "prob_buy": pl.Float32,
    "prob_hold": pl.Float32,
}
_HIST_DF_SCHEMA = {**_HIST_SCHEMA, "model_key": pl.Utf8}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso(date_int: int) -> str:
    """20260716 → '2026-07-16'；异常回退 '0000-00-00'。"""
    try:
        d = int(date_int)
        return f"{d // 10000:04d}-{d // 100 % 100:02d}-{d % 100:02d}"
    except Exception:
        return "0000-00-00"


def _safe_name(model_key: str) -> str:
    """model_key → 文件系统安全名（确定性，含短哈希防碰撞）。"""
    base = re.sub(r"[^A-Za-z0-9._-]", "_", model_key)[:80]
    h = hashlib.md5(model_key.encode("utf-8")).hexdigest()[:8]
    return f"{base}_{h}"


def _hist_file(model_key: str) -> Path:
    return HIST_DIR / f"{_safe_name(model_key)}.parquet"


class LiveTradingStore:
    """列存 + 启动 eager 的实盘预测存储。

    内存态：
      * ``_meta``  —— meta.json（models / 词表）。
      * ``_snap``  —— 快照 polars DataFrame（eager）。
      * ``_hist``  —— {model_key: 流水 polars DataFrame}（eager 列存，紧凑）。
    """

    def __init__(self, path: Optional[Path] = None):
        # path 保留签名兼容：`.json` 视作旧 JSON 迁移源，否则忽略（固定目录）。
        self._meta: Dict[str, Any] = {"models": {}, "actions": ACTIONS, "prob_actions": PROB_ACTIONS}
        self._snap: pl.DataFrame = pl.DataFrame(schema=_SNAP_SCHEMA)
        self._hist: Dict[str, pl.DataFrame] = {}
        if path is not None and Path(path).suffix == ".json":
            self.migrate_from_legacy(Path(path))
        else:
            self._load_all()

    # ── IO ───────────────────────────────────────────────────
    def _load_all(self) -> None:
        if META_FILE.exists():
            try:
                self._meta = json.loads(META_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass
        self._meta.setdefault("models", {})
        self._meta.setdefault("actions", ACTIONS)
        self._meta.setdefault("prob_actions", PROB_ACTIONS)
        if SNAP_FILE.exists():
            try:
                self._snap = pl.read_parquet(SNAP_FILE, columns=list(_SNAP_SCHEMA))
            except Exception as exc:
                logger.warning(f"快照读取失败: {exc}")
        # 流水不启动预载：启动只需快照（21MB）；流水按需懒加载（单模型 36MB，
        # 详情/predict 首次访问才读，就地重建 dict）——控内存，pop-in 不可感知。
        HIST_DIR.mkdir(parents=True, exist_ok=True)

    def save(self):
        LIVE_STORE_DIR.mkdir(parents=True, exist_ok=True)
        HIST_DIR.mkdir(parents=True, exist_ok=True)
        self._snap.write_parquet(SNAP_FILE)
        META_FILE.write_text(json.dumps(self._meta, ensure_ascii=False, indent=2), encoding="utf-8")

    # ── 流水：列存 → dict ────────────────────────────────────
    def _recon_entry(self, row: dict) -> dict:
        return {
            "date": _iso(row["date_int"]),
            "date_int": int(row["date_int"] or 0),
            "action": ACTIONS[int(row["action"] or 0)],
            "nav": float(row["nav"] or 1.0),
            "position": int(row["position"] or 0),
            "di": (int(row["di"]) if row.get("di") is not None else None),
            "probs": {
                "observe": float(row["prob_observe"] or 0.0),
                "sell": float(row["prob_sell"] or 0.0),
                "buy": float(row["prob_buy"] or 0.0),
                "hold": float(row["prob_hold"] or 0.0),
            },
        }

    def _recon_hist(self, model_key: str, code: Optional[str] = None):
        """流水列存 DF → dict。code=None 返回 {code: [entry,…]}；否则单股 list。"""
        df = self._hist.get(model_key)
        if df is None:
            f = _hist_file(model_key)
            if not f.exists():
                return [] if code is not None else {}
            try:
                df = pl.read_parquet(f)
            except Exception as exc:
                logger.warning(f"流水读取失败 {model_key}: {exc}")
                return [] if code is not None else {}
            self._hist = {model_key: df}   # 只留当前模型 DF，控内存（详情/predict 同时只用 1 个）
        if df.is_empty():
            return [] if code is not None else {}
        if code is not None:
            rows = df.filter(pl.col("code") == code).sort("step_idx").to_dicts()
            return [self._recon_entry(r) for r in rows]
        out: Dict[str, list] = {}
        for r in df.sort(["code", "step_idx"]).to_dicts():
            out.setdefault(r["code"], []).append(self._recon_entry(r))
        return out

    # ── 记录重建 ─────────────────────────────────────────────
    def _recon_record(self, row: dict, hist: Optional[list]) -> dict:
        """快照行 → stock_records 单条。hist=None 合成末条；否则挂全量流水。"""
        rec: Dict[str, Any] = {
            "name": row.get("name") or "",
            "position": int(row["position"] or 0),
            "terminal_return": float(row["terminal_return"] or 0.0),
            "nav": float(row["nav"] or 1.0),
            "trade_count": int(row["trade_count"] or 0),
            "last_trade_return": float(row["last_trade_return"] or 0.0),
            "last_action": ACTIONS[int(row["last_action"] or 0)],
            "last_action_probs": {
                "observe": float(row["prob_observe"] or 0.0),
                "sell": float(row["prob_sell"] or 0.0),
                "buy": float(row["prob_buy"] or 0.0),
                "hold": float(row["prob_hold"] or 0.0),
            },
            "last_step_return": float(row["last_step_return"] or 0.0),
            "hist_len": int(row.get("hist_len") or 0),
            "hist_first_date_int": (int(row["hist_first_date_int"])
                                    if row.get("hist_first_date_int") is not None else None),
        }
        if hist is not None:
            rec["history"] = hist
        else:
            ld = int(row["hist_last_date_int"] or 0)
            rec["history"] = [{
                "date": _iso(ld) if ld else None,
                "date_int": ld,
                "action": ACTIONS[int(row["hist_last_action"] or 0)],
                "nav": float(row["hist_last_nav"] or 1.0),
                "position": int(row["hist_last_position"] or 0),
            }] if ld else []
        # carry_state：存在性 ⟺ cs_nav 非空
        if row.get("cs_nav") is not None:
            rec["carry_state"] = {
                "position": int(row.get("cs_position") or 0),
                "nav": float(row["cs_nav"] or 1.0),
                "peak_nav": float(row.get("cs_peak_nav") or 1.0),
                "step_index": int(row.get("cs_step_index") or 0),
                "entry_price": float(row.get("cs_entry_price") or 0.0),
                "holding_age": int(row.get("cs_holding_age") or 0),
            }
        return rec

    def _snap_rows(self, model_key: str) -> List[dict]:
        if self._snap.is_empty():
            return []
        return self._snap.filter(pl.col("model_key") == model_key).to_dicts()

    # ── Query ────────────────────────────────────────────────
    def model_keys(self) -> List[str]:
        return sorted((self._meta.get("models") or {}).keys())

    def has_model(self, model_key: str) -> bool:
        return model_key in (self._meta.get("models") or {})

    def dataset_latest_date(self, model_key: str) -> Optional[str]:
        return (self._meta.get("models", {}).get(model_key) or {}).get("dataset_latest_date")

    def model_meta(self, model_key: str) -> dict:
        return dict((self._meta.get("models", {}).get(model_key) or {}))

    def stock_count(self, model_key: str) -> int:
        return int((self._meta.get("models", {}).get(model_key) or {}).get("stock_count", 0))

    def stock_records(self, model_key: str) -> Dict[str, dict]:
        """标量记录（history 合成末条）——列表/汇总/侧栏快照读方。"""
        return {r["code"]: self._recon_record(r, None) for r in self._snap_rows(model_key)}

    def full_records(self, model_key: str) -> Dict[str, dict]:
        """全量记录（含真流水）——predict 写方（carry/累加）。"""
        hist = self._recon_hist(model_key)
        return {r["code"]: self._recon_record(r, hist.get(r["code"], [])) for r in self._snap_rows(model_key)}

    def trade_markers(self, model_key, codes, start, end):
        """复盘预览只取目标股票、日期和动作，避免逐股重建完整流水。"""
        df = self._hist.get(model_key)
        if df is None:
            path = _hist_file(model_key)
            if not path.is_file():
                return {}
            query = pl.scan_parquet(path)
        else:
            query = df.lazy()
        rows = (query.select("code", "date_int", "action")
                .filter(pl.col("date_int").is_between(int(start.replace("-", "")), int(end.replace("-", ""))),
                        pl.col("code").str.slice(-6).is_in(list(codes)))
                .collect())
        result = {}
        for code, day, action in rows.iter_rows():
            markers = result.setdefault(code[-6:], {})
            if action in (ACTION_CODE["buy"], ACTION_CODE["sell"]):
                markers[_iso(day)] = ACTIONS[action]
        return result

    def stock_history(self, model_key: str, code: str) -> list:
        """单股全量流水（就地过滤重建）——详情图曲线/买卖标记。"""
        return self._recon_hist(model_key, code)

    def model_history(self, model_key: str) -> Dict[str, list]:
        return self._recon_hist(model_key)

    def carry_states_for_codes(self, model_key: str, codes: List[str]) -> List[Optional[dict]]:
        rows = {r["code"]: r for r in self._snap_rows(model_key)}
        out: List[Optional[dict]] = []
        for code in codes:
            r = rows.get(code)
            out.append(self._recon_record(r, None).get("carry_state") if r else None)
        return out

    # ── Update ───────────────────────────────────────────────
    def update_model(self, model_key: str, dataset_latest_date: str, stock_records: Dict[str, dict],
                     seq_len: int = 0, extra_meta: Optional[dict] = None):
        """替换该模型全部股票记录（快照 + 流水）；extra_meta 合并进 meta。"""
        meta = {
            "dataset_latest_date": dataset_latest_date,
            "updated_at": _now_iso(),
            "stock_count": len(stock_records),
            "seq_len": seq_len,
        }
        if extra_meta:
            meta.update(extra_meta)

        snap_rows: List[dict] = []
        hist_rows: List[dict] = []
        for code, rec in stock_records.items():
            hist = rec.get("history") or []
            first_int = min((int(h.get("date_int") or 0) for h in hist if int(h.get("date_int") or 0) > 0), default=0)
            last = hist[-1] if hist else {}
            last_int = int(last.get("date_int") or 0)
            cs = rec.get("carry_state")
            last_probs = rec.get("last_action_probs") or {}
            snap_rows.append({
                "code": code,
                "name": rec.get("name") or "",
                "position": int(rec.get("position", 0) or 0),
                "terminal_return": float(rec.get("terminal_return", 0.0) or 0.0),
                "nav": float(rec.get("nav", 1.0) or 1.0),
                "trade_count": int(rec.get("trade_count", 0) or 0),
                "last_trade_return": float(rec.get("last_trade_return", 0.0) or 0.0),
                "last_action": ACTION_CODE.get(str(rec.get("last_action", "observe")), 0),
                "prob_observe": float(last_probs.get("observe", 0.0) or 0.0),
                "prob_sell": float(last_probs.get("sell", 0.0) or 0.0),
                "prob_buy": float(last_probs.get("buy", 0.0) or 0.0),
                "prob_hold": float(last_probs.get("hold", 0.0) or 0.0),
                "last_step_return": float(rec.get("last_step_return", 0.0) or 0.0),
                "hist_len": len(hist),
                "hist_first_date_int": first_int or None,
                "hist_last_date_int": last_int or None,
                "hist_last_action": ACTION_CODE.get(str(last.get("action", "observe")), 0) if hist else None,
                "hist_last_nav": float(last.get("nav", 1.0) or 1.0) if hist else None,
                "hist_last_position": int(last.get("position", 0) or 0) if hist else None,
                "cs_position": (int(cs.get("position", 0) or 0) if cs else None),
                "cs_nav": (float(cs.get("nav", 1.0) or 1.0) if cs else None),
                "cs_peak_nav": (float(cs.get("peak_nav", 1.0) or 1.0) if cs else None),
                "cs_step_index": (int(cs.get("step_index", 0) or 0) if cs else None),
                "cs_entry_price": (float(cs.get("entry_price", 0.0) or 0.0) if cs else None),
                "cs_holding_age": (int(cs.get("holding_age", 0) or 0) if cs else None),
                "model_key": model_key,
            })
            for i, e in enumerate(hist):
                probs = e.get("probs") or {}
                hist_rows.append({
                    "code": code,
                    "step_idx": i,
                    "date_int": int(e.get("date_int") or 0),
                    "action": ACTION_CODE.get(str(e.get("action", "observe")), 0),
                    "nav": float(e.get("nav", 1.0) or 1.0),
                    "position": int(e.get("position", 0) or 0),
                    "di": (int(e["di"]) if e.get("di") is not None else None),
                    "prob_observe": float(probs.get("observe", 0.0) or 0.0),
                    "prob_sell": float(probs.get("sell", 0.0) or 0.0),
                    "prob_buy": float(probs.get("buy", 0.0) or 0.0),
                    "prob_hold": float(probs.get("hold", 0.0) or 0.0),
                    "model_key": model_key,
                })

        # 快照替换该模型行
        new_snap = pl.DataFrame(snap_rows, schema=_SNAP_SCHEMA)
        if not self._snap.is_empty():
            self._snap = pl.concat([self._snap.filter(pl.col("model_key") != model_key), new_snap])
        else:
            self._snap = new_snap
        # 流水（列存 DF 入内存 + 落盘；只留当前模型，控内存）
        hist_df = pl.DataFrame(hist_rows, schema=_HIST_DF_SCHEMA)
        self._hist = {model_key: hist_df}
        HIST_DIR.mkdir(parents=True, exist_ok=True)
        hist_df.write_parquet(_hist_file(model_key))
        self._meta.setdefault("models", {})[model_key] = meta
        self.save()
        logger.info("live store updated: model=%s date=%s stocks=%d", model_key, dataset_latest_date, len(stock_records))

    # ── Clear ────────────────────────────────────────────────
    def rename_model(self, old_key: str, new_key: str) -> bool:
        """记录桶改名（旧无口径后缀桶 → 口径桶）：快照+流水+meta 整体搬移。

        目标桶已存在则不动（新旧两套记录都保留）；返回是否发生搬迁。
        """
        if old_key == new_key or not self.has_model(old_key) or self.has_model(new_key):
            return False
        meta = self.model_meta(old_key)
        self.update_model(new_key, str(meta.get("dataset_latest_date") or ""),
                          self.full_records(old_key),
                          seq_len=int(meta.get("seq_len") or 0), extra_meta=meta)
        self.clear_model(old_key)
        logger.info("live store renamed: %s -> %s", old_key, new_key)
        return True

    def clear_model(self, model_key: str) -> bool:
        if model_key not in (self._meta.get("models") or {}):
            return False
        self._meta["models"].pop(model_key, None)
        if not self._snap.is_empty():
            self._snap = self._snap.filter(pl.col("model_key") != model_key)
        self._hist.pop(model_key, None)
        f = _hist_file(model_key)
        if f.exists():
            f.unlink()
        self.save()
        logger.info("live store cleared: model=%s", model_key)
        return True

    def clear_series(self, series: str) -> int:
        keys = [k for k in self.model_keys() if str(k).partition(":")[0] == series]
        for k in keys:
            self.clear_model(k)
        if keys:
            logger.info("live store cleared: series=%s buckets=%d", series, len(keys))
        return len(keys)

    def has_series(self, series: str) -> bool:
        return any(str(k).partition(":")[0] == series for k in self.model_keys())

    # ── 迁移 ─────────────────────────────────────────────────
    def migrate_from_legacy(self, legacy_path: Path) -> int:
        """旧 live_trading.json（{model:{meta,stocks}}）→ 新列存；返回迁移模型数。"""
        logger.info(f"迁移旧实盘存储: {legacy_path}")
        data = json.loads(Path(legacy_path).read_bytes())
        n = 0
        for model_key, entry in (data or {}).items():
            meta = dict(entry.get("meta") or {})
            self.update_model(
                model_key,
                str(meta.get("dataset_latest_date") or ""),
                entry.get("stocks") or {},
                seq_len=int(meta.get("seq_len") or 0),
                extra_meta={k: v for k, v in meta.items()
                            if k not in ("dataset_latest_date", "updated_at", "stock_count", "seq_len")},
            )
            n += 1
        logger.info(f"迁移完成: {n} 个模型 → {LIVE_STORE_DIR}")
        return n
