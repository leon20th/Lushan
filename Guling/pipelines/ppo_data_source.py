#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""boot_camp 数据源适配层：PPO base_feature 管线 → RL_LIVE_MODEL_PROTOCOL §3.1 批次契约。

2026-09-13 重写（用户要求）：**零绕过统一出口**——
- 一切批次样本一律经 AshareData.dataloader.
  build_train_and_val_dataloaders 构建的 val loader 取出（该函数 = 全项目唯一数据出口）；
- 不再持有 storage 单例、不再自建 Dataset、不再在适配层直读行情 parquet（旧实现三处全部删除）；
  展示快照（看K线 UI）改经统一出口模块的 load_single_stock_kline 快速单文件读（仅展示，不进模型输入）；
- 文件清单（*.parquet 文件名）与 meta.json 属「目录/版本级信息」，按目录读取。

批次仅含 §3.1 六键 + 展示用 "turn"/"code"：
	code(str list), input_date(B,T) int64, input_ohlc_price(B,T,4),
	input_volume(B,T), is_uplimit(B,T), is_downlimit(B,T), turn(B,T)
LoaderPPO 只读六键，特征在其内部由 PPO 管线现算 ⇒ machine/predictor 无需改动。

已知口径差异（相对旧 storage 适配层）：
- 窗口准入沿用管线口径：isST/isNew 过滤由 dataset 完成（m15 列在 base_feature 不存在）；
- 目标日范围 = [begin, next(end)]（比旧实现多尾日一天，由调用方过滤兜底）；
- 数据新鲜度以 base_feature/meta.json 为准。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd
import torch

from env_setting import ROOT
from AshareData.utils.exchanges_utils.a_open import get_trade_date_list
from AshareData.utils.exchanges_utils.stock_utils import code_list

DATA_DIR = f"{ROOT}/AshareData/dataset/built_data/base_feature"
SEQ_LEN = 60  # §3.1 特征段行数（与 loader 线模型一致）

_TRADE_DATES: Optional[np.ndarray] = None


@dataclass
class KlineDataConfig:
	"""旧 boot_camp 调用点兼容的 config（seq_len 语义 = 窗口总行数）。"""

	seq_len: int = 60
	data_dir: str = DATA_DIR
	begin_date: Optional[str] = None
	end_date: Optional[str] = None
	special_codes: List[str] = field(default_factory=list)
	max_codes: Optional[int] = None


# ==================================================================
# 基础工具（日历/日期；不触行情数据）
# ==================================================================
def _trade_dates() -> np.ndarray:
	global _TRADE_DATES
	if _TRADE_DATES is None:
		_TRADE_DATES = np.asarray([int(d) for d in get_trade_date_list()], dtype=np.int64)
	return _TRADE_DATES


def _to_date_int(value: Any) -> int:
	text = str(value).strip().replace("-", "").replace("/", "")
	return int(datetime.strptime(text[:8], "%Y%m%d").strftime("%Y%m%d"))


def _date_to_idx(value: Any) -> int:
	"""YYYYMMDD → 日历位置（非交易日取 bisect 位置，同 dataset 的 _date_to_idx_or_bisect）。"""
	return int(np.searchsorted(_trade_dates(), _to_date_int(value)))


# ==================================================================
# 唯一取数通道：build_train_and_val_dataloaders 的 val loader
# ==================================================================
def _build_val_loader(codes: List[str], total_rows: int,
					  begin_date: Optional[str], end_date: Optional[str],
					  need_m15: bool = False):
	"""val loader：每批 = 同一目标日、样本窗口 = total_rows 行（feature 段 + 未来段）。

	特征段固定 SEQ_LEN（< total_rows 时），窗口总长 = feature + horizon = total_rows；
	total_rows ≤ SEQ_LEN+1 时退化为 feature=total-1 / horizon=1（展示表等小窗场景）。
	"""
	from AshareData.dataloader import (
		KlineDataConfig as PPOConfig, build_train_and_val_dataloaders)

	total = int(total_rows)
	feat = min(SEQ_LEN, max(1, total - 1))
	horizon = max(1, total - feat)
	cfg = PPOConfig(feature_len=feat, special_codes=list(codes))
	_train_loader, val_loader = build_train_and_val_dataloaders(
		config=cfg, feature_len=feat, target_horizon=horizon,
		begin_date=begin_date, end_date=end_date,
		split_train_and_val_date=begin_date or "2005-01-01",
		need_m15=need_m15, batch_size=1, num_workers=0,
		val_batch_size=100000, val_sort_by_date=True, val_group_by_date=False)
	return val_loader


def _contract_of(batch: Dict[str, Any]) -> Dict[str, Any]:
	"""原始 batch（含 61/90 行列）→ §3.1 批次 dict（字段/量纲与旧适配层逐位同构）。"""
	tdi = batch["trade_date_idx"].numpy().astype(np.int64)
	cal = _trade_dates()
	cidx = batch["code_idx"].numpy().astype(np.int64)
	lim = batch["is_limit_up"].numpy().astype(np.float32)
	ohlc = np.stack([batch[c].numpy() for c in ("open", "high", "low", "close")],
					axis=-1).astype(np.float32)
	return {
		"code": [code_list[int(i)] for i in cidx[:, 0]],
		"input_date": torch.from_numpy(cal[tdi]),
		"input_ohlc_price": torch.from_numpy(ohlc),
		"input_volume": batch["volume"].float(),
		"is_uplimit": torch.from_numpy((lim > 0.5).astype(np.float32)),
		"is_downlimit": torch.from_numpy((lim < -0.5).astype(np.float32)),
		"turn": batch["turn"].float(),
	}


def _chunk_batch(batch: Dict[str, Any], chunk: int) -> List[Dict[str, Any]]:
	"""§3.1 批次按 chunk 行数切块（保留旧 DataLoader(batch_size) 的迭代粒度）。"""
	contract = _contract_of(batch)
	n = len(contract["code"])
	size = max(1, int(chunk))
	return [{k: ([v[i] for i in range(s, min(s + size, n))] if k == "code"
				 else v[s:min(s + size, n)])
			 for k, v in contract.items()}
			for s in range(0, n, size)]


# ==================================================================
# 旧 dataloader 的 boot_camp 接口（签名兼容）
# ==================================================================
def build_single_code_dataloader(
	code: str,
	config: Optional[KlineDataConfig] = None,
	batch_size: int = 64,
	num_workers: int = 4,
	begin_date: Optional[str] = None,
	end_date: Optional[str] = None,
	sample_ratio: float = 1.0,
	sample_seed: int = 0,
	order_seed: Optional[int] = None,
	strict_m15: bool = False,
	target_horizon: int = 1,
	target_date_explode: bool = False,
) -> List[Dict[str, Any]]:
	"""训练回合：单股、batch=1；按 sample_seed 均匀随机抽一个窗口（等价旧随机排列取首个）。"""
	code = str(code).strip()
	if not code:
		raise ValueError("code is required")
	if code not in code_list:
		raise KeyError(f"code 不在 base_feature 数据中: {code}")
	cfg = config or KlineDataConfig()
	loader = _build_val_loader([code], int(cfg.seq_len), begin_date, end_date)
	batches = list(loader)
	if not batches:
		raise ValueError(f"no valid windows for {code}")
	idx = int(np.random.RandomState(int(sample_seed)).randint(len(batches)))
	return [_contract_of(batches[idx])]


def build_predict_next_trade_date_dataloader(
	config: Optional[KlineDataConfig] = None,
	batch_size: int = 64,
	num_workers: int = 4,
	need_m15: bool = True,
	last_date: Optional[str] = None,
	strict_m15: bool = False,
) -> List[Dict[str, Any]]:
	"""实盘预测批次：末行日期 == last_date 的股票各一个整窗样本（经统一出口的 val loader）。"""
	cfg = config or KlineDataConfig()
	selected = str(last_date).strip() if last_date else str(get_dataset_meta(cfg).get("latest_date", ""))[:10]
	if not selected:
		raise ValueError("last_date 未指定且 meta.json 无 latest_date")
	loader = _build_val_loader([], int(cfg.seq_len), selected, selected,
							   need_m15=need_m15)
	last_idx = _date_to_idx(selected)
	out: List[Dict[str, Any]] = []
	for batch in loader:
		if int(batch["trade_date_idx"][0, -1]) != last_idx:
			continue
		out.extend(_chunk_batch(batch, batch_size))
	return out


def get_dataset_meta(config: Optional[KlineDataConfig] = None) -> Optional[Dict[str, Any]]:
	"""base_feature/meta.json，latest_date 规范为 "YYYY-MM-DD"（旧消费方 [:10] 切片）。"""
	cfg = config or KlineDataConfig()
	meta_path = os.path.join(cfg.data_dir, "meta.json")
	if not os.path.exists(meta_path):
		return None
	try:
		with open(meta_path, "r", encoding="utf-8") as f:
			meta = json.load(f)
	except Exception:
		return None
	latest = str(meta.get("latest_date", "")).strip().replace("-", "")[:8]
	if len(latest) == 8:
		meta["latest_date"] = f"{latest[:4]}-{latest[4:6]}-{latest[6:]}"
	return meta


def load_single_stock_kline(
	code: str,
	seq_len: int = 60,
	last_date: Optional[str] = None,
	data_dir: Optional[str] = None,
) -> Optional[pd.DataFrame]:
	"""末 seq_len 行 OHLCVT 展示表（12 列 schema）；直调统一出口模块的快速单文件读。

	纯看K线路径：不构建样本池/不加载 extra 特征表、不做窗口质量过滤；
	模型输入严禁走此函数（一切样本仍仅经 build_train_and_val_dataloaders）。
	"""
	from AshareData.dataloader import load_single_stock_kline as _fast_kline
	return _fast_kline(
		code, seq_len=int(seq_len), last_date=last_date,
		data_dir=data_dir or DATA_DIR)


def list_data_files(data_dir: Optional[str] = None) -> List[str]:
	"""全部可选 code（分页 npy 子目录名，目录级信息）。"""
	from AshareData.datautils.dataloaders.feature_build.model_ready import KLINE_NPY_DIR
	try:
		return sorted(d for d in os.listdir(KLINE_NPY_DIR)
					  if os.path.isdir(os.path.join(KLINE_NPY_DIR, d)))
	except OSError:
		return []
