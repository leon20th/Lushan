#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轻量 tooltip：悬停延迟弹出的小浮窗。

文本可为 ``str``，也可为 ``callable(event) -> str | None``（canvas 类控件按坐标返回内容）。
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
        self._label = None
        self._pending = ("", 0, 0)
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Motion>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")

    def _schedule(self, event):
        text = (self._text(event) if callable(self._text) else self._text) or ""
        text = str(text).strip()
        if not text:
            self._hide()
            return
        self._pending = (text, event.x_root + 14, event.y_root + 18)
        if self._tip is not None:
            self._tip.geometry(f"+{event.x_root + 14}+{event.y_root + 18}")
            self._label.configure(text=text)
            return
        if self._after_id is None:
            self._after_id = self.widget.after(self._delay, self._show)

    def _show(self):
        self._after_id = None
        text, x, y = self._pending
        self._tip = tk.Toplevel(self.widget)
        self._tip.wm_overrideredirect(True)
        self._tip.wm_geometry(f"+{x}+{y}")
        self._tip.attributes("-topmost", True)
        self._label = tk.Label(
            self._tip, text=text, justify="left",
            bg=c(CTkColors.CARD_ALT_BG), fg=c(CTkColors.TEXT),
            font=(FONT_FAMILY, 10), padx=8, pady=4, relief="flat",
            highlightthickness=1, highlightbackground=c(CTkColors.BORDER_SOFT))
        self._label.pack()

    def _hide(self, _event=None):
        if self._after_id is not None:
            self.widget.after_cancel(self._after_id)
            self._after_id = None
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None
            self._label = None
