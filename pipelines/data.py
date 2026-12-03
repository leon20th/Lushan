#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数据管线：bootcamp 全部数据获取的唯一入口（底层走 PPOFramework base_feature）.

- update_market_data   — 行情数据更新（kline 抓取 + PPO 特征重建脚本编排，输出经 on_line 回显）
- get_dataset_meta     — base_feature/meta.json
- build_predict_loader — 实盘预测 loader（next-trade-date 批次）
- build_round_loader   — 训练回合单股 loader
- load_stock_kline     — 详情页单股 K 线
- compute_seq_len      — 详情图窗口长度（最早操作 → last_date 覆盖）

数据源适配层见 pipelines/ppo_data_source.py（PPO base_feature → §3.1 批次契约）。
"""

import os
import subprocess
from bisect import bisect_right
from typing import Optional

from AshareData.utils.log_util import get_logger

from Lushan.pipelines.ppo_data_source import (
	KlineDataConfig,
	build_predict_next_trade_date_dataloader,
	build_single_code_dataloader,
	get_dataset_meta as _get_dataset_meta,
	load_single_stock_kline as _load_single_stock_kline,
)

logger = get_logger("Lushan.pipelines.data")

STATE_SEQ_LEN = 60  # state_model 滑窗长度

MARKET_DATA_SCRIPTS = [
	"run.sh",   # 仓库根统一流水线：update_all（ts kline（tushare）+m15+新闻+榜单 → build_all_feature）
]


def update_market_data(project_root: str, python_bin: str, cancel_event, on_line,
					   c1430: bool = False):
	"""按序执行 MARKET_DATA_SCRIPTS，输出经 *on_line(text, tag="")* 回显。

	tag: "header" / "ok" / "fail"（与终端配色一致）。取消时 kill 当前子进程并返回；
	脚本失败（非 0 退出）时打印 [FAIL] 并停止后续脚本。
	c1430=True（盘中 14:30~15:00）：改走轻量盘中链 [m15 --c1430 → update_c1430]，
	只更新今天 1430 快照所需（m15 今日 bar + kline/kline_1430 今天行），不跑全量。
	"""
	if c1430:
		steps = [
			("m15 盘中（今日→1430）", [python_bin, "-u",
				"AshareData/datautils/kline_scripts/m15/update_m15.py", "--c1430"]),
			("c1430 今日行增量", [python_bin, "-u",
				"AshareData/datautils/dataloaders/feature_build/update_c1430.py"]),
		]
	else:
		steps = [(rel, ["bash", rel]) for rel in MARKET_DATA_SCRIPTS]
	total = len(steps)
	for idx, (label, cmd) in enumerate(steps, 1):
		if cancel_event.is_set():
			return
		on_line(f"[{idx}/{total}] {label}", "header")

		script = os.path.join(project_root, cmd[-1])
		if cmd[0] == "bash" and not os.path.isfile(script):
			on_line(f"  [SKIP] 文件不存在: {script}", "fail")
			continue

		proc = subprocess.Popen(
			cmd,
			stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
			cwd=project_root,
			env={**os.environ, "PYTHON_BIN": python_bin})
		try:
			for raw in proc.stdout:
				if cancel_event.is_set():
					proc.kill()
					return
				line = raw.decode("utf-8", errors="replace")
				if "\r" in line:
					clean = line.split("\r")[-1].rstrip("\n")
					if clean:
						on_line(clean)
				elif line.strip():
					on_line(line.rstrip("\n"))
			proc.wait()
		except BaseException:
			proc.kill()
			proc.wait()
			raise
		if proc.returncode == 0:
			on_line(f"  [OK] {label}", "ok")
		else:
			on_line(f"  [FAIL] exit code {proc.returncode}", "fail")
			return


def get_dataset_meta() -> dict:
	"""base_feature/meta.json（latest_date 已规范为 YYYY-MM-DD）；不存在时返回 {}。"""
	return _get_dataset_meta() or {}


def build_predict_loader(seq_len: int, last_date: str, batch_size: int, num_workers: int,
						 strict_m15: bool = True):
	"""实盘预测 loader：按 seq_len 构造 next-trade-date 批次。"""
	return build_predict_next_trade_date_dataloader(
		config=KlineDataConfig(seq_len=seq_len), last_date=last_date,
		batch_size=batch_size, num_workers=num_workers, strict_m15=strict_m15)


def build_round_loader(code: str, config: KlineDataConfig, begin_date: Optional[str], sample_seed: int):
	"""训练回合 loader：单股、batch=1、无 worker（回合数据抽样）。"""
	return build_single_code_dataloader(
		code=code, config=config, batch_size=1, num_workers=0,
		begin_date=begin_date, end_date=None,
		sample_seed=sample_seed, order_seed=sample_seed, strict_m15=True)


def load_stock_kline(code: str, seq_len: int, last_date: str):
	"""详情页单股 K 线（最近 seq_len 根；None 表示无数据）。"""
	return _load_single_stock_kline(code, seq_len=seq_len, last_date=last_date)


def compute_seq_len(stocks_meta: dict, last_date: str, trade_dates: list) -> int:
	"""详情图窗口长度: 覆盖最早买卖操作到 last_date 的交易日数（state 60 + gap - 1）。"""
	earliest_op = None
	for rec in stocks_meta.values():
		for h in rec.get("history", []):
			d = h.get("date_int", 0)
			if d > 0 and (earliest_op is None or d < earliest_op):
				earliest_op = d

	if earliest_op and last_date:
		idx_start = bisect_right(trade_dates, str(earliest_op))
		idx_end = bisect_right(trade_dates, last_date.replace("-", ""))
		gap_days = max(0, idx_end - idx_start)
	else:
		gap_days = 0
	return STATE_SEQ_LEN + max(0, gap_days - 1)
