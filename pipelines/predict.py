#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""模型预测管线：bootcamp 全部模型预测的唯一入口.

合并自原 services/machine.py（预测器管理 + 单批预测 + 回合缓存）与
services/live_prediction.py（实盘增量 rollout）：
- available_machine_model_keys / available_machine_single_stock_keys /
  available_machine_versions / default_machine_model_key / machine_model_label — 模型列表
- InferenceConfig / MachineAssistant — 设备与预测器管理、predict_batch、回合预测缓存
- int_to_datestr / compute_last_trade_return / run_live_prediction — 实盘预测管线

数据获取一律走 pipelines.data（build_predict_loader / STATE_SEQ_LEN），
本模块不直接依赖 model_framework.dataloader。
"""

from __future__ import annotations

import contextlib
import queue
import threading
import time
from typing import Any, Dict, Optional

from PPOFramework.kline_model.predict_registry import (
	DEFAULT_PPO_MODEL_KEY,
	available_baseline_model_keys,
	available_ppo_model_keys,
	available_ppo_model_versions,
	available_quality_model_keys,
	available_scanned_model_keys,
	normalize_ppo_model_key,
	ppo_model_label,
	single_stock_model_keys,
)

from AshareData.utils.log_util import get_logger
from env_setting import pick_device
from Lushan.pipelines.data import STATE_SEQ_LEN
from Lushan.pipelines.trade_quality import trade_quality_scores

logger = get_logger("Lushan.pipelines.predict")

def available_machine_model_keys() -> list[str]:
	return available_ppo_model_keys()


def available_machine_baseline_keys() -> list[str]:
	"""baseline_models 档案中的 PPO 臂（实盘工具栏「基线」源）。"""
	return available_baseline_model_keys()


def available_machine_scanned_keys() -> list[str]:
	"""models/ 目录扫描发现的模型（实盘工具栏「目前」源）。"""
	return available_scanned_model_keys()


def available_machine_quality_keys() -> list[str]:
	"""交易审美分系列（params 带 trade_score_coef>0，ts2/tso 目录）。"""
	return available_quality_model_keys()


def available_machine_single_stock_keys() -> list[str]:
	"""单股票策略模型短名（创建机器账号下拉框用；横截面模型不适用于单股回合）。"""
	return single_stock_model_keys()


def available_machine_versions(model_key: str, source: str = "全部") -> list[str]:
	"""模型可用版本（best/latest/epN）；source=「基线」时取档案内 ckpt。"""
	return available_ppo_model_versions(model_key, "baseline" if source == "基线" else "scanned")


def default_machine_model_key() -> str:
	return resolve_machine_model_key(None)


def resolve_machine_model_key(model_key: str | None = None) -> str:
	"""把模型键解析为「本机可用」的键；请求键不存在时回退到首个可用模型并告警。

	硬编码的 DEFAULT_PPO_MODEL_KEY（g10v18b:best）在不同机器上未必存在（模型集不同，
	如本机只有 g13dual10f*/g14dualh60*），原先会让启动直接 ValueError。这里保证总能
	返回一个可用键，避免「换台机器就启动不了」。
	"""
	try:
		return normalize_ppo_model_key(model_key)
	except ValueError:
		avail = available_ppo_model_keys()
		if not avail:
			raise
		fallback = avail[0]
		logger.warning(
			"模型 %s 在本机不可用 → 回退到 %s（可选: %s）",
			model_key or DEFAULT_PPO_MODEL_KEY, fallback, ", ".join(avail))
		return normalize_ppo_model_key(fallback)


def machine_model_label(model_key: str | None) -> str:
	"""模型显示名；键不可用时返回原键字符串（不抛错，避免 UI 因陈旧绑定崩溃）。"""
	try:
		return ppo_model_label(model_key)
	except Exception:
		return str(model_key or "")


class InferenceConfig:
	"""Auto-detected hardware parameters for inference."""

	def __init__(self, device: Optional[str] = None):
		import torch
		self.has_cuda: bool = torch.cuda.is_available()
		# auto：有 NVIDIA 用 cuda，Apple Silicon 用 mps（M5 实测前向与 CPU 逐位一致、约 2×），否则 cpu
		self.device: str = pick_device(device)
		if self.has_cuda and self.device.startswith("cuda"):
			dev_idx = torch.device(self.device).index or 0
			vram_gb = torch.cuda.get_device_properties(dev_idx).total_memory / (1024 ** 3)
			# Conservative batch sizes — attention layers scale quadratically.
			if vram_gb >= 24:
				self.batch_size: int = 256
			elif vram_gb >= 16:
				self.batch_size = 128
			elif vram_gb >= 8:
				self.batch_size = 64
			else:
				self.batch_size = 32
			self.num_workers: int = 4
			self.use_amp: bool = True
		else:
			self.batch_size = 64
			self.num_workers = 0
			self.use_amp = False

	def __repr__(self):
		return (f"InferenceConfig(device={self.device}, batch_size={self.batch_size}, "
				f"num_workers={self.num_workers}, amp={self.use_amp})")


class MachineAssistant:
	"""Lazy-loads the PPO predictor and caches per-round predictions."""

	def __init__(self, device: Optional[str] = None, model_key: str = DEFAULT_PPO_MODEL_KEY):
		# device 与 InferenceConfig 同口径（None → 有加速就用）；原先硬编码 "cpu" 会让
		# _ensure_predictor 另建一份 CPU 预测器，而实盘 rollout 走的是 mps/cuda。
		self.device = pick_device(device)
		self._model_key = resolve_machine_model_key(model_key)
		self._predictors: Dict[tuple, Any] = {}
		self._prediction = None
		self._summary = None
		self._round_key = None
		self._cache = {}
		self._inference_config: Optional[InferenceConfig] = None

	# ---------- Inference config (auto-detect once) ----------
	@property
	def inference_config(self) -> InferenceConfig:
		if self._inference_config is None:
			self._inference_config = InferenceConfig(self.device)
		return self._inference_config

	def set_device(self, device: Optional[str] = None) -> str:
		"""切换推理设备（「其他配置」→ GPU）；清空旧卡 predictor 缓存并释放显存。"""
		dev = pick_device(device)
		if dev != self.device:
			self.device = dev
			self._inference_config = None
			self._predictors.clear()
			release_gpu_cache()
			logger.info("MachineAssistant device → %s", dev)
		return self.device

	# ---------- Round lifecycle ----------
	def reset_for_new_round(self):
		self._prediction = None
		self._summary = None
		self._round_key = None
		self._cache.clear()

	def set_round_key(self, round_key):
		self._round_key = round_key

	@property
	def model_key(self):
		return self._model_key

	def set_model_key(self, model_key: str) -> bool:
		normalized = normalize_ppo_model_key(model_key)
		if normalized == self._model_key:
			return False
		self._model_key = normalized
		self.reset_for_new_round()
		return True

	@property
	def prediction(self):
		return self._prediction

	@property
	def summary(self):
		return self._summary

	def cache_prediction(self, batch, prediction, summary=None, round_key: str = None, model_key: str = None):
		if batch is None:
			return
		cache_key = self._cache_key(batch=batch, round_key=round_key, model_key=model_key)
		self._cache[cache_key] = (prediction, summary)

	def has_cached(self, batch, round_key: str = None) -> bool:
		"""该 batch 是否已有缓存结果（只查缓存，不触发计算）。"""
		if batch is None:
			return False
		return self._cache_key(batch=batch, round_key=round_key) in self._cache

	def ensure_prediction(self, batch, force: bool = False, round_key: str = None):
		"""Compute the prediction for ``batch`` if not already cached.

		后台线程完成时若 round_key 已不是当前局，只入缓存、不发布到 _prediction/_summary，
		避免旧任务结果覆盖当前局/回看视图。Returns the prediction dict (or ``None``).
		"""
		if batch is None:
			return None
		cache_key = self._cache_key(batch=batch, round_key=round_key)
		if cache_key in self._cache and not force:
			cached_prediction, cached_summary = self._cache[cache_key]
			if round_key is None or round_key == self._round_key:
				self._prediction = cached_prediction
				self._summary = cached_summary
			return cached_prediction
		predictor = self._ensure_predictor()
		prediction = predictor.predict(batch=batch, deterministic=True)
		summaries = prediction.get("summary")
		summary = summaries[0] if summaries else None
		self.cache_prediction(batch=batch, prediction=prediction, summary=summary, round_key=round_key)
		if round_key is None or round_key == self._round_key:   # 计算期间可能已切局 → 只入缓存
			self._prediction = prediction
			self._summary = summary
		return prediction

	# ---------- Predictor management ----------
	def _cache_key(self, batch, round_key: str = None, model_key: str = None):
		return (
			normalize_ppo_model_key(model_key or self._model_key),
			round_key or self._round_key,
			id(batch),
		)

	def _ensure_predictor(self):
		return self.get_predictor(self._model_key, self.device)

	def get_predictor(self, model_key: str, device: str = "cpu", source: str = "scanned"):
		"""Return a cached predictor for (model_key, device, source), creating if needed."""
		# 也可能来自持久化的 old 键（历史 round）→ 与本机可用集求交，避免「旧键就崩」
		norm_key = resolve_machine_model_key(model_key)
		cache_key = (norm_key, device, source)
		predictor = self._predictors.get(cache_key)
		if predictor is not None:
			return predictor
		# Import lazily so importing this module doesn't drag in torch etc.
		from PPOFramework.kline_model.predict_registry import (
			PredictPPOGeneral,
		)
		predictor = PredictPPOGeneral(model_key=norm_key, device=device, source=source)
		self._predictors[cache_key] = predictor
		return predictor

	# ---------- Unified batch prediction ----------
	def predict_batch(
		self,
		batch: dict,
		model_key: Optional[str] = None,
		device: Optional[str] = None,
		deterministic: bool = True,
		initial_states: Optional[list] = None,
		step_fraction_denominator: Optional[float] = None,
	) -> dict:
		"""Predict a single batch with full hardware optimization.

		Handles: device transfer, inference_mode, AMP autocast,
		and predictor lookup — all in one call.

		Args:
			batch: Dataloader batch dict.
			model_key: Model version (defaults to self._model_key).
			device: Target device (defaults to self.inference_config.device).
			deterministic: Whether to use greedy argmax actions.
			initial_states: Per-code carry_states for incremental rollout.
			step_fraction_denominator: Denominator for step_frac calculation.

		Returns:
			Prediction dict from the PPO model.
		"""
		import torch

		cfg = self.inference_config
		dev = device or cfg.device
		mk = model_key or self._model_key
		predictor = self.get_predictor(mk, dev)

		# Move tensors to device（非 cpu 一律对齐，含 mps；原先只看 has_cuda 会让 mps 下设备不一致）。
		if str(dev) != "cpu":
			batch = {k: v.to(dev) if isinstance(v, torch.Tensor) else v for k, v in batch.items()}

		# Build context managers for inference_mode + optional AMP.
		amp_ctx = (
			torch.autocast(device_type="cuda", dtype=torch.float16)
			if cfg.use_amp and dev.startswith("cuda")
			else contextlib.nullcontext()
		)

		with torch.inference_mode(), amp_ctx:
			return predictor.predict(
				batch=batch,
				deterministic=deterministic,
				initial_states=initial_states,
				step_fraction_denominator=step_fraction_denominator,
			)

	def rollout_range(self, start_date: str, end_date: str, carries: Optional[dict] = None,
					  model_key: Optional[str] = None, cancel_event=None, on_day=None,
					  fee_buy_bps: float = 0.0, fee_sell_bps: float = 0.0,
					  c1430: bool = False, flat_daily: bool = False,
					  source: str = "scanned") -> dict:
		"""实盘增量 rollout：一次回放 [start_date, end_date]（trainer eval 内核）。

		数据/决策均在后端 predict_ppo.LoaderPPO.rollout 内完成（复用 _eval_days）；
		返回 {code: {ops, final, summary}}。fee_* 为单票资金口径的双边费用（bps，缺省 0）。
		source=baseline 时从基线档案缓存目录加载（只读 baseline_models）。"""
		predictor = self.get_predictor(model_key or self._model_key, self.inference_config.device,
									  source=source)
		if not hasattr(predictor, "rollout"):
			raise RuntimeError("当前后端不支持 rollout（需 loader 线 predict_ppo.LoaderPPO）")
		try:
			return predictor.rollout(start_date, end_date, carries=carries,
									 cancel_event=cancel_event, on_day=on_day,
									 fee_buy_bps=fee_buy_bps, fee_sell_bps=fee_sell_bps,
									 use_c1430=c1430, flat_daily=flat_daily)
		finally:
			release_gpu_cache()

	def rollout_portfolio(self, start_date: str, end_date: str, n_slots: int = 8,
					  fee_buy_bps: float = 2.5, fee_sell_bps: float = 12.5,
					  sizing_mode: str = "cash_over_rem", initial_book=None,
					  model_key: Optional[str] = None, cancel_event=None, on_day=None,
					  c1430: bool = False, flat_daily: bool = False,
					  source: str = "scanned") -> dict:
		"""组合口径回放（loader 线 LoaderPPO.rollout_portfolio；trainer 同一账本）。"""
		predictor = self.get_predictor(model_key or self._model_key, self.inference_config.device,
									  source=source)
		if not hasattr(predictor, "rollout_portfolio"):
			raise RuntimeError("当前后端不支持组合回放（需 loader 线 predict_ppo.LoaderPPO）")
		try:
			return predictor.rollout_portfolio(start_date, end_date, n_slots=n_slots,
											   fee_buy_bps=fee_buy_bps, fee_sell_bps=fee_sell_bps,
											   sizing_mode=sizing_mode, initial_book=initial_book,
										   cancel_event=cancel_event, on_day=on_day,
									   use_c1430=c1430, flat_daily=flat_daily)
		finally:
			release_gpu_cache()


def int_to_datestr(d: int) -> str:
	"""Convert int date 20260810 → '2026-08-10'."""
	return f"{d // 10000}-{(d % 10000) // 100:02d}-{d % 100:02d}"


def compute_last_trade_return(ops: list, history: list, final_position: int, final_nav: float):
	"""Compute return of the most recent trade.

	- Holding (position=1): return from last buy to current nav.
	- Just sold (position=0): return from last buy to sell nav.
	Looks through current ops first, then falls back to history.
	"""
	def _find_last_buy_nav():
		"""Find nav_before of the last buy in ops, or nav from history."""
		for op in reversed(ops):
			if op.get("action") == "buy":
				return float(op.get("nav_before", 0))
		for entry in reversed(history):
			if entry.get("action") == "buy":
				return float(entry.get("nav", 0))
		return 0.0

	if final_position == 1:
		# Currently holding — return from last buy to now.
		buy_nav = _find_last_buy_nav()
		return (final_nav / buy_nav - 1.0) if buy_nav > 0 else 0.0

	# position == 0: just sold or never bought.
	# Find the sell nav from ops (the nav at sell time).
	sell_nav = 0.0
	for op in reversed(ops):
		if op.get("action") == "sell":
			sell_nav = float(op.get("nav", 0))
			break
	if sell_nav <= 0:
		return 0.0
	buy_nav = _find_last_buy_nav()
	return (sell_nav / buy_nav - 1.0) if buy_nav > 0 else 0.0


def release_gpu_cache() -> None:
	"""把 PyTorch 缓存池里的空闲块还给驱动（预测收尾调用）。

	实盘回放是「一天一批 = 全市场」：约 4961 只 × 61 bar × 928 维，单日输入就 ~1GiB，
	加上状态塔激活峰值好几 GB。PyTorch 默认把这些块留在缓存池里不还给驱动——
	算完看起来显存一直“满着”。已持有的模型/张量不受影响，只归还空闲块。
	"""
	import gc

	gc.collect()
	try:
		import torch

		if torch.cuda.is_available():
			torch.cuda.empty_cache()
	except Exception:
		pass


def run_live_prediction(machine, store, data, model_key: str, start_date: str, end_date: str,
					cancel_event: Optional[threading.Event] = None,
					progress_queue: Optional[queue.Queue] = None,
						fee_buy_bps: float = 0.0, fee_sell_bps: float = 0.0,
						c1430: bool = False,
						source: str = "scanned",
						record_key: str = "") -> tuple:
	"""Run PPO prediction for the date range [start_date, end_date].

	carry_state is derived from history at the trading day *before*
	start_date, so PPO's starting position always matches the history
	context — no more hold-with-position-change bugs.
	record_key=store 桶键（默认 model_key）：增量合并/承接读该桶的旧记录。
	"""
	import tqdm as _tqdm
	from bisect import bisect_left, bisect_right

	cfg = machine.inference_config
	state_seq_len = STATE_SEQ_LEN
	if cancel_event is None:
		cancel_event = threading.Event()
	if progress_queue is None:
		progress_queue = queue.Queue()
	rk = record_key or model_key

	# Compute gap_days = number of trading days in [start_date, end_date].
	trade_dates = data.get_trade_date_list()
	start_int = start_date.replace("-", "")
	end_int = end_date.replace("-", "")
	start_idx = bisect_left(trade_dates, start_int)
	end_idx = bisect_right(trade_dates, end_int)
	gap_days = max(0, end_idx - start_idx)
	seq_len = state_seq_len + max(0, gap_days - 1)

	logger.info("live prediction: start=%s end=%s gap=%d seq_len=%d %s",
				start_date, end_date, gap_days, seq_len, cfg)
	progress_queue.put(("log", (f"区间: {start_date} ~ {end_date}  交易日数={gap_days}  seq_len={seq_len}  batch_size={cfg.batch_size}", "step")))
	progress_queue.put(("log", ("开始预测…", "step")))

	# 数据与决策全部走 machine.rollout_range（trainer _eval_days 内核，一次区间回放）；
	# 该路径的 storage/loader 均由 build_train_and_val_dataloaders 统一出口产出。
	stock_records: Dict[str, dict] = {}
	existing_stocks = store.full_records(rk) if store.has_model(rk) else {}

	# ── Build carry_states from history at (start_date - 1 trading day).
	# This guarantees PPO starts with the same position as the history
	# context, eliminating the carry_state / history desync bug.
	prev_trade_day_int = trade_dates[start_idx - 1] if start_idx > 0 else None
	start_int_val = int(start_int)

	def _carry_from_history(code: str) -> Optional[dict]:
		"""窗口前一日（prev_td）的账户状态：nav/peak/entry/holding_age 全部由流水严格重建。

		2026-12-14 修复：旧版 peak/entry_price/holding_age 取自记录末端 carry_state
		（= 最新日状态），只要窗口不是「接在历史尾部往后推」就会把未来状态带回去
		（重跑/重看某段窗口时账户特征全错）；而 prev_td 前根本没有流水时返回 None，
		由 _carry_of 决定语义（空仓起，绝不拿末端 carry 叠加 → 修 723% 复利 bug）。
		"""
		hist = existing_stocks.get(code, {}).get("history", [])
		if not hist or prev_trade_day_int is None:
			return None
		prev_td = int(prev_trade_day_int)
		peak, last_buy_i, hit = 1.0, -1, -1
		for i, entry in enumerate(hist):
			d = int(entry.get("date_int", 0) or 0)
			if d > prev_td:
				break
			peak = max(peak, float(entry.get("nav", 1.0) or 1.0))
			if str(entry.get("action") or "") == "buy":
				last_buy_i = i
			hit = i
		if hit < 0:
			return None           # 窗口起点之前没有任何流水 → 空仓起（不用末端 carry）
		entry = hist[hit]
		nav = float(entry.get("nav", 1.0) or 1.0)
		position = int(entry.get("position", 0) or 0)
		# entry_price / holding_age：新流水逐日存了账户快照（2026-12-14 起），
		# 直接用；旧流水没有 → 用「最后一次买入日的收盘价」重建（买入按当日收盘成交）。
		if entry.get("entry_price") is not None:
			entry_price = float(entry.get("entry_price") or 0.0)
			holding_age = int(entry.get("holding_age", 0) or 0)
		else:
			entry_price = 0.0
			holding_age = 0
			if last_buy_i >= 0 and position > 0:
				_b = hist[last_buy_i]
				entry_price = float(_b.get("close", 0.0) or 0.0)
				holding_age = max(0, hit - last_buy_i)
		return {
			"position": position,
			"nav": nav,
			"peak_nav": peak,
			"step_index": int(entry.get("step_index", 0) or 0) or hit + 1,
			# loader 线（holding_age 账户）需要；v7/ndays 忽略多余键
			"entry_price": entry_price,
			"holding_age": holding_age,
		}

	progress_queue.put(("log", (f"seq_len={seq_len}  gap={gap_days}  batch_size={cfg.batch_size}", "step")))

	# ── 一次区间 rollout：完全复用 trainer 的 _eval_days 决策内核（与 run_eval 同径）。
	#    carry 语义（2026-12-14 修正）：
	#      · 窗口前一日有流水 → 从那个状态接续（增量向前推的正常路径）；
	#      · 窗口从历史起点之前开始（重跑/扩大窗口）→ **空仓 1.0 起**，由重放
	#        重建该段，历史按合并规则覆盖——旧版错误地回退到末端 carry_state，
	#        导致同一段收益被反复复合（实测 723% 假收益）；
	#      · 无任何历史（新票）→ 有 carry_state 旧记录时仍用其；否则空仓。
	def _carry_of(code):
		rec = existing_stocks.get(code, {})
		cs = _carry_from_history(code)
		if cs is not None:
			return cs
		if rec.get("history"):
			return None           # 窗口从头重放：空仓重算，绝不叠末端 carry
		return rec.get("carry_state")

	carries = {code: cs for code in existing_stocks if (cs := _carry_of(code))}

	_t_day0 = time.time()

	def _on_day(done, total):
		# 每个决策日都报（原为每 5 天一行 ⇒ 首轮 30 天有 20s 静默，极易被当成卡死），
		# 并带上已用/预计剩余时间。实测 4967 次进度写入 UI 累计仅 0.2s，无性能顾虑。
		el = time.time() - _t_day0
		eta = el / max(1, done) * (total - done)
		progress_queue.put(("log", (f"回放决策日 {done}/{total}  已用 {el:.0f}s  约剩 {eta:.0f}s", "")))
		progress_queue.put(("status", f"回放决策日 {done}/{total}（已用 {el:.0f}s，约剩 {eta:.0f}s）"))

	results = machine.rollout_range(
		start_date=start_date, end_date=end_date, carries=carries,
		model_key=model_key, cancel_event=cancel_event, on_day=_on_day,
		fee_buy_bps=fee_buy_bps, fee_sell_bps=fee_sell_bps, c1430=c1430, source=source)
	if not results:
		raise RuntimeError(
			f"截止 {end_date} 无可用股票数据（数据最新日期可能早于该日），请先更新行情数据")

	total_batches = len(results)
	pbar = _tqdm.tqdm(results.items(), total=total_batches, desc="Aggregate", unit="stocks")
	try:
		for batch_idx, (code, res) in enumerate(pbar):
			if cancel_event.is_set():
				progress_queue.put(("log", ("用户终止预测", "fail")))
				return stock_records, seq_len
			code_list = [code]
			prediction = {"summary": [res["summary"]],
						  "operation_records": [res["ops"]],
						  "final_states": [res["final"]]}

			for i in range(len(code_list)):
				code = code_list[i]
				summary = prediction["summary"][i] if i < len(prediction["summary"]) else {}
				ops = prediction["operation_records"][i] if i < len(prediction["operation_records"]) else []
				final_state = prediction["final_states"][i] if i < len(prediction["final_states"]) else {}

				last_op = ops[-1] if ops else {}
				# 展示原始（未掩码）softmax；旧记录无 raw 时回退掩码后分布。
				last_probs = (last_op.get("raw_action_probabilities")
							  or last_op.get("action_probabilities", {}))
				name = data.stock_code_to_name(code) or existing_stocks.get(code, {}).get("name", "")

				new_carry = {
					"position": int(final_state.get("position", 0)),
					"nav": float(final_state.get("nav", 1.0)),
					"peak_nav": float(final_state.get("peak_nav", 1.0)),
					"step_index": int(final_state.get("step_index", 0)),
					# loader 线（holding_age 账户）跨 predict 往返需要；v7/ndays 忽略
					"entry_price": float(final_state.get("entry_price", 0.0) or 0.0),
					"holding_age": int(final_state.get("holding_age", 0) or 0),
				}

				prev = existing_stocks.get(code, {})
				new_last_trade_ret = compute_last_trade_return(
					ops, prev.get("history", []),
					final_position=int(final_state.get("position", 0)),
					final_nav=float(final_state.get("nav", 1.0)))

				# Merge history: keep entries outside [start_int, end_int],
				# replace entries inside the range with new ops.
				history = [h for h in prev.get("history", [])
						   if h.get("date_int", 0) < start_int_val or h.get("date_int", 0) > int(end_int)]
				_base_step = int((carries.get(code) or {}).get("step_index", 0) or 0)
				for op in ops:
					op_date_int = int(op.get("date", 0))
					op_date_str = int_to_datestr(op_date_int) if op_date_int else end_date
					history.append({
						"date": op_date_str,
						"date_int": op_date_int,
						"action": op.get("action", "observe"),
						"nav": float(op.get("nav", 1.0)),
						"position": int(op.get("position_after", 0)),
					# 当日账户快照（2026-12-14 起）：重跑/接续窗口时 carry 严格由流水重建，
					# 不再依赖记录末端的 carry_state（旧版会把未来峰值/成本带回过去）。
					"close": op.get("close"),
					"entry_price": op.get("entry_price"),
					"peak_nav": op.get("peak_nav"),
					"holding_age": op.get("holding_age"),
					"step_index": (None if op.get("step_index") is None
								   else _base_step + int(op.get("step_index") or 0)),
					# 当日原始 softmax（与 last_action_probs 同口径）：供 K线悬浮窗逐日展示
					"probs": dict(op.get("raw_action_probabilities") or op.get("action_probabilities") or {}),
					})

				# 每笔平仓交易结算质量分（形状分−持有桶中心，与训练 reward 同公式）
				q_total, q_n = trade_quality_scores(history)

				stock_records[code] = {
					"name": name,
					"position": int(final_state.get("position", 0)),
					"terminal_return": float(summary.get("terminal_return", 0.0)),
					"nav": float(final_state.get("nav", 1.0)),
					# 交易次数按合并后流水重算（2026-12-14）：旧版 上轮计数+本轮 在
					# 重叠窗口重跑时反复累加（实测 42 笔 vs 真实 22 笔）。
					"trade_count": sum(1 for _h in history
									   if str(_h.get("action") or "") in ("buy", "sell")),
					"last_trade_return": new_last_trade_ret,
					"last_action": last_op.get("action", "observe"),
					"last_action_probs": {k: float(v) for k, v in last_probs.items()},
					"last_step_return": float(last_op.get("step_return", 0.0)),
					"quality_score": q_total,
					"quality_trades": q_n,
					"carry_state": new_carry,
					"history": history,
				}

			batch_msg = f"批次 {batch_idx+1}/{total_batches} | 已处理 {len(stock_records)} 只股票"
			progress_queue.put(("log", (batch_msg, "")))
			progress_queue.put(("status", batch_msg))

		pbar.set_postfix(stocks=len(stock_records))
		return stock_records, seq_len
	finally:
		pbar.close()


def _sanitize_portfolio_summary(summary: dict) -> dict:
	"""NaN/Inf → None（JSON 安全）。"""
	out = {}
	for k, v in summary.items():
		if isinstance(v, float) and (v != v or v in (float("inf"), float("-inf"))):
			out[k] = None
		else:
			out[k] = v
	return out


def _portfolio_ledger_to_records(ledger: dict, data,
								 prev: Optional[Dict[str, dict]] = None) -> Dict[str, dict]:
	"""组合回放 ledger → 实盘 store 的 per-stock 记录（**全市场**）。

	参与组合的股票：history 每天一条（买入/卖出/持有当日），nav = 该票在组合内期间的
	逐日复利净值（未持有日冻结）；terminal_return 含未实现（持仓中）。
	未参与组合的股票（全市场其余票）：归零账户 + 末决策日信号（last_action_probs 为
	**原始 softmax**，展示「模型原始偏好」，见 run_eval_portfolio 的 ledger["last"]）。
	last_action 一律取**末决策日动作**（ledger["last"] 的 action_id）：history 只记
	成交/持有日，早先已平仓的票若取 history 尾条会把几周前的旧卖出行当成「最后操作」；
	无决策信号（旧账本）时才回退 history 尾条。
	承接轮（ledger["initial"] 非空）：上轮持仓以快照为初值（nav/peak/entry_nav 连续）；
	prev = 上轮 records 时 history 按窗口起点累计（保留起点前旧条目，trade_count 累加）。
	"""
	from AshareData.utils.exchanges_utils.stock_utils import code_list
	from PPOFramework.kline_model.kline_ppo_model.predict_ppo import ACTION_NAMES

	dates = {int(k): int(v) for k, v in (ledger.get("date_of_di") or {}).items()}
	last_di = max(dates) if dates else 0
	events_by_di: Dict[int, list] = {}
	for di, j, a, px in ledger.get("events") or []:
		events_by_di.setdefault(int(di), []).append((int(j), str(a), float(px)))
	marks_by_di: Dict[int, list] = {}
	for di, j, r in ledger.get("marks") or []:
		marks_by_di.setdefault(int(di), []).append((int(j), float(r)))
	last_decision = ledger.get("last") or {}
	probs_by = ledger.get("probs") or {}      # "di:code_idx" -> 当日原始 softmax list（逐日补存）
	final_held = {int(j) for j in (ledger.get("final_held") or [])}

	st: Dict[int, dict] = {}

	def _s(j: int) -> dict:
		return st.setdefault(int(j), {
			"nav": 1.0, "peak": 1.0, "held": False, "entry_nav": None,
			"entry_price": 0.0, "entry_di": None, "last_closed": None, "count": 0,
			"history": [],
		})

	# 承接上轮：上轮影子账户以快照初值恢复（nav/peak 平仓后冻结仍进 policy 输入，
	# 未持仓但有交易史的票也要恢复；entry_di 用 holding_age 折算成窗口前偏移，仅影响
	# 输出 holding_age 的连续计数）。
	_di_vals = [int(d["di"]) for d in (ledger.get("days") or [])]
	first_di = min(_di_vals) if _di_vals else 0
	for _j, _a in ((ledger.get("initial") or {}).get("accounts") or {}).items():
		s = _s(int(_j))
		s["nav"] = max(1e-12, float(_a.get("nav") or 1.0))
		s["peak"] = max(float(_a.get("peak_nav") or s["nav"]), s["nav"])
		s["entry_nav"] = max(1e-12, float(_a.get("entry_nav") or 1.0))
		s["entry_price"] = max(0.0, float(_a.get("entry_price") or 0.0))
		if int(_a.get("position") or 0):
			s["held"] = True
			s["entry_di"] = first_di - max(0, int(_a.get("holding_age") or 0))

	for day in sorted(ledger.get("days") or [], key=lambda d: int(d["di"])):
		di = int(day["di"])
		date_int = dates.get(di, 0)
		date_str = int_to_datestr(date_int) if date_int else ""
		day_actions = {}
		# marks 先行（含逃生门 ST 强平时点的重估）：卖出结算净值先吃到末日腿；
		# 买入 entry_nav 取 mark 前净值（= 决策日收盘口径）；常规买卖与旧顺序逐位等价。
		pre_nav = {}
		for j, r in marks_by_di.get(di, []):
			s = _s(j)
			pre_nav[int(j)] = s["nav"]
			s["nav"] *= (1.0 + r)
			if s["nav"] > s["peak"]:
				s["peak"] = s["nav"]
		for j, a, px in events_by_di.get(di, []):
			s = _s(j)
			if a == "buy":
				s["held"], s["entry_nav"], s["entry_price"], s["entry_di"] = (
					True, pre_nav.get(int(j), s["nav"]), px, di)
			else:
				if s["held"] and s["entry_nav"]:
					s["last_closed"] = s["nav"] / s["entry_nav"] - 1.0
				s["held"], s["entry_nav"] = False, None
			s["count"] += 1
			day_actions[j] = a
		for j in set(day_actions) | {j for j, _ in marks_by_di.get(di, [])}:
			s = _s(j)
			if j in day_actions:
				act = day_actions[j]
			elif s["held"]:
				act = "hold"
			else:
				continue
			s["history"].append({
				"date": date_str, "date_int": int(date_int), "action": act,
				"nav": float(s["nav"]), "position": 1 if s["held"] else 0,
				"di": int(di),
				"probs": ({ACTION_NAMES[k]: float(v) for k, v in enumerate(probs_by.get(f"{di}:{j}") or [])}
						  if probs_by.get(f"{di}:{j}") else {}),
			})

	# 全市场：末决策日有信号的票即使从未参与组合也要出记录（归零账户 + 原始信号）。
	for j in last_decision:
		_s(int(j))

	records: Dict[str, dict] = {}
	for j, s in st.items():
		code = code_list[int(j)] if 0 <= int(j) < len(code_list) else str(j)
		held = int(j) in final_held
		nav = float(s["nav"])
		if held and s["entry_nav"]:
			last_ret = nav / s["entry_nav"] - 1.0
		else:
			last_ret = s["last_closed"]
		if last_ret is None:       # 从未交易（全市场新增记录）：无平仓收益
			last_ret = 0.0
		entry = last_decision.get(int(j))
		if entry and len(entry) >= 3:
			act_id, probs, probs_raw = int(entry[0]), list(entry[1]), list(entry[2])
		elif entry:
			act_id, probs, probs_raw = int(entry[0]), list(entry[1]), []
		else:
			act_id, probs, probs_raw = None, [], []
		sig_di = int(entry[3]) if (entry and len(entry) >= 4) else None
		sig_date = dates.get(sig_di, 0) if sig_di is not None else 0
		last_hist = s["history"][-1] if s["history"] else None
		if last_hist is not None and (
				act_id is None or (sig_di is not None and int(last_hist.get("date_int") or 0) > sig_date)):
			last_action_name = str(last_hist["action"])   # 更晚的实际操作（如 ST 强平）优先
		elif act_id is not None:
			last_action_name = ACTION_NAMES.get(act_id, "observe")
		else:
			last_action_name = "observe"
		probs_dict = {}
		for src in (probs_raw, probs):     # 展示原始 softmax；缺 raw（旧账本）回退掩码后
			if src:
				for idx, nm in ACTION_NAMES.items():
					if idx < len(src):
						probs_dict[nm] = float(src[idx])
				break
		holding_age = 0
		if held and s["entry_di"] is not None:
			holding_age = max(1, int(last_di) - int(s["entry_di"]) + 1)
		records[code] = {
			"name": data.stock_code_to_name(code) or "",
			"position": 1 if held else 0,
			"terminal_return": nav - 1.0,
			"nav": nav,
			"trade_count": int(s["count"]),
			"last_trade_return": last_ret,
			"last_action": last_action_name,
			"last_action_probs": probs_dict,
			"last_step_return": 0.0,
			"carry_state": {
				"position": 1 if held else 0,
				"nav": nav,
				"peak_nav": float(s["peak"]),
				"step_index": len(s["history"]),
				"entry_price": float(s["entry_price"] or 0.0),
				"holding_age": int(holding_age),
			},
			"history": s["history"],
		}
		p = (prev or {}).get(code) or {}
		if p:
			first_int = int(s["history"][0]["date_int"]) if s["history"] else None
			old = [h for h in (p.get("history") or [])
				   if first_int is None or int(h.get("date_int") or 0) < first_int]
			records[code]["history"] = old + s["history"]
			records[code]["trade_count"] = int(p.get("trade_count") or 0) + int(s["count"])
		q_total, q_n = trade_quality_scores(records[code]["history"])
		records[code]["quality_score"] = q_total
		records[code]["quality_trades"] = q_n
	return records


def run_live_prediction_portfolio(machine, store, data, model_key: str,
								  start_date: str, end_date: str,
								  n_slots: int = 8, fee_buy_bps: float = 2.5,
								  fee_sell_bps: float = 12.5,
								  sizing_mode: str = "cash_over_rem",
								  cancel_event: Optional[threading.Event] = None,
								  progress_queue: Optional[queue.Queue] = None,
								  c1430: bool = False,
				  source: str = "scanned",
				  record_key: str = ""):
	"""组合口径实盘回放（run_eval_portfolio 同一账本）→ (records, seq_len, extra_meta)。

	承接：上轮末账本快照（meta["book_end"]，按 model_key 隔离）在 start 晚于
	上轮末决策日时回灌（影子账户 + 现金/每仓市值）——增量窗口从真实持仓续算；
	窗口重叠（start ≤ 上轮末日）则忽略快照按空账户重放。承接轮的 records 与上轮
	history/trade_count 累计。[extra_meta["book_end"]] 供下一轮承接（取消不落库）。
	record_key=store 桶键（默认 model_key）：承接/累加读该桶的旧账本与旧记录。
	"""
	from bisect import bisect_left, bisect_right

	if cancel_event is None:
		cancel_event = threading.Event()
	if progress_queue is None:
		progress_queue = queue.Queue()
	rk = record_key or model_key
	trade_dates = data.get_trade_date_list()
	start_int = start_date.replace("-", "")
	end_int = end_date.replace("-", "")
	start_idx = bisect_left(trade_dates, start_int)
	end_idx = bisect_right(trade_dates, end_int)
	gap_days = max(0, end_idx - start_idx)
	seq_len = STATE_SEQ_LEN + max(0, gap_days - 1)
	progress_queue.put(("log", (f"组合口径回放: {start_date} ~ {end_date}  "
									f"N={n_slots} fee={fee_buy_bps}/{fee_sell_bps}bps  交易日={gap_days}", "step")))
	# ── 承接上轮：读该 model_key 的末账本快照（start ≤ 上轮末日时忽略，避免用未来状态重放）。
	prev_meta = (store.model_meta(rk)
				 if (store is not None and store.has_model(rk)) else {})
	prev_records = store.full_records(rk) if prev_meta else {}
	prev_book = prev_meta.get("book_end") or {}
	initial_book = None
	if prev_book.get("accounts"):
		from AshareData.utils.exchanges_utils.stock_utils import code_list
		prev_end_int = str(prev_book.get("date") or "").replace("-", "")
		if prev_end_int and start_int > prev_end_int:
			accts = {}
			for code, a in (prev_book.get("accounts") or {}).items():
				try:
					accts[code_list.index(code)] = a
				except ValueError:
					continue
			if accts:
				initial_book = {"nav_level": float(prev_book.get("nav_level") or 1.0),
								"cash": float(prev_book.get("cash") or 0.0),
								"accounts": accts}
				_gap = start_idx - bisect_right(trade_dates, prev_end_int)
				_n_held = sum(1 for a in accts.values() if a.get("position"))
				progress_queue.put(("log", (
					f"承接上一轮 {prev_book.get('date')}: 持仓 {_n_held} 只 / 账户 {len(accts)} 只 / 现金 "
					f"{float(prev_book.get('cash') or 0.0) / max(1e-12, float(prev_book.get('nav_level') or 1.0)) * 100:.1f}%"
					+ (f"（与起始日间隔 {_gap} 个交易日，空档期收益不计）" if _gap else ""), "step")))
		else:
			progress_queue.put(("log", (
				f"承接忽略：起始日 {start_date} 未晚于上轮末决策日 {prev_book.get('date')}，按空账户重放", "fail")))
	result = machine.rollout_portfolio(
		start_date=start_date, end_date=end_date,
		n_slots=int(n_slots), fee_buy_bps=float(fee_buy_bps),
		fee_sell_bps=float(fee_sell_bps), sizing_mode=str(sizing_mode),
		initial_book=initial_book,
		model_key=model_key, cancel_event=cancel_event,
		c1430=c1430, source=source,
		on_day=(lambda done, total: progress_queue.put(
			("status", f"组合回放 {done}/{total}"))))
	ledger = result.get("ledger") or {}
	summary = _sanitize_portfolio_summary(result.get("summary") or {})
	records = _portfolio_ledger_to_records(
		ledger, data, prev=prev_records if initial_book else None)
	_port_q = sum(float(r.get("quality_score") or 0.0) for r in records.values())
	_port_n = sum(int(r.get("quality_trades") or 0) for r in records.values())
	summary["port_quality_score"] = _port_q
	summary["port_quality_trades"] = _port_n
	extra_meta = {
		"mode": "portfolio",
		"portfolio": summary,
		"n_slots": int(n_slots),
		"fee_buy_bps": float(fee_buy_bps),
		"fee_sell_bps": float(fee_sell_bps),
		"sizing_mode": str(sizing_mode),
		"c1430": bool(c1430),
	}
	be = ledger.get("book_end") or {}
	if be and not ledger.get("cancelled"):
		# 末账本快照（code 键）→ store meta，供下一次增量更新承接。
		from AshareData.utils.exchanges_utils.stock_utils import code_list
		extra_meta["book_end"] = {
			"date": int_to_datestr(int(be.get("date") or 0)) if be.get("date") else "",
			"nav_level": float(be.get("nav_level") or 1.0),
			"cash": float(be.get("cash") or 0.0),
			"n_slots": int(be.get("n_slots") or n_slots),
			"fee_buy_bps": float(be.get("fee_buy_bps") or 0.0),
			"fee_sell_bps": float(be.get("fee_sell_bps") or 0.0),
			"sizing_mode": str(be.get("sizing_mode") or sizing_mode),
			"accounts": {code_list[int(j)]: a
						 for j, a in (be.get("accounts") or {}).items()
						 if 0 <= int(j) < len(code_list)},
		}
	if ledger.get("cancelled"):
		progress_queue.put(("log", (
			f"组合回放已终止: 已回放 {len(ledger.get('days') or [])}/"
			f"{int(float(summary.get('port_steps') or 0))} 决策日，结果未保存。", "fail")))
	else:
		progress_queue.put(("log", (
			f"组合回放完成: 参与股票 {len(records)} 只 | 净值 "
			f"{float(summary.get('port_final_nav') or 1.0):.4f} | 超额 "
			f"{float(summary.get('port_excess_ret') or 0.0) * 100:+.2f}%", "ok")))
	return records, seq_len, extra_meta


def run_live_prediction_flat(machine, store, data, model_key: str, record_key: str,
							 start_date: str, end_date: str,
							 is_portfolio: bool = False, n_slots: int = 8,
							 fee_buy_bps: float = 0.0, fee_sell_bps: float = 0.0,
							 sizing_mode: str = "cash_over_rem",
							 cancel_event: Optional[threading.Event] = None,
							 progress_queue: Optional[queue.Queue] = None,
							 c1430: bool = False,
							 source: str = "scanned") -> tuple:
	"""空仓模式回放：逐日独立（每日空仓起始、不承接前日），收益类一律按 0 记。

	实现 = 一次连续 rollout + `flat_daily=True`（决策内核 `_eval_days` 每决策日重置账户），
	代码完全复用连续回放（已对拍逐位等价：单票/组合双口径 4901 票 0 字段差）。
	history/trade_count 跨日累计（区间内旧条目替换、区间外保留）；position/last_action
	取各票最后出现日（末 op），terminal_return/nav/last_trade_return/quality_* 置 0/平价——
	与「第二天不考虑前一天，都是按空仓算」一致。
	"""
	from bisect import bisect_left, bisect_right

	if cancel_event is None:
		cancel_event = threading.Event()
	if progress_queue is None:
		progress_queue = queue.Queue()
	trade_dates = data.get_trade_date_list()
	start_int = start_date.replace("-", "")
	end_int = end_date.replace("-", "")
	start_idx = bisect_left(trade_dates, start_int)
	end_idx = bisect_right(trade_dates, end_int)
	gap_days = max(0, end_idx - start_idx)
	seq_len = STATE_SEQ_LEN + max(0, gap_days - 1)
	progress_queue.put(("log", (f"空仓模式回放: {start_date} ~ {end_date}  交易日={gap_days}  "
								f"每日空仓起始、不承接前日（{'资金池' if is_portfolio else '单票资金'}口径）", "step")))

	existing = store.full_records(record_key) if store.has_model(record_key) else {}
	records: Dict[str, dict] = {}
	_t0 = time.time()

	def _on_day(done: int, total: int):
		progress_queue.put(("status", f"空仓回放 {done}/{total}"))
		progress_queue.put(("log", (f"空仓回放 ({done}/{total}  已用 {time.time() - _t0:.0f}s)", "")))

	# 单次连续 rollout + flat_daily（决策内核每日重置账户）：完全复用连续回放代码，
	# 逐日空仓语义由 flat_daily 一个参数保证（已对拍逐位等价）。
	if is_portfolio:
		res = machine.rollout_portfolio(
			start_date=start_date, end_date=end_date, n_slots=int(n_slots),
			fee_buy_bps=float(fee_buy_bps), fee_sell_bps=float(fee_sell_bps),
			sizing_mode=str(sizing_mode), initial_book=None,
			model_key=model_key, cancel_event=cancel_event, on_day=_on_day,
			c1430=c1430, source=source, flat_daily=True)
		day_recs = _portfolio_ledger_to_records(res.get("ledger") or {}, data)
		rows = [(code,
				 [{"date": str(h.get("date") or ""), "date_int": int(h.get("date_int") or 0),
				   "action": str(h.get("action") or "observe"), "nav": 1.0,
				   "position": int(h.get("position", 0) or 0)} for h in dr.get("history", [])],
				 int(dr.get("position", 0) or 0), str(dr.get("last_action") or "observe"),
				 dict(dr.get("last_action_probs") or {}), int(dr.get("trade_count", 0) or 0))
				for code, dr in day_recs.items()]
	else:
		res = machine.rollout_range(
			start_date=start_date, end_date=end_date, carries=None, model_key=model_key,
			cancel_event=cancel_event, on_day=_on_day, fee_buy_bps=float(fee_buy_bps),
			fee_sell_bps=float(fee_sell_bps), c1430=c1430, source=source, flat_daily=True)
		rows = []
		for code, r in res.items():
			ops = r.get("ops") or []
			if not ops:
				continue
			last_op = ops[-1]
			probs = (last_op.get("raw_action_probabilities")
					 or last_op.get("action_probabilities") or {})
			norm_hist = [{"date": int_to_datestr(int(op.get("date") or 0)) if op.get("date") else "",
						  "date_int": int(op.get("date") or 0),
						  "action": str(op.get("action") or "observe"), "nav": 1.0,
						  "position": int(op.get("position_after", 0) or 0),
						  "probs": dict(op.get("raw_action_probabilities") or op.get("action_probabilities") or {})} for op in ops]
			# flat_daily：position 取末 op 的 position_after（final 是区间末重置后状态，不可用）
			rows.append((code, norm_hist,
						 int(last_op.get("position_after", 0) or 0),
						 str(last_op.get("action") or "observe"),
						 {k: float(v) for k, v in probs.items()},
						 int((r.get("summary") or {}).get("trade_count", 0) or 0)))
	for code, hist, pos, act, probs, ntr in rows:
		rec = records.setdefault(code, {
			"name": data.stock_code_to_name(code) or existing.get(code, {}).get("name", ""),
			"position": 0, "terminal_return": 0.0, "nav": 1.0, "trade_count": 0,
			"last_trade_return": 0.0, "last_action": "observe", "last_action_probs": {},
			"last_step_return": 0.0, "quality_score": 0.0, "quality_trades": 0,
			"history": []})
		rec["position"] = pos
		rec["last_action"] = act
		rec["last_action_probs"] = probs
		rec["trade_count"] += ntr
		rec["history"].extend(hist)

	if not records:
		raise RuntimeError(f"{start_date}~{end_date} 无可用交易日/股票数据，未更新")
	# 合并旧桶：区间内旧条目替换、区间外保留（与连续实盘同口径）；trade_count 累计。
	start_int_val, end_int_val = int(start_int), int(end_int)
	for code, rec in records.items():
		prev = existing.get(code, {})
		old = [h for h in prev.get("history", [])
			   if int(h.get("date_int") or 0) < start_int_val
			   or int(h.get("date_int") or 0) > end_int_val]
		rec["history"] = old + rec["history"]
		rec["trade_count"] = int(prev.get("trade_count") or 0) + rec["trade_count"]
	return records, seq_len
