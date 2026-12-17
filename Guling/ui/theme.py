#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""UI palette, chart themes, CTk configuration, and matplotlib font setup.

The colour system follows CustomTkinter's built-in light/dark mode:
- ``CTkColors`` exposes every semantic colour as a ``(light, dark)`` tuple.
  CTk widgets pick the correct value automatically when the appearance mode
  changes via ``ctk.set_appearance_mode()``.
- For non-CTk widgets (tk.Canvas, tk.Text, tk.Listbox, …) use
  ``get_current_colors()`` to obtain a plain ``{key: hex}`` dict for the
  *currently active* mode, and ``register_theme_callback`` to be notified
  when the user toggles the theme.
"""

import tkinter as tk
import customtkinter as ctk
import matplotlib

# ======================================================================
# Theme-change callback registry (for non-CTk widgets)
# ======================================================================
_theme_callbacks: list = []


def register_theme_callback(fn):
    """Register *fn* to be called whenever the UI theme toggles."""
    _theme_callbacks.append(fn)


def unregister_theme_callback(fn):
    if fn in _theme_callbacks:
        _theme_callbacks.remove(fn)


def fire_theme_callbacks():
    """Invoke all registered theme-change callbacks and refresh themed widgets.

    All widget updates are batched and flushed in a single ``update_idletasks``
    pass at the end to minimise visual flicker.
    """
    for fn in _theme_callbacks:
        try:
            fn()
        except Exception:
            pass
    for w in list(_themed_widgets):
        try:
            w._apply_theme()
        except Exception:
            pass
    # Flush all pending geometry / redraw requests in one pass so that
    # intermediate states (e.g. dark canvas bg + light CTkFrame) are never
    # painted to the screen.
    try:
        import tkinter as _tk
        _root = _tk._default_root
        if _root is not None:
            _root.update_idletasks()
    except Exception:
        pass


# ======================================================================
# Themed non-CTk widgets (tk.Canvas / tk.Text)
#
# These automatically update their bg/fg colours when the theme toggles,
# eliminating the need for per-widget register_theme_callback boilerplate.
# ======================================================================

# Registry so fire_theme_callbacks can update all themed widgets at once.
_themed_widgets: list = []


def strip_canvas_border(canvas, bg=None):
    """Strip highlight/border from *any* tk.Canvas and keep colours in sync.

    Works on plain ``tk.Canvas``, ``ThemedCanvas``, and ``FigureCanvasTkAgg``
    internal canvases.  Call once after creation and again whenever the
    background colour changes (e.g. chart theme toggle).

    Parameters
    ----------
    canvas : tk.Canvas
        The canvas widget to patch.
    bg : str or None
        Explicit background hex colour.  If *None*, reads the canvas' current
        ``bg`` option.
    """
    if bg is None:
        try:
            bg = canvas.cget("bg")
        except Exception:
            bg = "#000000"
    try:
        canvas.configure(highlightthickness=0, highlightbackground=bg,
                         highlightcolor=bg, bd=0)
    except Exception:
        pass


class ThemedCanvas(tk.Canvas):
    """A tk.Canvas that auto-updates its background on theme toggle.

    Parameters
    ----------
    theme_key : str
        Key into ``get_current_colors()`` for the background (default ``"CARD_BG"``).
    on_theme_change : callable or None
        Optional callback invoked *after* the bg is updated (e.g. to redraw content).
    """

    def __init__(self, master, theme_key: str = "CARD_BG", on_theme_change=None, **kwargs):
        tc = get_current_colors()
        bg = tc.get(theme_key, "#000000")
        kwargs.setdefault("bg", bg)
        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("highlightbackground", bg)
        kwargs.setdefault("highlightcolor", bg)
        kwargs.setdefault("bd", 0)
        super().__init__(master, **kwargs)
        self._theme_key = theme_key
        self._on_theme_change = on_theme_change
        _themed_widgets.append(self)

    def _apply_theme(self):
        tc = get_current_colors()
        bg = tc.get(self._theme_key, "#000000")
        try:
            self.configure(bg=bg, highlightbackground=bg, highlightcolor=bg)
        except Exception:
            pass
        if self._on_theme_change:
            try:
                self._on_theme_change()
            except Exception:
                pass

    def destroy(self):
        try:
            _themed_widgets.remove(self)
        except ValueError:
            pass
        super().destroy()


class ThemedText(tk.Text):
    """A tk.Text that auto-updates bg/fg/insert colours on theme toggle.

    Parameters
    ----------
    bg_key : str
        Key for background (default ``"CARD_BG"``).
    fg_key : str
        Key for foreground (default ``"TEXT"``).
    on_theme_change : callable or None
        Optional callback invoked after colours are updated.
    """

    def __init__(self, master, bg_key: str = "CARD_BG", fg_key: str = "TEXT",
                 on_theme_change=None, **kwargs):
        tc = get_current_colors()
        kwargs.setdefault("bg", tc.get(bg_key, "#000000"))
        kwargs.setdefault("fg", tc.get(fg_key, "#ffffff"))
        kwargs.setdefault("insertbackground", tc.get(fg_key, "#ffffff"))
        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("bd", 0)
        super().__init__(master, **kwargs)
        self._bg_key = bg_key
        self._fg_key = fg_key
        self._on_theme_change = on_theme_change
        _themed_widgets.append(self)

    def _apply_theme(self):
        tc = get_current_colors()
        try:
            self.configure(
                bg=tc.get(self._bg_key, "#000000"),
                fg=tc.get(self._fg_key, "#ffffff"),
                insertbackground=tc.get(self._fg_key, "#ffffff"))
        except Exception:
            pass
        if self._on_theme_change:
            try:
                self._on_theme_change()
            except Exception:
                pass

    def destroy(self):
        try:
            _themed_widgets.remove(self)
        except ValueError:
            pass
        super().destroy()


class ThemedFigureCanvas:
    """Wrapper around ``FigureCanvasTkAgg`` that auto-manages theme borders.

    Drop-in replacement: exposes ``.canvas``, ``.widget``, and proxies all
    attribute access to the underlying ``FigureCanvasTkAgg``.

    Parameters
    ----------
    figure : matplotlib.figure.Figure
    master : widget
    get_bg : callable or None
        ``get_bg() -> str`` returns the current background hex colour.
        Called during init and on every theme toggle.  If *None*, the
        background is read from the chart theme matching the current
        CTk appearance mode.
    on_theme_change : callable or None
        Extra callback invoked *after* border/bg update (e.g. to redraw).
    """

    def __init__(self, figure, master, get_bg=None, on_theme_change=None):
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
        self._figure = figure
        self._canvas = FigureCanvasTkAgg(figure, master=master)
        self._get_bg = get_bg
        self._on_theme_change = on_theme_change
        self._strip_border()
        self._resize_job = None
        self._last_px = (0, 0)
        self.widget.bind("<Configure>", self._on_widget_resize, add="+")
        _themed_widgets.append(self)

    # ---- adaptive sizing ----

    def _on_widget_resize(self, event):
        """画布尺寸变化 → figure 跟随（防抖、真变才动）。"""
        if event.width < 40 or event.height < 40:
            return
        if abs(event.width - self._last_px[0]) < 2 and abs(event.height - self._last_px[1]) < 2:
            return
        self._last_px = (event.width, event.height)
        if self._resize_job is not None:
            self.widget.after_cancel(self._resize_job)
        self._resize_job = self.widget.after(120, self._apply_resize, event.width, event.height)

    def _apply_resize(self, w, h):
        self._resize_job = None
        if not self.widget.winfo_exists():
            return
        dpi = self._figure.dpi
        self._figure.set_size_inches(w / dpi, h / dpi, forward=False)
        self._canvas.draw_idle()

    # ---- public helpers ----

    @property
    def canvas(self):
        """The underlying ``FigureCanvasTkAgg``."""
        return self._canvas

    @property
    def widget(self):
        """The ``tk.Canvas`` widget returned by ``get_tk_widget()``."""
        return self._canvas.get_tk_widget()

    def _resolve_bg(self):
        if self._get_bg:
            return self._get_bg()
        from Guling.ui.theme import get_chart_theme, current_chart_theme_key
        return get_chart_theme(current_chart_theme_key()).get("figure_bg", "#000000")

    def _strip_border(self):
        bg = self._resolve_bg()
        strip_canvas_border(self._canvas.get_tk_widget(), bg)

    def _apply_theme(self):
        """Called by ``fire_theme_callbacks`` on every theme toggle."""
        self._strip_border()
        if self._on_theme_change:
            try:
                self._on_theme_change()
            except Exception:
                pass

    def destroy(self):
        try:
            _themed_widgets.remove(self)
        except ValueError:
            pass

    # ---- proxy to FigureCanvasTkAgg ----

    def __getattr__(self, name):
        return getattr(self._canvas, name)


# ======================================================================
# Colour palettes — one dict per mode
# ======================================================================

_DARK = {
    "SHELL_BG":       "#0f1520",
    "TOPBAR_BG":      "#141c2b",
    "PANEL_BG":       "#161e2e",
    "CHART_WRAP_BG":  "#101620",
    "CARD_BG":        "#1c2536",
    "CARD_ALT_BG":    "#212d42",
    "ROW_HOVER":      "#2a3852",
    "INPUT_BG":       "#171f30",
    "BORDER":         "#303d52",
    "BORDER_SOFT":    "#263048",
    "TITLE":          "#f0f4fa",
    "TEXT":           "#e0e8f5",
    "MUTED":          "#8394ad",
    "ACCENT":         "#FDE9D9",
    "ACCENT_HOVER":   "#FFF3E8",
    "ACCENT_TEXT":    "#e8833a",
    "ACCENT_ALT":     "#9266f7",
    "ACCENT_ALT_HOVER":"#b08cff",
    "WARN":           "#f5a623",
    "SUCCESS":        "#34d399",
    "DANGER":         "#f87171",
    "BTN_PRIMARY_BG":     "#F5C89A",
    "BTN_PRIMARY_HOVER":  "#EDBE8C",
    "BTN_DANGER_BG":      "#9b2c2c",
    "BTN_DANGER_HOVER":   "#b91c1c",
    "BTN_NEUTRAL_BG":     "#202c40",
    "BTN_NEUTRAL_HOVER":  "#2b3d58",
    "BTN_TOGGLE_OFF_BG":  "#2b3a50",
    "BTN_TOGGLE_ON_BG":   "#F5C89A",
    "TAB_BG":         "#111a28",
    "TAB_ACTIVE_BG":  "#1e2d48",
    "TAB_INACTIVE_BG":   "#202c40",
    "TAB_INACTIVE_HOVER":"#2b3d58",
    # Non-CTk widget colours (tk.Text, tk.Canvas, tk.Listbox …)
    "WIDGET_BG":      "#1c2536",
    "WIDGET_FG":      "#e0e8f5",
    "WIDGET_SELECT_BG":"#F5C89A",
    "WIDGET_SELECT_FG":"#ffffff",
    "WIDGET_INSERT":  "#e0e8f5",
    "WIDGET_BORDER":  "#303d52",
    "WIDGET_HIGHLIGHT":"#FDE9D9",
    # Input focus ring
    "INPUT_FOCUS":    "#FDE9D9",
    # Terminal colours
    "TERM_BG":        "#0d1117",
    "TERM_FG":        "#d0d8e5",
    "TERM_OK":        "#3fb950",
    "TERM_FAIL":      "#f87171",
    "TERM_HEADER":    "#e8833a",
    "TERM_STEP":      "#b08cff",
    # Checkbox
    "CHECK_BORDER":   "#d6deea",
    "CHECK_FILL_ON":  "#F5C89A",
    "CHECK_FILL_OFF": "#212d42",
    "CHECK_MARK":     "#ffffff",
    # Button text (light bg → dark text; dark bg → white text)
    "BTN_PRIMARY_TEXT":  "#1a1a2e",
    "BTN_DANGER_TEXT":   "#ffffff",
    "BTN_ACCENT_TEXT":   "#ffffff",
    # Pinyin candidate popup
    "PINYIN_CAND_BG":     "#3a3a4a",
    "PINYIN_CAND_FG":     "#dcdcdc",
    "PINYIN_CAND_HOVER":  "#5a5a7a",
    "PINYIN_CAND_ACTIVE": "#6c6c8a",
    # Splash screen
    "SPLASH_BG":          "#000000",
    "SPLASH_TITLE":       "#e8edf5",
    "SPLASH_STATUS":      "#7b8da6",
    "SPLASH_PROGRESS_BG": "#1a2332",
    # Alert dialog accents
    "ALERT_INFO":  "#FDE9D9",
    "ALERT_WARN":  "#f59e0b",
    "ALERT_ERROR": "#ef4444",
}

_LIGHT = {
    "SHELL_BG":       "#f4f5f7",
    "TOPBAR_BG":      "#ffffff",
    "PANEL_BG":       "#fafbfc",
    "CHART_WRAP_BG":  "#f7f8fa",
    "CARD_BG":        "#ffffff",
    "CARD_ALT_BG":    "#f2f3f5",
    "ROW_HOVER":      "#e9eef6",
    "INPUT_BG":       "#ffffff",
    "BORDER":         "#d4d8e0",
    "BORDER_SOFT":    "#e8eaef",
    "TITLE":          "#111827",
    "TEXT":           "#1f2937",
    "MUTED":          "#6b7280",
    "ACCENT":         "#FDE9D9",
    "ACCENT_HOVER":   "#F5C89A",
    "ACCENT_TEXT":    "#d35400",
    "ACCENT_ALT":     "#7c3aed",
    "ACCENT_ALT_HOVER":"#6d28d9",
    "WARN":           "#d97706",
    "SUCCESS":        "#059669",
    "DANGER":         "#dc2626",
    "BTN_PRIMARY_BG":     "#F5C89A",
    "BTN_PRIMARY_HOVER":  "#D4A574",
    "BTN_DANGER_BG":      "#dc2626",
    "BTN_DANGER_HOVER":   "#b91c1c",
    "BTN_NEUTRAL_BG":     "#dfe1e6",
    "BTN_NEUTRAL_HOVER":  "#d0d3da",
    "BTN_TOGGLE_OFF_BG":  "#d4d7de",
    "BTN_TOGGLE_ON_BG":   "#F5C89A",
    "TAB_BG":         "#eaecf0",
    "TAB_ACTIVE_BG":  "#ffffff",
    "TAB_INACTIVE_BG":   "#dfe1e6",
    "TAB_INACTIVE_HOVER":"#d0d3da",
    # Non-CTk widget colours
    "WIDGET_BG":      "#ffffff",
    "WIDGET_FG":      "#1f2937",
    "WIDGET_SELECT_BG":"#F5C89A",
    "WIDGET_SELECT_FG":"#ffffff",
    "WIDGET_INSERT":  "#1f2937",
    "WIDGET_BORDER":  "#d4d8e0",
    "WIDGET_HIGHLIGHT":"#F5C89A",
    # Input focus ring
    "INPUT_FOCUS":    "#F5C89A",
    # Terminal colours
    "TERM_BG":        "#fafbfc",
    "TERM_FG":        "#1f2937",
    "TERM_OK":        "#059669",
    "TERM_FAIL":      "#dc2626",
    "TERM_HEADER":    "#d35400",
    "TERM_STEP":      "#7c3aed",
    # Checkbox
    "CHECK_BORDER":   "#9ca3af",
    "CHECK_FILL_ON":  "#F5C89A",
    "CHECK_FILL_OFF": "#ffffff",
    "CHECK_MARK":     "#ffffff",
    # Button text
    "BTN_PRIMARY_TEXT":  "#1a1a2e",
    "BTN_DANGER_TEXT":   "#ffffff",
    "BTN_ACCENT_TEXT":   "#ffffff",
    # Pinyin candidate popup
    "PINYIN_CAND_BG":     "#f3f4f6",
    "PINYIN_CAND_FG":     "#1f2937",
    "PINYIN_CAND_HOVER":  "#e5e7eb",
    "PINYIN_CAND_ACTIVE": "#d1d5db",
    # Splash screen
    "SPLASH_BG":          "#000000",
    "SPLASH_TITLE":       "#e8edf5",
    "SPLASH_STATUS":      "#7b8da6",
    "SPLASH_PROGRESS_BG": "#1a2332",
    # Alert dialog accents
    "ALERT_INFO":  "#FDE9D9",
    "ALERT_WARN":  "#f59e0b",
    "ALERT_ERROR": "#ef4444",
}


def get_current_colors() -> dict:
    """Return the colour dict for the *currently active* CTk appearance mode."""
    if ctk.get_appearance_mode().lower() == "light":
        return _LIGHT
    return _DARK


def c(color_tuple) -> str:
    """Extract the current-mode single colour from a ``(light, dark)`` tuple.

    Useful for non-CTk APIs that expect a single colour string
    (e.g. ``tk.Canvas.create_text(fill=c(CTkColors.TEXT))``).
    """
    if isinstance(color_tuple, (list, tuple)) and len(color_tuple) == 2:
        return color_tuple[0] if ctk.get_appearance_mode().lower() == "light" else color_tuple[1]
    return color_tuple


def current_chart_theme_key() -> str:
    """Return ``'light'`` or ``'dark'`` matching the current appearance mode."""
    return "light" if ctk.get_appearance_mode().lower() == "light" else "dark"


# ======================================================================
# CTk-friendly colour constants — (light, dark) tuples
#
# Usage: ``fg_color=CTkColors.SHELL_BG``  — CTk picks the right value
# automatically based on the current appearance mode.
# ======================================================================

class CTkColors:
    """Semantic colours as ``(light_hex, dark_hex)`` tuples for CTk widgets."""

    # Shell
    SHELL_BG      = (_LIGHT["SHELL_BG"],      _DARK["SHELL_BG"])
    TOPBAR_BG     = (_LIGHT["TOPBAR_BG"],      _DARK["TOPBAR_BG"])
    PANEL_BG      = (_LIGHT["PANEL_BG"],       _DARK["PANEL_BG"])
    CHART_WRAP_BG = (_LIGHT["CHART_WRAP_BG"],  _DARK["CHART_WRAP_BG"])
    CARD_BG       = (_LIGHT["CARD_BG"],        _DARK["CARD_BG"])
    CARD_ALT_BG   = (_LIGHT["CARD_ALT_BG"],    _DARK["CARD_ALT_BG"])
    ROW_HOVER     = (_LIGHT["ROW_HOVER"],      _DARK["ROW_HOVER"])

    # Borders
    BORDER       = (_LIGHT["BORDER"],       _DARK["BORDER"])
    BORDER_SOFT  = (_LIGHT["BORDER_SOFT"],  _DARK["BORDER_SOFT"])

    # Text
    TITLE = (_LIGHT["TITLE"], _DARK["TITLE"])
    TEXT  = (_LIGHT["TEXT"],  _DARK["TEXT"])
    MUTED = (_LIGHT["MUTED"], _DARK["MUTED"])

    # Accents
    ACCENT       = (_LIGHT["ACCENT"],       _DARK["ACCENT"])
    ACCENT_HOVER = (_LIGHT["ACCENT_HOVER"], _DARK["ACCENT_HOVER"])
    ACCENT_TEXT  = (_LIGHT["ACCENT_TEXT"],  _DARK["ACCENT_TEXT"])
    ACCENT_ALT   = (_LIGHT["ACCENT_ALT"],   _DARK["ACCENT_ALT"])
    ACCENT_ALT_HOVER = (_LIGHT["ACCENT_ALT_HOVER"], _DARK["ACCENT_ALT_HOVER"])
    WARN         = (_LIGHT["WARN"],         _DARK["WARN"])

    # Semantic
    SUCCESS = (_LIGHT["SUCCESS"], _DARK["SUCCESS"])
    DANGER  = (_LIGHT["DANGER"],  _DARK["DANGER"])

    # Buttons
    BTN_PRIMARY_BG    = (_LIGHT["BTN_PRIMARY_BG"],    _DARK["BTN_PRIMARY_BG"])
    BTN_PRIMARY_HOVER = (_LIGHT["BTN_PRIMARY_HOVER"], _DARK["BTN_PRIMARY_HOVER"])
    BTN_DANGER_BG     = (_LIGHT["BTN_DANGER_BG"],     _DARK["BTN_DANGER_BG"])
    BTN_DANGER_HOVER  = (_LIGHT["BTN_DANGER_HOVER"],  _DARK["BTN_DANGER_HOVER"])
    BTN_NEUTRAL_BG    = (_LIGHT["BTN_NEUTRAL_BG"],    _DARK["BTN_NEUTRAL_BG"])
    BTN_NEUTRAL_HOVER = (_LIGHT["BTN_NEUTRAL_HOVER"], _DARK["BTN_NEUTRAL_HOVER"])
    BTN_TOGGLE_OFF_BG = (_LIGHT["BTN_TOGGLE_OFF_BG"], _DARK["BTN_TOGGLE_OFF_BG"])
    BTN_TOGGLE_ON_BG  = (_LIGHT["BTN_TOGGLE_ON_BG"],  _DARK["BTN_TOGGLE_ON_BG"])

    # Tab
    TAB_BG        = (_LIGHT["TAB_BG"],        _DARK["TAB_BG"])
    TAB_ACTIVE_BG = (_LIGHT["TAB_ACTIVE_BG"], _DARK["TAB_ACTIVE_BG"])
    TAB_INACTIVE_BG    = (_LIGHT["TAB_INACTIVE_BG"],    _DARK["TAB_INACTIVE_BG"])
    TAB_INACTIVE_HOVER = (_LIGHT["TAB_INACTIVE_HOVER"], _DARK["TAB_INACTIVE_HOVER"])

    # Input focus
    INPUT_FOCUS = (_LIGHT["INPUT_FOCUS"], _DARK["INPUT_FOCUS"])

    # Button text
    BTN_PRIMARY_TEXT = (_LIGHT["BTN_PRIMARY_TEXT"], _DARK["BTN_PRIMARY_TEXT"])
    BTN_DANGER_TEXT  = (_LIGHT["BTN_DANGER_TEXT"],  _DARK["BTN_DANGER_TEXT"])
    BTN_ACCENT_TEXT  = (_LIGHT["BTN_ACCENT_TEXT"],  _DARK["BTN_ACCENT_TEXT"])

    # Pinyin candidate popup
    PINYIN_CAND_BG     = (_LIGHT["PINYIN_CAND_BG"],     _DARK["PINYIN_CAND_BG"])
    PINYIN_CAND_FG     = (_LIGHT["PINYIN_CAND_FG"],     _DARK["PINYIN_CAND_FG"])
    PINYIN_CAND_HOVER  = (_LIGHT["PINYIN_CAND_HOVER"],  _DARK["PINYIN_CAND_HOVER"])
    PINYIN_CAND_ACTIVE = (_LIGHT["PINYIN_CAND_ACTIVE"], _DARK["PINYIN_CAND_ACTIVE"])

    # Splash screen
    SPLASH_BG          = (_LIGHT["SPLASH_BG"],          _DARK["SPLASH_BG"])
    SPLASH_TITLE       = (_LIGHT["SPLASH_TITLE"],       _DARK["SPLASH_TITLE"])
    SPLASH_STATUS      = (_LIGHT["SPLASH_STATUS"],      _DARK["SPLASH_STATUS"])
    SPLASH_PROGRESS_BG = (_LIGHT["SPLASH_PROGRESS_BG"], _DARK["SPLASH_PROGRESS_BG"])

    # Alert dialog accents
    ALERT_INFO  = (_LIGHT["ALERT_INFO"],  _DARK["ALERT_INFO"])
    ALERT_WARN  = (_LIGHT["ALERT_WARN"],  _DARK["ALERT_WARN"])
    ALERT_ERROR = (_LIGHT["ALERT_ERROR"], _DARK["ALERT_ERROR"])

    # Terminal (non-CTk, for completeness)
    TERM_BG     = (_LIGHT["TERM_BG"],     _DARK["TERM_BG"])
    TERM_FG     = (_LIGHT["TERM_FG"],     _DARK["TERM_FG"])
    TERM_OK     = (_LIGHT["TERM_OK"],     _DARK["TERM_OK"])
    TERM_FAIL   = (_LIGHT["TERM_FAIL"],   _DARK["TERM_FAIL"])
    TERM_HEADER = (_LIGHT["TERM_HEADER"], _DARK["TERM_HEADER"])
    TERM_STEP   = (_LIGHT["TERM_STEP"],   _DARK["TERM_STEP"])


# ======================================================================
# Backward-compat: UI_THEME dict (dark-only, for legacy code)
# ======================================================================

UI_THEME = dict(_DARK)


# ======================================================================
# Chart colour themes (Matplotlib — unchanged)
# ======================================================================

CHART_THEMES = {
    "dark": {
        "label": "黑色",
        "figure_bg": "#0e1420",
        "axes_bg": "#0e1420",
        "grid_price": "#2a1515",
        "grid_minor": "#1a2235",
        "spine": "#3a4a65",
        "tick": "#8899b0",
        "text": "#c0ccdf",
        "title_text": "#f0f4fa",
        "macd_text": "#b0bdd0",
        "up": "#ef4444",
        "down": "#10b981",
        "ma5": "#eab308",
        "ma10": "#22d3ee",
        "ma20": "#a855f7",
        "ma30": "#f97316",
        "ma60": "#ec4899",
        "price_box_text": "#ffffff",
    },
    "light": {
        "label": "白色",
        "figure_bg": "#f8f9fb",
        "axes_bg": "#ffffff",
        "grid_price": "#e8d4d4",
        "grid_minor": "#eaecef",
        "spine": "#c4c9d4",
        "tick": "#4a5568",
        "text": "#2d3748",
        "title_text": "#1a202c",
        "macd_text": "#4a5568",
        "up": "#dc2626",
        "down": "#059669",
        "ma5": "#ca8a04",
        "ma10": "#0891b2",
        "ma20": "#7c3aed",
        "ma30": "#ea580c",
        "ma60": "#db2777",
        "price_box_text": "#ffffff",
    },
}


# ======================================================================
# Font configuration
# ======================================================================

CJK_FONT_STACK = [
    "WenQuanYi Micro Hei",
    "WenQuanYi Zen Hei",
    "Noto Sans CJK SC",
    "Noto Sans CJK JP",
    "Microsoft YaHei",
    "SimHei",
    "Arial Unicode MS",
    "DejaVu Sans",
]

FONT_FAMILY = "Microsoft YaHei"


# Detect best available CJK font on Linux
import shutil as _shutil
for _candidate in CJK_FONT_STACK:
    if _shutil.which("fc-list") is not None:
        import subprocess as _sp
        try:
            _out = _sp.check_output(["fc-list", f":family={_candidate}"], stderr=_sp.DEVNULL, text=True)
            if _out.strip():
                FONT_FAMILY = _candidate
                break
        except Exception:
            pass
    elif _candidate == "Microsoft YaHei":
        break  # Windows default


def apply_ctk_theme():
    """Apply the CTk theme and appearance mode (does NOT set appearance_mode — caller should do that)."""
    ctk.set_default_color_theme("dark-blue")
    ctk.set_widget_scaling(1.05)
    ctk.set_window_scaling(1.05)


# matplotlib 需要字体族**自带 bold 字面**：WenQuanYi Micro Hei 只有 regular，
# 每次画 fontweight="bold" 的图表文本都会刷
#   findfont: Failed to find font weight bold for WenQuanYi Micro Hei, now using 400.
# 图表单独用「带 bold 的 CJK 族优先」的字体栈（UI 字体 FONT_FAMILY 不变）。
MPL_FONT_STACK = [
    "Noto Sans CJK SC",
    "Noto Sans CJK JP",
    "Source Han Sans SC",
    "Microsoft YaHei",
    "SimHei",
    "PingFang SC",
    "Hiragino Sans GB",
    *CJK_FONT_STACK,
]


def configure_matplotlib_fonts():
    """Try common CJK fonts first so chart text like 开/高/低/收 renders on Linux."""
    matplotlib.rcParams["font.family"] = "sans-serif"
    matplotlib.rcParams["font.sans-serif"] = list(dict.fromkeys(MPL_FONT_STACK))
    matplotlib.rcParams["axes.unicode_minus"] = False


def get_chart_theme(key: str) -> dict:
    return CHART_THEMES.get(key, CHART_THEMES["dark"])


def find_chart_theme_key_by_label(label: str, default: str = "dark") -> str:
    for key, theme in CHART_THEMES.items():
        if theme["label"] == label:
            return key
    return default
