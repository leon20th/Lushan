#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""庐山 - K线训练营: slim orchestrator — CTk edition.

All heavy imports are deferred so the splash screen appears instantly.
"""

from __future__ import annotations

import argparse
import logging
import os
import threading
from tkinter import StringVar
import customtkinter as ctk

from Lushan.ui.helpers import size_window
from Lushan.ui.theme import (
	apply_ctk_theme,
	configure_matplotlib_fonts,
	CTkColors,
	fire_theme_callbacks,
	current_chart_theme_key,
)


class KlineBootCampApp:

	def __init__(self, root: ctk.CTk):
		self.root = root
		self.root.title("庐山")
		# 按屏幕实际尺寸收敛（详见 helpers.size_window）：大屏机器上的写死尺寸放到
		# 小屏 MacBook 上会变成「窗口被裁小、最小尺寸却比屏幕还大」的约束冲突。
		size_window(self.root, 1848, 1100, min_width=1680, min_height=980)
		self.root.configure(fg_color=CTkColors.SHELL_BG)

		self.training_tab = None
		self.live_tab = None
		self._training_tab_loaded = False

		# Theme toggle button (CTk — auto-adapts to current mode)
		initial_mode = ctk.get_appearance_mode().lower()
		self._theme_btn = ctk.CTkButton(
			root,
			text="Light" if initial_mode == "light" else "Dark",
			width=42, height=34, corner_radius=10,
			fg_color=CTkColors.CARD_BG,
			hover_color=CTkColors.CARD_ALT_BG,
			text_color=CTkColors.WARN,
			font=("", 14),
			cursor="hand2",
			command=self._toggle_theme,
		)
		self._theme_btn.place(relx=1.0, x=-14, y=8, anchor="ne")

		self._run_startup_loading()

	def _toggle_theme(self):
		current = ctk.get_appearance_mode().lower()
		new_mode = "Light" if current == "dark" else "Dark"
		ctk.set_appearance_mode(new_mode)
		# Update button icon
		self._theme_btn.configure(
			text="Light" if new_mode == "Light" else "Dark",
		)
		# Fire callbacks for non-CTk widgets (updates ThemedCanvas bg/border,
		# and marks training tab chart as dirty via _on_chart_theme_changed).
		fire_theme_callbacks()
		# Sync chart theme key and label in training tab
		if self.training_tab:
			self.training_tab.chart_theme_key = current_chart_theme_key()
			self.training_tab.chart_theme_var.set(
				{"dark": "\u9ed1\u8272", "light": "\u767d\u8272"}[current_chart_theme_key()]
			)
			# If training tab is currently visible, redraw now; otherwise
			# _switch_tab will pick up the dirty flag on next switch.
			if self._current_tab == "训练":
				self.training_tab._redraw_current_chart()

	def _run_startup_loading(self):
		from Lushan.ui.startup import StartupOverlay
		self._overlay = overlay = StartupOverlay(self.root)
		overlay.show()
		# 强制重绘用 update_idletasks（只处理重绘/空闲任务）。
		# 不用 root.update()：部分 Tk 8.5 构建在 macOS 上 update() 会占满 CPU 卡死，
		# 导致启动流程停在这一步（表现为窗口白屏、无任何内容）。
		self.root.update_idletasks()

		def _paint(pct, status):
			overlay.set_progress(pct, status)
			self.root.update_idletasks()

		def _guard(step):
			"""单个启动步骤失败时不再静默——把错误显示出来，避免停在白屏/启动页。"""
			try:
				step()
			except Exception as e:
				import traceback
				tb = traceback.format_exc()
				print(f'[启动失败] {type(e).__name__}: {e}\n{tb}', flush=True)
				try:
					overlay.show_error(f'{type(e).__name__}: {e}')
				except Exception:
					pass

		def _step1():
			# jieba/拼音索引：冷启动立即后台并行加载（2026-12-14 用户令：不能等首次
			# 输入才建，也不能推迟到启动完成后；jieba.initialize ~0.5s + 索引构建在
			# 后台线程跑，与后续初始化/建界面重叠）。
			self._start_pinyin_preload()
			_paint(0.10, "正在初始化服务...")
			self.root.after(30, _step2)

		def _step2():
			_guard(self._init_services)
			_paint(0.35, "正在加载数据索引...")
			self.root.after(30, _step3)

		def _step3():
			_guard(self._init_data)
			# 实盘首屏行后台预构建（纯数据、无 Tk）：与后续建界面并行，
			# 实盘 tab 构建时直接命中行缓存（把「实盘页信息」放进启动期加载）。
			self._start_live_rows_prefetch()
			_paint(0.50, "正在构建界面...")
			self.root.after(20, _step4)

		# 分阶段建界面（2026-12-13）：原来 _build_ui 一次阻塞 ~10s，启动画面
		# 完全不重绘（WSLg 下表现为白屏/卡死）；拆成 骨架 → 训练页 → 实盘页
		# 三段，段间让出事件循环给启动画面重绘。
		def _step4():
			_guard(self._build_ui)                 # 骨架：tab 栏 + 内容容器
			_paint(0.65, "正在加载训练页...")
			self.root.after(20, _step4b)

		def _step4b():
			_guard(self._build_training_tab)       # 轻（~0.3s）
			_paint(0.72, "正在加载实盘页（模型与股票列表）...")
			self.root.after(20, _step4c)

		def _step4c():
			_guard(self._build_live_tab)           # 重（~5s）：模型列表 + 全市场行
			_paint(0.97, "正在完成启动...")
			self.root.after(20, _step5)

		def _step5():
			_paint(1.0, "准备就绪")
			self.root.after(250, _done)

		def _done():
			overlay.destroy()
			# 启动画面已撤：立即放行拼音/jieba 预载（冷启动时就已挂起线程，
			# 不抢启动期 GIL，也不等首次输入）。
			try:
				from Lushan.ui.pinyin_entry import release_preload
				release_preload()
			except Exception:
				pass

		self.root.after(100, _step1)

	def _start_pinyin_preload(self):
		"""冷启动即后台预热拼音/jieba 索引（线程内做；失败不影响使用——首次输入会自建）。"""
		try:
			from Lushan.ui.pinyin_entry import start_preload_thread
			start_preload_thread()
		except Exception:
			pass

	def _start_live_rows_prefetch(self):
		"""启动画面期间后台预构建实盘首屏行（纯数据，不碰 Tk）。

		与 LiveTab._refresh_model_list/_record_key 同口径解析默认 系列:版本 + 模式/
		口径指纹；算出的基础行由 build_live_rows 内部缓存（_ROWS_CACHE）持有，
		实盘 tab 构建时同一键直接命中。任何异常/键不准 = 仅回退到原本的同步构建，
		零副作用。
		"""
		def work():
			try:
				from Lushan.data.manager import DataManager
				from Lushan.data.live_config import LIVE_MODE_FLAT, profile_tag
				from Lushan.pipelines.predict import (
					available_machine_baseline_keys,
					available_machine_model_keys, available_machine_versions)
				from Lushan.app.live.common import build_live_rows

				dm = DataManager()
				cfg = dm.get_live_config()
				store = dm.store
				# 与 LiveTab._refresh_model_list 同源：来源 tab（全部/基线）决定注册表与
				# 可见系列，两边不一致时预取算出的桶键与 populate 不同 = 白干。
				source = cfg.last_source()
				keys = (available_machine_baseline_keys() if source == "基线"
						else available_machine_model_keys())
				registered = sorted({k.partition(":")[0] for k in keys})
				if not registered:
					return
				visible = [s for s in cfg.visible_series(source) if s in registered]
				if not visible:
					visible = (registered if source == "基线"
							   else (registered[:1] or ["(无)"]))
				last = cfg.last_model()
				m_series, _, m_ckpt = (self.machine.model_key or "").partition(":")
				series = last[0] if (last and last[0] in visible) else \
					(m_series if m_series in visible else visible[0])
				versions = available_machine_versions(series, source)
				if last and last[0] == series and last[1] in versions:
					version = last[1]
				elif m_series == series and m_ckpt in versions:
					version = m_ckpt
				else:
					version = "best" if "best" in versions else versions[0]
				key = f"{series}:{version}"
				if cfg.last_live_mode() == LIVE_MODE_FLAT:
					key += "::flat"
				key += f"::p{profile_tag(cfg.profile(series))}"
				if not store.has_model(key):
					return
				build_live_rows(store, key, dm,
								c1430=bool(store.model_meta(key).get("c1430")))
			except Exception:
				pass   # 预热失败不影响启动：实盘 tab 会按原路径同步构建

		threading.Thread(target=work, name="live-rows-prefetch", daemon=True).start()

	def _init_services(self):
		from Lushan.services.constants import HISTORY_FILE, TOTAL_BARS
		from Lushan.data.round_data import RoundDataProvider
		from Lushan.data.history_store import HistoryStore
		from Lushan.pipelines.predict import MachineAssistant
		from Lushan.data.index.limit_reason_store import LimitReasonStore
		from Lushan.data.other_config import resolve_inference_device

		self.round_data = RoundDataProvider(seq_len=TOTAL_BARS)
		self.history = HistoryStore(HISTORY_FILE)
		self.machine = MachineAssistant(device=resolve_inference_device())
		self.limit_reason_store = LimitReasonStore()

		self.current_account = self.history.resolve_initial_account()
		self.history.ensure_account(self.current_account)
		self.account_select_var = StringVar(value=self.current_account)

		self.current_robot_account = self.history.resolve_initial_robot_account()
		self.history.ensure_robot_account(self.current_robot_account)
		self.machine.set_model_key(self.history.robot_account_model_key(self.current_robot_account))

	def _init_data(self):
		"""Eager-load all data during splash animation."""
		from Lushan.ui.pinyin_entry import PinyinEntry  # noqa: F401
		from Lushan.data.manager import DataManager
		DataManager().load_all()

	def _build_ui(self):
		"""建界面骨架：tab 栏 + 两个内容容器（重活 tab 由启动步骤分步构建）。"""
		from Lushan.ui.theme import CTkColors, FONT_FAMILY

		# --- Chrome-style tab bar ---
		self._tab_names = ["实盘", "训练"]
		self._current_tab = "实盘"
		self._tab_buttons = {}
		self._tab_views = {}

		# Tab bar container.
		self._tab_bar = ctk.CTkFrame(self.root, fg_color=CTkColors.TAB_BG, height=42, corner_radius=0)
		self._tab_bar.pack(fill="x", side="top")
		self._tab_bar.pack_propagate(False)

		# Tab buttons row.
		self._tab_btn_row = ctk.CTkFrame(self._tab_bar, fg_color=CTkColors.TAB_BG)
		self._tab_btn_row.pack(side="bottom", anchor="w", padx=(8, 0))

		for name in self._tab_names:
			btn = ctk.CTkButton(
				self._tab_btn_row,
				text=f"  {name}  ",
				font=(FONT_FAMILY, 14, "bold"),
				corner_radius=8,
				height=34,
				fg_color=CTkColors.TAB_ACTIVE_BG if name == "实盘" else CTkColors.TAB_INACTIVE_BG,
				hover_color=CTkColors.TAB_ACTIVE_BG if name == "实盘" else CTkColors.TAB_INACTIVE_HOVER,
				text_color=CTkColors.TEXT if name == "实盘" else CTkColors.MUTED,
				cursor="hand2",
				command=lambda n=name: self._switch_tab(n),
			)
			btn.pack(side="left", padx=(0, 2))
			self._tab_buttons[name] = btn

		from Lushan.services.tasks import tasks_for
		center = tasks_for(self)
		indicator = ctk.CTkButton(self._tab_btn_row, text="任务", width=82, height=30,
								  fg_color="transparent", hover_color=CTkColors.CARD_ALT_BG,
								  text_color=CTkColors.ACCENT_TEXT, font=(FONT_FAMILY, 13, "bold"),
								  command=lambda: center.show(self.root))
		def update_indicator():
			count = sum(job.end_time is None for job in center.tasks())
			if count:
				indicator.configure(text=f"任务 · {count}")
				if not indicator.winfo_manager():
					indicator.pack(side="left", padx=8)
			else:
				indicator.pack_forget()
			self.root.after(1000, update_indicator)
		update_indicator()
		self.root.bind("<Control-j>", lambda event: center.show(self.root), add="+")

		# Content area（2026-12-13 用户令：去掉标签页下方的 3px 强调色横线）。
		self._tab_content_frame = ctk.CTkFrame(self.root, fg_color=CTkColors.TAB_ACTIVE_BG, corner_radius=0)
		self._tab_content_frame.pack(fill="both", expand=True)

		# Create views for each tab（题材池 = 实盘页子页面，无独立视图）。
		for name in self._tab_names:
			view = ctk.CTkFrame(self._tab_content_frame, fg_color=CTkColors.TAB_ACTIVE_BG, corner_radius=0)
			self._tab_views[name] = view

		self.live_tab_view = self._tab_views["实盘"]
		self.training_tab_view = self._tab_views["训练"]

		# 重活 tab 不在骨架里建（见 _build_training_tab/_build_live_tab）。

		# Show initial tab.
		self._tab_views["实盘"].pack(fill="both", expand=True)

		# Keep theme button on top
		self._theme_btn.lift()
		# 主界面根级兄弟窗口已创建（Tk 新窗口默认叠在最上层）——立即把启动遮罩
		# 重新置顶，否则遮罩会被 tab 栏/白色内容帧盖住（= 启动后白屏的真因）。
		getattr(self._overlay, "_keep_on_top", lambda: None)()
		self._ui_built = True

	def _build_training_tab(self):
		from Lushan.app.training import TrainingTab
		self.training_tab = TrainingTab(self.training_tab_view, self)

	def _build_live_tab(self):
		from Lushan.app.live import LiveTab
		self.live_tab = LiveTab(self.live_tab_view, self)

	def _switch_tab(self, name: str):
		"""Switch to the named tab (Chrome-style)."""
		if name == self._current_tab:
			return
		from Lushan.ui.navigation import dismiss_action_menu
		dismiss_action_menu(self.root)
		if self.live_tab is not None:
			self.live_tab._close_toolbar_menu()
			self.live_tab._close_select_panel()
		# Unpack old.
		self._tab_views[self._current_tab].pack_forget()
		# Deactivate old button.
		old_btn = self._tab_buttons[self._current_tab]
		old_btn.configure(
			fg_color=CTkColors.TAB_INACTIVE_BG,
			hover_color=CTkColors.TAB_INACTIVE_HOVER,
			text_color=CTkColors.MUTED,
		)
		# Activate new.
		self._current_tab = name
		new_btn = self._tab_buttons[name]
		new_btn.configure(
			fg_color=CTkColors.TAB_ACTIVE_BG,
			hover_color=CTkColors.TAB_ACTIVE_BG,
			text_color=CTkColors.TEXT,
		)
		self._tab_views[name].pack(fill="both", expand=True)
		# Trigger lazy load for training tab.
		if name == "训练":
			self._ensure_training_tab_loaded()
			# Only redraw chart if the theme changed while this tab was hidden.
			if getattr(self.training_tab, '_chart_theme_dirty', False):
				self.root.after_idle(self.training_tab._redraw_current_chart)
				self.training_tab._chart_theme_dirty = False

	def _ensure_training_tab_loaded(self):
		if self._training_tab_loaded:
			return
		self._training_tab_loaded = True

		self.training_tab._set_status_rich([
			[("加载首局中...", "warn")],
			[("正在准备训练数据，请稍候", "normal")],
		])

		def _worker():
			try:
				payload = self.round_data.build_payload()
				self.round_data.store_payload(payload)
				self.root.after(0, _on_done)
			except Exception as exc:
				self.root.after(0, lambda e=str(exc): _on_error(e))

		def _on_done():
			self.training_tab.start_new_round()

		def _on_error(err_msg):
			self._training_tab_loaded = False
			self.training_tab._set_status_rich([
				[("加载失败", "warn")],
				[(f"训练数据初始化失败: {err_msg}", "normal")],
				[("请切换到此 tab 重试", "normal")],
			])

		threading.Thread(target=_worker, daemon=True).start()

	def _on_account_combobox_selected(self, _value=None):
		name = self.account_select_var.get()
		if self.training_tab and self.training_tab.reviewing_previous_round:
			self.account_select_var.set(self.current_account)
			from Lushan.ui.dialogs import show_alert
			show_alert(self.root, "只读回看中", "当前处于上一局只读回看模式。请先点击'返回当前局'，再继续修改账户。", level="warn")
			return
		if name:
			self._activate_account(name)

	def _activate_account(self, name, refresh_menu: bool = False):
		if not name:
			return
		self.current_account = str(name)
		self.account_select_var.set(self.current_account)
		if refresh_menu and self.training_tab and hasattr(self.training_tab, "account_combo"):
			self.training_tab.account_combo.configure(values=self.history.account_names())
		self.history.save(self.current_account, current_robot_account=self.current_robot_account)
		if self.training_tab:
			self.training_tab._refresh_history_summary()
			self.training_tab.start_new_round()

	def _switch_or_create_account(self):
		if self.training_tab and self.training_tab.reviewing_previous_round:
			from Lushan.ui.dialogs import show_alert
			show_alert(self.root, "只读回看中", "当前处于上一局只读回看模式。请先点击'返回当前局'，再继续修改账户。", level="warn")
			return
		from Lushan.ui.dialogs import ask_text
		new_name = ask_text(self.root, "新建账户", "请输入新账户名称:")
		if not new_name or not new_name.strip():
			return
		self.history.ensure_account(new_name.strip())
		self._activate_account(new_name.strip(), refresh_menu=True)

	def _logout_current_account(self):
		if self.training_tab and self.training_tab.reviewing_previous_round:
			from Lushan.ui.dialogs import show_alert
			show_alert(self.root, "只读回看中", "当前处于上一局只读回看模式。请先点击'返回当前局'，再继续修改账户。", level="warn")
			return
		from Lushan.ui.dialogs import ask_yes_no
		if not ask_yes_no(self.root, "确认注销", f"确认注销当前账户 {self.current_account} 吗？\n此操作会删除该账户及其全部历史记录，且不可恢复。"):
			return
		self.history.remove_account(self.current_account)
		self.history.save(self.current_account, current_robot_account=self.current_robot_account)
		candidates = self.history.account_names()
		target = candidates[0] if candidates else "Buffett"
		if not candidates:
			self.history.ensure_account(target)
			self.history.save(target, current_robot_account=self.current_robot_account)
		if self.training_tab and hasattr(self.training_tab, "account_combo"):
			self.training_tab.account_combo.configure(values=self.history.account_names())
		self._activate_account(target)

	def _current_robot_model_key(self, name: str | None = None) -> str:
		return self.history.robot_account_model_key(str(name or self.current_robot_account or "").strip())

	def _activate_robot_account(self, name: str, model_key: str | None = None):
		if not name:
			return
		name = str(name).strip()
		if not name:
			return
		self.history.ensure_robot_account(name, model_key=model_key)
		bound_model_key = self.history.robot_account_model_key(name)
		self.machine.set_model_key(bound_model_key)
		self.current_robot_account = name
		if self.training_tab and not self.training_tab.round_finished:
			self.training_tab.machine_round_start_cash = self.history.latest_robot_final_asset(name)
		self.history.save(self.current_account, current_robot_account=self.current_robot_account)
		if self.training_tab:
			self.training_tab._refresh_robot_history_summary()
			self.training_tab.robot_card_subtitle_var.set(self.training_tab._robot_account_subtitle(name))


def _parse_args():
	parser = argparse.ArgumentParser(description="庐山 - K线训练营")
	return parser.parse_args()


def main():
	_parse_args()
	ctk.set_appearance_mode("system")  # CTk built-in: auto-follow OS theme
	apply_ctk_theme()
	configure_matplotlib_fonts()
	root = ctk.CTk()
	# Tk 背景错误静默：销毁阶段残留的 after 计时器（CTk 的 update/dpi 轮询/按钮
	# 动画、本应用轮询 lambda）触发 'invalid command name'，且默认 bgerror 处理器
	# 在应用销毁后自身失效反复刷屏 → 背景错误统一吞掉（均为退出竞态噪音）。
	root.createcommand('bgerror', lambda *args: None)
	KlineBootCampApp(root)
	root.mainloop()
	# 跳过解释器 finalization 硬退出：torch/cuda/pyarrow 的原生线程在 Py_FinalizeEx
	# 阶段竞态触发 PyGILState_Release 崩溃（SIGABRT/core dump）。状态均增量落盘、
	# 无 atexit 收尾，先冲日志缓冲再退出。
	logging.shutdown()
	os._exit(0)


if __name__ == "__main__":
	main()
