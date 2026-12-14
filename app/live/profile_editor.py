#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘口径编辑行：装进「更新实盘」弹窗（仅当前模型系列）。

2026-12-13 自「详细配置」面板移入。口径两种：单票资金（每票独立账户，可选费用）/
资金池（共享现金 + N 名额 + 费用）。「恢复默认」优先恢复模型**训练配置**
（ckpt/params.json），失败才回落内置默认。

确定即保存到配置（按系列覆盖）并按新口径执行本次更新；历史实盘记录**不清空**
（多口径记录并存，旧记录按旧口径记账）。
"""

from tkinter import StringVar

import customtkinter as ctk

from Lushan.data.live_config import default_profile, training_profile
from Lushan.ui.theme import CTkColors, FONT_FAMILY
from Lushan.ui.dialogs import show_alert

MODE_LABELS = {"perstock": "单票资金（每票独立账户）", "portfolio": "资金池（共享现金+名额）"}
LABEL_TO_MODE = {v: k for k, v in MODE_LABELS.items()}


def attach_profile_editor(parent, live_config, series: str):
    """把实盘口径编辑行装进 parent，返回 collect() -> dict | None。

    collect 在「确定」时调用：校验输入并返回口径字段
    （mode/费率[+名额/sizing_mode]）；非法输入弹提示并返回 None（弹窗保持打开）。
    """
    short = str(series).partition(":")[0]
    box = ctk.CTkFrame(parent, fg_color=CTkColors.CARD_ALT_BG, corner_radius=8)
    box.pack(fill="x", pady=(10, 6))
    ctk.CTkLabel(box, text=f"实盘口径（{short}）", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12, "bold")) \
        .pack(anchor="w", padx=12, pady=(8, 4))

    p = live_config.profile(short)
    mode_var = StringVar(value=MODE_LABELS.get(p.get("mode", "perstock"),
                                               MODE_LABELS["perstock"]))
    n_var = StringVar(value=str(int(p.get("n_slots") or 8)))
    fb_var = StringVar(value=f"{float(p.get('fee_buy_bps') or 0):g}")
    fs_var = StringVar(value=f"{float(p.get('fee_sell_bps') or 0):g}")

    def _sync_slots():
        # 名额（cap）只属于资金池口径；单票资金下置灰。
        n_entry.configure(state="normal" if mode_var.get() == MODE_LABELS["portfolio"]
                          else "disabled")

    def _reset():
        # 优先模型训练配置（ckpt/params.json），缺失才回落内置默认。
        p0 = training_profile(short) or default_profile(short)
        mode_var.set(MODE_LABELS.get(p0.get("mode", "perstock"), MODE_LABELS["perstock"]))
        n_var.set(str(int(p0.get("n_slots") or 8)))
        fb_var.set(f"{float(p0.get('fee_buy_bps') or 0):g}")
        fs_var.set(f"{float(p0.get('fee_sell_bps') or 0):g}")
        _sync_slots()

    row1 = ctk.CTkFrame(box, fg_color=CTkColors.CARD_ALT_BG)
    row1.pack(fill="x", padx=12, pady=(0, 6))
    ctk.CTkLabel(row1, text="口径", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    ctk.CTkComboBox(row1, variable=mode_var, values=list(MODE_LABELS.values()),
                    state="readonly", font=(FONT_FAMILY, 12, "bold"), width=190,
                    command=lambda _v=None: _sync_slots()) \
        .pack(side="left", padx=(6, 0))

    row2 = ctk.CTkFrame(box, fg_color=CTkColors.CARD_ALT_BG)
    row2.pack(fill="x", padx=12, pady=(0, 6))
    ctk.CTkLabel(row2, text="名额 N（仅资金池）", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    n_entry = ctk.CTkEntry(row2, textvariable=n_var, width=54, font=(FONT_FAMILY, 12))
    n_entry.pack(side="left", padx=(6, 14))
    ctk.CTkLabel(row2, text="买费 bps", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    ctk.CTkEntry(row2, textvariable=fb_var, width=54, font=(FONT_FAMILY, 12)) \
        .pack(side="left", padx=(6, 14))
    ctk.CTkLabel(row2, text="卖费 bps", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    ctk.CTkEntry(row2, textvariable=fs_var, width=54, font=(FONT_FAMILY, 12)) \
        .pack(side="left", padx=(6, 14))
    ctk.CTkButton(row2, text="恢复默认", command=_reset, fg_color=CTkColors.CARD_BG,
                  text_color=CTkColors.MUTED, hover_color=CTkColors.BORDER_SOFT,
                  font=(FONT_FAMILY, 11, "bold"), height=28, corner_radius=6, width=72) \
        .pack(side="left")

    def collect():
        try:
            n = max(1, int(float(n_var.get() or 8)))
            fb = max(0.0, float(fb_var.get() or 0))
            fs = max(0.0, float(fs_var.get() or 0))
        except ValueError:
            show_alert(parent.winfo_toplevel(), "输入错误",
                       "名额 / 费率必须是数字。", level="warn")
            return None
        mode = LABEL_TO_MODE.get(mode_var.get(), "perstock")
        prof = {"mode": mode, "fee_buy_bps": fb, "fee_sell_bps": fs}
        if mode == "portfolio":   # 名额/资金分配只属于资金池口径
            prof["n_slots"] = n
            prof["sizing_mode"] = "cash_over_rem"
        return {"profile": prof}

    _sync_slots()
    return collect
