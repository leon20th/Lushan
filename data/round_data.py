#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Load and cache per-code K-line rounds from the PPO base_feature dataset."""

from __future__ import annotations

import random
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from Lushan.pipelines.data import (
	KlineDataConfig,
	build_round_loader,
)

from AshareData.utils.exchanges_utils.stock_utils import get_code_with_exchange, stock_code_to_name

from Lushan.services.constants import INITIAL_BARS, TOTAL_BARS


@dataclass(frozen=True)
class RoundFilterSettings:
	code: str | None = None
	begin_date: str | None = None
	end_date: str | None = None


class RoundDataProvider:
	"""Builds one round of OHLCV data from the dataloader and preloads the next."""

	def __init__(self, seq_len: int = TOTAL_BARS, max_attempts: int = 200):
		self.config = KlineDataConfig(seq_len=seq_len)
		self._all_codes = self._list_data_files()
		self.file_list = list(self._all_codes)
		self.max_attempts = max_attempts
		self.filters = RoundFilterSettings()

		self._cache_lock = threading.Lock()
		self._next_payload = None
		self._next_payload_revision = 0
		self._preload_thread = None
		self._filter_revision = 0

	# ---------- Public API ----------
	def build_payload(self) -> dict:
		"""Build one round payload by sampling codes until one succeeds."""
		filters = self.filters
		candidate_codes = list(self.file_list)
		return self._build_payload_for_filters(filters, candidate_codes)

	def get_filters(self) -> RoundFilterSettings:
		return self.filters

	def all_codes(self) -> list[str]:
		return list(self._all_codes)

	def set_filters(self, code: str | None = None, begin_date: str | None = None, end_date: str | None = None):
		filters = self._normalize_filters(code=code, begin_date=begin_date, end_date=end_date)
		candidate_codes = [filters.code] if filters.code else list(self._all_codes)
		if not candidate_codes:
			raise RuntimeError("没有可用的股票数据，请检查 base_feature 数据目录")
		self.filters = filters
		self.file_list = candidate_codes
		with self._cache_lock:
			self._filter_revision += 1
			self._next_payload = None
			self._next_payload_revision = self._filter_revision

	def filter_summary(self) -> str:
		code_text = self.filters.code or "全市场"
		if self.filters.code:
			code_name = stock_code_to_name(self.filters.code)
			if code_name:
				code_text = f"{self.filters.code}/{code_name}"
		if self.filters.begin_date and self.filters.end_date:
			date_text = f"{self.filters.begin_date} 至 {self.filters.end_date}"
		elif self.filters.begin_date:
			date_text = f"{self.filters.begin_date} 起"
		elif self.filters.end_date:
			date_text = f"{self.filters.end_date} 止"
		else:
			date_text = "全日期"
		return f"筛选: {code_text} | {date_text}"

	def consume_or_build(self) -> dict:
		"""Return a cached preloaded payload if available, otherwise build one now."""
		with self._cache_lock:
			payload = self._next_payload if self._next_payload_revision == self._filter_revision else None
			self._next_payload = None
			self._next_payload_revision = self._filter_revision
		if payload is not None:
			return payload
		return self.build_payload()

	def preload_next_round_async(self):
		"""Kick off a background thread to prefetch the next round's payload."""
		if self._preload_thread is not None and self._preload_thread.is_alive():
			return

		filters = self.filters
		candidate_codes = list(self.file_list)
		revision = self._filter_revision

		def _worker():
			try:
				payload = self._build_payload_for_filters(filters, candidate_codes)
			except Exception:
				payload = None
			if payload is None:
				return
			with self._cache_lock:
				if revision != self._filter_revision:
					return
				if self._next_payload is None:
					self._next_payload = payload
					self._next_payload_revision = revision

		self._preload_thread = threading.Thread(target=_worker, daemon=True)
		self._preload_thread.start()

	def store_payload(self, payload: dict):
		"""Store a payload prepared elsewhere (e.g. from the startup worker)."""
		with self._cache_lock:
			self._next_payload = payload
			self._next_payload_revision = self._filter_revision

	def _build_payload_for_filters(self, filters: RoundFilterSettings, candidate_codes: list[str]) -> dict:
		if not candidate_codes:
			raise RuntimeError("没有符合筛选条件的股票数据")

		for _ in range(self.max_attempts):
			code = random.choice(candidate_codes)
			try:
				seed = random.randint(0, 2**31 - 1)
				loader = build_round_loader(
					code=code,
					config=self.config,
					begin_date=filters.begin_date,
					sample_seed=seed,
				)
				batch = next(iter(loader))
				round_df = self._build_round_df_from_loader(batch)
			except Exception:
				continue
			if not self._round_df_matches_filters(round_df, filters):
				continue
			return {
				"df_all": round_df.copy(),
				"df_round": round_df,
				"batch": batch,
				"code": code,
				"start_idx": 0,
			}

		raise RuntimeError(f"没有找到满足条件的训练数据: {self.filter_summary()}")

	def _normalize_filters(
		self,
		code: str | None = None,
		begin_date: str | None = None,
		end_date: str | None = None,
	) -> RoundFilterSettings:
		normalized_code = self._normalize_code(code)
		normalized_begin = self._normalize_date(begin_date)
		normalized_end = self._normalize_date(end_date)
		if normalized_begin and normalized_end and normalized_begin > normalized_end:
			raise ValueError("开始日期不能晚于结束日期")
		return RoundFilterSettings(
			code=normalized_code,
			begin_date=normalized_begin,
			end_date=normalized_end,
		)

	def _normalize_code(self, code: str | None) -> str | None:
		if code is None:
			return None
		code_text = str(code).strip().lower()
		if not code_text:
			return None
		full_code = get_code_with_exchange(code_text) or code_text
		if full_code not in self._all_codes:
			raise ValueError(f"未找到股票代码: {code_text}")
		return full_code

	@staticmethod
	def _normalize_date(value: str | None) -> str | None:
		if value is None:
			return None
		text = str(value).strip()
		if not text:
			return None
		try:
			parsed = datetime.strptime(text, "%Y-%m-%d")
		except ValueError as exc:
			raise ValueError(f"日期格式错误: {text}，请使用 YYYY-MM-DD") from exc
		return parsed.strftime("%Y-%m-%d")

	@staticmethod
	def _round_df_matches_filters(round_df: pd.DataFrame, filters: RoundFilterSettings) -> bool:
		if round_df.empty:
			return False
		first_date = pd.Timestamp(round_df.iloc[0]["date"]).normalize()
		last_date = pd.Timestamp(round_df.iloc[-1]["date"]).normalize()
		if filters.begin_date and first_date < pd.Timestamp(filters.begin_date):
			return False
		if filters.end_date and last_date > pd.Timestamp(filters.end_date):
			return False
		return True

	# ---------- Internals ----------
	def _list_data_files(self) -> list:
		from AshareData.datautils.dataloaders.feature_build.model_ready import KLINE_NPY_DIR
		data_dir = Path(KLINE_NPY_DIR)
		files = sorted(p.name for p in data_dir.glob("*") if p.is_dir())
		if not files:
			raise FileNotFoundError(f"未找到数据文件: {data_dir}")
		return files

	@staticmethod
	def _build_round_df_from_loader(batch) -> pd.DataFrame:
		if not batch:
			raise ValueError("empty batch")

		date_int = batch["input_date"][0].detach().cpu().numpy().astype(np.int64)
		ohlc = batch["input_ohlc_price"][0].detach().cpu().numpy().astype(np.float64)
		volume = batch["input_volume"][0].detach().cpu().numpy().astype(np.float64)
		turn = batch["turn"][0].detach().cpu().numpy().astype(np.float64)
		uplimit = batch["is_uplimit"][0].detach().cpu().numpy().astype(np.float64)
		downlimit = batch["is_downlimit"][0].detach().cpu().numpy().astype(np.float64)

		if len(date_int) != TOTAL_BARS:
			raise ValueError(
				f"unexpected bar count from dataloader: {len(date_int)} (expected {TOTAL_BARS})"
			)

		df = build_ohlcv_df(date_int, ohlc, volume, turn, uplimit, downlimit)
		if df["date"].isna().any():
			raise ValueError("invalid dates from dataloader")
		return df


def build_ohlcv_df(date_int: np.ndarray, ohlc: np.ndarray, volume: np.ndarray,
				   turn: np.ndarray, uplimit: np.ndarray, downlimit: np.ndarray) -> pd.DataFrame:
	"""Build a standard OHLCV DataFrame from per-stock numpy arrays.

	Shared by ``RoundDataProvider`` (batch → single stock) and the live
	detail view (batch → multiple stocks).
	"""
	dates = pd.to_datetime(date_int.astype(str), format="%Y%m%d", errors="coerce")
	close = ohlc[:, 3]
	preclose = np.concatenate([[close[0]], close[:-1]], axis=0)
	pct_chg = np.where(np.abs(preclose) > 1e-8, (close - preclose) / preclose * 100.0, 0.0)
	return pd.DataFrame({
		"date": dates, "open": ohlc[:, 0], "high": ohlc[:, 1],
		"low": ohlc[:, 2], "close": ohlc[:, 3],
		"volume": volume, "turnoverRate": turn,
		"preclose": preclose, "pctChg": pct_chg,
		"is_uplimit": uplimit, "is_downlimit": downlimit, "isST": 0.0,
	}).reset_index(drop=True)


def limit_state(row: pd.Series) -> dict:
	"""Return up/down-limit and one-word-limit flags for a single OHLC row."""
	is_up_limit = bool(float(row.get("is_uplimit", 0.0)) > 0)
	is_down_limit = bool(float(row.get("is_downlimit", 0.0)) > 0)
	open_p = float(row.get("open", np.nan)) if "open" in row else np.nan
	high = float(row.get("high", np.nan)) if "high" in row else np.nan
	low = float(row.get("low", np.nan)) if "low" in row else np.nan
	close = float(row.get("close", np.nan)) if "close" in row else np.nan
	is_one_word = (
		pd.notna(open_p)
		and pd.notna(high)
		and pd.notna(low)
		and pd.notna(close)
		and abs(open_p - high) < 1e-8
		and abs(high - low) < 1e-8
		and abs(low - close) < 1e-8
	)
	return {
		"is_up_limit": is_up_limit,
		"is_down_limit": is_down_limit,
		"is_one_word": is_one_word,
	}


# INITIAL_BARS is re-exported for callers that want to compute machine-record offsets.
__all__ = ["RoundDataProvider", "RoundFilterSettings", "limit_state", "INITIAL_BARS"]
