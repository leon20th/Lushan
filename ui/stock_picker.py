#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reusable stock picker widget for Lushan tabs — CTk edition.

Provides:
- ``StockPickerPanel`` — embeddable search + result list for stock selection.
- ``open_stock_picker_dialog`` — modal wrapper around ``StockPickerPanel``.
"""

from __future__ import annotations

from tkinter import BOTH, LEFT, RIGHT, X, Y, StringVar
import tkinter as tk
import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, get_current_colors, register_theme_callback
from Lushan.ui.helpers import (
    make_primary_button,
    make_ghost_button,
    create_entry,
)
from Lushan.ui.dialogs import (
    create_styled_dialog,
    finalize_styled_dialog,
)
from AshareData.utils.exchanges_utils.stock_utils import (
    StockSearchRecord,
    filter_stock_search_records,
    list_stock_search_records,
    stock_code_to_name,
)


# ======================================================================
# Panel widget
# ======================================================================

class StockPickerPanel(ctk.CTkFrame):
    """Embeddable stock search panel with query entry, result list, and status."""

    def __init__(
        self,
        parent,
        stock_records: list,
        *,
        initial_code: str | None = None,
        on_confirm=None,
        allow_all_market: bool = True,
    ):
        super().__init__(parent, fg_color=CTkColors.CARD_ALT_BG)

        self._stock_records = stock_records
        self._on_confirm = on_confirm
        self._allow_all_market = allow_all_market

        self._selected_code = initial_code or ""
        self._search_state: dict = {
            "matches": [],
            "selection_text": initial_code or "",
            "updating": False,
        }

        self.code_var = StringVar(value=initial_code or "")
        self.query_var = StringVar(value=initial_code or "")
        self.status_var = StringVar(
            value=f"当前选择: {self._choice_text(initial_code)}"
        )

        self._build()

    # ------------------------------------------------------------------
    # Public helpers
    # ------------------------------------------------------------------
    def get_selected_code(self) -> str:
        return self._selected_code

    def set_selected_code(self, code: str | None):
        self._apply_record(self._find_record(code), update_query=True)

    # ------------------------------------------------------------------
    # Internal UI
    # ------------------------------------------------------------------
    def _build(self):
        # Title.
        ctk.CTkLabel(
            self, text="股票检索",
            text_color=CTkColors.TEXT,
            font=(FONT_FAMILY, 14, "bold"),
        ).pack(anchor="w", padx=16, pady=(14, 6))

        # Query entry.
        field = ctk.CTkFrame(self, fg_color="transparent")
        field.pack(fill=X, padx=16, pady=(0, 10))
        ctk.CTkLabel(
            field, text="检索股票",
            text_color=CTkColors.TEXT,
            font=(FONT_FAMILY, 12, "bold"), anchor="w",
        ).pack(fill=X)
        self._query_entry = create_entry(
            field, textvariable=self.query_var, font=(FONT_FAMILY, 13),
        )
        self._query_entry.pack(fill=X, pady=(6, 4), ipady=6)
        ctk.CTkLabel(
            field,
            text="支持 600000 / sh.600000 / 浦发银行 / pfyh；输入后可直接回车或从列表选择。",
            text_color=CTkColors.MUTED,
            font=(FONT_FAMILY, 11), anchor="w",
        ).pack(fill=X)

        # Result listbox (pure tk — CTk has no Listbox).
        result_wrap = ctk.CTkFrame(self, fg_color="transparent")
        result_wrap.pack(fill=BOTH, expand=True, padx=16, pady=(0, 6))
        tc = get_current_colors()
        self._result_box = tk.Listbox(
            result_wrap, height=12,
            bg=tc["WIDGET_BG"], fg=tc["WIDGET_FG"],
            selectbackground=tc["WIDGET_SELECT_BG"],
            selectforeground=tc["WIDGET_SELECT_FG"],
            activestyle="none", font=(FONT_FAMILY, 12),
            relief="flat", highlightthickness=1,
            highlightbackground=tc["WIDGET_BORDER"],
            highlightcolor=tc["WIDGET_HIGHLIGHT"],
            exportselection=False,
        )
        self._result_box.pack(side=LEFT, fill=BOTH, expand=True)
        scroll = ctk.CTkScrollbar(result_wrap, orientation="vertical", command=self._result_box.yview)
        scroll.pack(side=RIGHT, fill=Y)
        self._result_box.configure(yscrollcommand=scroll.set)
        self._result_box.bind("<<ListboxSelect>>", self._on_list_select)
        self._result_box.bind("<Double-Button-1>", self._on_list_select)
        register_theme_callback(self._apply_listbox_theme)

        # Status label.
        ctk.CTkLabel(
            self, textvariable=self.status_var,
            text_color=CTkColors.MUTED,
            font=(FONT_FAMILY, 11, "bold"), anchor="w",
        ).pack(fill=X, padx=16, pady=(0, 14))

        self.query_var.trace_add("write", self._on_query_changed)
        self._refresh_results()

    # ------------------------------------------------------------------
    # Internal logic
    # ------------------------------------------------------------------
    def _apply_listbox_theme(self):
        """Update Listbox colours to match the current theme."""
        tc = get_current_colors()
        try:
            self._result_box.configure(
                bg=tc["WIDGET_BG"], fg=tc["WIDGET_FG"],
                selectbackground=tc["WIDGET_SELECT_BG"],
                selectforeground=tc["WIDGET_SELECT_FG"],
                highlightbackground=tc["WIDGET_BORDER"],
                highlightcolor=tc["WIDGET_HIGHLIGHT"])
        except Exception:
            pass

    def _choice_text(self, code: str | None, empty_label: str = "全市场随机抽取") -> str:
        if not code:
            return empty_label
        name = stock_code_to_name(code)
        return f"{code}  {name}" if name else str(code)

    def _find_record(self, code: str | None) -> StockSearchRecord | None:
        if not code:
            return None
        code = str(code).strip()
        return next((r for r in self._stock_records if r.code == code), None)

    def _apply_record(self, record, *, update_query: bool = True):
        if record is None:
            self._selected_code = ""
            self.code_var.set("")
            if update_query:
                self.query_var.set("")
            self.status_var.set(f"当前选择: {self._choice_text(None)}")
            if self._on_confirm:
                self._on_confirm(None)
            return
        self._selected_code = record.code
        self.code_var.set(record.code)
        if update_query:
            self.query_var.set(record.code)
        self.status_var.set(f"当前选择: {self._choice_text(record.code)}")
        if self._on_confirm:
            self._on_confirm(record.code)

    def _clear_selection(self):
        self._apply_record(None)

    def _on_query_changed(self, *_):
        if self._search_state["updating"]:
            return
        self._refresh_results()
        self._result_box.yview_moveto(0)

    def _refresh_results(self):
        query = self.query_var.get().strip()
        if query:
            matches = filter_stock_search_records(query, self._stock_records, limit=200)
        else:
            matches = list(self._stock_records)[:200]
        self._search_state["matches"] = matches
        self._result_box.delete(0, tk.END)
        for r in matches:
            self._result_box.insert(tk.END, r.display_text)

    def _on_list_select(self, _event=None):
        sel = self._result_box.curselection()
        if not sel:
            return
        matches = self._search_state["matches"]
        idx = sel[0]
        if 0 <= idx < len(matches):
            self._apply_record(matches[idx])


# ======================================================================
# Modal dialog wrapper
# ======================================================================

def open_stock_picker_dialog(
    root,
    stock_records=None,
    *,
    title: str = "选择股票",
    initial_code: str | None = None,
    on_confirm=None,
    allow_all_market: bool = True,
    clear_applies: bool = False,
):
    """Open a modal stock picker dialog.

    *stock_records*: pre-built search records. If None, built from all codes.
    *clear_applies*: True 时「取消筛选」直接生效（回到全市场并关闭弹窗），无需再点「确定」。
    """
    if stock_records is None:
        stock_records = list_stock_search_records()
    result = {"code": initial_code}

    dialog, card = create_styled_dialog(root, title=title, width=580, height=580)

    panel = StockPickerPanel(
        card,
        stock_records,
        initial_code=initial_code,
        on_confirm=lambda code: result.update({"code": code}),
        allow_all_market=allow_all_market,
    )
    panel.pack(fill=BOTH, expand=True, padx=6, pady=6)

    def _ok():
        result["code"] = panel.get_selected_code()
        dialog.destroy()

    def _clear_filter():
        panel._clear_selection()
        if clear_applies:
            # 取消筛选 = 回到全市场：直接生效并关闭，无需再点「确定」。
            result["code"] = ""
            dialog.destroy()

    btn_row = ctk.CTkFrame(card, fg_color="transparent")
    btn_row.pack(fill=X, padx=16, pady=(0, 12))
    make_ghost_button(btn_row, "取消筛选", _clear_filter, height=34, font_size=12).pack(side=LEFT)
    make_ghost_button(btn_row, "取消", dialog.destroy, height=34, font_size=12).pack(side=RIGHT)
    ok_btn = make_primary_button(btn_row, "确定", _ok, height=34, font_size=12)
    ok_btn.pack(side=RIGHT, padx=(0, 8))

    dialog.bind("<Escape>", lambda _e: dialog.destroy())
    finalize_styled_dialog(root, dialog, 580, 580, focus_widget=panel._query_entry)
    dialog.wait_window()

    if on_confirm:
        on_confirm(result.get("code"))
    return result.get("code")
