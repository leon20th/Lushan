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

        # ---- 开盘啦涨停事件索引（kpl_events.parquet） ----
        self._kpl_hit_store: Optional[KplHitStore] = None

        # ---- 当前停牌名单（notrade_yet.csv；按 mtime 缓存） ----
        self._notrade_stocks: dict = {}
        self._notrade_mtime = None

        # ---- 日线收盘价尾部读取缓存（get_close_on；按文件 mtime 失效） ----
        self._close_cache: dict = {}

        # ---- 自选股分类 ----
        self._watchlist_store: Optional[WatchlistStore] = None

        # ---- 实盘配置（系列可见性 / 实盘口径；默认内置，详细配置可改） ----
        self._live_config: Optional[LiveConfigStore] = None

    # ==================================================================
    # Convenience: load all
    # ==================================================================
    def load_all(self):
        """Eager-load all lazy data.  Call during splash screen or init."""
        self.get_limit_reason_store()
        self.get_kpl_latest_hits()
        self.get_suspended_stocks()
        self.get_trade_dates()
        self.get_dataset_meta()
        self.get_watchlist_store()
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
        self._store.data = data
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

    # ==================================================================
    # kline close — 单股指定日期收盘价 / N 日涨幅（日线 CSV 尾部读取，按 mtime 缓存）
    # ==================================================================
    def get_close_on(self, code: str, date_key: str) -> Optional[float]:
        """{code} 在 {date_key(YYYYMMDD)} 的收盘价；文件缺失/无法解析 → None。

        读 daily_kline/{code}.csv 尾部窗口取目标日（缺失回退最新收盘）。"""
        rows = self._close_rows(code)
        for d, cl in rows:
            if d == date_key:
                return cl
        return rows[-1][1] if rows else None

    def get_gain_over(self, code: str, date_key: str, days: int = 5) -> Optional[float]:
        """{code} 截至 {date_key} 的 N 个交易日涨幅：close[t] / close[t-N] − 1。

        历史不足（尾部窗口内无第 N 行）或文件缺失 → None。"""
        rows = self._close_rows(code)
        if not rows:
            return None
        idx = next((i for i, (d, _) in enumerate(rows) if d == date_key), len(rows) - 1)
        if idx < days:
            return None
        base = rows[idx - days][1]
        return rows[idx][1] / base - 1.0 if base > 0 else None

    def _close_rows(self, code: str) -> list:
        """日线尾部 [(date, close), ...]（按文件 mtime 缓存；缺失 → []）。"""
        from AshareData.paths import DAILY_KLINE_DIR
        path = f"{DAILY_KLINE_DIR}/{code}.csv"
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return []
        cached = self._close_cache.get(code)
        if cached is None or cached[0] != mtime:
            cached = (mtime, self._read_kline_tail(path))
            self._close_cache[code] = cached
        return cached[1]

    @staticmethod
    def _read_kline_tail(path: str, tail_bytes: int = 8192) -> list:
        """日线 CSV 尾部 [(date, close), ...]（文件序 = 时间序，含最后若干行）。"""
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            text = f.read().decode("utf-8", errors="ignore")
        lines = text.splitlines()
        if size > tail_bytes and lines:
            lines = lines[1:]   # 首行可能被截断
        rows = []
        for line in lines:
            parts = line.split(",")
            if len(parts) > 5 and parts[5]:
                try:
                    rows.append((parts[0].strip(), float(parts[5])))
                except ValueError:
                    continue
        return rows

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
