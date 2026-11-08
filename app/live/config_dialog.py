#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘「详细配置」面板：系列可见性 + 每系列实盘口径。

默认值（内置、用户不可见）见 data/live_config.py：
  - 默认只显示 g13dual10f，其他系列需在此手动勾选
  - 打开时默认选中**实盘页当前模型**，并载入其在用口径
  - 「恢复默认」优先恢复到模型的**训练配置**（params.json），失败才回落内置默认
口径两种：单票资金（每票独立账户，可选费用）/ 资金池（共享现金 + N 名额 + 费用）。
"""

from tkinter import BooleanVar, StringVar, X
import customtkinter as ctk

from Lushan.data.live_config import (
    DEFAULT_VISIBLE_SERIES, default_profile, training_profile)
from Lushan.ui.search_combo import SearchComboBox
from Lushan.ui.theme import CTkColors, FONT_FAMILY
from Lushan.ui.dialogs import (
    ask_yes_no, create_styled_dialog, finalize_styled_dialog, show_alert)
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live.config_dialog")

MODE_LABELS = {"perstock": "单票资金（每票独立账户）", "portfolio": "资金池（共享现金+名额）"}
LABEL_TO_MODE = {v: k for k, v in MODE_LABELS.items()}

VIS_PAGE_SIZE = 12   # 系列可见性勾选名单每页个数（6 行 × 2 列；档案名很长，3 列会溢出窗口）


def open_live_config_dialog(parent, live_config, all_series, on_saved=None, store=None,
                            current_series=None, baseline_series=None, title="实盘详细配置"):
    """打开详细配置面板。all_series=扫描目录（models/）系列；baseline_series=基线档案
    （baseline_models/）系列（两个 tab 分开展示，勾选合并保存）；on_saved=保存后回调；
    store=LiveTradingStore（保存时若口径变更，提示清空该系列历史实盘记录）；
    current_series=实盘页当前选中的系列（面板默认选中它并载入其在用口径）。
    title=面板标题（质量分 tab 传入自己的标题，与实盘分开）。"""
    # 高度传小值：真实高度在 finalize 时按内容需求高自适应（fit 取 max(内容高,此值)）。
    dialog, card = create_styled_dialog(parent, title=title, width=820, height=300)

    ctk.CTkLabel(card, text=title, fg_color=CTkColors.CARD_BG,
                 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 16, "bold")) \
        .pack(anchor="w", padx=24, pady=(18, 2))
    ctk.CTkLabel(card,
                 text="「全部」= models 扫描目录发现；「基线」= baseline_models 档案（冻结副本）。"
                      "勾选系列后实盘页可选，实盘口径决定「更新实盘」的执行与记账方式。",
                 fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED,
                 font=(FONT_FAMILY, 11)).pack(anchor="w", padx=24, pady=(0, 6))

    # ---- 模型来源 tab（全部 / 基线）----
    pools = {"全部": list(all_series), "基线": list(baseline_series or [])}
    # 默认源：一侧为空时自动落到非空侧（实盘双池默认「全部」；单基线池的 tab 默认「基线」）
    src_state = {"cur": ("基线" if not all_series and (baseline_series or []) else "全部")}

    def _pool() -> list:
        return pools[src_state["cur"]]

    src_seg = ctk.CTkSegmentedButton(
        card, values=["全部", "基线"],
        font=(FONT_FAMILY, 11, "bold"), height=28,
        selected_color=CTkColors.BTN_PRIMARY_BG,
        selected_hover_color=CTkColors.BTN_PRIMARY_HOVER,
        unselected_color=CTkColors.CARD_ALT_BG,
        unselected_hover_color=CTkColors.CARD_BG,
        text_color=CTkColors.TEXT,
        border_width=0, bg_color=CTkColors.CARD_BG,
        fg_color=CTkColors.CARD_BG,   # 段间圆角填充色：缺省灰 → 接缝露出深灰缺口
        corner_radius=8)
    src_seg.pack(anchor="w", padx=24, pady=(0, 10))
    src_seg.set(src_state["cur"])

    # ---- 系列可见性 ----
    vis_box = ctk.CTkFrame(card, fg_color=CTkColors.CARD_ALT_BG, corner_radius=8)
    vis_box.pack(fill=X, padx=24, pady=(0, 10))
    ctk.CTkLabel(vis_box, text="实盘页可选系列", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12, "bold")) \
        .pack(anchor="w", padx=12, pady=(8, 2))
    grid = ctk.CTkFrame(vis_box, fg_color=CTkColors.CARD_ALT_BG)
    grid.pack(fill=X, padx=12, pady=(0, 10))
    vis_vars: dict = {}
    check_widgets: dict = {}
    vis_checked: dict = {}   # (来源, 系列) -> bool：勾选按来源独立，且切 tab 不丢草稿

    def _stash_vis():
        """把当前 tab 的勾选存回草稿（切 tab / 保存前调用）。"""
        cur = src_state["cur"]
        for s, var in vis_vars.items():
            vis_checked[(cur, s)] = bool(var.get())

    def _rebuild_pool():
        """按当前来源重建勾选框（分页滚动复用同一批 widget）。

        勾选状态以 (来源, 系列) 为键存草稿：「全部」里勾选不会影响「基线」，
        反之亦然；切 tab 再切回也不丢。
        """
        for cb in check_widgets.values():
            cb.destroy()
        check_widgets.clear()
        vis_vars.clear()
        cur = src_state["cur"]
        saved = set(live_config.visible_series(cur))
        for s in _pool():
            key = (cur, s)
            if key not in vis_checked:
                vis_checked[key] = s in saved
            vis_vars[s] = BooleanVar(value=vis_checked[key])
            check_widgets[s] = ctk.CTkCheckBox(
                grid, text=s, variable=vis_vars[s], font=(FONT_FAMILY, 12),
                fg_color=CTkColors.BTN_PRIMARY_BG,
                hover_color=CTkColors.BTN_PRIMARY_HOVER,
                text_color=CTkColors.TEXT,
                checkmark_color=CTkColors.TEXT,
                checkbox_width=18, checkbox_height=18)

    _rebuild_pool()

    # 名单过长 → 分页展示（每页 VIS_PAGE_SIZE 个），避免撑爆对话框高度。
    vis_page = 0
    vis_pages = max(1, (len(all_series) + VIS_PAGE_SIZE - 1) // VIS_PAGE_SIZE)
    page_var = StringVar()

    def _update_vis_nav():
        prev_btn.configure(state="normal" if vis_page > 0 else "disabled")
        next_btn.configure(state="normal" if vis_page < vis_pages - 1 else "disabled")

    def _render_vis_page():
        for cb in check_widgets.values():
            cb.grid_forget()
        page = _pool()[vis_page * VIS_PAGE_SIZE:(vis_page + 1) * VIS_PAGE_SIZE]
        for i, s in enumerate(page):
            check_widgets[s].grid(row=i // 2, column=i % 2, sticky="w", padx=8, pady=4)
        page_var.set(f"第 {vis_page + 1}/{vis_pages} 页 · 共 {len(_pool())} 个系列")
        _update_vis_nav()

    def _vis_prev():
        nonlocal vis_page
        if vis_page > 0:
            vis_page -= 1
            _render_vis_page()

    def _vis_next():
        nonlocal vis_page
        if vis_page < vis_pages - 1:
            vis_page += 1
            _render_vis_page()

    nav = ctk.CTkFrame(vis_box, fg_color=CTkColors.CARD_ALT_BG)
    nav.pack(fill=X, padx=12, pady=(0, 8))
    prev_btn = ctk.CTkButton(nav, text="‹ 上一页", width=76, height=26, corner_radius=6,
                             font=(FONT_FAMILY, 11, "bold"),
                             fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT,
                             hover_color=CTkColors.BORDER_SOFT, command=_vis_prev)
    prev_btn.pack(side="left")
    next_btn = ctk.CTkButton(nav, text="下一页 ›", width=76, height=26, corner_radius=6,
                             font=(FONT_FAMILY, 11, "bold"),
                             fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT,
                             hover_color=CTkColors.BORDER_SOFT, command=_vis_next)
    next_btn.pack(side="left", padx=(8, 0))
    ctk.CTkLabel(nav, textvariable=page_var, fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)) \
        .pack(side="left", padx=12)
    _render_vis_page()

    # ---- 实盘口径 ----
    prof_box = ctk.CTkFrame(card, fg_color=CTkColors.CARD_ALT_BG, corner_radius=8)
    prof_box.pack(fill=X, padx=24, pady=(0, 10))
    ctk.CTkLabel(prof_box, text="实盘口径（每系列）", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12, "bold")) \
        .pack(anchor="w", padx=12, pady=(8, 4))

    draft = {}  # series -> profile（面板内暂存，保存时落盘）

    series_var = StringVar(value=next(
        (s for s in [current_series, *DEFAULT_VISIBLE_SERIES] if s in all_series),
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
        mode = LABEL_TO_MODE.get(mode_var.get(), "perstock")
        prof = {"mode": mode, "fee_buy_bps": fb, "fee_sell_bps": fs}
        if mode == "portfolio":   # 名额/资金分配只属于资金池口径
            prof["n_slots"] = n
            prof["sizing_mode"] = "cash_over_rem"
        return prof

    def _current_series():
        # 可搜索下拉框允许自由输入 → 非法文本回退到合法系列。
        s = series_var.get()
        if s not in _pool():
            s = next((x for x in [current_series, *DEFAULT_VISIBLE_SERIES] if x in _pool()),
                     _pool()[0] if _pool() else "")
            series_var.set(s)
        return s

    def _load_profile(_value=None):
        s = _current_series()
        p = draft.get(s) or live_config.profile(s)
        mode_var.set(MODE_LABELS.get(p.get("mode", "perstock"), MODE_LABELS["perstock"]))
        n_var.set(str(int(p.get("n_slots") or 8)))
        fb_var.set(f"{float(p.get('fee_buy_bps') or 0):g}")
        fs_var.set(f"{float(p.get('fee_sell_bps') or 0):g}")
        status_var.set("")
        _sync_slots_enabled()

    def _sync_slots_enabled(_value=None):
        # 名额（cap）只属于资金池口径；单票资金下置灰。
        n_entry.configure(state="normal" if mode_var.get() == MODE_LABELS["portfolio"]
                         else "disabled")

    def _apply():
        s = _current_series()
        prof = _current_ui_profile()
        if prof is None:
            show_alert(dialog, "输入错误", "名额 / 费率必须是数字。", level="warn")
            return
        draft[s] = prof
        if prof["mode"] == "portfolio":
            status_var.set(f"已应用：{s} → 资金池 N={prof['n_slots']}，"
                           f"费 {prof['fee_buy_bps']:g}/{prof['fee_sell_bps']:g}bps")
        else:
            status_var.set(f"已应用：{s} → 单票资金（每票独立账户），"
                           f"费 {prof['fee_buy_bps']:g}/{prof['fee_sell_bps']:g}bps")

    def _reset():
        s = _current_series()
        p = training_profile(s) or default_profile(s)
        draft[s] = p
        _load_profile()
        src = "模型训练配置" if training_profile(s) else "内置默认"
        status_var.set(f"已恢复到{src}：{s}")

    def _save():
        # 两个来源各存各的（勾选互不影响）；当前 tab 先把草稿落回。
        _stash_vis()
        per_source = {}
        for src, pool in pools.items():
            checked = [s for s in pool if vis_checked.get((src, s))]
            if pool and not checked:
                show_alert(dialog, "至少保留一个系列",
                           f"「{src}」请至少勾选一个系列。", level="warn")
                return
            preferred = [s for s in DEFAULT_VISIBLE_SERIES if s in checked]
            per_source[src] = preferred + [s for s in checked if s not in preferred]
        for src, visible in per_source.items():
            live_config.set_visible_series(visible, src)

        def _norm(p):   # 名额/分配只属于资金池：单票资金比对时剔除（防内置残留键假差异）
            p = dict(p)
            if p.get("mode") != "portfolio":
                p.pop("n_slots", None)
                p.pop("sizing_mode", None)
            return p

        changed = [(s, prof) for s, prof in draft.items()
                   if _norm(prof) != _norm(live_config.profile(s))]
        for s, prof in changed:
            live_config.set_profile(s, prof)
        live_config.save()
        # 口径变更且该系列已有实盘记录 → 提醒清空（旧记录按旧口径记账，不可比）。
        if store is not None and changed:
            hits = [s for s, _ in changed
                    if any(str(k).partition(":")[0] == s for k in store.model_keys())]
            for s in hits:
                if ask_yes_no(dialog, "口径已变更",
                              f"{s} 的实盘口径与之前不同，历史实盘记录按旧口径记账、已不可比。\n"
                              f"是否清空 {s} 的全部实盘记录？（下次「更新实盘」会按新口径重建）",
                              ok_text="清空记录", cancel_text="保留"):
                    store.clear_series(s)
        logger.info("live config saved: visible=%s profiles=%d", per_source, len(draft))
        dialog.destroy()
        if on_saved:
            on_saved()

    row1 = ctk.CTkFrame(prof_box, fg_color=CTkColors.CARD_ALT_BG)
    row1.pack(fill=X, padx=12, pady=(0, 6))
    ctk.CTkLabel(row1, text="系列", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")

    def _ordered_series() -> list:
        """口径选单：已勾选的系列在前、未勾选的在后面（每次打开时重算，最多展 10 个）。"""
        pool = _pool()
        picked = [s for s in pool if s in vis_vars and vis_vars[s].get()]
        return picked + [s for s in pool if s not in picked]

    series_search = SearchComboBox(row1, values=_ordered_series(), textvariable=series_var,
                                   values_provider=_ordered_series,
                                   command=_load_profile, width=180, max_candidates=10,
                                   font=(FONT_FAMILY, 12, "bold"))
    series_search.pack(side="left", padx=(6, 16))

    def _switch_source(value: str):
        """切换模型来源 tab：先把当前勾选存进草稿，再重建勾选池/分页并重载口径。"""
        if value == src_state["cur"]:
            return
        _stash_vis()
        src_state["cur"] = value
        nonlocal vis_page, vis_pages
        vis_page = 0
        vis_pages = max(1, (len(_pool()) + VIS_PAGE_SIZE - 1) // VIS_PAGE_SIZE)
        _rebuild_pool()
        _render_vis_page()
        s = series_var.get()
        if s not in _pool():
            series_var.set(_pool()[0] if _pool() else "")
        _load_profile()

    src_seg.configure(command=_switch_source)
    ctk.CTkLabel(row1, text="口径", fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)).pack(side="left")
    ctk.CTkComboBox(row1, variable=mode_var, values=list(MODE_LABELS.values()),
                    state="readonly", font=(FONT_FAMILY, 12, "bold"), width=190,
                    command=_sync_slots_enabled) \
        .pack(side="left", padx=(6, 0))

    row2 = ctk.CTkFrame(prof_box, fg_color=CTkColors.CARD_ALT_BG)
    row2.pack(fill=X, padx=12, pady=(0, 6))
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

    _load_profile()  # 初始即载入当前选中系列的在用口径（而非硬编码默认值）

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

    # 高度自适应：fit 前 card 尚未关闭 propagate，winfo_reqheight = 标题栏+内容+按钮的自然高；
    # fit() 再以主窗口高度封顶（不会超出屏幕）。
    parent.update_idletasks()
    finalize_styled_dialog(parent, dialog, 820, max(320, dialog.card.winfo_reqheight()),
                           focus_widget=save_btn)
    _load_profile()
