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

from typing import List, Optional

from Lushan.data.live_config import LiveConfigStore
from Lushan.data.live_store import LiveTradingStore
from Lushan.data.index.limit_reason_store import LimitReasonStore
from Lushan.data.watchlist_store import WatchlistStore
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.data_manager")


class DataManager:
    """单例数据管理器。

    使用方式::

        dm = DataManager()
        index = dm.get_uplimit_index()
        dm.reload_all()        # 清除全部缓存并重新加载
        dm.build_all()         # 构建全部可构建数据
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

        # ---- 涨跌停概念索引 ----
        self._uplimit_index: Optional[dict] = None

        # ---- 交易日列表 ----
        self._trade_dates: Optional[List[str]] = None

        # ---- 数据集元信息 ----
        self._dataset_meta: Optional[dict] = None

        # ---- 涨跌停原因索引 ----
        self._limit_reason_store: Optional[LimitReasonStore] = None

        # ---- 自选股分类 ----
        self._watchlist_store: Optional[WatchlistStore] = None

        # ---- 实盘配置（系列可见性 / 实盘口径；默认内置，详细配置可改） ----
        self._live_config: Optional[LiveConfigStore] = None

    # ==================================================================
    # Convenience: load all
    # ==================================================================
    def load_all(self):
        """Eager-load all lazy data.  Call during splash screen or init."""
        self.get_uplimit_index()
        self.get_trade_dates()
        self.get_dataset_meta()
        self.get_limit_reason_store()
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
    # uplimit_index — 涨跌停概念索引
    # ==================================================================
    def get_uplimit_index(self) -> dict:
        """获取涨跌停概念索引（惰性加载，自动检测过期并重建）。"""
        if self._uplimit_index is None:
            self._load_uplimit_index()
        # Auto-rebuild if index doesn't cover the latest trading date.
        if self._uplimit_index and self._index_is_stale(self._uplimit_index):
            logger.info("uplimit_index is stale — triggering rebuild")
            self.build_uplimit_index()
        return self._uplimit_index or {}

    def _index_is_stale(self, index: dict) -> bool:
        """Check if the newest date in the index is older than the uniform_data
        meta latest_date."""
        if not index:
            return False
        meta = self.get_dataset_meta()
        latest = str(meta.get("latest_date", ""))[:10]
        if not latest:
            return False
        max_date = ""
        for info in index.values():
            if isinstance(info, dict):
                d = info.get("last_uplimit_date", "")
                if d > max_date:
                    max_date = d
        return max_date and max_date < latest

    def _load_uplimit_index(self):
        try:
            from Lushan.data.index.zhangdieting_index import (
                load_uplimit_index,
            )
            self._uplimit_index = load_uplimit_index()
            logger.info("uplimit_index loaded: %d entries",
                        len(self._uplimit_index))
        except Exception:
            logger.warning("failed to load uplimit_index")
            self._uplimit_index = {}

    def build_uplimit_index(self):
        """重建涨跌停概念索引（可能耗时，强制重扫 CSV）。"""
        try:
            from Lushan.data.index.zhangdieting_index import (
                build_uplimit_index,
            )
            # force_rebuild=True: rescan CSVs, don't reuse stale pickle cache.
            new_index = build_uplimit_index(force_rebuild=True)
            self._uplimit_index = new_index
            logger.info("uplimit_index rebuilt: %d entries", len(new_index))
        except Exception:
            logger.exception("failed to build uplimit_index")

    def reload_uplimit_index(self):
        """清除缓存并重新加载。"""
        self._uplimit_index = None
        self._load_uplimit_index()

    def set_uplimit_index(self, data: dict):
        """直接设置涨跌停概念索引。"""
        self._uplimit_index = data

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
        """获取涨跌停原因索引存储（session 内惰性初始化一次）。"""
        if self._limit_reason_store is None:
            self._limit_reason_store = LimitReasonStore()
        return self._limit_reason_store

    def get_limit_reason(self, code: str, trade_date: object,
                         direction: str) -> Optional[dict]:
        """快捷查询：股票在某交易日的涨跌停原因。"""
        return self.get_limit_reason_store().get_reason(code, trade_date, direction)

    def build_limit_reason(self):
        """重建涨跌停原因索引 JSON 文件（可能耗时）。

        调用 data_process 中的 index_builders 和 dietingban_builder。
        """
        try:
            from RegimeFramework.datautils.dataloaders.data_process.index_builders import (
                build_zhangting_reason_index,
            )
            from RegimeFramework.datautils.dataloaders.data_process.dietingban_builder import (
                build_dietingban_reason_index,
            )
            build_zhangting_reason_index()
            build_dietingban_reason_index()
            logger.info("limit_reason indexes rebuilt")
            # Force LimitReasonStore to reload (clears mtime cache).
            self._limit_reason_store = LimitReasonStore()
        except Exception:
            logger.exception("failed to build limit_reason indexes")

    def reload_limit_reason(self):
        """清除涨跌停原因索引缓存（下次访问时自动按 mtime 重载）。"""
        self._limit_reason_store = LimitReasonStore()

    def set_limit_reason(self):
        """涨跌停原因由构建管线产生，不支持直接设置。"""
        pass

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
    # 统一操作 — build_all / reload_all
    # ==================================================================
    def build_all(self):
        """构建全部可构建的数据源。

        可构建的数据源: uplimit_index, limit_reason
        不可构建（外部数据）: live_store, trade_dates, dataset_meta
        """
        logger.info("DataManager.build_all: starting...")
        for name, build_fn in [
            ("uplimit_index", self.build_uplimit_index),
            ("limit_reason", self.build_limit_reason),
        ]:
            try:
                logger.info("  building %s ...", name)
                build_fn()
            except Exception:
                logger.exception("  FAILED: %s", name)
        logger.info("DataManager.build_all: done")

    def reload_all(self):
        """清除全部缓存并重新加载所有数据源。"""
        logger.info("DataManager.reload_all: clearing all caches...")
        self._uplimit_index = None
        self._trade_dates = None
        self._dataset_meta = None
        self._limit_reason_store = None
        self._watchlist_store = None
        self._live_config = LiveConfigStore()
        self._store = LiveTradingStore()

        # Trigger reloads.
        self._load_uplimit_index()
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
