#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""训练回合流程 mixin: 开仓/持仓/卖出/结算/快照回看/统计."""

from __future__ import annotations

import tkinter as tk

import numpy as np
import pandas as pd


from AshareData.utils.exchanges_utils.stock_utils import stock_code_to_name

from Lushan.services.constants import (
	INITIAL_BARS,
	START_CASH,
	TOTAL_BARS)
from Lushan.ui.theme import (
	CTkColors)
from Lushan.ui.helpers import (
	sync_pnl_color,
	value_tag)
from Lushan.ui.dialogs import (
	ask_yes_no,
	show_alert)
from Lushan.data.round_data import limit_state
from Lushan.data.history_store import summarize_robot_rounds, summarize_rounds

from Lushan.app.training.common import TradeRecord


class RoundFlowMixin:
	"""回合生命周期：数据抽取、买卖操作、结算、历史持久化与只读回看。"""

	def start_new_round(self, show_error: bool = True):
		if self.reviewing_previous_round:
			show_alert(self.app.root, "只读回看中", "当前处于上一局只读回看模式。请先点击'返回当前局'，再继续开始新的一局。", level="warn")
			return False
		try:
			self._pick_round_data()
		except Exception as exc:
			self._last_round_load_error = str(exc)
			if show_error:
				show_alert(self.app.root, "无可用数据", f"无法开始新的一局:\n{exc}", level="warn")
			return False

		self._last_round_load_error = None
		self.reviewing_previous_round = False
		self._pre_review_snapshot = None
		self._review_human_machine_enabled = None
		self._review_machine_instant_reference = None
		self.reveal_idx = INITIAL_BARS
		self.round_finished = False

		self.round_start_cash = self.app.history.latest_final_asset(self.app.current_account)
		self.machine_round_start_cash = self.app.history.latest_robot_final_asset(self.app.current_robot_account)
		self.cash = self.round_start_cash
		self.position = 0
		self.shares = 0.0
		self.buy_price = None
		self.trade_records = []
		self.action_log = []

		self.round_start_price = float(self.df_round.iloc[INITIAL_BARS - 1]["close"])
		self.round_end_price = float(self.df_round.iloc[-1]["close"])

		self.stock_title_var.set("")
		self._set_status_rich([])
		if self.human_machine_enabled:
			self._ensure_machine_prediction(force=False)

		self._refresh_ui()
		self._update_previous_round_button_state()
		self.app.round_data.preload_next_round_async()
		return True

	def _pick_round_data(self):
		payload = self.app.round_data.consume_or_build()
		self.df_all = payload["df_all"]
		self.df_round = payload["df_round"]
		self.round_batch = payload.get("batch")
		self.code = payload["code"]
		self.stock_name = stock_code_to_name(self.code) or self.code
		self.round_start_idx = payload["start_idx"]

		self.app.machine.reset_for_new_round()
		self.app.machine.set_round_key(f"{self.code}:{self.round_start_idx}:{id(self.round_batch)}")
		self._update_machine_summary_text()

	def _current_row(self):
		return self.df_round.iloc[self.reveal_idx - 1]

	def _portfolio_value(self, price):
		return self.cash + self.shares * price

	def _advance_day(self):
		if self.reveal_idx < TOTAL_BARS:
			self.reveal_idx += 1
			self._refresh_ui()
			if self.reveal_idx == TOTAL_BARS:
				self.finish_round()

	def action_buy(self):
		if self.reviewing_previous_round:
			return
		row = self._current_row()
		price = float(row["close"])
		dt = row["date"].strftime("%Y-%m-%d")
		state = limit_state(row)
		if state["is_up_limit"] and state["is_one_word"]:
			return
		if self.position == 1:
			self._advance_day()
			return
		self.shares = self.cash / price
		self.cash = 0.0
		self.position = 1
		self.buy_price = price
		self.action_log.append((dt, "BUY", price))
		self._advance_day()

	def action_hold(self):
		if self.reviewing_previous_round:
			return
		row = self._current_row()
		dt = row["date"].strftime("%Y-%m-%d")
		price = float(row["close"])
		self.action_log.append((dt, "HOLD", price))
		self._advance_day()

	def action_sell(self):
		if self.reviewing_previous_round:
			return
		row = self._current_row()
		price = float(row["close"])
		dt = row["date"].strftime("%Y-%m-%d")
		state = limit_state(row)
		if state["is_down_limit"] and state["is_one_word"]:
			return
		if self.position == 0:
			self._advance_day()
			return
		self.cash = self.shares * price
		self.shares = 0.0
		self.position = 0
		if self.buy_price is not None and self.buy_price > 0:
			pnl_rate = price / self.buy_price - 1.0
			self.trade_records.append(TradeRecord(self.buy_price, price, pnl_rate))
		self.buy_price = None
		self.action_log.append((dt, "SELL", price))
		self._advance_day()

	def finish_round(self):
		if self.human_machine_enabled:
			self._ensure_machine_prediction(force=False, block=True)
		final_close = float(self.df_round.iloc[TOTAL_BARS - 1]["close"])
		if self.position == 1:
			self.cash = self.shares * final_close
			self.shares = 0.0
			self.position = 0
			if self.buy_price is not None and self.buy_price > 0:
				pnl_rate = final_close / self.buy_price - 1.0
				self.trade_records.append(TradeRecord(self.buy_price, final_close, pnl_rate))
			self.buy_price = None

		self.reveal_idx = TOTAL_BARS
		self.round_finished = True
		if not self.trade_records and not any(a in {"BUY", "SELL", "HOLD"} for _, a, _ in self.action_log):
			last_date = self.df_round.iloc[-1]["date"].strftime("%Y-%m-%d")
			self.action_log.append((last_date, "NOOP", None))

		self._persist_round_history_records()
		self._remember_session_round_snapshot()
		self._render_settlement_status()
		self._refresh_history_summary()
		self._refresh_ui()
		self._update_previous_round_button_state()

	def _build_round_snapshot(self) -> dict | None:
		if self.df_round.empty:
			return None
		machine_prediction = self.app.machine.prediction
		machine_summary = self.app.machine.summary
		stats = getattr(self, "_last_round_stats", None)
		return {
			"code": self.code, "stock_name": self.stock_name,
			"df_round": self.df_round.copy(), "df_all": self.df_all.copy(),
			"round_start_idx": self.round_start_idx,
			"round_start_price": self.round_start_price, "round_end_price": self.round_end_price,
			"round_start_cash": self.round_start_cash, "machine_round_start_cash": self.machine_round_start_cash,
			"cash": self.cash, "position": self.position, "shares": self.shares, "buy_price": self.buy_price,
			"trade_records": [{"buy_price": r.buy_price, "sell_price": r.sell_price, "pnl_rate": r.pnl_rate} for r in self.trade_records],
			"action_log": list(self.action_log),
			"current_price": self.current_price, "current_day_change": self.current_day_change,
			"current_day_pct": self.current_day_pct, "current_turnover_rate": self.current_turnover_rate,
			"stats": dict(stats) if stats else None,
			"human_machine_enabled": self.human_machine_enabled,
			"machine_summary": None if machine_summary is None else dict(machine_summary),
			"machine_model_key": self.app.machine.model_key,
			"last_round_machine": None if self._last_round_machine is None else dict(self._last_round_machine),
			"machine_prediction": machine_prediction,
			"machine_instant_reference": self.machine_instant_reference,
		}

	def _capture_current_view_snapshot(self) -> dict | None:
		snapshot = self._build_round_snapshot()
		if snapshot is None:
			return None
		snapshot.update({"round_batch": self.round_batch, "reveal_idx": self.reveal_idx, "round_finished": self.round_finished, "session_round_index": self.session_round_index})
		return snapshot

	def _apply_round_snapshot(self, snapshot: dict):
		self.df_round = snapshot.get("df_round", pd.DataFrame()).copy()
		self.df_all = snapshot.get("df_all", self.df_round).copy()
		self.code = snapshot.get("code", "")
		self.stock_name = snapshot.get("stock_name", stock_code_to_name(self.code) or self.code)
		self.round_start_idx = int(snapshot.get("round_start_idx", 0))
		self.round_start_price = float(snapshot.get("round_start_price", 0.0))
		self.round_end_price = float(snapshot.get("round_end_price", 0.0))
		self.round_start_cash = float(snapshot.get("round_start_cash", START_CASH))
		self.machine_round_start_cash = float(snapshot.get("machine_round_start_cash", START_CASH))
		self.cash = float(snapshot.get("cash", self.round_start_cash))
		self.position = int(snapshot.get("position", 0))
		self.shares = float(snapshot.get("shares", 0.0))
		buy_price = snapshot.get("buy_price")
		self.buy_price = None if buy_price is None else float(buy_price)
		self.trade_records = [TradeRecord(r["buy_price"], r["sell_price"], r["pnl_rate"]) for r in snapshot.get("trade_records", [])]
		self.action_log = list(snapshot.get("action_log", []))
		self.current_price = float(snapshot.get("current_price", self.round_end_price))
		self.current_day_change = float(snapshot.get("current_day_change", 0.0))
		self.current_day_pct = float(snapshot.get("current_day_pct", 0.0))
		self.current_turnover_rate = float(snapshot.get("current_turnover_rate", np.nan))

	def _restore_machine_snapshot(self, snapshot: dict, *, round_key: str, batch=None):
		cached_model_key = snapshot.get("machine_model_key")
		if cached_model_key is not None:
			self.app.machine.set_model_key(cached_model_key)
		self.app.machine._prediction = snapshot.get("machine_prediction")
		self.app.machine._summary = snapshot.get("machine_summary")
		self.app.machine.set_round_key(round_key)
		if batch is not None and snapshot.get("machine_prediction") is not None:
			self.app.machine.cache_prediction(batch=batch, prediction=snapshot.get("machine_prediction"), summary=snapshot.get("machine_summary"), round_key=round_key, model_key=cached_model_key)

	def _remember_session_round_snapshot(self):
		snapshot = self._build_round_snapshot()
		if snapshot is None:
			return
		self.session_round_history.append(snapshot)
		self.session_round_index = len(self.session_round_history) - 1

	def _show_previous_round(self):
		if not self.session_round_history:
			return
		if not self.reviewing_previous_round:
			self._pre_review_snapshot = self._capture_current_view_snapshot()
			if self.round_finished and len(self.session_round_history) > 1:
				self.session_round_index = len(self.session_round_history) - 2
			else:
				self.session_round_index = len(self.session_round_history) - 1
		elif self.session_round_index > 0:
			self.session_round_index -= 1
		self._restore_session_round(self.session_round_history[self.session_round_index])

	def _restore_session_round(self, snapshot: dict):
		if not snapshot:
			return
		self.reviewing_previous_round = True
		self._apply_round_snapshot(snapshot)
		review_machine_enabled = snapshot.get("human_machine_enabled")
		if review_machine_enabled is None:
			review_machine_enabled = snapshot.get("machine_summary") is not None or snapshot.get("last_round_machine") is not None
		self._review_human_machine_enabled = bool(review_machine_enabled)
		self._review_machine_instant_reference = bool(snapshot.get("machine_instant_reference", False))
		self.round_batch = None
		self.reveal_idx = TOTAL_BARS
		self.round_finished = True
		self._restore_machine_snapshot(snapshot, round_key=f"review:{self.code}:{self.round_start_idx}:{self.session_round_index}")
		self._last_round_stats = snapshot.get("stats") or {
			"interval_ret": self._interval_return(), "final_ret": self._strategy_return(use_current=False),
			"round_pnl": self.cash - self.round_start_cash, "trade_count": len(self.trade_records),
			"wins": sum(1 for r in self.trade_records if r.pnl_rate > 0),
			"loss": len(self.trade_records) - sum(1 for r in self.trade_records if r.pnl_rate > 0),
			"win_rate": self._win_rate(),
			"start_date": self.df_round.iloc[0]["date"].strftime("%Y-%m-%d") if not self.df_round.empty else "",
			"end_date": self.df_round.iloc[-1]["date"].strftime("%Y-%m-%d") if not self.df_round.empty else "",
		}
		cached = snapshot.get("last_round_machine")
		machine_summary = snapshot.get("machine_summary")
		if cached:
			self._last_round_machine = dict(cached)
		elif machine_summary:
			machine_ret = float(machine_summary.get("terminal_return", 0.0))
			start_asset = self._normalized_machine_round_start_cash()
			final_asset = start_asset * (1.0 + machine_ret)
			self._last_round_machine = {"ret": machine_ret, "start_asset": start_asset, "final_asset": final_asset, "pnl": final_asset - start_asset}
		else:
			self._last_round_machine = None
		self.stock_title_var.set("")
		self._update_human_machine_button()
		self._refresh_machine_status_ui()
		self._refresh_ui(action_log=self.action_log)
		self._update_previous_round_button_state()

	def _restore_current_view_snapshot(self, snapshot: dict):
		if not snapshot:
			return
		self.reviewing_previous_round = False
		self._review_human_machine_enabled = None
		self._review_machine_instant_reference = None
		self._apply_round_snapshot(snapshot)
		self.round_batch = snapshot.get("round_batch")
		self.reveal_idx = int(snapshot.get("reveal_idx", INITIAL_BARS))
		self.round_finished = bool(snapshot.get("round_finished", False))
		self.session_round_index = int(snapshot.get("session_round_index", self.session_round_index))
		self.human_machine_enabled = bool(snapshot.get("human_machine_enabled", False))
		self.machine_instant_reference = bool(snapshot.get("machine_instant_reference", False))
		self._last_round_stats = snapshot.get("stats")
		cached = snapshot.get("last_round_machine")
		self._last_round_machine = None if cached is None else dict(cached)
		self._restore_machine_snapshot(snapshot, round_key=f"{self.code}:{self.round_start_idx}:{id(self.round_batch)}", batch=self.round_batch)
		self.stock_title_var.set("")
		self._update_human_machine_button()
		self._refresh_machine_status_ui()
		self._refresh_ui(action_log=self.action_log)
		self._update_previous_round_button_state()

	def _return_to_current_round(self):
		snapshot = self._pre_review_snapshot
		if not snapshot:
			return
		self._pre_review_snapshot = None
		self._restore_current_view_snapshot(snapshot)

	def _update_previous_round_button_state(self):
		if not hasattr(self, "btn_previous_round"):
			return
		if self.reviewing_previous_round:
			can_review_previous = self.session_round_index > 0
		else:
			can_review_previous = bool(self.session_round_history) and (not self.round_finished or len(self.session_round_history) > 1)
		self.btn_previous_round.configure(state="normal" if can_review_previous else tk.DISABLED, text="更早一局" if self.reviewing_previous_round else "上一局")

	def _interval_return(self, use_current: bool = False) -> float:
		if self.round_start_price <= 0:
			return 0.0
		end_price = self.current_price if use_current else self.round_end_price
		return end_price / self.round_start_price - 1.0

	def _strategy_return(self, use_current: bool = False) -> float:
		v = self._portfolio_value(self.current_price) if use_current else self.cash
		if self.round_start_cash <= 0:
			return 0.0
		return v / self.round_start_cash - 1.0

	def _normalized_machine_round_start_cash(self) -> float:
		try:
			asset = float(self.machine_round_start_cash)
		except Exception:
			return START_CASH
		return asset if asset > 0 else START_CASH

	def _win_rate(self) -> float:
		if not self.trade_records:
			return 0.0
		return sum(1 for r in self.trade_records if r.pnl_rate > 0) / len(self.trade_records)

	def _persist_round_history_records(self):
		final_ret = self._strategy_return(use_current=False)
		interval_ret = self._interval_return()
		round_pnl = self.cash - self.round_start_cash
		trade_count = len(self.trade_records)
		wins = sum(1 for r in self.trade_records if r.pnl_rate > 0)
		win_rate = self._win_rate()
		start_date = self.df_round.iloc[0]["date"].strftime("%Y-%m-%d")
		end_date = self.df_round.iloc[-1]["date"].strftime("%Y-%m-%d")

		self.app.history.append_round(self.app.current_account, {
			"account": self.app.current_account, "code": self.code,
			"start_date": start_date, "end_date": end_date,
			"start_asset": self.round_start_cash, "interval_ret": interval_ret,
			"strategy_ret": final_ret, "pnl": round_pnl, "final_asset": self.cash,
			"trade_count": trade_count, "wins": wins, "loss": trade_count - wins, "win_rate": win_rate,
		})
		self._last_round_stats = {"interval_ret": interval_ret, "final_ret": final_ret, "round_pnl": round_pnl, "trade_count": trade_count, "wins": wins, "loss": trade_count - wins, "win_rate": win_rate, "start_date": start_date, "end_date": end_date}

		if self.app.machine.summary:
			machine_ret = float(self.app.machine.summary.get("terminal_return", 0.0))
			start_asset = self._normalized_machine_round_start_cash()
			final_asset = start_asset * (1.0 + machine_ret)
			self.app.history.append_robot_round(self.app.current_robot_account, {
				"code": self.code, "start_date": start_date, "end_date": end_date,
				"start_asset": start_asset, "strategy_ret": machine_ret, "final_asset": final_asset,
				"pnl": final_asset - start_asset, "win_rate": 1.0 if machine_ret > 0 else 0.0,
			})
			self._last_round_machine = {"ret": machine_ret, "start_asset": start_asset, "final_asset": final_asset, "pnl": final_asset - start_asset}
		else:
			self._last_round_machine = None

		self.app.history.save(self.app.current_account, current_robot_account=self.app.current_robot_account)

	def _round_operation_summary(self) -> str:
		actions = [a for _, a, _ in self.action_log if a != "NOOP"]
		if not actions:
			return "无操作"
		parts = []
		if sum(1 for a in actions if a == "BUY"):
			parts.append(f"买{sum(1 for a in actions if a == 'BUY')}")
		if sum(1 for a in actions if a == "SELL"):
			parts.append(f"卖{sum(1 for a in actions if a == 'SELL')}")
		if sum(1 for a in actions if a == "HOLD"):
			parts.append(f"观望{sum(1 for a in actions if a == 'HOLD')}")
		return " ".join(parts) if parts else "无操作"

	def _render_settlement_status(self):
		stats = self._last_round_stats
		machine = self._last_round_machine
		machine_ret_text = "--" if machine is None else f"{machine['ret'] * 100:.2f}%"
		machine_ret_tag = "normal" if machine is None else value_tag(machine["ret"])
		machine_asset_text = "--" if machine is None else f"¥{machine['final_asset']:,.2f}"
		machine_asset_tag = "normal" if machine is None else value_tag(machine["ret"] or 0.0)

		lines = [
			[("结算  股票:", "warn"), (f"{self.stock_name}/{self.code}  ", "warn"), ("日期:", "warn"), (f"{stats['start_date']} 至 {stats['end_date']}", "warn")],
			[("区间涨幅:", "normal"), (f"{stats['interval_ret'] * 100:.2f}%  ", value_tag(stats["interval_ret"])),
			 ("策略收益率:", "normal"), (f"{stats['final_ret'] * 100:.2f}%  ", value_tag(stats["final_ret"])),
			 ("期末资产:", "normal"), (f"¥{self.cash:,.2f}", value_tag(stats["round_pnl"]))],
			[("交易:", "normal"), (f"{stats['trade_count']}", "normal"), (" (胜", "normal"), (f"{stats['wins']}", "pos"),
			 ("/负", "normal"), (f"{stats['loss']}", "neg"), (")  成功率:", "normal"),
			 (f"{stats['win_rate'] * 100:.2f}%", "pos" if stats["win_rate"] >= 0.5 else "neg"),
			 ("  操作:", "normal"), (self._round_operation_summary(), "normal")],
			[("模型收益率:", "normal"), (machine_ret_text, machine_ret_tag), ("  模型期末资产:", "normal"), (machine_asset_text, machine_asset_tag)],
		]
		if self.reviewing_previous_round:
			lines.insert(0, [("只读回看  返回当前局后可继续本局操作", "normal")])
		self._set_status_rich(lines)

	def _sync_readonly_review_controls(self):
		readonly = self.reviewing_previous_round
		if hasattr(self, "account_option"):
			self.account_option.configure(state="disabled" if readonly else "readonly")
		for attr in ("btn_create_account", "btn_logout_account", "btn_round_filter", "btn_human_machine"):
			widget = getattr(self, attr, None)
			if widget:
				widget.configure(state="disabled" if readonly else tk.NORMAL)
		self._update_previous_round_button_state()

	def _refresh_history_summary(self):
		self.app.history.ensure_account(self.app.current_account)
		summary = summarize_rounds(self.app.history.rounds_for(self.app.current_account))
		self.history_rounds_var.set(f"历史局数: {summary['count']}")
		self.history_avg_ret_var.set(f"历史总收益率: {summary['total_return'] * 100:.2f}%")
		self.history_total_pnl_var.set(f"历史累计收益: ¥{summary['total_pnl']:,.2f}")
		self.history_winrate_var.set(f"历史胜率: {summary['win_rate'] * 100:.2f}%")
		self.metric_rounds_value_var.set(f"{summary['count']}")
		self.metric_avg_ret_value_var.set(f"{summary['total_return'] * 100:.2f}%")
		self.metric_total_pnl_value_var.set(f"¥{summary['total_pnl']:,.2f}")
		self.metric_hist_winrate_value_var.set(f"{summary['win_rate'] * 100:.2f}%")
		if summary["count"] == 0:
			self.label_hist_avg_ret.configure(text_color=CTkColors.TEXT)
			self.label_hist_winrate.configure(text_color=CTkColors.TEXT)
		else:
			sync_pnl_color(self.label_hist_avg_ret, summary["total_return"])
			sync_pnl_color(self.label_hist_winrate, summary["win_rate"] - 0.5)
		self._refresh_robot_history_summary()

	def _refresh_robot_history_summary(self):
		summary = summarize_robot_rounds(self.app.history.robot_rounds_for(self.app.current_robot_account))
		self.robot_metric_rounds_value_var.set(f"{summary['count']}")
		self.robot_metric_avg_ret_value_var.set(f"{summary['total_return'] * 100:.2f}%")
		self.robot_metric_total_pnl_value_var.set(f"¥{summary['total_pnl']:,.2f}")
		self.robot_metric_winrate_value_var.set(f"{summary['win_rate'] * 100:.2f}%")
		self.robot_card_subtitle_var.set(self._robot_account_subtitle())
		if not hasattr(self, "label_robot_avg_ret"):
			return
		if summary["count"] <= 0:
			self.label_robot_avg_ret.configure(text_color=CTkColors.TEXT)
			self.label_robot_winrate.configure(text_color=CTkColors.TEXT)
		else:
			sync_pnl_color(self.label_robot_avg_ret, summary["total_return"])
			sync_pnl_color(self.label_robot_winrate, summary["win_rate"] - 0.5)

	def _clear_current_account_history(self):
		self.app.history.ensure_account(self.app.current_account)
		if not ask_yes_no(self.app.root, "确认清空", f"确认清空账户 {self.app.current_account} 的历史记录吗？\n此操作不可恢复。"):
			return
		self.app.history.clear_account_rounds(self.app.current_account)
		self.app.history.save(self.app.current_account, current_robot_account=self.app.current_robot_account)
		self._refresh_history_summary()

	def _refresh_round_filter_summary(self):
		self.filter_summary_var.set(self.app.round_data.filter_summary())
