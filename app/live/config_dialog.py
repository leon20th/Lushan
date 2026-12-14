#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘「选择其他模型」面板：系列可见性（勾选实盘页可选系列）。

单列可滚动列表 + 搜索框（2026-12-14 用户要求；旧版为 2 列分页）。
默认值（内置、用户不可见）见 data/live_config.py：
  - 默认只显示 g13dual10f，其他系列需在此手动勾选
"""

from tkinter import BooleanVar, Canvas, StringVar, X
import customtkinter as ctk

from Lushan.data.live_config import DEFAULT_VISIBLE_SERIES
from Lushan.ui.theme import CTkColors, FONT_FAMILY, c as theme_color
from Lushan.ui.dialogs import (
    create_styled_dialog, finalize_styled_dialog)
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live.config_dialog")

SCROLL_HEIGHT = 300   # 系列列表滚动区可视高度（单列；列表长时滚动而非分页）


def _round_rect(cv, x0, y0, x1, y1, r=5, **kw):
    """Canvas 圆角矩形（平滑多边形近似）。"""
    return cv.create_polygon(
        x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1,
        x1 - r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0,
        smooth=True, **kw)


class _CheckRow(Canvas):
    """轻量复选行：Canvas 自绘圆角勾选框 + 文字。

    CTkCheckBox 单个 ~4.6ms（280 个系列要 1.3s，打不开）；原生 Checkbutton
    样式丑（2026-12-14 用户否决）。自绘 ~0.1ms/行，观感与 CTk 一致。"""

    HEIGHT = 26
    BOX = 18

    def __init__(self, parent, text: str, var: BooleanVar):
        self._bg = theme_color(CTkColors.CARD_ALT_BG)
        self._bg_hover = theme_color(CTkColors.CARD_BG)
        self._accent = theme_color(CTkColors.BTN_PRIMARY_BG)
        self._mark = theme_color(CTkColors.BTN_PRIMARY_TEXT)
        self._border = theme_color(CTkColors.BORDER)
        self._box_bg = theme_color(CTkColors.CARD_BG)
        self._fg = theme_color(CTkColors.TEXT)
        super().__init__(parent, height=self.HEIGHT, bg=self._bg, bd=0,
                         highlightthickness=0, cursor="hand2")
        self._var = var
        self._text = text
        self._var.trace_add("write", lambda *_a: self._draw())
        self.bind("<Button-1>", self._toggle)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self._draw()

    def _toggle(self, _e=None):
        self._var.set(not self._var.get())

    def _on_enter(self, _e=None):
        self.configure(bg=self._bg_hover)

    def _on_leave(self, _e=None):
        self.configure(bg=self._bg)

    def _draw(self):
        self.delete("all")
        b = self.BOX
        x0, y0 = 6, (self.HEIGHT - b) // 2
        x1, y1 = x0 + b, y0 + b
        if self._var.get():
            _round_rect(self, x0, y0, x1, y1, 5, fill=self._accent, outline="")
            self.create_line(x0 + 4, y0 + 9, x0 + 7.5, y0 + 12.5, x0 + 14, y0 + 5,
                             fill=self._mark, width=2,
                             capstyle="round", joinstyle="round")
        else:
            _round_rect(self, x0, y0, x1, y1, 5, fill=self._box_bg,
                        outline=self._border, width=1)
        self.create_text(x0 + b + 10, self.HEIGHT // 2, text=self._text,
                         anchor="w", fill=self._fg, font=(FONT_FAMILY, 11))


def open_live_config_dialog(parent, live_config, all_series, on_saved=None,
                            baseline_series=None, title="选择其他模型"):
    """打开详细配置面板。all_series=扫描目录（models/）系列；baseline_series=基线档案
    （baseline_models/）系列（两个 tab 分开展示，勾选合并保存）；on_saved=保存后回调。
    title=面板标题（质量分 tab 传入自己的标题，与实盘分开）。
    实盘口径编辑在「更新实盘」弹窗内（见 live/profile_editor.py）。"""
    # 高度传小值：真实高度在 finalize 时按内容需求高自适应（fit 取 max(内容高,此值)）。
    dialog, card = create_styled_dialog(parent, title=title, width=820, height=300)

    ctk.CTkLabel(card,
                 text="「全部」= models 扫描目录发现；「基线」= baseline_models 档案（冻结副本）。"
                      "勾选系列后实盘页可选；实盘口径在「更新实盘」弹窗内设置。",
                 fg_color=CTkColors.CARD_BG, text_color=CTkColors.MUTED,
                 font=(FONT_FAMILY, 11)).pack(anchor="w", padx=24, pady=(12, 6))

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
    # 搜索框：按子串过滤系列（大小写不敏感）；列表单列可滚动（不分页）。
    # 不用 textvariable：CTkEntry 带 textvariable 时占位符不生效（实测），
    # 直接读 entry.get() + KeyRelease 触发重渲染。
    search_entry = ctk.CTkEntry(vis_box, height=30, corner_radius=6,
                                placeholder_text="搜索系列…",
                                placeholder_text_color=theme_color(CTkColors.MUTED),
                                fg_color=CTkColors.CARD_BG, border_color=CTkColors.BORDER,
                                text_color=CTkColors.TEXT, font=(FONT_FAMILY, 12))
    search_entry.pack(fill=X, padx=12, pady=(0, 8))
    scroll = ctk.CTkScrollableFrame(
        vis_box, fg_color=CTkColors.CARD_ALT_BG, height=SCROLL_HEIGHT,
        scrollbar_button_color=CTkColors.BORDER_SOFT)
    scroll.pack(fill=X, padx=12, pady=(0, 8))
    vis_vars: dict = {}
    check_widgets: dict = {}
    vis_checked: dict = {}   # (来源, 系列) -> bool：勾选按来源独立，且切 tab 不丢草稿

    def _stash_vis():
        """把当前 tab 的勾选存回草稿（切 tab / 保存前调用）。"""
        cur = src_state["cur"]
        for s, var in vis_vars.items():
            vis_checked[(cur, s)] = bool(var.get())

    def _rebuild_pool():
        """按当前来源重建勾选框（单列滚动列表复用同一批 widget）。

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
            # 自绘复选行（Canvas 圆角框 + 勾号）：CTkCheckBox 4.6ms/个 太慢，
            # 原生 Checkbutton 样式被否决 → 自绘 ~0.1ms/行。
            check_widgets[s] = _CheckRow(scroll, s, vis_vars[s])

    _rebuild_pool()

    # 单列展示 + 搜索过滤（关键词不匹配的项 pack_forget，不销毁——勾选草稿不变）。
    count_var = StringVar()

    def _render_list():
        kw = search_entry.get().strip().lower()
        shown = 0
        for s in _pool():
            cb = check_widgets.get(s)
            if cb is None:
                continue
            cb.pack_forget()
            if kw and kw not in s.lower():
                continue
            cb.pack(fill=X, anchor="w", padx=6, pady=3)
            shown += 1
        count_var.set(f"共 {len(_pool())} 个系列"
                      + (f"，匹配 {shown} 个" if kw else ""))

    nav = ctk.CTkFrame(vis_box, fg_color=CTkColors.CARD_ALT_BG)
    nav.pack(fill=X, padx=12, pady=(0, 8))
    ctk.CTkLabel(nav, textvariable=count_var, fg_color=CTkColors.CARD_ALT_BG,
                 text_color=CTkColors.MUTED, font=(FONT_FAMILY, 11)) \
        .pack(side="left")
    search_entry.bind("<KeyRelease>", lambda _e: _render_list())
    _render_list()

    def _save():
        # 两个来源各存各的（勾选互不影响）；当前 tab 先把草稿落回。
        _stash_vis()
        per_source = {}
        for src, pool in pools.items():
            # 该来源本次从未展示过（没切到它的 tab）→ 不写空列表覆盖磁盘既有勾选；
            # 允许一个系列都不勾（2026-12-13 用户令：没有也可以）。
            if not any(k[0] == src for k in vis_checked):
                continue
            checked = [s for s in pool if vis_checked.get((src, s))]
            preferred = [s for s in DEFAULT_VISIBLE_SERIES if s in checked]
            per_source[src] = preferred + [s for s in checked if s not in preferred]
        for src, visible in per_source.items():
            live_config.set_visible_series(visible, src)
        live_config.save()
        logger.info("live config saved: visible=%s", per_source)
        dialog.destroy()
        if on_saved:
            on_saved()

    def _switch_source(value: str):
        """切换模型来源 tab：先把当前勾选存进草稿，再重建勾选列表。"""
        if value == src_state["cur"]:
            return
        _stash_vis()
        src_state["cur"] = value
        _rebuild_pool()
        _render_list()

    src_seg.configure(command=_switch_source)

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
