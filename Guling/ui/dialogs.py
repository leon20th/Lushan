#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Modal dialog helpers using in-window overlays (no Toplevel, no WM issues)."""

from __future__ import annotations

import tkinter as tk
import customtkinter as ctk

from Guling.ui.theme import CTkColors, FONT_FAMILY
from Guling.ui.helpers import (
    make_primary_button,
    make_ghost_button,
    make_ctk_button,
    create_entry,
    create_pinyin_entry,
)


_ALERT_ACCENT = {
    "info": CTkColors.ALERT_INFO,
    "warn": CTkColors.ALERT_WARN,
    "error": CTkColors.ALERT_ERROR,
}


# ══════════════════════════════════════════════════════════════════════
# Inline overlay — floating card with drop-shadow, no backdrop
# ══════════════════════════════════════════════════════════════════════

class _InlineOverlay:
    """A floating card overlay placed directly on the root window.

    No backdrop, no shadow — just the card.  Dismiss via close button (✕),
    ESC key, or action buttons (OK / Cancel).

    Compatible with the old ``create_styled_dialog`` / ``finalize_styled_dialog``
    API: the overlay object exposes ``wait_window()``, ``destroy()``, ``bind()``,
    and ``protocol()`` as no-op shims.
    """

    def __init__(self, root, title: str, width: int, height: int,
                 dismiss_on_outside: bool = False):
        # 嵌套弹窗（父级本身是 _InlineOverlay，如 picker 开在主对话框上）→ 落到真正的 Tk 根窗口。
        if isinstance(root, _InlineOverlay):
            root = root.root
        self.root = root
        self._result = None
        self._var = tk.BooleanVar(value=False)
        self._ret_bindings = []  # (widget, seq, func_id) for cleanup
        self._width = width
        self._height = height
        self._dismiss_on_outside = dismiss_on_outside
        self._outside_armed = False
        self._outside_fid = None

        # ── Card (centred on screen) ─────────────────────────────────
        self.card = ctk.CTkFrame(
            root,
            fg_color=CTkColors.CARD_BG,
            corner_radius=14,
            border_width=1,
            border_color=CTkColors.BORDER,
        )

        # ── Title bar inside the card ──────────────────────────────────
        self._title_bar = ctk.CTkFrame(
            self.card,
            fg_color="transparent",
            height=38,
        )
        self._title_bar.pack(fill=tk.X, padx=16, pady=(10, 0))
        self._title_bar.pack_propagate(False)

        ctk.CTkLabel(
            self._title_bar,
            text=title,
            text_color=CTkColors.TEXT,
            font=(FONT_FAMILY, 14, "bold"),
            anchor="w",
        ).pack(side=tk.LEFT)

        close_btn = ctk.CTkButton(
            self._title_bar,
            text="✕",
            width=28, height=28,
            fg_color="transparent",
            hover_color=CTkColors.CARD_ALT_BG,
            text_color=CTkColors.MUTED,
            font=(FONT_FAMILY, 14),
            command=lambda: self.destroy(),
        )
        close_btn.pack(side=tk.RIGHT)

        # Separator
        ctk.CTkFrame(
            self.card,
            fg_color=CTkColors.BORDER,
            height=1, corner_radius=0,
        ).pack(fill=tk.X, padx=12, pady=(6, 0))

        # ── Content area (below separator, inside card) ────────────────
        self._body = ctk.CTkFrame(self.card, fg_color="transparent")
        self._body.pack(fill=tk.BOTH, expand=True, padx=16, pady=(4, 12))

        # ESC → dismiss
        self.bind("<Escape>", lambda e: self.destroy())

        # 外部点击 → dismiss（仅显式启用的弹层；延迟 250ms 武装，避免
        # “打开本次弹窗的那一下点击”立刻把它关掉）。
        if dismiss_on_outside:
            self.root.after_idle(self._bind_outside)

    # ── 外部点击关闭 ──────────────────────────────────────────

    def _bind_outside(self):
        self._outside_fid = self.root.bind(
            "<Button-1>", self._on_outside_click, add="+")
        self.root.after(250, self._arm_outside)

    def _arm_outside(self):
        self._outside_armed = True

    def _on_outside_click(self, event):
        if not self._outside_armed:
            return
        w = self.root.winfo_containing(event.x_root, event.y_root)
        while w is not None:
            if w is self.card:
                return
            w = getattr(w, "master", None)
        self.destroy()

    # ── public API ────────────────────────────────────────────────────

    def body(self):
        """Return the content frame — pack your widgets into this."""
        return self._body

    def fit(self, min_w: int, min_h: int, *, focus_widget=None):
        """Size and centre the card.

        自适应：宽高以「内容实际请求」为准（CTk 缩放后内容变大也不裁底部按钮），
        再夹到主窗可视范围内；内容不超过设计尺寸时保持设计尺寸。
        """
        self.root.update_idletasks()
        rw = self.root.winfo_width()
        rh = self.root.winfo_height()
        req_w = max(min_w, self._width, self.card.winfo_reqwidth())
        req_h = max(min_h, self._height, self.card.winfo_reqheight())
        final_w = min(req_w, max(rw - 40, 320))
        final_h = min(req_h, max(rh - 40, 320))
        cx = max(0, (rw - final_w) // 2)
        cy = max(0, (rh - final_h) // 2)

        self.card.pack_propagate(False)
        try:
            self.card.configure(width=final_w, height=final_h)
        except Exception:
            pass
        self.card.place(x=cx, y=cy)
        self.card.lift()

        if focus_widget is not None and focus_widget.winfo_exists():
            focus_widget.focus_set()

    def wait(self):
        """Block until ``dismiss(value)`` is called.  Returns the value."""
        self.root.wait_variable(self._var)
        return self._result

    def dismiss(self, value=None):
        """Close the overlay and return *value* from ``wait()``."""
        if self._var.get():
            return  # already dismissed
        self._result = value
        self._cleanup()
        # Synchronous hide + repaint: place_forget un-maps the card, and
        # update() forces tkinter to immediately repaint the uncovered
        # area.  This feels like a natural response to the dismiss action
        # rather than a delayed stutter from after_idle.
        self.card.place_forget()
        try:
            # update_idletasks：只重绘，不用 update()（部分 Tk 8.5 在 macOS 上 update() 会卡死）
            self.root.update_idletasks()
        except Exception:
            pass
        self.card.destroy()
        self._var.set(True)

    # ── Compatibility shims (mimic Toplevel API) ──────────────────────

    def destroy(self):
        """Alias for ``dismiss(None)`` — compatible with old Toplevel API."""
        if self._var.get():
            return
        self.dismiss(None)

    def wait_window(self):
        """Alias for ``wait()`` — compatible with old Toplevel API."""
        return self.wait()

    def bind(self, sequence=None, func=None, add=None):
        """Bind an event on the root window; cleaned up on dismiss."""
        if sequence is None or func is None:
            return ""
        fid = self.root.bind(sequence, func, add=add)
        self._ret_bindings.append((self.root, sequence, fid))
        return fid

    def protocol(self, name=None, func=None):
        """No-op shim — in-window overlays have no WM protocols."""
        pass

    # ── internal ──────────────────────────────────────────────────────

    def _cleanup(self):
        for widget, seq, fid in self._ret_bindings:
            try:
                widget.unbind(seq, fid)
            except Exception:
                pass
        self._ret_bindings.clear()
        if self._outside_fid:
            try:
                self.root.unbind("<Button-1>", self._outside_fid)
            except Exception:
                pass
            self._outside_fid = None


# ══════════════════════════════════════════════════════════════════════
# Compatibility layer — same signatures as old Toplevel-based API
# ══════════════════════════════════════════════════════════════════════

def create_styled_dialog(root, title: str, width: int, height: int,
                         dismiss_on_outside: bool = False):
    """Create an in-window overlay dialog.

    Returns ``(overlay, card_frame)`` where *overlay* supports
    ``wait_window()``, ``destroy()``, ``bind()``, and *card_frame* is a
    CTkFrame for building dialog content.
    """
    ov = _InlineOverlay(root, title=title, width=width, height=height,
                        dismiss_on_outside=dismiss_on_outside)
    return ov, ov.body()


def finalize_styled_dialog(
    parent,
    dialog,
    min_width: int,
    min_height: int,
    *,
    allow_resize: bool = False,
    focus_widget=None,
):
    """Finalize an overlay dialog created by ``create_styled_dialog``.

    *allow_resize* is accepted for API compatibility but has no effect
    (in-window cards size themselves to content, clamped to the main window).
    """
    dialog.fit(min_width, min_height, focus_widget=focus_widget)


# ══════════════════════════════════════════════════════════════════════
# Convenience dialogs
# ══════════════════════════════════════════════════════════════════════

def show_alert(root, title: str, message: str, level: str = "info"):
    """Show a modal informational dialog with an OK button."""
    accent = _ALERT_ACCENT.get(level, _ALERT_ACCENT["info"])
    ov = _InlineOverlay(root, title=title, width=560, height=260)
    body = ov.body()

    ctk.CTkFrame(body, fg_color=accent, height=4, corner_radius=0).pack(fill=tk.X)

    head = ctk.CTkFrame(body, fg_color="transparent")
    head.pack(fill=tk.X, pady=(14, 6))
    ctk.CTkLabel(
        head, text=title,
        text_color=CTkColors.TEXT,
        font=(FONT_FAMILY, 16, "bold"),
    ).pack(side=tk.LEFT)

    ctk.CTkLabel(
        body, text=message,
        justify=tk.LEFT, anchor="nw", wraplength=500,
        text_color=CTkColors.TEXT,
        font=(FONT_FAMILY, 13),
    ).pack(fill=tk.BOTH, expand=True, pady=(2, 8))

    btn = make_ctk_button(
        body, "知道了",
        command=lambda: ov.destroy(),
        fg_color=CTkColors.BTN_NEUTRAL_BG,
        hover_color=CTkColors.BTN_NEUTRAL_HOVER,
        text_color=CTkColors.TEXT, height=36, font_size=13,
    )
    btn.pack(side=tk.RIGHT, pady=(0, 4))
    ov.bind("<Return>", lambda e: ov.destroy())
    ov.fit(560, 260, focus_widget=btn)
    ov.wait()


def ask_yes_no(root, title: str, message: str,
               ok_text: str = "确定", cancel_text: str = "取消") -> bool:
    """Show a modal yes/no dialog. Returns True when the user confirms."""
    ov = _InlineOverlay(root, title=title, width=560, height=250)
    body = ov.body()

    ctk.CTkLabel(
        body, text=message,
        justify=tk.LEFT, anchor="nw", wraplength=500,
        text_color=CTkColors.TEXT,
        font=(FONT_FAMILY, 13),
    ).pack(fill=tk.BOTH, expand=True, pady=(10, 8))

    btn_row = ctk.CTkFrame(body, fg_color="transparent")
    btn_row.pack(fill=tk.X, pady=(4, 0))

    make_ghost_button(btn_row, cancel_text,
                      lambda: ov.dismiss(False),
                      height=36, font_size=13).pack(side=tk.RIGHT)
    ok_btn = make_primary_button(btn_row, ok_text,
                                 lambda: ov.dismiss(True),
                                 height=36, font_size=13)
    ok_btn.pack(side=tk.RIGHT, padx=(0, 10))

    ov.bind("<Return>", lambda e: ov.dismiss(True))
    ov.fit(560, 250, focus_widget=ok_btn)
    return bool(ov.wait())


def ask_text(root, title: str, prompt: str):
    """Show a modal text input dialog. Returns the stripped input, or None on cancel."""
    ov = _InlineOverlay(root, title=title, width=560, height=250)
    body = ov.body()

    ctk.CTkLabel(
        body, text=prompt,
        justify=tk.LEFT, anchor="w",
        text_color=CTkColors.TEXT,
        font=(FONT_FAMILY, 13),
    ).pack(fill=tk.X, pady=(10, 8))

    entry = create_pinyin_entry(body, font=(FONT_FAMILY, 14))
    entry.pack(fill=tk.X, pady=(0, 8), ipady=8)

    btn_row = ctk.CTkFrame(body, fg_color="transparent")
    btn_row.pack(fill=tk.X, pady=(4, 0))

    make_ghost_button(btn_row, "取消",
                      lambda: ov.dismiss(None),
                      height=36, font_size=13).pack(side=tk.RIGHT)
    ok_btn = make_primary_button(btn_row, "确定",
                                 lambda: ov.dismiss(entry.get().strip()),
                                 height=36, font_size=13)
    ok_btn.pack(side=tk.RIGHT, padx=(0, 10))

    ov.bind("<Return>", lambda e: ov.dismiss(entry.get().strip()))
    ov.fit(560, 250, focus_widget=entry)
    return ov.wait()


def ask_date(root, title: str, message: str, default: str = "",
             ok_text: str = "确定", show_gap: bool = True) -> dict | None:
    """Show a modal dialog with date + optional gap_days entry."""
    h = 320 if show_gap else 260
    ov = _InlineOverlay(root, title=title, width=620, height=h)
    body = ov.body()

    if message:
        ctk.CTkLabel(
            body, text=message,
            text_color=CTkColors.MUTED,
            font=(FONT_FAMILY, 12),
            justify=tk.LEFT, anchor="w", wraplength=560,
        ).pack(fill=tk.X, pady=(8, 6))

    date_row = ctk.CTkFrame(body, fg_color="transparent")
    date_row.pack(fill=tk.X, pady=(6, 6))
    ctk.CTkLabel(
        date_row, text="日期 (YYYY-MM-DD)",
        text_color=CTkColors.TEXT,
        font=(FONT_FAMILY, 13, "bold"),
    ).pack(side=tk.LEFT, padx=(0, 12))
    date_entry = create_entry(date_row, font=(FONT_FAMILY, 13), width=180)
    date_entry.pack(side=tk.LEFT)
    if default:
        date_entry.insert(0, default)

    gap_entry = None
    if show_gap:
        gap_row = ctk.CTkFrame(body, fg_color="transparent")
        gap_row.pack(fill=tk.X, pady=(4, 6))
        ctk.CTkLabel(
            gap_row, text="回溯交易日数",
            text_color=CTkColors.TEXT,
            font=(FONT_FAMILY, 13, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 12))
        gap_entry = create_entry(gap_row, font=(FONT_FAMILY, 13), width=100)
        gap_entry.pack(side=tk.LEFT)
        gap_entry.insert(0, "60")

    btn_row = ctk.CTkFrame(body, fg_color="transparent")
    btn_row.pack(fill=tk.X, pady=(10, 0))

    def _confirm():
        date_val = date_entry.get().strip()
        gap_val = int(gap_entry.get().strip()) if (gap_entry and gap_entry.get().strip()) else 0
        ov.dismiss({"date": date_val, "gap_days": gap_val})

    make_ghost_button(btn_row, "取消",
                      lambda: ov.dismiss(None),
                      height=36, font_size=13).pack(side=tk.RIGHT)
    ok_btn = make_primary_button(btn_row, ok_text, _confirm, height=36, font_size=13)
    ok_btn.pack(side=tk.RIGHT, padx=(0, 10))

    ov.bind("<Return>", lambda e: _confirm())
    ov.fit(620, h, focus_widget=date_entry)
    return ov.wait()


def ask_date_range(root, title: str, message: str,
                   default_start: str = "", default_end: str = "",
                   ok_text: str = "确定", extra_body=None) -> dict | None:
    """Date range dialog with start/end fields.

    extra_body: 可选 ``(body) -> collect`` 工厂——把附加控件打包进 body（日期行
    下方），返回 collect() -> dict | None；「确定」时调用 collect 取附加字段并入
    结果，collect 返回 None 表示校验失败（弹窗保持打开）。

    Returns ``{"start_date": str, "end_date": str, **extra}`` or None on cancel.
    """
    h = 340
    ov = _InlineOverlay(root, title=title, width=620, height=h)
    body = ov.body()

    if message:
        ctk.CTkLabel(
            body, text=message,
            text_color=CTkColors.MUTED,
            font=(FONT_FAMILY, 12),
            justify=tk.LEFT, anchor="w", wraplength=560,
        ).pack(fill=tk.X, pady=(8, 6))

    start_row = ctk.CTkFrame(body, fg_color="transparent")
    start_row.pack(fill=tk.X, pady=(6, 6))
    ctk.CTkLabel(
        start_row, text="起始日期",
        text_color=CTkColors.TEXT,
        font=(FONT_FAMILY, 13, "bold"),
    ).pack(side=tk.LEFT, padx=(0, 12))
    start_entry = create_entry(start_row, font=(FONT_FAMILY, 13), width=180)
    start_entry.pack(side=tk.LEFT)
    if default_start:
        start_entry.insert(0, default_start)

    end_row = ctk.CTkFrame(body, fg_color="transparent")
    end_row.pack(fill=tk.X, pady=(4, 6))
    ctk.CTkLabel(
        end_row, text="截止日期",
        text_color=CTkColors.TEXT,
        font=(FONT_FAMILY, 13, "bold"),
    ).pack(side=tk.LEFT, padx=(0, 12))
    end_entry = create_entry(end_row, font=(FONT_FAMILY, 13), width=180)
    end_entry.pack(side=tk.LEFT)
    if default_end:
        end_entry.insert(0, default_end)

    hint = ctk.CTkLabel(
        body, text="格式: YYYY-MM-DD",
        text_color=CTkColors.MUTED,
        font=(FONT_FAMILY, 11),
        justify=tk.LEFT, anchor="w",
    )
    hint.pack(fill=tk.X, padx=2, pady=(0, 6))

    collect_extra = extra_body(body) if extra_body else None

    btn_row = ctk.CTkFrame(body, fg_color="transparent")
    btn_row.pack(fill=tk.X, pady=(10, 0))

    def _confirm():
        s = start_entry.get().strip()
        e = end_entry.get().strip()
        if not (s and e):
            return
        extra = collect_extra() if collect_extra else {}
        if extra is None:
            return   # 附加区校验失败，弹窗保持打开（由 collect 自行提示）
        ov.dismiss({"start_date": s, "end_date": e, **extra})

    make_ghost_button(btn_row, "取消",
                      lambda: ov.dismiss(None),
                      height=36, font_size=13).pack(side=tk.RIGHT)
    ok_btn = make_primary_button(btn_row, ok_text, _confirm, height=36, font_size=13)
    ok_btn.pack(side=tk.RIGHT, padx=(0, 10))

    ov.bind("<Return>", lambda e: _confirm())
    ov.fit(620, h, focus_widget=start_entry)
    return ov.wait()


def show_limit_reason(root, store, code: str, name: str, hit: dict):
    """Show limit-up/down reason dialog."""
    direction = str(hit.get("direction", "")).lower()
    label = "涨停" if direction == "up" else "跌停"
    stock_label = f"{name}/{code}" if name else code
    date_label = str(hit.get("date_label", "") or hit.get("date_key", ""))

    try:
        payload = store.get_reason(code, hit.get("date_key"), direction)
    except Exception:
        payload = None

    if payload and payload.get("reason_text"):
        reason_text = str(payload.get("reason_text", "")).strip()
        reason_tags = [str(t).strip() for t in payload.get("reason_tags", []) if str(t).strip()]
        msg = [stock_label, f"日期: {date_label}", "", f"{label}原因:", reason_text]
        if reason_tags:
            msg.extend(["", f"标签: {' | '.join(reason_tags)}"])
        show_alert(root, f"{label}原因", "\n".join(msg), level="info")
    elif payload:
        # 记录在（确实是涨停/跌停），但数据源未给原因（如近期跌停板文件无原因列）。
        show_alert(
            root, f"{label}原因",
            f"{stock_label}\n日期: {date_label}\n\n该日{label}，但数据源未提供原因。",
            level="info",
        )
    else:
        show_alert(
            root, f"{label}原因",
            f"{stock_label}\n日期: {date_label}\n\n未找到预构建的{label}原因记录。",
            level="warn",
        )
