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
import signal
import subprocess
from bisect import bisect_right
from typing import Optional

from AshareData.utils.log_util import get_logger

from Lushan.data.other_config import describe_choice, subprocess_gpu_env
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


def _stop_update_process(proc):
	"""停止整组更新进程并回收父进程，避免取消后 worker 继续改写行情。"""
	def stop(sig):
		try:
			if os.name == 'posix':
				os.killpg(proc.pid, sig)
			elif sig == signal.SIGTERM:
				proc.terminate()
			else:
				proc.kill()
		except ProcessLookupError:
			pass
	stop(signal.SIGTERM)
	try:
		proc.wait(timeout=5)
	except subprocess.TimeoutExpired:
		stop(signal.SIGKILL)
		proc.wait()
	# 父进程可能先退出，但同组 worker 仍在运行。
	if os.name == 'posix':
		stop(signal.SIGKILL)


def update_market_data(project_root: str, python_bin: str, cancel_event, on_line,
					   c1430: bool = False):
	"""按序执行 MARKET_DATA_SCRIPTS，输出经 *on_line(text, tag="")* 回显。

	tag: "header" / "ok" / "fail"。取消时 kill 当前子进程并返回；
	脚本失败（非 0 退出）时打印 [FAIL] 并停止后续脚本。
	c1430=True（盘中 14:30~15:00）：改走轻量盘中链 [m15 --c1430 → update_c1430]，
	只更新今天 1430 快照所需（m15 今日 bar + kline/kline_1430 今天行），不跑全量。
	"""
	if c1430:
		from AshareData.utils.exchanges_utils.a_open import get_target_trade_date
		target_date = get_target_trade_date(c1430=True)
		steps = [
			("m15 盘中（今日→1430）", [python_bin, "-u",
				"AshareData/datautils/kline_scripts/m15/update_m15.py", "--c1430"]),
			("c1430 今日行增量", [python_bin, "-u",
				"AshareData/datautils/dataloaders/feature_build/update_c1430.py",
				"--today", target_date]),
		]
	else:
		steps = [(rel, ["bash", rel]) for rel in MARKET_DATA_SCRIPTS]
	gpu_env = subprocess_gpu_env()
	if gpu_env:
		on_line(f"GPU 指定: {describe_choice()}", "header")
	total = len(steps)
	for idx, (label, cmd) in enumerate(steps, 1):
		if cancel_event.is_set():
			return
		on_line(f"[{idx}/{total}] {label}", "header")

		script = os.path.join(project_root, cmd[-1])
		if cmd[0] == "bash" and not os.path.isfile(script):
			raise FileNotFoundError(f"行情更新脚本不存在: {script}")

		proc = subprocess.Popen(
			cmd,
			stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
			cwd=project_root,
			start_new_session=(os.name == 'posix'),
			env={**os.environ, "PYTHON_BIN": python_bin, **gpu_env})
		# A silent subprocess may block readline indefinitely. Monitor cancellation
		# independently and let just one thread stop the process group.
		import threading
		finished = threading.Event()
		stopped = threading.Event()
		def watch_cancel():
			while not finished.wait(.2):
				if cancel_event.is_set():
					stopped.set()
					_stop_update_process(proc)
					return
		watcher = threading.Thread(target=watch_cancel, daemon=True)
		watcher.start()
		try:
			for raw in proc.stdout:
				if cancel_event.is_set():
					break
				line = raw.decode("utf-8", errors="replace")
				if "\r" in line:
					clean = line.split("\r")[-1].rstrip("\n")
					if clean:
						on_line(clean)
				elif line.strip():
					on_line(line.rstrip("\n"))
			proc.wait()
		except BaseException:
			finished.set()
			watcher.join()
			if not cancel_event.is_set():
				_stop_update_process(proc)
			raise
		finally:
			finished.set()
			watcher.join()
			proc.stdout.close()
		if cancel_event.is_set():
			if not stopped.is_set():
				_stop_update_process(proc)
			return
		if proc.returncode == 0:
			on_line(f"  [OK] {label}", "ok")
		else:
			on_line(f"  [FAIL] exit code {proc.returncode}", "fail")
			raise RuntimeError(f"行情更新失败：{label}（退出码 {proc.returncode}）")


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


def load_stock_kline(code: str, seq_len: int, last_date: str, c1430: bool = False):
    """详情页单股 K 线（最近 seq_len 根；None 表示无数据）。

    c1430=True：历史行一律日线终值（日线店已含盘中今日行——update_c1430 同步写
    kline/kline_1430 两店），仅「未收盘今日」的涨跌停标记改用 14:30 判板
    （updown_c1430）。不混用 1430 历史快照（2026-12-14 修正：顺灏股份 12-11
    曾显示 -1.61% 的 14:30 值，应为终值 -2.77%）。"""
    df = _load_single_stock_kline(code, seq_len=seq_len, last_date=last_date)
    if not c1430 or df is None or getattr(df, "empty", False):
        return df
    return _patch_intraday_marks(str(code), df)


def _patch_intraday_marks(code: str, df):
    """未收盘行（date > 夜间链 latest_date）的涨跌停标记 → updown_c1430（14:30 判板）。"""
    import numpy as np
    import pandas as pd
    from AshareData.paths import BUILT_DATA_DIR
    from AshareData.utils.exchanges_utils.a_open import get_trade_date_idx
    from AshareData.utils.exchanges_utils.stock_utils import get_code_idx
    latest = str(get_dataset_meta().get("latest_date", ""))
    if not latest:
        return df
    mask = (df["date"] > pd.Timestamp(latest)).to_numpy()
    if not mask.any():
        return df
    try:
        ci = int(get_code_idx(code))
    except Exception:
        return df
    d = f"{BUILT_DATA_DIR}/loader_npy_c1430/updown_c1430"
    if ci < 0 or not os.path.exists(f"{d}/keys.npy"):
        return df
    keys, vals = np.load(f"{d}/keys.npy"), np.load(f"{d}/vals.npy")
    up, dn = df["is_uplimit"].to_numpy(float), df["is_downlimit"].to_numpy(float)
    for i in np.nonzero(mask)[0]:
        t = get_trade_date_idx(df["date"].iloc[i].strftime("%Y%m%d"))
        if t <= 0:
            continue
        k = t * 100000 + ci
        p = int(np.searchsorted(keys, k))
        st = int(vals[p][0]) if (p < len(keys) and int(keys[p]) == k) else 0
        up[i] = 1.0 if st == 1 else 0.0
        dn[i] = 1.0 if st == -1 else 0.0
    df = df.copy()
    df["is_uplimit"], df["is_downlimit"] = up, dn
    return df


def load_stock_kline_1430(code: str, seq_len: int = 60, last_date: str = None):
    """单股 kline_1430 页 → 与 load_single_stock_kline 同 12 列展示表（14:30 口径）。"""
    import glob
    import json
    import numpy as np
    import pandas as pd
    from AshareData.paths import BUILT_DATA_DIR
    from AshareData.utils.exchanges_utils.a_open import get_trade_date_list
    from AshareData.utils.exchanges_utils.stock_utils import get_code_idx
    root = f"{BUILT_DATA_DIR}/loader_npy_c1430/kline_1430"
    key = str(code).strip()
    parts = sorted(glob.glob(f"{root}/{key}/part_*.npy"))
    if not parts:
        return None
    with open(f"{root}/columns.json", encoding="utf-8") as fh:
        cols = json.load(fh)["cols"]
    arr = np.concatenate([np.load(p, mmap_mode="r") for p in parts])
    ix = {c: cols.index(c) for c in
          ("trade_date_idx", "open", "high", "low", "close", "preclose",
           "volume", "turn", "pctChg", "isST")}
    cal = np.asarray([int(d) for d in get_trade_date_list()], dtype=np.int64)
    tdis = arr[:, ix["trade_date_idx"]].astype(np.int64)
    sel = str(last_date).strip().replace("-", "")[:8] if last_date else ""
    if len(sel) == 8 and sel.isdigit():
        keep = tdis < int(np.searchsorted(cal, int(sel), side="right"))
    else:
        keep = np.ones(len(tdis), dtype=bool)
    rows = np.nonzero(keep)[0]
    rows = rows[max(0, len(rows) - max(1, int(seq_len))):]
    tdis = tdis[rows]
    # 涨跌停标记 = 14:30 判板（updown_c1430 伪涨停键表），与实盘特征同口径。
    is_up = np.zeros(len(rows))
    is_dn = np.zeros(len(rows))
    try:
        ci = int(get_code_idx(code))
    except Exception:
        ci = -1
    ud = f"{BUILT_DATA_DIR}/loader_npy_c1430/updown_c1430"
    if ci >= 0 and os.path.exists(f"{ud}/keys.npy"):
        uk = np.load(f"{ud}/keys.npy")
        if len(uk):
            uv = np.load(f"{ud}/vals.npy")[:, 0]
            ks = tdis.astype(np.int64) * 100000 + ci
            pos = np.clip(np.searchsorted(uk, ks), 0, len(uk) - 1)
            st = np.where(uk[pos] == ks, uv[pos], 0)
            is_up = (st == 1).astype(float)
            is_dn = (st == -1).astype(float)
    return pd.DataFrame({
        "date": pd.to_datetime(cal[tdis].astype(str), format="%Y%m%d", errors="coerce"),
        "open": arr[rows, ix["open"]].astype(np.float64),
        "high": arr[rows, ix["high"]].astype(np.float64),
        "low": arr[rows, ix["low"]].astype(np.float64),
        "close": arr[rows, ix["close"]].astype(np.float64),
        "volume": arr[rows, ix["volume"]].astype(np.float64),
        "turnoverRate": arr[rows, ix["turn"]].astype(np.float64),
        "preclose": arr[rows, ix["preclose"]].astype(np.float64),
        "pctChg": arr[rows, ix["pctChg"]].astype(np.float64),
        "is_uplimit": is_up, "is_downlimit": is_dn,
        "isST": arr[rows, ix["isST"]].astype(np.float64),
    }).reset_index(drop=True)


def compute_seq_len(stocks_meta: dict, last_date: str, trade_dates: list) -> int:
	"""详情图窗口长度: 覆盖最早买卖操作到 last_date 的交易日数（state 60 + gap - 1）。"""
	earliest_op = None
	for rec in stocks_meta.values():
		fi = rec.get("hist_first_date_int")
		if fi:
			earliest_op = int(fi) if earliest_op is None else min(earliest_op, int(fi))
			continue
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
