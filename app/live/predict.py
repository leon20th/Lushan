#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘预测管线 mixin: 行情同步与 PPO rollout 的 UI 编排（管线见 pipelines/）."""

import queue
import sys
import threading

from Lushan.ui.theme import CTkColors
from Lushan.ui.dialogs import (
	show_alert, ask_date_range, ask_yes_no)
from AshareData.utils.log_util import get_logger
from Lushan.pipelines.predict import (
	int_to_datestr, run_live_prediction, run_live_prediction_portfolio)

logger = get_logger("Lushan.live.predict")


class LivePredictMixin:
	"""实盘更新：模型加载 / 预测 worker / 进度队列 / 结果落库。"""

	def _on_update_market_data_clicked(self):
		# If already running, TaskRunner.start() will cancel it.
		if self._market_runner.running:
			self._market_runner.start(
				title="行情数据更新中", task_fn=lambda ce, tw: None)  # triggers cancel
			return

		def _task(cancel_event, term_write):
			from env_setting import ROOT
			from Lushan.pipelines.data import update_market_data
			update_market_data(project_root=ROOT, python_bin=sys.executable,
							   cancel_event=cancel_event, on_line=term_write)

		def _on_done(_result):
			self._market_runner.finish()
			self.status_var.set("行情数据更新完成，正在刷新数据…")
			self.data.reload_all()
			self._populate_treeview()
			self.status_var.set("行情数据更新完成")

		def _on_error(msg):
			self._market_runner.finish()
			self.status_var.set(f"行情更新失败: {msg}")

		self._market_runner.start(
			title="行情数据更新中", task_fn=_task,
			on_done=_on_done, on_error=_on_error, redirect_stdout=False)

	def _on_update_clicked(self):
		if self._prediction_running:
			if self._prediction_cancel:
				self._prediction_cancel.set()
				self._term_write("正在终止…", "header")
			return

		from bisect import bisect_right

		model_key = self._current_model_key or self.app.machine.model_key
		profile = self.live_config.profile(model_key)
		is_portfolio = str(profile.get("mode")) == "portfolio"
		meta = self.data.get_dataset_meta()
		if not meta or not meta.get("latest_date"):
			show_alert(self.app.root, "无数据", "未找到 _meta.json，请先构建 uniform 数据。", level="warn")
			return

		latest_date = str(meta["latest_date"])[:10]
		trade_dates = self.data.get_trade_date_list()
		old_date = self.store.dataset_latest_date(model_key)
		has_history = bool(old_date and self.store.has_model(model_key))
		if is_portfolio:
			has_history = False   # 组合口径按整段重放（替换桶），不做增量接续

		# Compute default start/end dates.
		if has_history:
			old_date_int = old_date.replace("-", "")
			idx = bisect_right(trade_dates, old_date_int)
			default_start = int_to_datestr(int(trade_dates[idx])) if idx < len(trade_dates) else latest_date
		else:
			end_idx = bisect_right(trade_dates, latest_date.replace("-", ""))
			start_idx = max(0, end_idx - 30)
			default_start = int_to_datestr(int(trade_dates[start_idx])) if start_idx < len(trade_dates) else latest_date
		default_end = latest_date
		# Clamp: start must not exceed end.
		if default_start > default_end:
			default_start = default_end

		msg = f"模型: {model_key}"
		if has_history:
			msg += f"\n上次更新: {old_date}"
			msg += f"\n默认区间: {default_start} ~ {default_end}（上次之后的交易日）"
		else:
			msg += f"\n默认区间: {default_start} ~ {default_end}（最近30个交易日）"
		if is_portfolio:
			msg += (f"\n口径: 资金池 N={profile.get('n_slots', 8)} · "
					f"费 {profile.get('fee_buy_bps', 0)}/{profile.get('fee_sell_bps', 0)}bps"
					f"（共享资金池 + 名额，按区间整段重放）")
		else:
			msg += (f"\n口径: 单票资金 · "
					f"费 {profile.get('fee_buy_bps', 0)}/{profile.get('fee_sell_bps', 0)}bps"
					f"（每票独立账户）")
		msg += "\n\n预测约5000只股票，需要一些时间。"
		chosen = ask_date_range(self.app.root, "实盘预测", msg,
								default_start=default_start, default_end=default_end)
		if not chosen:
			return
		start_date = chosen["start_date"]
		end_date = chosen["end_date"]

		# 组合口径不走增量校验，这里补一个通用起止检查。
		if start_date > end_date:
			show_alert(self.app.root, "日期错误",
					   f"起始日期 ({start_date}) 不能晚于截止日期 ({end_date})。",
					   level="warn")
			return

		# Validate date range constraints.
		if has_history:
			old_date_int = old_date.replace("-", "")
			next_idx = bisect_right(trade_dates, old_date_int)
			next_trade_day = trade_dates[next_idx] if next_idx < len(trade_dates) else None
			if next_trade_day:
				next_td_str = int_to_datestr(int(next_trade_day))
				start_int = start_date.replace("-", "")
				end_int = end_date.replace("-", "")
				if start_int > end_int:
					show_alert(self.app.root, "日期错误",
							   f"起始日期 ({start_date}) 不能晚于截止日期 ({end_date})。",
							   level="warn")
					return
				if start_int > next_trade_day:
					show_alert(self.app.root, "日期错误",
							   f"起始日期不能晚于 {next_td_str}（历史下一个交易日），否则会出现断点。",
							   level="warn")
					return
				if end_int < old_date_int:
					show_alert(self.app.root, "日期错误",
							   f"截止日期不能早于 {old_date}（上次更新日期），否则会导致上下文对不上。",
							   level="warn")
					return
			elif has_history and old_date >= latest_date:
				show_alert(self.app.root, "已是最新",
						   f"数据已是最新 ({latest_date})，无需更新。", level="info")
				return

		# ── Step 1: pre-load the model ON THE MAIN THREAD ──────────────
		self._set_prediction_button_running("加载模型…")
		self._term_text.delete("1.0", "end")
		if not self._term_visible:
			self._toggle_terminal()
		self._term_title_var.set("终端输出 — 实盘预测")
		self._term_write(f"模型: {model_key}  区间: {start_date} ~ {end_date}", "header")
		self._term_write("正在加载模型…", "step")
		self.status_var.set("正在加载模型…")
		self.app.root.update()

		try:
			dev = self.app.machine.inference_config.device
			self.app.machine.get_predictor(model_key, device=dev)
		except Exception as exc:
			self._set_prediction_button_idle()
			self._term_write(f"[ERROR] 模型加载失败: {exc}", "fail")
			self._term_title_var.set("终端输出 — 失败")
			self.status_var.set(f"模型加载失败: {exc}")
			show_alert(self.app.root, "更新失败", f"模型加载失败:\n{exc}", level="error")
			return

		self._term_write("模型加载完成，开始预测…", "ok")
		self.status_var.set("正在预测…")
		self.app.root.update()

		# ── Step 2: start prediction in a daemon thread ────────────────
		self._prediction_running = True
		self._prediction_cancel = threading.Event()
		self._prediction_queue = queue.Queue()
		cancel_event = self._prediction_cancel
		progress_queue = self._prediction_queue
		self._set_prediction_button_running("终止")

		def _worker():
			try:
				if is_portfolio:
					records, sl, extra = run_live_prediction_portfolio(
						self.app.machine, self.store, self.data,
						model_key, start_date, end_date,
						n_slots=int(profile.get("n_slots") or 8),
						fee_buy_bps=float(profile.get("fee_buy_bps") or 0.0),
						fee_sell_bps=float(profile.get("fee_sell_bps") or 0.0),
						sizing_mode=str(profile.get("sizing_mode") or "cash_over_rem"),
						cancel_event=cancel_event,
						progress_queue=progress_queue)
				else:
					records, sl = run_live_prediction(
						self.app.machine, self.store, self.data,
						model_key, start_date, end_date,
						cancel_event=cancel_event,
						progress_queue=progress_queue,
						fee_buy_bps=float(profile.get("fee_buy_bps") or 0.0),
						fee_sell_bps=float(profile.get("fee_sell_bps") or 0.0))
					extra = None
				# 任务终态必须完备：done / cancelled / error 恰好到达其一（缺失⇔ UI 卡死）。
				if cancel_event.is_set():
					progress_queue.put(("cancelled", None))
				else:
					progress_queue.put(("done", (model_key, end_date, records, sl, extra)))
			except Exception as exc:
				# 取消过程中出现的异常不作为失败上报（细节仍写终端），终态归入 cancelled。
				if cancel_event.is_set():
					progress_queue.put(("log", (f"[取消] 中断时异常: {exc}", "fail")))
					progress_queue.put(("cancelled", None))
				else:
					progress_queue.put(("error", str(exc)))

		threading.Thread(target=_worker, daemon=True).start()
		self._drain_prediction_progress()

	def _on_clear_records_clicked(self):
		"""清空当前模型桶的实盘记录；下次「更新实盘」回到默认最近 30 天区间。"""
		model_key = self._current_model_key or self.app.machine.model_key
		if self._prediction_running:
			show_alert(self.app.root, "预测运行中", "请先终止/等待实盘更新完成后再清空。", level="warn")
			return
		if not any(str(k).partition(":")[0] == str(model_key).partition(":")[0]
				   for k in self.store.model_keys()):
			show_alert(self.app.root, "无实盘记录", f"{model_key} 尚无实盘记录可清空。", level="info")
			return
		if not ask_yes_no(self.app.root, "清空实盘记录",
						f"将删除 {model_key} 的全部实盘记录（历史与持仓快照），不可恢复。\n"
						f"清空后下次「更新实盘」默认区间重置为最近 30 个交易日。",
						ok_text="清空", cancel_text="取消"):
			return
		if self.store.clear_model(model_key):
			self.status_var.set(f"已清空 {model_key} 的实盘记录")
		else:
			self.status_var.set(f"{model_key} 无单独桶（未删除任何记录）")
		self._populate_treeview()
		self._refresh_stats_strip()

	def _set_prediction_button_running(self, text: str):
		"""Turn the update button into a running/cancel indicator."""
		try:
			if not self.btn_update.winfo_exists():
				return
			if text == "终止":
				self.btn_update.configure(
					text=text,
					fg_color=CTkColors.BTN_DANGER_BG,
					hover_color=CTkColors.BTN_DANGER_HOVER,
					text_color=CTkColors.BTN_DANGER_TEXT,
					state="normal")
			else:
				# 原样快照只在进入运行态时保存一次；"终止" 是过渡态，不得覆写快照。
				self._prediction_saved_btn_text = self.btn_update.cget("text")
				self._prediction_saved_btn_fg = self.btn_update.cget("fg_color")
				self._prediction_saved_btn_hover = self.btn_update.cget("hover_color")
				self._prediction_saved_btn_text_color = self.btn_update.cget("text_color")
				self.btn_update.configure(text=text, state="disabled")
		except Exception:
			pass

	def _set_prediction_button_idle(self):
		"""Restore the button to its idle state."""
		self._prediction_running = False
		self._prediction_cancel = None
		try:
			if not self.btn_update.winfo_exists():
				return
			self.btn_update.configure(
				text=self._prediction_saved_btn_text,
				fg_color=self._prediction_saved_btn_fg,
				hover_color=self._prediction_saved_btn_hover,
				text_color=self._prediction_saved_btn_text_color,
				state="normal")
		except Exception:
			pass

	def _drain_prediction_progress(self):
		"""Periodic main-thread callback: drain the progress queue and update UI."""
		try:
			while True:
				kind, data = self._prediction_queue.get_nowait()
				if kind == "log":
					text, tag = data
					self._term_write(text, tag)
				elif kind == "status":
					self.status_var.set(str(data))
				elif kind == "done":
					mk, dt, records, sl, extra = data
					self._set_prediction_button_idle()
					self._on_update_done(mk, dt, records, sl, extra_meta=extra)
					return  # stop draining
				elif kind == "cancelled":
					self._set_prediction_button_idle()
					self._term_write("[已终止] 本次更新已取消，结果未保存。", "header")
					self._term_title_var.set("终端输出 — 已终止")
					self.status_var.set("已终止（未保存）")
					return  # stop draining
				elif kind == "error":
					err_msg = str(data)
					self._set_prediction_button_idle()
					self._term_write(f"[ERROR] {err_msg}", "fail")
					self._term_title_var.set("终端输出 — 失败")
					self.status_var.set(f"更新失败: {err_msg}")
					show_alert(self.app.root, "更新失败", f"实盘预测出错:\n{err_msg}", level="error")
					return
		except queue.Empty:
			pass

		if self._prediction_running:
			self.app.root.after(100, self._drain_prediction_progress)

	def _on_update_done(self, model_key, date, stock_records, seq_len, extra_meta=None):
		self._term_write(f"[OK] 模型 {model_key} 实盘数据已更新。日期: {date}，股票数: {len(stock_records)}", "ok")
		self._term_title_var.set("终端输出 — 更新完成")
		self.store.update_model(model_key, date, stock_records, seq_len=seq_len,
								extra_meta=extra_meta)
		# Reload all caches so indexes / meta reflect the new data.
		self.data.reload_all()
		series, _, version = model_key.partition(":")
		self.series_var.set(series)
		self.version_var.set(version)
		self._refresh_model_list()
		self._populate_treeview()
		self._refresh_stats_strip()
		# Refresh detail view's stock list if it's alive.
		if hasattr(self, '_detail_view') and self._detail_view is not None:
			try:
				self._detail_view.refresh_stock_list(model_key)
			except Exception:
				pass
		# 涨跌停索引直接读 updown_limit.parquet（mtime 自动重载），无需重建。
		if self._active_category in ("__up__", "__down__"):
			self._apply_category_and_redraw()
		show_alert(self.app.root, "更新完成",
			f"模型 {model_key} 实盘数据已更新。\n日期: {date}\n股票数: {len(stock_records)}", level="info")
