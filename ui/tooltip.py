#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""现代卡片式 tooltip：悬停延迟弹出的小浮窗。

文本可为：
* ``str`` —— 纯正文单段；
* ``(header, body)`` 二元组 —— 标题行（加粗强调色）+ 正文两段式；
* ``callable(event) -> str | tuple | None``（canvas 类控件按坐标返回内容）。
"""

import tkinter as tk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, c

_TOOLTIP_DELAY_MS = 450


class ToolTip:
    """为任意控件绑定悬停提示；离开即消失，主题切换后重建时自动取新色。"""

    def __init__(self, widget, text, *, delay: int = _TOOLTIP_DELAY_MS):
        self.widget = widget
        self._text = text
        self._delay = delay
        self._after_id = None
        self._tip = None
        self._header = None
        self._label = None
        self._pending = ("", 0, 0)
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Motion>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    # ---- 内容归一 ----
    @staticmethod
    def _parts(text) -> tuple:
        """str → ('', text)；(header, body) 二元组原样拆开。"""
        if isinstance(text, tuple):
            return str(text[0] or ""), str(text[1] or "")
        return "", str(text or "")

    @staticmethod
    def _has_content(text) -> bool:
        return any(p.strip() for p in ToolTip._parts(text))

    # ---- 生命周期 ----
    def _schedule(self, event):
        text = (self._text(event) if callable(self._text) else self._text) or ""
        if not self._has_content(text):
            self._hide()
            return
        self._pending = (text, event.x_root + 14, event.y_root + 18)
        if self._tip is not None:
            self._tip.geometry(f"+{event.x_root + 14}+{event.y_root + 18}")
            self._apply(text)
            return
        if self._after_id is None:
            self._after_id = self.widget.after(self._delay, self._show)

    def _apply(self, text):
        header, body = self._parts(text)
        if self._header is not None:
            self._header.configure(text=header)
        self._label.configure(text=body)

    def _show(self):
        self._after_id = None
        text, x, y = self._pending
        header, body = self._parts(text)
        bg = c(CTkColors.CARD_BG)
        self._tip = tk.Toplevel(self.widget)
        self._tip.wm_overrideredirect(True)
        self._tip.wm_geometry(f"+{x}+{y}")
        self._tip.attributes("-topmost", True)
        card = tk.Frame(
            self._tip, bg=bg, highlightthickness=1,
            highlightbackground=c(CTkColors.BORDER_SOFT),
            padx=12, pady=8)
        card.pack()
        self._header = tk.Label(
            card, text=header, justify="left", anchor="w",
            bg=bg, fg=c(CTkColors.ACCENT_TEXT),
            font=(FONT_FAMILY, 13, "bold"))
        self._header.pack(anchor="w")
        self._label = tk.Label(
            card, text=body, justify="left", anchor="w", wraplength=520,
            bg=bg, fg=c(CTkColors.TEXT),
            font=(FONT_FAMILY, 13), relief="flat")
        self._label.pack(anchor="w", pady=((4, 0) if header else 0))

    def _hide(self, _event=None):
        if self._after_id is not None:
            self.widget.after_cancel(self._after_id)
            self._after_id = None
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None
            self._header = None
            self._label = None
