#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""训练 tab 对话框 mixin: 人机对弈 / 日期选择 / 回合筛选."""

import calendar
from datetime import date, datetime
from tkinter import BOTH, LEFT, RIGHT, X, StringVar
import tkinter as tk
import customtkinter as ctk



from Lushan.ui.stock_picker import StockPickerPanel

from Lushan.ui.theme import (
	CTkColors,
	FONT_FAMILY,
	ThemedCanvas,
	get_current_colors,
	register_theme_callback)
from Lushan.ui.helpers import (
	create_entry)
from Lushan.ui.dialogs import (
	ask_text,
	show_alert,
	create_styled_dialog,
	finalize_styled_dialog)
from Lushan.pipelines.predict import (
	available_machine_single_stock_keys,
	available_machine_versions,
	default_machine_model_key,
	machine_model_label)


class TrainingDialogsMixin:
	"""训练相关对话框：人机对弈配置、日期选择、回合筛选。"""

	def _open_human_machine_dialog(self):
		if self.reviewing_previous_round:
			show_alert(self.app.root, "只读回看中", "当前处于上一局只读回看模式。请先点击'返回当前局'，再继续修改人机共训配置。", level="warn")
			return
		dialog, card = create_styled_dialog(self.app.root, title="人机共训配置", width=720, height=520)
		enabled_var = tk.BooleanVar(value=self.human_machine_enabled)
		instant_var = tk.BooleanVar(value=self.machine_instant_reference)

		ctk.CTkLabel(card, text="配置模型参考模式", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 19, "bold")).pack(anchor="w", padx=24, pady=(20, 8))
		ctk.CTkLabel(card, text="选择已有模型账号，或在新建模型账号时绑定 v1/v2 模型；模型一旦绑定不可更改。", fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12)).pack(anchor="w", padx=24, pady=(0, 12))

		account_row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		account_row.pack(fill=X, padx=24, pady=(0, 12))
		ctk.CTkLabel(account_row, text="模型账号", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 13, "bold")).pack(side=LEFT, padx=(0, 12))

		robot_names = self.app.history.robot_account_names() or [self.app.current_robot_account]
		dialog_robot_var = StringVar(value=self.app.current_robot_account)
		bound_model_var = StringVar(value=machine_model_label(self.app._current_robot_model_key(self.app.current_robot_account)))

		def _sync_model_for_selected_robot(selected=None):
			# CTkComboBox 不触发 <<ComboboxSelected>>，必须走 command=。
			selected = str(selected or dialog_robot_var.get()).strip()
			if selected:
				bound_model_var.set(machine_model_label(self.app._current_robot_model_key(selected)))

		robot_combo = ctk.CTkComboBox(account_row, variable=dialog_robot_var, values=robot_names, state="readonly", font=(FONT_FAMILY, 12, "bold"), width=220, command=_sync_model_for_selected_robot)
		robot_combo.pack(side=LEFT)

		model_row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		model_row.pack(fill=X, padx=24, pady=(0, 12))
		ctk.CTkLabel(model_row, text="已绑定模型", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 13, "bold")).pack(side=LEFT, padx=(0, 12))
		ctk.CTkLabel(model_row, textvariable=bound_model_var, fg_color=CTkColors.CARD_BG, text_color=CTkColors.WARN, font=(FONT_FAMILY, 12, "bold")).pack(side=LEFT)
		ctk.CTkLabel(model_row, text="已有账号只显示绑定结果；如需其他模型，请新建模型账号。", fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12)).pack(side=LEFT, padx=(12, 0))

		def _create_robot_account():
			new_name = ask_text(self.app.root, "新建模型账号", "请输入新模型账号名称:")
			if not new_name or not new_name.strip():
				return
			new_name = new_name.strip()
			picker, picker_card = create_styled_dialog(dialog, title="选择PPO模型", width=480, height=290)
			ctk.CTkLabel(picker_card, text="为新模型账号选择绑定的 PPO 模型（仅单股票策略）", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 15, "bold")).pack(anchor="w", padx=24, pady=(20, 10))

			# 模型（仅单股票策略：行级独立，回合/实盘可只加载单只股票）+ 版本（ckpt ∈ best/latest/epN）。
			model_keys = available_machine_single_stock_keys()
			if not model_keys:
				show_alert(picker, "无可用模型", "未发现单股票策略模型（g10 系模型目录缺失）。", level="warn")
				picker.destroy()
				return
			default_short = default_machine_model_key().partition(":")[0]
			new_model_var = StringVar(value=default_short if default_short in model_keys else model_keys[0])
			new_version_var = StringVar(value="best")

			def _on_model_picked(selected=None):
				versions = available_machine_versions(str(selected or new_model_var.get()).strip())
				new_version_combo.configure(values=versions)
				if new_version_var.get().strip() not in versions:
					new_version_var.set(versions[0] if versions else "best")

			pick_row = ctk.CTkFrame(picker_card, fg_color=CTkColors.CARD_BG)
			pick_row.pack(fill=X, padx=24, pady=(0, 6))
			ctk.CTkLabel(pick_row, text="模型", fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12, "bold")).pack(side=LEFT)
			new_model_combo = ctk.CTkComboBox(pick_row, variable=new_model_var, values=model_keys, state="readonly", font=(FONT_FAMILY, 12, "bold"), width=160, command=_on_model_picked)
			new_model_combo.pack(side=LEFT, padx=(8, 20))
			ctk.CTkLabel(pick_row, text="版本", fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12, "bold")).pack(side=LEFT)
			new_version_combo = ctk.CTkComboBox(pick_row, variable=new_version_var, values=available_machine_versions(new_model_var.get()), state="readonly", font=(FONT_FAMILY, 12, "bold"), width=120)
			new_version_combo.pack(side=LEFT, padx=(8, 0))

			ctk.CTkLabel(picker_card, text="模型账号创建后将固定绑定该模型版本。", fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12)).pack(anchor="w", padx=24, pady=(6, 18))
			selection = {"model_key": None}
			btn_row = ctk.CTkFrame(picker_card, fg_color=CTkColors.CARD_BG)
			btn_row.pack(fill=X, padx=24, pady=(0, 20))
			cancel_picker_btn = ctk.CTkButton(btn_row, text="取消", command=picker.destroy, fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT, hover_color=CTkColors.BTN_NEUTRAL_HOVER, font=(FONT_FAMILY, 11, "bold"), height=34)
			cancel_picker_btn.pack(side=RIGHT, padx=(0, 10))
			def _picked_key() -> str:
				return f"{new_model_var.get().strip()}:{new_version_var.get().strip()}"
			confirm_picker_btn = ctk.CTkButton(btn_row, text="确定", command=lambda: (selection.update(model_key=_picked_key()), picker.destroy()), fg_color=CTkColors.BTN_TOGGLE_ON_BG, text_color=CTkColors.BTN_PRIMARY_TEXT, hover_color=CTkColors.BTN_TOGGLE_ON_BG, font=(FONT_FAMILY, 11, "bold"), height=34)
			confirm_picker_btn.pack(side=RIGHT, padx=(0, 10))
			finalize_styled_dialog(dialog, picker, 480, 290, focus_widget=confirm_picker_btn)
			picker.bind("<Return>", lambda _e: (selection.update(model_key=_picked_key()), picker.destroy()))
			picker.wait_window()
			selected_model_key = selection["model_key"]
			if not selected_model_key:
				return
			values = sorted(set(self.app.history.robot_account_names() + [new_name]))
			robot_combo.configure(values=values)
			dialog_robot_var.set(new_name)
			bound_model_var.set(machine_model_label(selected_model_key))
			self.app.history.ensure_robot_account(new_name, model_key=selected_model_key)

		new_robot_btn = ctk.CTkButton(account_row, text="新建", command=_create_robot_account, fg_color=CTkColors.BTN_PRIMARY_BG, text_color=CTkColors.BTN_PRIMARY_TEXT, hover_color=CTkColors.BTN_PRIMARY_HOVER, font=(FONT_FAMILY, 11, "bold"), height=34)
		new_robot_btn.pack(side=LEFT, padx=(10, 0))

		body = ctk.CTkFrame(card, fg_color=CTkColors.CARD_ALT_BG, border_width=1, border_color=CTkColors.BORDER)
		body.pack(fill=BOTH, expand=True, padx=24, pady=(0, 12))
		self._make_large_checkbox(body, "开启人机共训", enabled_var, pady=(20, 14))
		self._make_large_checkbox(body, "即时参考（开启后立刻展示模型买卖点）", instant_var, pady=(0, 8))

		btn_row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		btn_row.pack(fill=X, padx=24, pady=(0, 20))
		cancel_btn = ctk.CTkButton(btn_row, text="取消", command=dialog.destroy, fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT, hover_color=CTkColors.BTN_NEUTRAL_HOVER, font=(FONT_FAMILY, 12, "bold"), height=34)
		cancel_btn.pack(side=RIGHT, padx=(0, 10))

		def _confirm():
			selected_robot = dialog_robot_var.get().strip() or self.app.current_robot_account
			try:
				self.app._activate_robot_account(selected_robot)
			except ValueError as exc:
				show_alert(dialog, "模型无效", str(exc), level="warn")
				return
			self._apply_human_machine_config(enabled_var.get(), instant_var.get())
			dialog.destroy()

		confirm_btn = ctk.CTkButton(btn_row, text="确定", command=_confirm, fg_color=CTkColors.BTN_TOGGLE_ON_BG, text_color=CTkColors.BTN_PRIMARY_TEXT, hover_color=CTkColors.BTN_TOGGLE_ON_BG, font=(FONT_FAMILY, 12, "bold"), height=34)
		confirm_btn.pack(side=RIGHT, padx=(0, 10))
		finalize_styled_dialog(self.app.root, dialog, 720, 520, allow_resize=True, focus_widget=confirm_btn)
		dialog.bind("<Escape>", lambda _: dialog.destroy())
		dialog.bind("<Return>", lambda _e: _confirm())
		dialog.wait_window()

	def _make_large_checkbox(self, parent, text, variable, pady=(0, 0)):
		row = ctk.CTkFrame(parent, fg_color=CTkColors.CARD_ALT_BG)
		row.pack(fill=X, pady=pady)
		box_size = 30
		box_canvas = ThemedCanvas(row, theme_key="CARD_ALT_BG", width=box_size, height=box_size)
		box_canvas.pack(side=LEFT)
		label = ctk.CTkLabel(row, text=text, fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 16, "bold"))
		label.pack(side=LEFT, padx=(12, 0))

		def _render(*_a):
			tc = get_current_colors()
			checked = bool(variable.get())
			box_canvas.delete("all")
			fill_color = tc["CHECK_FILL_ON"] if checked else tc["CHECK_FILL_OFF"]
			box_canvas.create_rectangle(2, 2, box_size - 2, box_size - 2, outline=tc["CHECK_BORDER"], width=2, fill=fill_color)
			if checked:
				mark_color = tc["CHECK_MARK"]
				box_canvas.create_line(8, 16, 13, 22, fill=mark_color, width=3, capstyle=tk.ROUND)
				box_canvas.create_line(13, 22, 23, 10, fill=mark_color, width=3, capstyle=tk.ROUND)

		def _toggle(_e=None):
			variable.set(not bool(variable.get()))
			_render()

		box_canvas.bind("<Button-1>", _toggle)
		label.bind("<Button-1>", _toggle)
		row.bind("<Button-1>", _toggle)
		variable.trace_add("write", _render)
		box_canvas._on_theme_change = _render
		_render()

	def _open_date_picker_dialog(self, parent, title, variable, allow_empty=True):
		picker, card = create_styled_dialog(parent, title=title, width=485, height=360)
		seed_text = variable.get().strip()
		try:
			seed_date = datetime.strptime(seed_text, "%Y-%m-%d").date() if seed_text else date.today()
		except ValueError:
			seed_date = date.today()
		year_var = tk.IntVar(value=seed_date.year)
		month_var = tk.IntVar(value=seed_date.month)
		day_var = tk.IntVar(value=seed_date.day)
		preview_var = StringVar(value=seed_date.strftime("%Y-%m-%d"))

		def _max_day():
			return calendar.monthrange(int(year_var.get()), int(month_var.get()))[1]

		def _sync_preview(*_a):
			if int(day_var.get()) > _max_day():
				day_var.set(_max_day())
			day_spin.configure(to=_max_day())
			preview_var.set(f"{int(year_var.get()):04d}-{int(month_var.get()):02d}-{int(day_var.get()):02d}")

		ctk.CTkLabel(card, text=title, fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 17, "bold")).pack(anchor="w", padx=24, pady=(18, 6))
		ctk.CTkLabel(card, text="可直接在筛选框输入日期，也可在这里选择年月日。", fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(anchor="w", padx=24, pady=(0, 10))
		body = ctk.CTkFrame(card, fg_color=CTkColors.CARD_ALT_BG, border_width=1, border_color=CTkColors.BORDER)
		body.pack(fill=BOTH, expand=True, padx=24, pady=(0, 12))
		ctk.CTkLabel(body, textvariable=preview_var, fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 22, "bold")).pack(anchor="center", pady=(18, 10))
		picker_row = ctk.CTkFrame(body, fg_color=CTkColors.CARD_ALT_BG)
		picker_row.pack(anchor="center", pady=(0, 16))

		def _make_spin(pw, text, fv, tv, tv_var):
			wrap = ctk.CTkFrame(pw, fg_color=CTkColors.CARD_ALT_BG)
			wrap.pack(side=LEFT)
			ctk.CTkLabel(wrap, text=text, fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12, "bold")).pack(anchor="w")
			tc = get_current_colors()
			spin = tk.Spinbox(wrap, from_=fv, to=tv, textvariable=tv_var, width=6, justify="center", font=(FONT_FAMILY, 14, "bold"), bg=tc["WIDGET_BG"], fg=tc["WIDGET_FG"], relief="flat", highlightthickness=1, highlightbackground=tc["WIDGET_BORDER"], highlightcolor=tc["WIDGET_HIGHLIGHT"])
			spin.pack(pady=(6, 0), ipady=6)
			def _sync_spin_theme():
				tcx = get_current_colors()
				try:
					spin.configure(bg=tcx["WIDGET_BG"], fg=tcx["WIDGET_FG"],
						highlightbackground=tcx["WIDGET_BORDER"], highlightcolor=tcx["WIDGET_HIGHLIGHT"])
				except Exception:
					pass
			register_theme_callback(_sync_spin_theme)
			return spin

		_make_spin(picker_row, "年", 1990, 2035, year_var)
		_make_spin(picker_row, "月", 1, 12, month_var)
		day_spin = _make_spin(picker_row, "日", 1, _max_day(), day_var)
		for v in (year_var, month_var, day_var):
			v.trace_add("write", _sync_preview)
		_sync_preview()

		btn_row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		btn_row.pack(fill=X, padx=24, pady=(0, 18))
		left_row = ctk.CTkFrame(btn_row, fg_color=CTkColors.CARD_BG)
		left_row.pack(side=LEFT)
		today_btn = ctk.CTkButton(left_row, text="今天", command=lambda: (year_var.set(date.today().year), month_var.set(date.today().month), day_var.set(date.today().day)), fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT, hover_color=CTkColors.BTN_NEUTRAL_HOVER, font=(FONT_FAMILY, 11, "bold"), height=34)
		today_btn.pack(side=LEFT)
		if allow_empty:
			clear_btn = ctk.CTkButton(left_row, text="清空", command=lambda: (variable.set(""), picker.destroy()), fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT, hover_color=CTkColors.BTN_NEUTRAL_HOVER, font=(FONT_FAMILY, 11, "bold"), height=34)
			clear_btn.pack(side=LEFT, padx=(8, 0))

		def _confirm():
			variable.set(preview_var.get())
			picker.destroy()

		cancel_btn = ctk.CTkButton(btn_row, text="取消", command=picker.destroy, fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT, hover_color=CTkColors.BTN_NEUTRAL_HOVER, font=(FONT_FAMILY, 11, "bold"), height=34)
		cancel_btn.pack(side=RIGHT, padx=(0, 10))
		ok_btn = ctk.CTkButton(btn_row, text="确定", command=_confirm, fg_color=CTkColors.BTN_TOGGLE_ON_BG, text_color=CTkColors.BTN_PRIMARY_TEXT, hover_color=CTkColors.BTN_TOGGLE_ON_BG, font=(FONT_FAMILY, 11, "bold"), height=34)
		ok_btn.pack(side=RIGHT, padx=(0, 10))
		finalize_styled_dialog(parent, picker, 485, 360, allow_resize=True, focus_widget=ok_btn)
		picker.bind("<Return>", lambda _e: _confirm())
		picker.wait_window()

	def _open_round_filter_dialog(self):
		if self.reviewing_previous_round:
			show_alert(self.app.root, "只读回看中", "当前处于上一局只读回看模式。请先点击'返回当前局'，再继续修改筛选设置。", level="warn")
			return
		dialog, card = create_styled_dialog(self.app.root, title="训练数据筛选", width=1130, height=760)
		current_filters = self.app.round_data.get_filters()
		stock_records = self._available_stock_search_records()
		begin_var = StringVar(value=current_filters.begin_date or "")
		end_var = StringVar(value=current_filters.end_date or "")

		def _build_date_field(p, title, var, hint):
			field = ctk.CTkFrame(p, fg_color=CTkColors.CARD_ALT_BG)
			field.pack(fill=X, padx=18, pady=(0, 12))
			ctk.CTkLabel(field, text=title, fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12, "bold"), anchor="w").pack(fill=X)
			row = ctk.CTkFrame(field, fg_color=CTkColors.CARD_ALT_BG)
			row.pack(fill=X, pady=(6, 4))
			entry = create_entry(row, textvariable=var, font=(FONT_FAMILY, 13))
			entry.pack(side=LEFT, fill=X, expand=True, ipady=8)
			pick_btn = ctk.CTkButton(row, text="选择", command=lambda: self._open_date_picker_dialog(dialog, title, var, allow_empty=True), fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT, hover_color=CTkColors.BTN_NEUTRAL_HOVER, font=(FONT_FAMILY, 12, "bold"), height=34)
			pick_btn.pack(side=LEFT, padx=(8, 0))
			clear_btn = ctk.CTkButton(row, text="清空", command=lambda: var.set(""), fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT, hover_color=CTkColors.BTN_NEUTRAL_HOVER, font=(FONT_FAMILY, 12, "bold"), height=34)
			clear_btn.pack(side=LEFT, padx=(8, 0))
			if hint:
				ctk.CTkLabel(field, text=hint, fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12), anchor="w").pack(fill=X)
			return entry

		ctk.CTkLabel(card, text="训练数据筛选", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 19, "bold")).pack(anchor="w", padx=24, pady=(20, 8))
		ctk.CTkLabel(card, text="股票支持按代码、名称和拼音首字母检索；日期支持直接输入或打开日期选择器。结束日期可留空。", fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12)).pack(anchor="w", padx=24, pady=(0, 6))
		ctk.CTkLabel(card, text=f"当前生效: {self.filter_summary_var.get()}", fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 11, "bold")).pack(anchor="w", padx=24, pady=(0, 12))

		content = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
		content.pack(fill=BOTH, expand=True, padx=24, pady=(0, 12))

		# --- Stock picker panel (reusable component) ---
		stock_outer = ctk.CTkFrame(content, fg_color=CTkColors.CARD_ALT_BG, border_width=1, border_color=CTkColors.BORDER)
		stock_outer.pack(side=LEFT, fill=BOTH, expand=True, padx=(0, 10))
		stock_panel = StockPickerPanel(
			stock_outer, stock_records,
			initial_code=current_filters.code,
			allow_all_market=True)
		stock_panel.pack(fill=BOTH, expand=True)

		# --- Date panel ---
		date_panel = ctk.CTkFrame(content, fg_color=CTkColors.CARD_ALT_BG, border_width=1, border_color=CTkColors.BORDER)
		date_panel.pack(side=LEFT, fill=BOTH, expand=True)

		ctk.CTkLabel(date_panel, text="日期范围", fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT, font=(FONT_FAMILY, 14, "bold")).pack(anchor="w", padx=18, pady=(18, 6))
		_build_date_field(date_panel, "开始日期", begin_var, "格式 YYYY-MM-DD；要求当前画面的首日不早于该日期。")
		_build_date_field(date_panel, "结束日期", end_var, "格式 YYYY-MM-DD；可留空，表示只限制开始日期或不限制结束日期。")
		ctk.CTkLabel(date_panel, text="日期既可以直接键入，也可以点击'选择'打开年月日组件。", fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12), anchor="w", justify=LEFT).pack(fill=X, padx=18, pady=(0, 18))

		footer = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG, border_width=1, border_color=CTkColors.BORDER)
		footer.pack(fill=X, pady=(4, 20))
		footer.pack_propagate(False)
		footer.configure(height=74)
		ctk.CTkLabel(footer, text="统一操作: 清除全部条件，或确定当前筛选并关闭弹窗。", fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED, font=(FONT_FAMILY, 12, "bold"), anchor="w").pack(side=LEFT, padx=18)
		action_group = ctk.CTkFrame(footer, fg_color=CTkColors.CARD_BG)
		action_group.pack(side=RIGHT, padx=16, pady=14)

		cancel_btn = ctk.CTkButton(action_group, text="取消", command=dialog.destroy, fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT, hover_color=CTkColors.BTN_NEUTRAL_HOVER, font=(FONT_FAMILY, 12, "bold"), height=34)
		cancel_btn.pack(side=RIGHT, padx=(0, 10))
		clear_btn = ctk.CTkButton(action_group, text="清除全部", command=lambda: (stock_panel._clear_selection(), begin_var.set(""), end_var.set("")), fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT, hover_color=CTkColors.BTN_NEUTRAL_HOVER, font=(FONT_FAMILY, 12, "bold"), height=34)
		clear_btn.pack(side=RIGHT, padx=(0, 10))

		def _confirm():
			previous_filters = self.app.round_data.get_filters()
			# Resolve stock from picker panel.
			resolved_record = stock_panel.resolve_query()
			qt = stock_panel.query_var.get().strip()
			if qt and resolved_record is None:
				show_alert(dialog, "股票未锁定", "请输入唯一股票代码/名称/拼音首字母，或从候选列表中明确选择一只股票。", level="warn")
				return
			code = resolved_record.code if resolved_record else stock_panel.get_selected_code()
			try:
				self.app.round_data.set_filters(code=code, begin_date=begin_var.get(), end_date=end_var.get())
			except ValueError as exc:
				show_alert(dialog, "筛选条件无效", str(exc), level="warn")
				return
			self._refresh_round_filter_summary()
			if self.start_new_round(show_error=False):
				dialog.destroy()
				return
			self.app.round_data.set_filters(code=previous_filters.code, begin_date=previous_filters.begin_date, end_date=previous_filters.end_date)
			self._refresh_round_filter_summary()
			show_alert(dialog, "无可用数据", self._last_round_load_error or "当前筛选条件下没有可用数据", level="warn")

		confirm_btn = ctk.CTkButton(action_group, text="确定并关闭", command=_confirm, fg_color=CTkColors.BTN_TOGGLE_ON_BG, text_color=CTkColors.BTN_PRIMARY_TEXT, hover_color=CTkColors.BTN_TOGGLE_ON_BG, font=(FONT_FAMILY, 12, "bold"), height=34)
		confirm_btn.pack(side=RIGHT, padx=(0, 10))
		finalize_styled_dialog(self.app.root, dialog, 1130, 760, allow_resize=True, focus_widget=stock_panel._query_entry)
		dialog.bind("<Escape>", lambda _: dialog.destroy())
		dialog.bind("<Return>", lambda _e: _confirm())
		dialog.wait_window()
