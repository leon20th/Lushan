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
        self._c1430_cache: dict = {}

        # ---- 开盘啦涨停事件索引（kpl_events.parquet） ----
        self._kpl_hit_store: Optional[KplHitStore] = None

        # ---- 当前停牌名单（notrade_yet.csv；按 mtime 缓存） ----
        self._notrade_stocks: dict = {}
        self._notrade_mtime = None

        # ---- 日线收盘价缓存（get_close_on/get_gain_over；按 v2 文件 mtime 失效） ----
        self._close_cache: dict = {}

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
        """后台预热 kline_1430 紧凑缓存（全市场尾两页列），首建表格零等待。"""
        import threading

        def _warm():
            try:
                from AshareData.paths import BUILT_DATA_DIR
                root = f"{BUILT_DATA_DIR}/loader_npy_c1430/kline_1430"
                for d in sorted(os.listdir(root)):
                    if os.path.isdir(f"{root}/{d}"):
                        self._k1430_rows(d)
            except Exception:
                pass

        threading.Thread(target=_warm, daemon=True).start()

    # ==================================================================
    # kline close — 单股指定日期收盘价 / N 日涨幅（v2 读时复权，按 mtime 缓存）
    # ==================================================================
    def get_close_on(self, code: str, date_key: str, c1430: bool = False) -> Optional[float]:
        """{code} 在 {date_key(YYYY-MM-DD)} 的收盘价；文件缺失/无法解析 → None。

        读 v2 日线（前复权）取目标日（缺失回退最新收盘）；c1430=True 改读
        kline_1430 页（14:30 口径收盘，与 c1430 实盘特征同源）。"""
        if c1430:
            tdis, closes, _ = self._k1430_rows(code)
            i = self._k1430_idx(tdis, date_key)
            return closes[i] if i is not None else None
        rows = self._close_rows(code)
        dk = str(date_key).replace("-", "")[:8]
        for d, cl in rows:
            if str(d).replace("-", "")[:8] == dk:
                return cl
        return rows[-1][1] if rows else None

    def get_gain_over(self, code: str, date_key: str, days: int = 5,
                      c1430: bool = False) -> Optional[float]:
        """{code} 截至 {date_key} 的 N 个交易日涨幅：close[t] / close[t-N] − 1。

        历史不足或文件缺失 → None；c1430=True 改用 kline_1430（14:30 口径）序列。"""
        dk = str(date_key).replace("-", "")[:8]
        if c1430:
            tdis, closes, _ = self._k1430_rows(code)
            i = self._k1430_idx(tdis, dk)
            if i is None or i < days:
                return None
            base = closes[i - days]
            return closes[i] / base - 1.0 if base > 0 else None
        rows = self._close_rows(code)
        if not rows:
            return None
        i = next((j for j, r in enumerate(rows)
                  if str(r[0]).replace("-", "")[:8] == dk), len(rows) - 1)
        if i < days:
            return None
        base = rows[i - days][1]
        return rows[i][1] / base - 1.0 if base > 0 else None

    def _close_rows(self, code: str) -> list:
        """ts 日线前复权 [(date, close), ...]（读时复权 adapter；按文件 mtime 缓存；缺失 → []）。"""
        from AshareData.paths import DAILY_KLINE_TS_DIR
        from AshareData.utils.kline_data_utils.kline_ts_reader import close_rows
        path = f"{DAILY_KLINE_TS_DIR}/{code}.csv"
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return []
        cached = self._close_cache.get(code)
        if cached is None or cached[0] != mtime:
            cached = (mtime, close_rows(code))
            self._close_cache[code] = cached
        return cached[1]

    # ==================================================================
    # c1430 口径（盘中 14:30 快照）— kline_1430 页 / updown_c1430 键表直读
    # ==================================================================
    def _k1430_rows(self, code: str):
        """(tdis, closes, pcts)：kline_1430 尾两页的 14:30 口径列（向量化紧凑缓存）。

        仅取尾 ~512 行（表格查询都在近期：当日/近 5 日/最新收盘）；tdis 升序，
        查日用 _k1430_idx（searchsorted）；按 mtime 缓存。"""
        import glob
        import json
        import numpy as np
        from AshareData.paths import BUILT_DATA_DIR
        key = str(code).strip()
        root = f"{BUILT_DATA_DIR}/loader_npy_c1430/kline_1430"
        base = f"{root}/{key}"
        parts = sorted(glob.glob(f"{base}/part_*.npy"))[-2:]
        if not parts:
            return None, None, None
        mt = max(os.path.getmtime(p) for p in parts)
        cached = self._c1430_cache.get(("k", key))
        if cached is None or cached[0] != mt:
            with open(f"{root}/columns.json", encoding="utf-8") as fh:
                cols = json.load(fh)["cols"]
            ti, ci, pi = cols.index("trade_date_idx"), cols.index("close"), cols.index("pctChg")
            ts, cs, gs = [], [], []
            for p in parts:
                a = np.load(p, mmap_mode="r")
                ts.append(np.asarray(a[:, ti], dtype=np.int64))
                cs.append(np.asarray(a[:, ci], dtype=np.float64))
                gs.append(np.asarray(a[:, pi], dtype=np.float64))
            cached = (mt, np.concatenate(ts), np.concatenate(cs), np.concatenate(gs))
            self._c1430_cache[("k", key)] = cached
        return cached[1], cached[2], cached[3]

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
        """当天涨幅：c1430=True 取 kline_1430 的 pctChg（14:30 口径）；否则 close[t]/close[t-1]−1。"""
        if c1430:
            tdis, _c, pcts = self._k1430_rows(code)
            i = self._k1430_idx(tdis, date_key, fallback=False)
            return pcts[i] / 100.0 if i is not None else None   # pctChg 列为百分数单位
        return self.get_gain_over(code, date_key, days=1)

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
