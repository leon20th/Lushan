#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Small reusable CTk helper widgets/functions."""

import sys
import tkinter as tk
from functools import partial
from tkinter import BOTH, LEFT, X, Y, StringVar, TkVersion
from types import SimpleNamespace

import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, c, get_current_colors, register_theme_callback

IS_MAC = sys.platform == "darwin"
# <TouchpadScroll> 事件类型只在 Tk 9 存在；Tk 8.6（Linux/X11 常见）绑定会抛
# TclError: bad event type or keysym "TouchpadScroll" ⇒ 按版本裁剪掉这两条序列。
HAS_TOUCHPAD_SCROLL = TkVersion >= 9


# ======================================================================
# 滚轮 / 触控板（跨平台归一）
# ======================================================================
#
# 三类输入（依据本机 Tk 9.1 的源码 macosx/tkMacOSXMouseEvent.c 与 lib/tk9.1/*.tcl）：
#   * 鼠标滚轮：<MouseWheel>，一格 %D=±120（Tk 8.6 的 macOS 只有 ±1 级）；
#     横向滚轮走 <Shift-MouseWheel> —— Tk 的修饰符是**精确匹配**，按住 Shift 时
#     <MouseWheel> 不会被触发，所以横滚必须单独绑一个序列。
#   * 高精度触控板（macOS / Windows）：Tk 9 **不再发 <MouseWheel>，改发
#     <TouchpadScroll>**：X/Y 两个 16 位像素增量打包进同一个 %D（X 高 16 位、
#     Y 低 16 位、补码），一次手势约 60Hz 连续发。Tk core 自己的 widget 对这批
#     事件也是「每 5 个只处理 1 个」，这里沿用同样的节流。
#   * X11：<Button-4>/<Button-5>，没有 delta。
#
# wheel_bindings() 把三类输入统一成「单轴滚轮事件 + 轴标记」交给同一个
# handler(event, horizontal)，handler 内部用 wheel_units() 换算 Tk 的 scroll units。

_TOUCHPAD_SKIP = 5   # Tk core 同款节流：约 60Hz → 约 12Hz


def _sign16(value: int) -> int:
    """16 位补码 → 有符号整数。"""
    return value - 0x10000 if value >= 0x8000 else value


def touchpad_deltas(event) -> tuple:
    """解出 <TouchpadScroll> 打包的 (x, y) 像素增量（正 = 向上/向左，同滚轮 %D 语义）。"""
    packed = (getattr(event, "delta", 0) or 0) & 0xFFFFFFFF
    return _sign16(packed >> 16), _sign16(packed & 0xFFFF)


def wheel_units(event, *, win_step: int = 3, mac_max: int = 3) -> int:
    """把「单轴滚轮/触控板」事件换算成 Tk 的 scroll units（负=向上/向左）。

    直接传给 `canvas.yview_scroll(...)` / `xview_scroll(...)`。
    """
    num = getattr(event, "num", None)
    if num in (4, 5):                      # X11：没有 delta，只有按钮号
        return -win_step if num == 4 else win_step
    delta = getattr(event, "delta", 0) or 0
    if not delta:
        return 0
    if IS_MAC and abs(int(delta)) < 120:
        # Tk 8.6 的 macOS：鼠标一格与触控板的每个事件都只有 ±1 级小整数。
        # `int(delta/120)` 在这里恒为 0（培训页左栏就是这样完全不滚）；
        # 固定「每事件 3 units」又会一飞到底 ⇒ 按幅度取 1~3。
        step = max(1, min(abs(int(delta)), mac_max))
    else:                                  # 一格 = ±120（Tk 9 的 macOS / Windows）
        step = (int(abs(delta) / 120) or 1) * win_step
    return -step if delta > 0 else step


def _as_wheel_event(event, delta: int):
    """把一个轴的触控板增量伪装成单轴滚轮事件，复用现有的 handler。"""
    return SimpleNamespace(
        delta=delta, num=None, state=getattr(event, "state", 0),
        x=getattr(event, "x", 0), y=getattr(event, "y", 0),
        widget=getattr(event, "widget", None), serial=getattr(event, "serial", 0))


class _TouchpadScrollDispatcher:
    """<TouchpadScroll> → 单轴滚轮事件（一个事件里可能 x/y 两轴都有值）。"""

    def __init__(self, handler) -> None:
        self._handler = handler
        self._count = 0

    def __call__(self, event) -> None:
        # 60Hz 的像素级事件全处理会淹掉重绘（K 线图尤其明显），Tk core 也是每 5 个取 1 个。
        if self._count % _TOUCHPAD_SKIP == 0:
            dx, dy = touchpad_deltas(event)
            for delta, horizontal in ((dy, False), (dx, True)):
                if delta:
                    self._handler(_as_wheel_event(event, delta), horizontal=horizontal)
        self._count += 1


def wheel_bindings(handler) -> list:
    """返回 [(事件序列, 回调)]：滚轮 / 横滚 / X11 / 触控板 全部归一。

    handler 形如 `handler(event, horizontal: bool = False)`，不必再猜 state 位。
    """
    touchpad = _TouchpadScrollDispatcher(handler)
    bindings = [
        ("<MouseWheel>", partial(handler, horizontal=False)),
        ("<Shift-MouseWheel>", partial(handler, horizontal=True)),
        ("<Button-4>", partial(handler, horizontal=False)),
        ("<Button-5>", partial(handler, horizontal=False)),
    ]
    if HAS_TOUCHPAD_SCROLL:   # Tk 8.6 没有 <TouchpadScroll>，绑定会抛 TclError
        bindings += [("<TouchpadScroll>", touchpad), ("<Shift-TouchpadScroll>", touchpad)]
    return bindings


def bind_wheel(widget, handler, *, add: str = "+") -> None:
    """把 wheel_bindings() 的全部序列绑到 widget 上。"""
    for sequence, callback in wheel_bindings(handler):
        widget.bind(sequence, callback, add=add)


# ======================================================================
# 窗口尺寸 / 重绘节流
# ======================================================================

def size_window(root, width: int, height: int, *, min_width: int, min_height: int) -> None:
    """把窗口的初始尺寸与最小尺寸收敛到屏幕以内。

    之前写死 1848x1100 / minsize 1680x980：在大屏机器上没事，换到 1512x982 的
    MacBook 后窗口被系统裁到屏幕以内，却仍对外宣称最小 1680 宽 ⇒ 每次激活/重排
    系统都要重新套用一次满足不了的约束（整窗重排重绘，看着像「重新加载」闪一下），
    而且用户也没法把窗口调窄（实际最小值被钉死在屏幕宽度上）。
    """
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    root.geometry(f"{min(width, screen_w)}x{min(height, screen_h)}")
    # 最小尺寸同样不能超过屏幕；超过时退到屏幕的 80%，给用户留出调整余地。
    root.minsize(min(min_width, screen_w if min_width <= screen_w else int(screen_w * 0.8)),
                 min(min_height, screen_h if min_height <= screen_h else int(screen_h * 0.8)))


def bind_resize_redraw(widget, redraw) -> None:
    """绑 `<Configure>`，但只在控件尺寸真的变化时才重绘。

    macOS 在窗口激活、重新布局、显示器变化时会补发一批 `<Configure>`，尺寸没变的
    那些没必要把整页重画一遍（表格/股票列表一页就是几百上千个 canvas item，重画
    一下就是一次可见的闪烁）。真实尺寸变化、数据变化（各处显式调用 redraw）都不受影响。
    """
    state = {"size": None}

    def _on_configure(event):
        size = (event.width, event.height)
        if size == state["size"]:
            return
        state["size"] = size
        redraw()

    widget.bind("<Configure>", _on_configure, add="+")


def make_hpaned(parent, *, sashwidth: int = 4):
    """统一风格横向可拖分栏：细 sash + 靠近 sash 显示双箭头光标。

    左右两格用 `paned.add(child, width=..., minsize=..., sticky="nsew")` 交给调用方。
    """
    paned = tk.PanedWindow(
        parent, orient=tk.HORIZONTAL, bg=c(CTkColors.BORDER_SOFT),
        sashwidth=sashwidth, sashrelief=tk.FLAT, opaqueresize=True)

    def _sash_cursor(event):
        cursor = ""
        for i in range(max(0, len(paned.panes()) - 1)):
            try:
                x, _y = paned.sash_coord(i)
            except Exception:
                continue
            if abs(event.x - x) <= 6:
                cursor = "sb_h_double_arrow"
                break
        paned.configure(cursor=cursor)

    paned.bind("<Motion>", _sash_cursor, add="+")
    return paned


# ======================================================================
# CTk button factories
# ======================================================================

def make_ctk_button(
    parent,
    text: str,
    command=None,
    *,
    fg_color: str = CTkColors.BTN_NEUTRAL_BG,
    hover_color: str = CTkColors.BTN_NEUTRAL_HOVER,
    text_color: str = CTkColors.TEXT,
    width: int = 0,
    height: int = 34,
    font_size: int = 12,
    font_weight: str = "bold",
    corner_radius: int = 8,
    border_width: int = 0,
    **kwargs,
) -> ctk.CTkButton:
    """Create a styled CTkButton with sensible defaults."""
    btn = ctk.CTkButton(
        parent,
        text=text,
        command=command,
        fg_color=fg_color,
        hover_color=hover_color,
        text_color=text_color,
        width=width,
        height=height,
        font=(FONT_FAMILY, font_size, font_weight) if font_weight else (FONT_FAMILY, font_size),
        corner_radius=corner_radius,
        border_width=border_width,
        cursor="hand2",
        **kwargs,
    )
    return btn


def make_primary_button(parent, text: str, command=None, **kwargs) -> ctk.CTkButton:
    """Primary action button (yellow accent)."""
    return make_ctk_button(
        parent, text, command,
        fg_color=CTkColors.BTN_PRIMARY_BG,
        hover_color=CTkColors.BTN_PRIMARY_HOVER,
        text_color=CTkColors.BTN_PRIMARY_TEXT,
        **kwargs,
    )


def make_danger_button(parent, text: str, command=None, **kwargs) -> ctk.CTkButton:
    """Danger/delete button (red)."""
    return make_ctk_button(
        parent, text, command,
        fg_color=CTkColors.BTN_DANGER_BG,
        hover_color=CTkColors.BTN_DANGER_HOVER,
        text_color=CTkColors.BTN_DANGER_TEXT,
        **kwargs,
    )


def make_ghost_button(parent, text: str, command=None, **kwargs) -> ctk.CTkButton:
    """Ghost/secondary button."""
    return make_ctk_button(
        parent, text, command,
        fg_color=CTkColors.BTN_NEUTRAL_BG,
        hover_color=CTkColors.BTN_NEUTRAL_HOVER,
        text_color=CTkColors.MUTED,
        **kwargs,
    )


def make_accent_button(parent, text: str, command=None, **kwargs) -> ctk.CTkButton:
    """Accent button (purple)."""
    return make_ctk_button(
        parent, text, command,
        fg_color=CTkColors.ACCENT_ALT,
        hover_color=CTkColors.ACCENT_ALT_HOVER,
        text_color=CTkColors.BTN_ACCENT_TEXT,
        **kwargs,
    )


# ======================================================================
# Metric tile (CTkFrame-based)
# ======================================================================

def make_metric_tile(
    parent,
    caption: str,
    value_var: StringVar,
    row: int,
    col: int,
    colspan: int = 1,
    small: bool = False,
    accent: str = None,
) -> ctk.CTkLabel:
    """Create a metric tile with a coloured accent strip; returns the value label."""
    accent_color = accent or CTkColors.ACCENT

    outer = ctk.CTkFrame(
        parent, fg_color=CTkColors.CARD_BG, corner_radius=8, border_width=0,
    )
    outer.grid(row=row, column=col, columnspan=colspan, sticky="nsew", padx=3, pady=3)
    parent.grid_columnconfigure(col, weight=1)
    if colspan > 1:
        for idx in range(col, col + colspan):
            parent.grid_columnconfigure(idx, weight=1)

    # Accent strip on the left.
    strip = ctk.CTkFrame(outer, fg_color=accent_color, width=4, corner_radius=0)
    strip.pack(side=LEFT, fill=Y)

    body = ctk.CTkFrame(outer, fg_color=CTkColors.CARD_ALT_BG, corner_radius=0)
    body.pack(side=LEFT, fill=BOTH, expand=True)

    ctk.CTkLabel(
        body, text=caption,
        text_color=CTkColors.MUTED,
        font=(FONT_FAMILY, 11 if small else 12),
        anchor="w",
    ).pack(anchor="w", padx=10, pady=(7, 1))

    label = ctk.CTkLabel(
        body, textvariable=value_var,
        text_color=CTkColors.TEXT,
        font=(FONT_FAMILY, 14 if small else 17, "bold"),
        anchor="w",
    )
    label.pack(fill=X, padx=10, pady=(0, 7))
    return label


# ======================================================================
# Sidebar card builder
# ======================================================================

def make_sidebar_card(parent, title: str, accent: str = None, pady=(0, 8)) -> ctk.CTkFrame:
    """Create a card with accent header stripe for side panels."""
    accent_color = accent or CTkColors.ACCENT
    card = ctk.CTkFrame(
        parent, fg_color=CTkColors.CARD_BG,
        corner_radius=10, border_width=1,
        border_color=CTkColors.BORDER_SOFT,
    )
    card.pack(fill=X, padx=10, pady=pady)

    # Accent stripe at top.
    ctk.CTkFrame(card, fg_color=accent_color, height=3, corner_radius=0).pack(fill=X)

    header = ctk.CTkFrame(card, fg_color="transparent")
    header.pack(fill=X, padx=12, pady=(10, 2))
    ctk.CTkLabel(
        header, text=title,
        text_color=CTkColors.TEXT,
        font=(FONT_FAMILY, 13, "bold"),
    ).pack(side=LEFT)

    # Divider line.
    ctk.CTkFrame(card, fg_color=CTkColors.BORDER_SOFT, height=1, corner_radius=0).pack(
        fill=X, padx=12, pady=(2, 2),
    )
    return card


# ======================================================================
# Entry factories (CTkEntry)
# ======================================================================

def create_entry(parent, **kwargs) -> ctk.CTkEntry:
    """Return a styled CTkEntry with app-theme defaults."""
    defaults = dict(
        fg_color=CTkColors.CARD_BG,
        text_color=CTkColors.TEXT,
        border_color=CTkColors.BORDER,
        font=(FONT_FAMILY, 13),
        corner_radius=8,
        border_width=1,
        height=38,
    )
    defaults.update(kwargs)
    return ctk.CTkEntry(parent, **defaults)


def create_pinyin_entry(parent, **kwargs):
    """Return a styled PinyinEntry with app-theme defaults.

    Uses tk.Entry internally (PinyinEntry subclasses tk.Entry),
    so we style it to match CTk colour palette and register a
    theme-change callback so colours update on toggle.
    """
    from Lushan.ui.pinyin_entry import PinyinEntry

    tc = get_current_colors()
    defaults = dict(
        bg=tc["WIDGET_BG"],
        fg=tc["WIDGET_FG"],
        insertbackground=tc["WIDGET_INSERT"],
        font=(FONT_FAMILY, 13),
        relief="flat",
        highlightthickness=1,
        highlightbackground=tc["WIDGET_BORDER"],
        highlightcolor=tc["WIDGET_HIGHLIGHT"],
    )
    defaults.update(kwargs)
    entry = PinyinEntry(parent, **defaults)

    def _update_theme():
        tc2 = get_current_colors()
        try:
            entry.configure(bg=tc2["WIDGET_BG"])
            entry.entry.configure(
                bg=tc2["WIDGET_BG"], fg=tc2["WIDGET_FG"],
                insertbackground=tc2["WIDGET_INSERT"],
                highlightbackground=tc2["WIDGET_BORDER"],
                highlightcolor=tc2["WIDGET_HIGHLIGHT"],
            )
        except Exception:
            pass
    register_theme_callback(_update_theme)
    return entry


# ======================================================================
# Value display helpers
# ======================================================================

def sync_pnl_color(label: ctk.CTkLabel, value: float):
    """Recolour a CTkLabel using themed danger/success (CN: red >= 0)."""
    label.configure(text_color=CTkColors.DANGER if value >= 0 else CTkColors.SUCCESS)


def value_tag(value: float) -> str:
    """Return the status_text tag matching the sign of ``value``."""
    return "pos" if value >= 0 else "neg"


# ======================================================================
# Legacy compat: bind_button_hover (for non-CTk widgets like tk.Canvas)
# ======================================================================

def bind_button_hover(button, base_bg: str, hover_bg: str):
    """Apply a light hover effect by swapping background colours on enter/leave.

    Used for legacy tk.Button / tk.Label widgets that aren't CTkButton.
    """
    try:
        button.configure(bg=base_bg, activebackground=hover_bg)
    except Exception:
        pass
    button.bind("<Enter>", lambda _event, btn=button, color=hover_bg: btn.configure(bg=color))
    button.bind("<Leave>", lambda _event, btn=button, color=base_bg: btn.configure(bg=color))
