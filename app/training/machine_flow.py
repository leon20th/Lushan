#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""训练人机对弈 mixin: robot account / 机器模型状态与配置."""

from __future__ import annotations

import threading

from Lushan.ui.theme import (
	CTkColors)
from Lushan.pipelines.predict import machine_model_label
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.training.machine_flow")


class MachineFlowMixin:
	"""人机对弈：机器账户、模型预测状态、即时参考配置。"""

	def _effective_human_machine_enabled(self) -> bool:
		if self.reviewing_previous_round and self._review_human_machine_enabled is not None:
			return bool(self._review_human_machine_enabled)
		return bool(self.human_machine_enabled)

	def _effective_machine_instant_reference(self) -> bool:
		if self.reviewing_previous_round and self._review_machine_instant_reference is not None:
			return bool(self._review_machine_instant_reference)
		return bool(self.machine_instant_reference)

	def _robot_account_subtitle(self, name: str | None = None) -> str:
		robot_name = str(name or self.app.current_robot_account or "").strip()
		if not robot_name:
			return "当前模型账号: -"
		return f"当前模型账号: {robot_name} | 模型: {machine_model_label(self.app._current_robot_model_key(robot_name))}"

	def _update_human_machine_button(self):
		if not hasattr(self, "btn_human_machine"):
			return
		enabled = self._effective_human_machine_enabled() if self.reviewing_previous_round else self.human_machine_enabled
		if enabled:
			base, hover, text, tc = CTkColors.BTN_TOGGLE_ON_BG, CTkColors.BTN_TOGGLE_ON_BG, "人机共训: 开", CTkColors.BTN_PRIMARY_TEXT
		else:
			base, hover, text, tc = CTkColors.BTN_TOGGLE_OFF_BG, CTkColors.BTN_TOGGLE_OFF_BG, "人机共训: 关", CTkColors.TEXT
		self.btn_human_machine.configure(text=text, fg_color=base, hover_color=hover, text_color=tc)

	def _machine_round_key(self) -> str:
		return f"{self.code}:{self.round_start_idx}:{id(self.round_batch)}"

	def _ensure_machine_prediction(self, force: bool = False, block: bool = False):
		"""机器预测：缓存未命中时默认后台线程计算（不阻塞 UI），完成后回调刷新。

		block=True（结算等需要结果的场景）时等后台任务或同步计算，保证结果就绪。
		"""
		if self.reviewing_previous_round:
			self._refresh_machine_status_ui()
			return self.app.machine.prediction
		if not self.human_machine_enabled:
			return None
		key = self._machine_round_key()
		job = self._machine_job
		if block:
			if job and job[0] == key:
				job[1].join()
				self._machine_job = None
			prediction = self.app.machine.ensure_prediction(self.round_batch, force=force, round_key=key)
			self._refresh_machine_status_ui()
			return prediction
		if not force and self.app.machine.has_cached(self.round_batch, round_key=key):
			prediction = self.app.machine.ensure_prediction(self.round_batch, round_key=key)  # 命中缓存，秒回
			self._refresh_machine_status_ui()
			return prediction
		if job and job[0] == key:
			self._refresh_machine_status_ui()
			return self.app.machine.prediction
		batch = self.round_batch
		from Lushan.services.tasks import tasks_for
		task = tasks_for(self.app).start(f"训练预测 · {self.code}")

		def _worker():
			# 纯计算线程：绝不调用任何 Tk API（跨线程 tk.call 要靠主线程事件循环转发，
			# 若主线程正阻塞在 join（结算路径）会死锁）。完成通知由主线程轮询。
			try:
				self.app.machine.ensure_prediction(batch, force=force, round_key=key)
			except Exception as exc:
				task.finish("失败", str(exc))
				logger.warning("machine prediction failed for %s: %s", key, exc)
			else:
				task.finish()

		worker = threading.Thread(target=_worker, daemon=True)
		self._machine_job = (key, worker)
		worker.start()
		self._poll_machine_prediction(key)
		self._refresh_machine_status_ui()
		return self.app.machine.prediction

	def _poll_machine_prediction(self, key: str):
		"""主线程轮询后台预测任务（worker 不碰 Tk，join 安全）。"""
		job = self._machine_job
		if not job or job[0] != key:
			return   # 已切局/已被结算路径接管
		if job[1].is_alive():
			try:
				self.app.root.after(150, lambda: self._poll_machine_prediction(key))
			except Exception:
				pass   # 窗口已销毁
			return
		self._on_machine_prediction_done(key)

	def _on_machine_prediction_done(self, key: str):
		job = self._machine_job
		if job and job[0] == key:
			self._machine_job = None
		if key != self._machine_round_key():
			return   # 已切局/切账号：旧任务结果不展示
		if self.reviewing_previous_round:
			return
		self._refresh_machine_status_ui()
		if self._effective_machine_instant_reference() and not self.round_finished:
			self._redraw_current_chart()

	def _refresh_machine_status_ui(self):
		self._update_machine_summary_text()
		if self.round_finished:
			self._sync_last_round_machine_from_summary()
			self._render_settlement_status()

	def _sync_last_round_machine_from_summary(self):
		summary = self.app.machine.summary
		if not summary:
			if self.reviewing_previous_round and self._last_round_machine is not None:
				return
			self._last_round_machine = None
			return
		machine_ret = float(summary.get("terminal_return", 0.0))
		start_asset = self._normalized_machine_round_start_cash()
		final_asset = start_asset * (1.0 + machine_ret)
		self._last_round_machine = {"ret": machine_ret, "start_asset": start_asset, "final_asset": final_asset, "pnl": final_asset - start_asset}

	def _update_machine_summary_text(self):
		enabled = self._effective_human_machine_enabled()
		instant = self._effective_machine_instant_reference()
		if not enabled:
			self.status_var.set("上一局未启用人机共训" if self.reviewing_previous_round else "人机共训: 关闭")
			return
		summary = self.app.machine.summary
		if not summary:
			if self.round_finished and self._last_round_machine is not None:
				self.status_var.set(f"模型: 收益率 {self._last_round_machine['ret'] * 100:+.2f}% | 参考:{'即时' if instant else '结算'}")
				return
			self.status_var.set("上一局未缓存模型结果" if self.reviewing_previous_round else "人机共训: 模型计算结果中...")
			return
		if not self.round_finished:
			self.status_var.set(f"人机共训: 开 | 参考:{'即时' if instant else '结算'}")
			return
		self.status_var.set(f"模型: 收益率 {summary['terminal_return'] * 100:+.2f}% | 买{summary.get('buy_count', '--')} 卖{summary.get('sell_count', '--')} | 参考:{'即时' if instant else '结算'}")

	def _apply_human_machine_config(self, enabled: bool, instant_reference: bool):
		if self.reviewing_previous_round:
			return
		self.human_machine_enabled = bool(enabled)
		self.machine_instant_reference = bool(instant_reference)
		self._update_human_machine_button()
		if self.human_machine_enabled:
			self._ensure_machine_prediction(force=False)
		else:
			self.app.machine.reset_for_new_round()
		self._update_machine_summary_text()
		if self.round_finished:
			self._render_settlement_status()
		self._redraw_current_chart()
