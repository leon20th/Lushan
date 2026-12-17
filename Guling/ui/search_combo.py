#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""可搜索下拉框 SearchComboBox：替代长名单的 CTkComboBox。

CTkComboBox 的候选菜单在 Linux 上太长触到屏幕边缘时会消失（窗口管理器菜单
定位问题）。本组件用「根窗口内浮层」实现下拉：候选列表按 max_candidates 截断
（超出滚动），浮层位置始终钳制在窗口内——下方放不下就翻到上方，不存在触边
消失问题。输入即过滤候选（精确 > 前缀 > 包含）。
"""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
import customtkinter as ctk

from Guling.ui.theme import (
    CTkColors, FONT_FAMILY, get_current_colors, register_theme_callback)


class SearchComboBox(ctk.CTkFrame):
    """可搜索下拉框：点击/输入过滤候选，候选列表最多展示 max_candidates 行。"""

    def __init__(self, master, values=None, *, textvariable=None, command=None,
                 width=170, height=30, max_candidates=8, font=None,
                 placeholder="输入以搜索…", values_provider=None):
        self._values = list(values or [])
        self._values_provider = values_provider   # 每次打开时重新取候选（顺序可动态）
        self._command = command
        self._max_candidates = max(3, int(max_candidates))
        self._var = textvariable if textvariable is not None else tk.StringVar(master=master)
        self._committed = str(self._var.get())
        self._entry_font = font or (FONT_FAMILY, 12)
        self._placeholder = placeholder

        self._root_win = None
        self._popup = None          # (frame, listbox, scrollbar, empty_label)
        self._lfont = None
        self._line_h = 26
        self._popup_open = False
        self._matches = []
        self._active = -1
        self._typed = False         # 打开后是否已手动输入（未输入时不按当前值过滤）
        self._syncing = False       # 防 var 回写递归
        self._picking = False       # 防程序化 selection 触发回选
        self._click_bind = None

        super().__init__(master, width=width, height=height, fg_color="transparent")
        self.pack_propagate(False)

        self._entry = ctk.CTkEntry(
            self, textvariable=self._var, height=height,
            font=self._entry_font, corner_radius=6,
            fg_color=CTkColors.CARD_BG, text_color=CTkColors.TEXT,
            border_color=CTkColors.BORDER, border_width=1,
            placeholder_text=self._placeholder)
        self._entry.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self._arrow = ctk.CTkButton(
            self, text="▾", width=height, height=height, corner_radius=6,
            font=self._entry_font, fg_color=CTkColors.CARD_ALT_BG,
            hover_color=CTkColors.BORDER_SOFT, text_color=CTkColors.MUTED,
            command=self._toggle)
        self._arrow.pack(side=tk.RIGHT, padx=(2, 0))

        self._entry.bind("<Button-1>", self._open)
        self._entry.bind("<Down>", self._on_down)
        self._entry.bind("<Up>", self._on_up)
        self._entry.bind("<Return>", self._on_enter)
        self._entry.bind("<Escape>", self._on_escape)
        self._var.trace_add("write", self._on_var_changed)
        self.bind("<Destroy>", self._on_destroy)

    # ==================================================================
    # 公共 API
    # ==================================================================
    def get(self) -> str:
        return self._var.get()

    def set(self, value: str):
        self._committed = str(value)
        self._syncing = True
        try:
            self._var.set(str(value))
        finally:
            self._syncing = False
        self._close()

    def set_values(self, values):
        """运行时替换候选集（如「详细配置」的模型来源 tab 切换）。"""
        self._values = list(values or [])
        self._close()

    # ==================================================================
    # 候选过滤（精确 > 前缀 > 包含，组内保持原顺序）
    # ==================================================================
    def _filter(self, query: str):
        q = str(query).strip().lower()
        if not q:
            return list(self._values)
        exact, prefix, sub = [], [], []
        for v in self._values:
            lv = v.lower()
            if lv == q:
                exact.append(v)
            elif lv.startswith(q):
                prefix.append(v)
            elif q in lv:
                sub.append(v)
        return exact + prefix + sub

    # ==================================================================
    # 浮层生命周期
    # ==================================================================
    def _ensure_popup(self):
        if self._popup is not None:
            return
        self._root_win = self.winfo_toplevel()
        self._lfont = tkfont.Font(font=(FONT_FAMILY, 12))
        self._line_h = self._lfont.metrics("linespace") + 6
        popup = ctk.CTkFrame(self._root_win, fg_color=CTkColors.CARD_BG,
                             border_width=1, border_color=CTkColors.BORDER,
                             corner_radius=8)
        popup.pack_propagate(False)
        tc = get_current_colors()
        lb = tk.Listbox(
            popup, font=(FONT_FAMILY, 12), height=1,
            bg=tc["WIDGET_BG"], fg=tc["WIDGET_FG"],
            selectbackground=tc["WIDGET_SELECT_BG"],
            selectforeground=tc["WIDGET_SELECT_FG"],
            activestyle="none", relief="flat", highlightthickness=1,
            highlightbackground=tc["WIDGET_BORDER"],
            highlightcolor=tc["WIDGET_HIGHLIGHT"],
            exportselection=False)
        sb = ctk.CTkScrollbar(popup, orientation="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        empty = ctk.CTkLabel(popup, text="无匹配", text_color=CTkColors.MUTED,
                             font=(FONT_FAMILY, 12))
        lb.bind("<<ListboxSelect>>", self._on_list_select)
        lb.bind("<Motion>", self._on_hover)
        lb.bind("<Return>", self._on_enter)
        lb.bind("<Escape>", self._on_escape)
        lb.bind("<MouseWheel>", lambda e: lb.yview_scroll(-int(e.delta / 120), "units"))
        self._popup, self._listbox, self._scrollbar, self._empty = popup, lb, sb, empty
        register_theme_callback(self._apply_theme)

    def _toggle(self):
        if self._popup_open:
            self._close()
        else:
            self._open()

    def _open(self, _event=None):
        self._ensure_popup()
        if self._values_provider is not None:
            try:
                self._values = list(self._values_provider() or [])
            except Exception:
                pass
        # 打开时列全量候选（当前值不参与过滤），只有手动打字才过滤。
        self._typed = False
        cur = self._var.get()
        self._active = self._values.index(cur) if cur in self._values else -1
        self._refresh()
        if self._popup_open:
            return
        self._popup_open = True
        self._click_bind = self._root_win.bind_all("<Button-1>", self._on_global_click, add="+")
        self._reposition()

    def _close(self):
        if not self._popup_open:
            return
        self._popup_open = False
        self._typed = False
        self._popup.place_forget()
        if self._click_bind is not None:
            try:
                self._root_win.unbind_all(self._click_bind)
            except Exception:
                pass
            self._click_bind = None

    def _refresh(self):
        if self._popup is None:
            return
        self._matches = self._filter(self._var.get() if self._typed else "")
        n = len(self._matches)
        self._active = min(self._active, n - 1) if n else -1
        self._listbox.delete(0, "end")
        for v in self._matches:
            self._listbox.insert("end", v)
        if n:
            rows = min(n, self._max_candidates)
            # 浮层内嵌在窗口里，不能超出窗口高度：按窗口高再收一次行数。
            win_h = max(self._root_win.winfo_height() if self._root_win else 600, 1)
            rows = min(rows, max(3, (win_h - 48) // max(self._line_h, 1)))
            self._listbox.configure(height=rows)
            self._listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
            if n > rows:
                self._scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
            else:
                self._scrollbar.pack_forget()
            self._empty.pack_forget()
            w = max(self.winfo_width() or 180,
                    min(self._lfont.measure(max(self._matches, key=len)) + 30, 400))
            h = rows * self._line_h + 8
        else:
            self._listbox.pack_forget()
            self._scrollbar.pack_forget()
            self._empty.pack(fill=tk.BOTH, expand=True)
            w = max(self.winfo_width() or 180, 180)
            h = self._line_h + 16
        self._popup.configure(width=w, height=h)
        if n and self._active >= 0:
            self._picking = True
            try:
                self._listbox.selection_set(self._active)
                self._listbox.activate(self._active)
                self._listbox.see(self._active)
            finally:
                self._picking = False
        if self._popup_open:
            self._reposition()

    def _reposition(self):
        """浮层定位：优先贴在组件下方，触底/触顶则钳制或翻到上方。"""
        if self._popup is None or not self._popup_open:
            return
        root = self._root_win
        self.update_idletasks()
        rx = self.winfo_rootx() - root.winfo_rootx()
        ry = self.winfo_rooty() - root.winfo_rooty()
        rw = max(root.winfo_width(), 1)
        rh = max(root.winfo_height(), 1)
        w = self._popup.winfo_reqwidth()
        h = self._popup.winfo_reqheight()
        x = min(max(0, rx), max(0, rw - w))
        y = ry + self.winfo_height() + 2
        if y + h > rh - 4:
            y = max(0, ry - h - 2)   # 放不下 → 翻到上方
        self._popup.place(x=x, y=y)
        self._popup.lift()

    def _apply_theme(self):
        try:
            tc = get_current_colors()
            self._listbox.configure(
                bg=tc["WIDGET_BG"], fg=tc["WIDGET_FG"],
                selectbackground=tc["WIDGET_SELECT_BG"],
                selectforeground=tc["WIDGET_SELECT_FG"],
                highlightbackground=tc["WIDGET_BORDER"],
                highlightcolor=tc["WIDGET_HIGHLIGHT"])
        except Exception:
            pass

    # ==================================================================
    # 交互
    # ==================================================================
    def _on_var_changed(self, *_args):
        if self._syncing or not self._popup_open:
            return
        self._typed = True
        self._refresh()

    def _on_down(self, _event=None):
        if not self._popup_open:
            self._open()
            return "break"
        if self._matches:
            self._active = (self._active + 1) % len(self._matches)
            self._highlight()
        return "break"

    def _on_up(self, _event=None):
        if not self._popup_open:
            self._open()
            return "break"
        if self._matches:
            self._active = (self._active - 1) % len(self._matches)
            self._highlight()
        return "break"

    def _on_enter(self, _event=None):
        self._matches = self._filter(self._var.get())
        if not self._matches:
            self._close()
            return "break"
        idx = self._active if 0 <= self._active < len(self._matches) else 0
        self._pick(self._matches[idx])
        return "break"

    def _on_escape(self, _event=None):
        if self._popup_open:
            self._close()
        self._syncing = True
        try:
            if self._var.get() != self._committed:
                self._var.set(self._committed)   # 放弃未确认输入，回到上次选中值
        finally:
            self._syncing = False
        return "break"

    def _on_global_click(self, event):
        w = getattr(event, "widget", None)
        while w is not None:
            if w is self or w is self._popup:
                return
            w = getattr(w, "master", None)
        self._close()

    def _highlight(self):
        self._picking = True
        try:
            self._listbox.selection_clear(0, "end")
            self._listbox.selection_set(self._active)
            self._listbox.activate(self._active)
            self._listbox.see(self._active)
        finally:
            self._picking = False

    def _on_list_select(self, _event=None):
        if self._picking:
            return
        sel = self._listbox.curselection()
        if not sel:
            return
        i = int(sel[0])
        if 0 <= i < len(self._matches):
            self._pick(self._matches[i])

    def _on_hover(self, event):
        i = self._listbox.nearest(event.y)
        if i < 0 or i >= len(self._matches) or i == self._active:
            return
        self._active = i
        self._picking = True
        try:
            self._listbox.selection_clear(0, "end")
            self._listbox.selection_set(i)
        finally:
            self._picking = False

    def _pick(self, value):
        self._committed = str(value)
        self._syncing = True
        try:
            self._var.set(str(value))
        finally:
            self._syncing = False
        self._close()
        self._entry.focus_set()
        if self._command:
            self._command(str(value))

    def _on_destroy(self, _event=None):
        self._close()
        if self._popup is not None:
            try:
                self._popup.destroy()
            except Exception:
                pass
            self._popup = None
