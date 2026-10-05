#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JSON-backed history store for the K-line boot camp.

Owns user account rounds, a nested ``__robots__`` dict with per-robot buckets,
and a ``__meta__`` section that remembers the last-active user/robot account.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from Lushan.services.constants import (
	DEFAULT_ROBOT_ACCOUNT,
	MAX_HISTORY_ROUNDS,
	META_KEY,
	ROBOT_ACCOUNT_KEY,
	ROBOTS_KEY,
	START_CASH,
)
from RegimeFramework.regime_models.regime_denoise_notrade_multitask_conformer_macd.predict_ppo_general import (
	DEFAULT_PPO_MODEL_KEY,
	normalize_ppo_model_key,
)
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.history_store")


def _normalize_bound_model_key(model_key: str | None) -> str:
	"""已绑定模型 key 的宽容归一化：注册表已下线的旧模型回落到「本机可用」的模型。

	回落目标必须也是本机可用的键——此前直接回落 DEFAULT_PPO_MODEL_KEY，若该默认键
	在本机同样不存在（模型集不同）会二次报错，导致启动失败。
	"""
	try:
		return normalize_ppo_model_key(model_key)
	except ValueError:
		from Lushan.pipelines.predict import resolve_machine_model_key
		fallback = resolve_machine_model_key(None)
		logger.warning("robot 绑定的模型已下线: %s → 回落 %s", model_key, fallback)
		return fallback


class HistoryStore:
	def __init__(self, path: Path, default_account: str = "Buffett", default_robot_account: str = DEFAULT_ROBOT_ACCOUNT):
		self.path = Path(path)
		self.default_account = default_account
		self.default_robot_account = default_robot_account
		self.data = self._load_from_disk()
		# Drop the legacy single robot bucket — replaced by the __robots__ dict.
		self.data.pop(ROBOT_ACCOUNT_KEY, None)

	# ---------- IO ----------
	def _load_from_disk(self) -> dict:
		if not self.path.exists():
			return {}
		try:
			with self.path.open("r", encoding="utf-8") as f:
				data = json.load(f)
			if isinstance(data, dict):
				return data
		except Exception:
			return {}
		return {}

	def save(self, current_account: str, current_robot_account: str = None):
		self._meta()["last_account"] = current_account
		if current_robot_account:
			self._meta()["last_robot_account"] = current_robot_account
		self.path.parent.mkdir(parents=True, exist_ok=True)
		with self.path.open("w", encoding="utf-8") as f:
			json.dump(self.data, f, ensure_ascii=False, indent=2)

	# ---------- Meta / accounts ----------
	def _meta(self) -> dict:
		meta = self.data.get(META_KEY)
		if not isinstance(meta, dict):
			meta = {}
			self.data[META_KEY] = meta
		return meta

	def _accounts_view(self) -> dict:
		"""Return only user accounts, hiding meta and reserved keys."""
		return {k: v for k, v in self.data.items() if k != META_KEY and not str(k).startswith("__")}

	def account_names(self) -> list:
		return sorted(self._accounts_view().keys())

	def ensure_account(self, name: str):
		if not name or name == META_KEY:
			return
		if name not in self.data:
			self.data[name] = {"rounds": []}

	def remove_account(self, name: str):
		self.data.pop(name, None)

	def resolve_initial_account(self) -> str:
		accounts = self._accounts_view()
		meta = self.data.get(META_KEY, {})
		last_account = meta.get("last_account") if isinstance(meta, dict) else None
		if last_account and last_account in accounts:
			return last_account
		if self.default_account in accounts:
			return self.default_account
		if accounts:
			return sorted(accounts.keys())[0]
		return self.default_account

	# ---------- Rounds ----------
	def rounds_for(self, account: str) -> list:
		self.ensure_account(account)
		return self.data[account].get("rounds", [])

	def clear_account_rounds(self, account: str):
		self.ensure_account(account)
		self.data[account]["rounds"] = []

	def latest_final_asset(self, account: str) -> float:
		return _latest_asset_from_rounds(self.rounds_for(account))

	def append_round(self, account: str, record: dict):
		self.ensure_account(account)
		rounds = self.data[account].setdefault("rounds", [])
		rounds.append(record)
		# Cap history to avoid unbounded file growth.
		if len(rounds) > MAX_HISTORY_ROUNDS:
			self.data[account]["rounds"] = rounds[-MAX_HISTORY_ROUNDS:]

	# ---------- Robot accounts ----------
	def _robots(self) -> dict:
		bucket = self.data.get(ROBOTS_KEY)
		if not isinstance(bucket, dict):
			bucket = {}
			self.data[ROBOTS_KEY] = bucket
		return bucket

	def robot_account_names(self) -> list:
		return sorted(self._robots().keys())

	def ensure_robot_account(self, name: str, model_key: str | None = None):
		if not name:
			return
		robots = self._robots()
		entry = robots.get(name)
		normalized_model_key = normalize_ppo_model_key(model_key) if model_key is not None else None
		if not isinstance(entry, dict):
			entry = {"rounds": []}
			robots[name] = entry
			entry["model_key"] = normalized_model_key or DEFAULT_PPO_MODEL_KEY
		if not isinstance(entry.get("rounds"), list):
			entry["rounds"] = []
		existing_model_key = entry.get("model_key")
		if existing_model_key is None:
			entry["model_key"] = normalized_model_key or DEFAULT_PPO_MODEL_KEY
			return
		existing_model_key = _normalize_bound_model_key(existing_model_key)
		entry["model_key"] = existing_model_key
		if normalized_model_key is not None and normalized_model_key != existing_model_key:
			raise ValueError(f"模型账号 {name} 已绑定模型 {existing_model_key}，创建后不可更改")

	def robot_account_model_key(self, name: str) -> str:
		entry = self._robot_entry(name)
		return _normalize_bound_model_key(entry.get("model_key", DEFAULT_PPO_MODEL_KEY))

	def set_robot_account_model_key(self, name: str, model_key: str):
		entry = self._robot_entry(name)
		normalized_model_key = normalize_ppo_model_key(model_key)
		existing_model_key = entry.get("model_key")
		if existing_model_key is None:
			entry["model_key"] = normalized_model_key
			return
		existing_model_key = _normalize_bound_model_key(existing_model_key)
		entry["model_key"] = existing_model_key
		if normalized_model_key != existing_model_key:
			raise ValueError(f"模型账号 {name} 已绑定模型 {existing_model_key}，创建后不可更改")

	def remove_robot_account(self, name: str):
		self._robots().pop(name, None)

	def resolve_initial_robot_account(self) -> str:
		robots = self._robots()
		meta = self.data.get(META_KEY, {})
		last = meta.get("last_robot_account") if isinstance(meta, dict) else None
		if last and last in robots:
			return last
		if self.default_robot_account in robots:
			return self.default_robot_account
		if robots:
			return sorted(robots.keys())[0]
		return self.default_robot_account

	def robot_rounds_for(self, name: str) -> list:
		return self._robot_entry(name).get("rounds", [])

	def clear_robot_account_rounds(self, name: str):
		self._robot_entry(name)["rounds"] = []

	def latest_robot_final_asset(self, name: str) -> float:
		return _latest_asset_from_rounds(self.robot_rounds_for(name))

	def append_robot_round(self, name: str, record: dict):
		rounds = self._robot_entry(name).setdefault("rounds", [])
		rounds.append(record)
		if len(rounds) > MAX_HISTORY_ROUNDS:
			self._robots()[name]["rounds"] = rounds[-MAX_HISTORY_ROUNDS:]

	def _robot_entry(self, name: str) -> dict:
		self.ensure_robot_account(name)
		return self._robots()[name]


def summarize_rounds(rounds: list) -> dict:
	"""Aggregate a list of round records for display in the sidebar."""
	return _summarize_asset_chain(rounds)


def summarize_robot_rounds(rounds: list) -> dict:
	"""Aggregate robot rounds (records always carry ``pnl``/``strategy_ret``)."""
	return _summarize_asset_chain(rounds)


def _summarize_asset_chain(rounds: list) -> dict:
	count = len(rounds)
	if count == 0:
		return {
			"count": 0,
			"total_pnl": 0.0,
			"total_return": 0.0,
			"win_rate": 0.0,
			"start_asset": START_CASH,
			"final_asset": START_CASH,
		}

	start_asset = _first_positive_start_asset(rounds)
	running_asset = start_asset
	win_count = 0
	for record in rounds:
		record_ret = _record_return(record)
		if record_ret > 0:
			win_count += 1

		record_start = _positive_float(record.get("start_asset"))
		record_final = _positive_float(record.get("final_asset"))
		if record_start is not None and record_final is not None and _approx_equal(record_start, running_asset):
			running_asset = record_final
			continue
		running_asset *= 1.0 + record_ret

	total_return = running_asset / start_asset - 1.0 if start_asset > 0 else 0.0
	total_pnl = running_asset - start_asset
	return {
		"count": count,
		"total_pnl": total_pnl,
		"total_return": total_return,
		"win_rate": win_count / count,
		"start_asset": start_asset,
		"final_asset": running_asset,
	}


def _latest_asset_from_rounds(rounds: list) -> float:
	summary = _summarize_asset_chain(rounds)
	asset = float(summary.get("final_asset", START_CASH))
	if not math.isfinite(asset) or asset <= 0:
		return START_CASH
	return asset


def _first_positive_start_asset(rounds: list) -> float:
	for record in rounds:
		asset = _positive_float(record.get("start_asset"))
		if asset is not None:
			return asset
	return START_CASH


def _record_return(record: dict) -> float:
	try:
		value = float(record.get("strategy_ret", 0.0))
		if math.isfinite(value):
			return value
	except Exception:
		pass

	start_asset = _positive_float(record.get("start_asset"))
	final_asset = _positive_float(record.get("final_asset"))
	if start_asset is not None and final_asset is not None:
		return final_asset / start_asset - 1.0
	return 0.0


def _positive_float(value) -> float | None:
	try:
		parsed = float(value)
	except Exception:
		return None
	if not math.isfinite(parsed) or parsed <= 0:
		return None
	return parsed


def _approx_equal(left: float, right: float) -> bool:
	tolerance = max(1e-6 * max(abs(left), abs(right)), 1e-4)
	return abs(left - right) <= tolerance
