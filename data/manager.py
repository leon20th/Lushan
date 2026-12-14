#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一数据管理器 — 集中管理所有后端数据加载、构建、刷新。

每种数据源提供四个标准操作:
  * get_xxx()    — 获取数据（惰性加载 + 缓存）
  * build_xxx()  — 从原始数据源构建 / 重建
  * reload_xxx() — 清除缓存并重新加载
  * set_xxx()    — 直接设置 / 更新数据

外部数据源（无 build 能力的）build 方法置空。
"""

import os
import threading
from typing import List, Optional

from Lushan.data.live_config import LiveConfigStore
from Lushan.data.live_store import LiveTradingStore
from Lushan.data.index.kpl_hit_store import KplHitStore
from Lushan.data.index.limit_reason_store import LimitReasonStore
from Lushan.data.watchlist_store import WatchlistStore
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.data_manager")


class DataManager:
    """单例数据管理器。

    使用方式::

        dm = DataManager()
        hits = dm.get_uplimit_index()
        dm.reload_all()        # 清除全部缓存并重新加载
    """

    # ==================================================================
    # Singleton
    # ==================================================================
    _instance: Optional["DataManager"] = None

    def __new__(cls) -> "DataManager":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init()
        return cls._instance

    def _init(self):
        # ---- 实盘预测存储 ----
        self._store = LiveTradingStore()

        # ---- 交易日列表 ----
        self._trade_dates: Optional[List[str]] = None

        # ---- 数据集元信息 ----
        self._dataset_meta: Optional[dict] = None

        # ---- 涨跌停索引（原因 + 名单，parquet 数据源） ----
        self._limit_reason_store: Optional[LimitReasonStore] = None
        self._c1430_cache: dict = {}          # c1430 伪涨停键表（键 "ud"）

        # ---- 开盘啦涨停事件索引（kpl_events.parquet） ----
        self._kpl_hit_store: Optional[KplHitStore] = None

        # ---- 当前停牌名单（notrade_yet.csv；按 mtime 缓存） ----
        self._notrade_stocks: dict = {}
        self._notrade_mtime = None

        # ---- 行情常驻快照（页存储尾 2 页 × 3 列；kind → 数组，会话内构建一次） ----
        self._page_cols_cache: dict = {}      # {root_dir: {列名: 索引}}（columns.json）
        self._recent_cache: dict = {}
        self._recent_locks: dict = {}         # kind → Lock（两口径互不阻塞）

        # ---- 自选股分类 ----
        self._watchlist_store: Optional[WatchlistStore] = None

        # ---- 实盘配置（系列可见性 / 实盘口径；默认内置，详细配置可改） ----
        self._live_config: Optional[LiveConfigStore] = None

    # ==================================================================
    # Convenience: load all
    # ==================================================================
    def load_all(self):
        """Eager-load all lazy data.  Call during splash screen or init.

        重索引（涨跌停原因 ≈2s）改后台线程预热，不阻塞启动；
        首次使用时若未就绪会在内部构建锁上等待。
        """
        self.get_limit_reason_store()
        self.get_suspended_stocks()
        self.get_trade_dates()
        self.get_dataset_meta()
        self.get_watchlist_store()
        self.warm_c1430_async()   # kline_1430 紧凑缓存后台预热（列表首建零等待）

        def _warm():
            try:
                self.get_limit_reason_store().warm()
                self.get_kpl_latest_hits()
            except Exception as exc:
                logger.warning(f"索引预热失败: {exc}")

        threading.Thread(target=_warm, name="data-warm", daemon=True).start()
        logger.info("all data loaded")

    # ==================================================================
    # live_store — 实盘预测数据 (JSON)
    # ==================================================================
    @property
    def store(self) -> LiveTradingStore:
        """获取实盘预测存储（直接访问，无惰性加载）。"""
        return self._store

    def get_live_store(self) -> LiveTradingStore:
        """获取实盘预测存储。"""
        return self._store

    def build_live_store(self):
        """实盘数据由外部预测流程产生，无自动构建。"""
        pass

    def reload_live_store(self):
        """重新从磁盘加载实盘预测 JSON。"""
        self._store = LiveTradingStore()
        logger.info("live_store reloaded")

    def set_live_store(self, data: dict):
        """直接替换实盘数据（慎用）。"""
        for model_key, entry in (data or {}).items():
            meta = dict(entry.get("meta") or {})
            self._store.update_model(
                model_key, str(meta.get("dataset_latest_date") or ""),
                entry.get("stocks") or {}, seq_len=int(meta.get("seq_len") or 0),
                extra_meta={k: v for k, v in meta.items()
                            if k not in ("dataset_latest_date", "updated_at", "stock_count", "seq_len")})
        self._store.save()

    # ==================================================================
    # uplimit_index — 最近一次涨停索引（parquet 数据源，见 limit_reason_store）
    # ==================================================================
    def get_uplimit_index(self) -> dict:
        """{6位代码: {last_uplimit_date, last_uplimit_conception}} — 每只股票
        最后一次涨停。数据源为 updown_limit.parquet，随 build_all_feature 增量
        更新，无需单独构建。"""
        store = self.get_limit_reason_store()
        try:
            return {code: {"last_uplimit_date": f"{d[:4]}-{d[4:6]}-{d[6:]}",
                           "last_uplimit_conception": payload.get("reason_text", "")}
                    for code, (d, payload) in store.latest_hits("up").items()}
        except Exception:
            logger.exception("failed to load uplimit_index")
            return {}

    # ==================================================================
    # trade_dates — 交易日列表
    # ==================================================================
    def get_trade_dates(self) -> List[str]:
        """获取全量交易日列表（session 内惰性加载一次）。"""
        if self._trade_dates is None:
            self._load_trade_dates()
        return self._trade_dates or []

    get_trade_date_list = get_trade_dates  # 向后兼容别名

    def _load_trade_dates(self):
        from AshareData.utils.exchanges_utils.a_open import get_trade_date_list
        self._trade_dates = sorted(get_trade_date_list())

    def build_trade_dates(self):
        """交易日列表来自外部数据源，无构建操作。"""
        pass

    def reload_trade_dates(self):
        """清除缓存并重新加载。"""
        self._trade_dates = None
        self._load_trade_dates()

    def set_trade_dates(self, data: List[str]):
        """直接设置交易日列表。"""
        self._trade_dates = sorted(data)

    # ==================================================================
    # dataset_meta — 数据集元信息 (_meta.json)
    # ==================================================================
    def get_dataset_meta(self) -> dict:
        """获取 uniform 数据集元信息（session 内惰性加载一次）。"""
        if self._dataset_meta is None:
            self._load_dataset_meta()
        return self._dataset_meta or {}

    def _load_dataset_meta(self):
        from Lushan.pipelines.data import get_dataset_meta
        self._dataset_meta = get_dataset_meta() or {}

    def build_dataset_meta(self):
        """数据集元信息由 uniform 构建管线产生，无独立构建。"""
        pass

    def reload_dataset_meta(self):
        """清除缓存并重新加载。"""
        self._dataset_meta = None
        self._load_dataset_meta()

    def set_dataset_meta(self, data: dict):
        """直接设置数据集元信息。"""
        self._dataset_meta = data

    # ==================================================================
    # limit_reason — 涨跌停原因索引
    # ==================================================================
    def get_limit_reason_store(self) -> LimitReasonStore:
        """获取涨跌停原因索引存储（session 内惰性初始化一次）。

        内部按 parquet mtime 自动重载，无需显式 build/reload。"""
        if self._limit_reason_store is None:
            self._limit_reason_store = LimitReasonStore()
        return self._limit_reason_store

    def get_limit_reason(self, code: str, trade_date: object,
                         direction: str) -> Optional[dict]:
        """快捷查询：股票在某交易日的涨跌停原因。"""
        return self.get_limit_reason_store().get_reason(code, trade_date, direction)

    # ==================================================================
    # kpl — 开盘啦最近涨停归类（kpl_events.parquet，见 kpl_hit_store）
    # ==================================================================
    def get_kpl_hit_store(self) -> KplHitStore:
        """获取开盘啦涨停事件索引存储（session 内惰性初始化一次）。

        内部按 parquet mtime 自动重载，无需显式 build/reload。"""
        if self._kpl_hit_store is None:
            self._kpl_hit_store = KplHitStore()
        return self._kpl_hit_store

    def get_kpl_latest_hits(self) -> dict:
        """{6位代码: {date, zs_name, segment, board_txt, boards}} —
        每只股票最近一次可分类涨停（剔除「其他」）。"""
        return self.get_kpl_hit_store().latest_hits()

    # ==================================================================
    # suspended — 当前停牌名单（notrade_yet.csv，kline 更新流水线维护）
    # ==================================================================
    def get_suspended_stocks(self) -> dict:
        """{6位代码: 停牌起始日 YYYY-MM-DD} — 当前处于连续停牌的股票（复牌后自动移除）。

        数据源: kline_data/info/notrade_yet.csv（按 mtime 缓存）。"""
        from AshareData.paths import INFO_DIR
        path = f"{INFO_DIR}/notrade_yet.csv"
        mtime = os.path.getmtime(path) if os.path.exists(path) else None
        if mtime != self._notrade_mtime:
            self._notrade_stocks = {}
            if mtime is not None:
                with open(path, encoding="utf-8-sig") as f:
                    next(f, None)  # 表头 code,notrade_date
                    for line in f:
                        parts = line.strip().split(",")
                        if len(parts) >= 2 and parts[1]:
                            self._notrade_stocks[parts[0].split(".")[-1]] = parts[1]
            self._notrade_mtime = mtime
        return dict(self._notrade_stocks)

    def reload_suspended_stocks(self):
        """清除缓存（下次 get 重新读取）。"""
        self._notrade_mtime = None

    def warm_c1430_async(self):
        """后台并行构建两口径常驻快照（各自独立锁；表格口径混合时不互相阻塞）。"""

        def _warm(kind):
            try:
                self._recent(kind)
            except Exception:
                pass

        for kind in ("kline", "kline_1430"):
            threading.Thread(target=_warm, args=(kind,), daemon=True).start()

    # ==================================================================
    # 收盘价 / N 日涨幅 — 页存储常驻快照（2026-12-13）
    #   loader_npy_c1430/kline      日线（前复权，官方 pctChg）
    #   loader_npy_c1430/kline_1430 盘中 14:30 口径
    # 数据已构建好 → 启动时把全市场尾 16 行的 3 列一次读进内存常驻
    # （5438 票 × 16 行 × 3 列 ≈ 1MB/口径），此后查询零 I/O。
    # 行数定 16：表格三列最深只用到 5 日涨幅（6 行）；取 512 行会让每票
    # 碰满 380KB × 两分片（全市场 2GB/口径，冷读拖慢启动 8s+）。更深的
    # 历史（详情页/选更早日期）走按需页读，不预载。
    # 绝不可按列切宽表（那会把整片 190 列×256 行都翻一遍，实测慢 10×）。
    # ==================================================================
    def _page_cols(self, root: str) -> dict:
        """页存储 columns.json → {列名: 索引}（按 root 缓存）。"""
        import json
        cols = self._page_cols_cache.get(root)
        if cols is None:
            with open(f"{root}/columns.json", encoding="utf-8") as fh:
                names = json.load(fh)["cols"]
            cols = {name: i for i, name in enumerate(names)}
            self._page_cols_cache[root] = cols
        return cols

    _RECENT_ROWS = 16                         # 常驻尾行数（覆盖 5 日涨幅 6 行 + 余量）

    def _build_recent(self, kind: str) -> dict:
        """全市场尾 16 行 × 3 列 → 常驻数组（mmap 窄拷贝一次，~1s）。"""
        import glob
        import numpy as np
        from AshareData.paths import BUILT_DATA_DIR
        root = f"{BUILT_DATA_DIR}/loader_npy_c1430/{kind}"
        cols = self._page_cols(root)
        idx = [cols["trade_date_idx"], cols["close"], cols["pctChg"]]
        R = self._RECENT_ROWS
        codes = sorted(d for d in os.listdir(root) if os.path.isdir(f"{root}/{d}"))
        n = len(codes)
        tdis = np.zeros((n, R), dtype=np.int32)
        close = np.full((n, R), np.nan, dtype=np.float32)
        pct = np.full((n, R), np.nan, dtype=np.float32)
        lens = np.zeros(n, dtype=np.int32)
        row = {}
        for i, code in enumerate(codes):
            parts = sorted(glob.glob(f"{root}/{code}/part_*.npy"))[-2:]
            if not parts:
                continue
            got = 0                      # 只读尾行；尾分片不够再补上一分片
            for p in reversed(parts):
                if got >= R:
                    break
                a = np.load(p, mmap_mode="r")
                take = min(R - got, int(a.shape[0]))
                seg = np.asarray(a[-take:][:, idx], dtype=np.float32)
                tdis[i, R - got - take:R - got] = seg[:, 0]
                close[i, R - got - take:R - got] = seg[:, 1]
                pct[i, R - got - take:R - got] = seg[:, 2]
                got += take
            if got:
                lens[i] = got
                row[code] = i
        return dict(row=row, lens=lens, tdis=tdis, close=close, pct=pct)

    def _recent(self, kind: str) -> dict:
        """{kind} 常驻快照（会话内构建一次；按口径独立锁）。"""
        snap = self._recent_cache.get(kind)
        if snap is not None:
            return snap
        lock = self._recent_locks.setdefault(kind, threading.Lock())
        with lock:
            snap = self._recent_cache.get(kind)
            if snap is None:
                snap = self._build_recent(kind)
                self._recent_cache[kind] = snap
        return snap

    def reload_recent(self):
        """丢弃常驻行情快照（数据更新后调用；下次查询重建）。"""
        self._recent_cache.clear()

    def _rows(self, kind: str, code: str):
        """(tdis, closes, pcts) 常驻快照中该票的尾段；无该票 → (None, None, None)。"""
        snap = self._recent(kind)
        r = snap["row"].get(str(code).strip())
        if r is None:
            return None, None, None
        k = self._RECENT_ROWS - int(snap["lens"][r])
        return snap["tdis"][r, k:], snap["close"][r, k:], snap["pct"][r, k:]

    def _k1430_rows(self, code: str):
        """(tdis, closes, pcts)：kline_1430 尾段（14:30 口径，常驻快照）。"""
        return self._rows("kline_1430", code)

    def _kline_rows(self, code: str):
        """(tdis, closes, pcts)：日线 kline 尾段（前复权 + 官方 pctChg，常驻快照）。"""
        return self._rows("kline", code)

    # ---- 口径选择（2026-12-14）：已完成日=日线终值；未完成日（盘中）=kline_1430 快照 ----
    def _complete_tdi(self) -> Optional[int]:
        """夜间链最新完整交易日 tdi（base_feature meta latest_date）；无 → None。"""
        from AshareData.utils.exchanges_utils.a_open import get_trade_date_idx
        d = str(self.get_dataset_meta().get("latest_date", ""))[:10].replace("-", "")
        t = get_trade_date_idx(d) if d else -1
        return t if t > 0 else None

    def is_intraday_date(self, date_key: str) -> bool:
        """该日是否未完成（> 夜间链最新完整交易日）→ 展示需用 14:30 快照口径。"""
        from AshareData.utils.exchanges_utils.a_open import get_trade_date_idx
        t = get_trade_date_idx(str(date_key).replace("-", "")[:8])
        if t <= 0:
            return False
        cut = self._complete_tdi()
        return cut is None or t > cut

    def _market_rows(self, code: str, date_key: str, c1430: bool):
        """(tdis, closes, pcts)：已完成日 → 日线（收盘终值）；未完成日 → kline_1430。"""
        if c1430 and self.is_intraday_date(date_key):
            return self._k1430_rows(code)
        return self._kline_rows(code)

    def get_close_on(self, code: str, date_key: str, c1430: bool = False) -> Optional[float]:
        """{code} 在 {date_key} 的收盘价（页存储尾窗；无该日回退最新一行，无数据 → None）。"""
        tdis, closes, _p = self._market_rows(code, date_key, c1430)
        i = self._k1430_idx(tdis, date_key)
        return float(closes[i]) if i is not None else None

    def get_gain_over(self, code: str, date_key: str, days: int = 5,
                      c1430: bool = False) -> Optional[float]:
        """{code} 截至 {date_key} 的 N 日涨幅 close[t]/close[t-N]−1（前复权尾窗）。

        盘中日：分子=今日 14:30 快照收盘，分母=日线 t-N 终值（已完成日）；
        已完成日（含 c1430 历史回看）：两瑞均日线终值。历史不足/无数据 → None。"""
        if c1430 and self.is_intraday_date(date_key):
            import numpy as np
            tdis, closes, _p = self._k1430_rows(code)
            i = self._k1430_idx(tdis, date_key)
            if tdis is None or i is None:
                return None
            t = int(tdis[i])
            dtdis, dcloses, _dp = self._kline_rows(code)
            if dtdis is None:
                return None
            b = int(np.searchsorted(dtdis, t - days))
            if b >= len(dtdis) or int(dtdis[b]) != t - days:
                return None
            base = float(dcloses[b])
            return float(closes[i] / base - 1.0) if base > 0 else None
        tdis, closes, _p = self._kline_rows(code)
        i = self._k1430_idx(tdis, date_key)
        if i is None or i < days:
            return None
        base = closes[i - days]
        return float(closes[i] / base - 1.0) if base > 0 else None

    @staticmethod
    def _k1430_idx(tdis, date_key, fallback: bool = True):
        """date8 → tdis 行号；无该日行时按 fallback 回退末行（否则 None）。"""
        import numpy as np
        from AshareData.utils.exchanges_utils.a_open import get_trade_date_idx
        if tdis is None or not len(tdis):
            return None
        t = get_trade_date_idx(str(date_key).replace("-", "")[:8])
        if t >= 0:
            i = int(np.searchsorted(tdis, t))
            if i < len(tdis) and int(tdis[i]) == t:
                return i
        return len(tdis) - 1 if fallback else None

    def get_day_change(self, code: str, date_key: str, c1430: bool = False) -> Optional[float]:
        """当天涨幅：已完成日=日线终值，盘中日=14:30 快照（官方 pctChg，百分数 → 小数）。"""
        tdis, _c, pcts = self._market_rows(code, date_key, c1430)
        i = self._k1430_idx(tdis, date_key, fallback=False)
        return float(pcts[i]) / 100.0 if i is not None else None

    def get_day_status_1430(self, code: str, date_key: str) -> int:
        """14:30 判板（updown_c1430 伪涨停键表）：1=涨停 / -1=跌停 / 0=否或无行。"""
        import numpy as np
        from AshareData.paths import BUILT_DATA_DIR
        from AshareData.utils.exchanges_utils.a_open import get_trade_date_idx
        from AshareData.utils.exchanges_utils.stock_utils import get_code_idx
        tdi = get_trade_date_idx(str(date_key).replace("-", ""))
        try:
            ci = int(get_code_idx(code))
        except Exception:
            ci = -1
        if tdi < 0 or ci < 0:
            return 0
        d = f"{BUILT_DATA_DIR}/loader_npy_c1430/updown_c1430"
        try:
            mt = os.path.getmtime(f"{d}/keys.npy")
        except OSError:
            return 0
        cached = self._c1430_cache.get("ud")
        if cached is None or cached[0] != mt:
            cached = (mt, np.load(f"{d}/keys.npy"), np.load(f"{d}/vals.npy"))
            self._c1430_cache["ud"] = cached
        keys, vals = cached[1], cached[2]
        k = int(tdi) * 100000 + ci
        i = int(np.searchsorted(keys, k))
        if i < len(keys) and int(keys[i]) == k:
            return int(vals[i][0])   # use[0] = is_limit_up
        return 0

    # ==================================================================
    # watchlist — 自选股分类
    # ==================================================================
    def get_watchlist_store(self) -> WatchlistStore:
        """获取自选股分类存储（惰性初始化）。"""
        if self._watchlist_store is None:
            self._watchlist_store = WatchlistStore()
        return self._watchlist_store

    def build_watchlist(self):
        """自选分类无构建管线。"""
        pass

    def reload_watchlist(self):
        """重新加载自选分类。"""
        self._watchlist_store = WatchlistStore()

    def set_watchlist(self):
        """自选分类通过 store 直接操作，无需 set。"""
        pass

    # ==================================================================
    # live_config — 实盘页系列可见性 / 实盘口径
    # ==================================================================
    def get_live_config(self) -> LiveConfigStore:
        """获取实盘配置（惰性初始化；默认值见 live_config 模块）。"""
        if self._live_config is None:
            self._live_config = LiveConfigStore()
        return self._live_config

    # ==================================================================
    # stock_utils — 股票名称 / 搜索记录 (轻量工具，无缓存)
    # ==================================================================
    @staticmethod
    def stock_code_to_name(code: str) -> str:
        """股票代码 → 中文名称（底层有缓存）。"""
        from AshareData.utils.exchanges_utils.stock_utils import stock_code_to_name as _fn
        return _fn(code)

    @staticmethod
    def list_stock_search_records(codes: List[str]) -> list:
        """构建股票搜索记录列表（供 stock_picker 使用）。"""
        from AshareData.utils.exchanges_utils.stock_utils import list_stock_search_records as _fn
        return _fn(codes)

    # ==================================================================
    # 统一操作 — reload_all
    # ==================================================================
    def reload_all(self):
        """清除全部缓存并重新加载所有数据源。"""
        logger.info("DataManager.reload_all: clearing all caches...")
        self._trade_dates = None
        self._dataset_meta = None
        self._limit_reason_store = None
        self._kpl_hit_store = None
        self._notrade_mtime = None
        self.reload_recent()
        self._watchlist_store = None
        self._live_config = LiveConfigStore()
        self._store = LiveTradingStore()

        # Trigger reloads.
        self._load_trade_dates()
        self._load_dataset_meta()
        self.get_limit_reason_store()
        self.get_watchlist_store()
        logger.info("DataManager.reload_all: done")

    # ==================================================================
    # 向后兼容别名 (保留旧 API)
    # ==================================================================
    def clear_caches(self):
        """[已废弃] 使用 reload_all() 代替。"""
        self.reload_all()
