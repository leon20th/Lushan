#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""其他配置面板：选择 Lushan 任务使用的 GPU（应用级，.user_data/other_config.json）。"""

import customtkinter as ctk

from Guling.data.other_config import (
    GPU_AUTO, gpu_choice, gpu_options, set_gpu_choice)
from Guling.ui.dialogs import create_styled_dialog, finalize_styled_dialog
from Guling.ui.theme import CTkColors, FONT_FAMILY


def open_other_config_dialog(parent, on_saved=None):
    """打开「其他配置」：选 GPU（自动 / 指定某张卡）。

    on_saved(choice) 在保存后调用（choice 为 'auto' 或 'GPU-<uuid>'）。
    """
    dialog, card = create_styled_dialog(parent, title="其他配置", width=580, height=280)

    ctk.CTkLabel(
        card,
        text="GPU 选择（用于「更新实盘」「更新行情数据」等任务；自动 = 默认设备）",
        fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED,
        font=(FONT_FAMILY, 11),
    ).pack(anchor="w", padx=24, pady=(12, 8))

    box = ctk.CTkFrame(card, fg_color=CTkColors.CARD_ALT_BG, corner_radius=8)
    box.pack(fill="x", padx=24, pady=(0, 8))

    opts = gpu_options()
    cur = gpu_choice()
    valid = {o["value"] for o in opts}
    sel = {"value": cur if cur in valid else GPU_AUTO}
    labels = {o["value"]: o["label"] for o in opts}
    buttons: dict = {}

    def _refresh():
        for val, btn in buttons.items():
            on = val == sel["value"]
            btn.configure(
                fg_color=CTkColors.BTN_PRIMARY_BG if on else CTkColors.CARD_BG,
                hover_color=CTkColors.BTN_PRIMARY_HOVER if on else CTkColors.CARD_BG,
                text_color=CTkColors.BTN_PRIMARY_TEXT if on else CTkColors.TEXT,
                text=("✓ " if on else "   ") + labels[val])

    def _pick(val):
        sel["value"] = val
        _refresh()

    for o in opts:
        val = o["value"]
        btn = ctk.CTkButton(
            box, text="", anchor="w", height=36, corner_radius=6, border_width=0,
            font=(FONT_FAMILY, 12, "bold"),
            command=lambda v=val: _pick(v))
        btn.pack(fill="x", padx=10, pady=3)
        buttons[val] = btn
    _refresh()

    ctk.CTkLabel(
        card,
        text="更新实盘 / 训练页模型推理：进程内使用所选 GPU；更新行情数据：子进程注入 CUDA_VISIBLE_DEVICES。",
        fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED,
        font=(FONT_FAMILY, 10), wraplength=520, justify="left",
    ).pack(anchor="w", padx=24, pady=(0, 4))

    btn_row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
    btn_row.pack(fill="x", padx=24, pady=(4, 16))
    ctk.CTkButton(
        btn_row, text="取消", command=dialog.destroy,
        fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT,
        hover_color=CTkColors.BTN_NEUTRAL_HOVER,
        font=(FONT_FAMILY, 11, "bold"), height=34, corner_radius=8,
    ).pack(side="right", padx=(10, 0))

    def _save():
        value = sel["value"]
        set_gpu_choice(value)
        dialog.destroy()
        if on_saved:
            on_saved(value)

    save_btn = ctk.CTkButton(
        btn_row, text="保存", command=_save,
        fg_color=CTkColors.BTN_TOGGLE_ON_BG, text_color=CTkColors.BTN_PRIMARY_TEXT,
        hover_color=CTkColors.BTN_TOGGLE_ON_BG,
        font=(FONT_FAMILY, 11, "bold"), height=34, corner_radius=8,
    )
    save_btn.pack(side="right")

    parent.update_idletasks()
    finalize_styled_dialog(parent, dialog, 580,
                           max(300, dialog.card.winfo_reqheight()),
                           focus_widget=save_btn)
