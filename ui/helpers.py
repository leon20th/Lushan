#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Small reusable CTk helper widgets/functions."""

from tkinter import BOTH, LEFT, X, Y, StringVar
import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, get_current_colors, register_theme_callback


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
