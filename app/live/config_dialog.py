#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘「详细配置」面板：系列可见性 + 每系列实盘口径。

默认值（内置、用户不可见）见 data/live_config.py：
  - 默认只显示 g6c64 / g10v18b，其他系列需在此手动勾选
  - g6c64 默认组合口径（N=8，费 2.5/12.5bps）；g10v18b 默认无费口径
"""

from tkinter import BooleanVar, StringVar, X
import customtkinter as ctk

from Lushan.data.live_config import (
    DEFAULT_VISIBLE_SERIES, default_profile)
from Lushan.ui.theme import CTkColors, FONT_FAMILY
from Lushan.ui.dialogs import (
    create_styled_dialog, finalize_styled_dialog, show_alert)
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live.config_dialog")

MODE_LABELS = {"perstock": "无费口径（每票独立）", "portfolio": "组合口径（资金池）"}
LABEL_TO_MODE = {v: k for k, v in MODE_LABELS.items()}


def open_live_config_dialog(parent, live_config, all_series, on_saved=None):
    """打开详细配置面板。all_series=注册表内全部系列；on_saved=保存后回调。"""
    dialog, card = create_styled_dialog(parent, title="实盘详细配置", width=680, height=540)

    ctk.CTkLabel(card, text="实盘详细配置", fg_color=CTkColors.CARD_BG,
                 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 16, "bold")) \
        .pack(anchor="w", padx=24, pady=(18, 2))
    ctk.CTkLabel(card,
                 text="默认仅显示 g6c64 / g10v18b；勾选其他系列后实盘页可选。"
                      "实盘口径决定「更新实盘」的执行与记账方式。",
                 fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED,
                 font=(FONT_FAMILY, 11)).pack(anchor="w", padx=24, pady=(0, 10))

    # ---- 系列可见性 ----
    vis_box = ctk.CTkFrame(card, fg_color=CTkColors.CARD_ALT_BG, corner_radius=8)
    vis_box.pack(fill=X, padx=24, pady=(0, 10))
    ctk.CTkLabel(vis_box, text="实盘页可选系列", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12, "bold")) \
        .pack(anchor="w", padx=12, pady=(8, 2))
    grid = ctk.CTkFrame(vis_box, fg_color=CTkColors.CARD_ALT_BG)
    grid.pack(fill=X, padx=12, pady=(0, 10))
    visible_now = set(live_config.visible_series())
    vis_vars = {}
    for i, s in enumerate(all_series):
        var = BooleanVar(value=s in visible_now)
        vis_vars[s] = var
        ctk.CTkCheckBox(grid, text=s, variable=var, font=(FONT_FAMILY, 12),
                        fg_color=CTkColors.BTN_PRIMARY_BG,
                        hover_color=CTkColors.BTN_PRIMARY_HOVER,
                        text_color=CTkColors.TEXT,
                        checkbox_width=18, checkbox_height=18) \
            .grid(row=i // 3, column=i % 3, sticky="w", padx=8, pady=4)

    # ---- 实盘口径 ----
    prof_box = ctk.CTkFrame(card, fg_color=CTkColors.CARD_ALT_BG, corner_radius=8)
    prof_box.pack(fill=X, padx=24, pady=(0, 10))
    ctk.CTkLabel(prof_box, text="实盘口径（每系列）", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12, "bold")) \
        .pack(anchor="w", padx=12, pady=(8, 4))

    draft = {}  # series -> profile（面板内暂存，保存时落盘）

    series_var = StringVar(value=next(
        (s for s in DEFAULT_VISIBLE_SERIES if s in all_series),
        all_series[0] if all_series else ""))
    mode_var = StringVar(value=MODE_LABELS["perstock"])
    n_var = StringVar(value="8")
    fb_var = StringVar(value="0")
    fs_var = StringVar(value="0")
    status_var = StringVar(value="")

    def _current_ui_profile():
        try:
            n = max(1, int(float(n_var.get() or 8)))
            fb = max(0.0, float(fb_var.get() or 0))
            fs = max(0.0, float(fs_var.get() or 0))
        except ValueError:
            return None
        return {"mode": LABEL_TO_MODE.get(mode_var.get(), "perstock"), "n_slots": n,
                "fee_buy_bps": fb, "fee_sell_bps": fs, "sizing_mode": "cash_over_rem"}

    def _load_profile(_value=None):
        s = series_var.get()
        p = draft.get(s) or live_config.profile(s)
        mode_var.set(MODE_LABELS.get(p.get("mode", "perstock"), MODE_LABELS["perstock"]))
        n_var.set(str(int(p.get("n_slots") or 8)))
        fb_var.set(f"{float(p.get('fee_buy_bps') or 0):g}")
        fs_var.set(f"{float(p.get('fee_sell_bps') or 0):g}")
        status_var.set("")

    def _apply():
        s = series_var.get()
        prof = _current_ui_profile()
        if prof is None:
            show_alert(dialog, "输入错误", "名额 / 费率必须是数字。", level="warn")
            return
        draft[s] = prof
        if prof["mode"] == "portfolio":
            status_var.set(f"已应用：{s} → 组合口径 N={prof['n_slots']}，"
                           f"费 {prof['fee_buy_bps']:g}/{prof['fee_sell_bps']:g}bps")
        else:
            status_var.set(f"已应用：{s} → 无费口径（每票独立账户，不扣费）")

    def _reset():
        s = series_var.get()
        draft[s] = default_profile(s)
        _load_profile()
        status_var.set(f"已恢复内置默认：{s}")

    def _save():
        checked = [s for s in all_series if vis_vars[s].get()]
        if not checked:
            show_alert(dialog, "至少保留一个系列", "请至少勾选一个系列。", level="warn")
            return
        preferred = [s for s in DEFAULT_VISIBLE_SERIES if s in checked]
        visible = preferred + [s for s in checked if s not in preferred]
        live_config.set_visible_series(visible)
        for s, prof in draft.items():
            live_config.set_profile(s, prof)
        live_config.save()
        logger.info("live config saved: visible=%s profiles=%d", visible, len(draft))
        dialog.destroy()
        if on_saved:
            on_saved()

    row1 = ctk.CTkFrame(prof_box, fg_color=CTkColors.CARD_ALT_BG)
    row1.pack(fill=X, padx=12, pady=(0, 6))
    ctk.CTkLabel(row1, text="系列", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    ctk.CTkComboBox(row1, variable=series_var, values=all_series, state="readonly",
                    font=(FONT_FAMILY, 12, "bold"), width=110, command=_load_profile) \
        .pack(side="left", padx=(6, 16))
    ctk.CTkLabel(row1, text="口径", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    ctk.CTkComboBox(row1, variable=mode_var, values=list(MODE_LABELS.values()),
                    state="readonly", font=(FONT_FAMILY, 12, "bold"), width=190) \
        .pack(side="left", padx=(6, 0))

    row2 = ctk.CTkFrame(prof_box, fg_color=CTkColors.CARD_ALT_BG)
    row2.pack(fill=X, padx=12, pady=(0, 6))
    ctk.CTkLabel(row2, text="组合名额 N", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    ctk.CTkEntry(row2, textvariable=n_var, width=54, font=(FONT_FAMILY, 12)) \
        .pack(side="left", padx=(6, 14))
    ctk.CTkLabel(row2, text="买费 bps", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    ctk.CTkEntry(row2, textvariable=fb_var, width=54, font=(FONT_FAMILY, 12)) \
        .pack(side="left", padx=(6, 14))
    ctk.CTkLabel(row2, text="卖费 bps", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    ctk.CTkEntry(row2, textvariable=fs_var, width=54, font=(FONT_FAMILY, 12)) \
        .pack(side="left", padx=(6, 14))
    ctk.CTkButton(row2, text="应用", command=_apply, fg_color=CTkColors.CARD_BG,
                  text_color=CTkColors.TEXT, hover_color=CTkColors.BORDER_SOFT,
                  font=(FONT_FAMILY, 11, "bold"), height=28, corner_radius=6, width=56) \
        .pack(side="left", padx=(0, 8))
    ctk.CTkButton(row2, text="恢复默认", command=_reset, fg_color=CTkColors.CARD_BG,
                  text_color=CTkColors.MUTED, hover_color=CTkColors.BORDER_SOFT,
                  font=(FONT_FAMILY, 11, "bold"), height=28, corner_radius=6, width=72) \
        .pack(side="left")

    ctk.CTkLabel(prof_box, textvariable=status_var, fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.ACCENT_TEXT, font=(FONT_FAMILY, 11)) \
        .pack(anchor="w", padx=12, pady=(0, 10))

    # ---- 底部按钮 ----
    btn_row = ctk.CTkFrame(card, fg_color=CTkColors.CARD_BG)
    btn_row.pack(fill=X, padx=24, pady=(4, 16))
    ctk.CTkButton(btn_row, text="取消", command=dialog.destroy,
                  fg_color=CTkColors.BTN_NEUTRAL_BG, text_color=CTkColors.TEXT,
                  hover_color=CTkColors.BTN_NEUTRAL_HOVER,
                  font=(FONT_FAMILY, 11, "bold"), height=34, corner_radius=8) \
        .pack(side="right", padx=(10, 0))
    save_btn = ctk.CTkButton(btn_row, text="保存", command=_save,
                             fg_color=CTkColors.BTN_TOGGLE_ON_BG,
                             text_color=CTkColors.BTN_PRIMARY_TEXT,
                             hover_color=CTkColors.BTN_TOGGLE_ON_BG,
                             font=(FONT_FAMILY, 11, "bold"), height=34, corner_radius=8)
    save_btn.pack(side="right")

    finalize_styled_dialog(parent, dialog, 680, 540, focus_widget=save_btn)
    _load_profile()
