#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Reusable task runner with terminal output, stdout redirect, and cancel support.

Usage::

    runner = TaskRunner(
        button=self.btn_update,
        button_text="更新实盘",
        term_panel=self,          # must expose _term_write / _term_text / _term_title_var / _toggle_terminal / _term_visible
        status_var=self.status_var,
    )

    def my_task(cancel_event: threading.Event, term_write):
        for i in range(100):
            if cancel_event.is_set():
                return "cancelled"
            term_write(f"step {i}")
        return result

    runner.start(
        title="实盘预测中",
        task_fn=my_task,
        on_done=lambda result: ...,
        on_error=lambda msg: ...,
    )
"""

from __future__ import annotations

import ctypes
import sys
import threading
import tkinter as tk
import customtkinter as ctk
from typing import Callable, Optional

from Lushan.ui.theme import CTkColors

# ──────────────────────────────────────────────────────────────────────
# Stream redirector
# ──────────────────────────────────────────────────────────────────────

class _TermStream:
    """File-like stream that redirects write() to an embedded terminal.
    Fully compatible with tqdm and other tools that check file attributes."""

    def __init__(self, term_write_fn, original_stream):
        self._write = term_write_fn
        self._orig = original_stream

    def write(self, text):
        if not text:
            return 0
        self._write(text.rstrip("\n"))
        return len(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def flush(self):
        pass

    def fileno(self):
        return self._orig.fileno()

    def isatty(self):
        return False

    def readable(self):
        return False

    def writable(self):
        return True

    @property
    def encoding(self):
        return getattr(self._orig, "encoding", "utf-8")

    @property
    def name(self):
        return getattr(self._orig, "name", "<term>")


# ──────────────────────────────────────────────────────────────────────
# TaskRunner
# ──────────────────────────────────────────────────────────────────────

class TaskCancelledError(BaseException):
    """Raised in the worker thread when the user cancels a task.
    Inherits BaseException (not Exception) so it won't be swallowed by
    generic ``except Exception`` blocks in third-party code."""
    pass


def _raise_in_thread(tid: int, exc_type):
    """Asynchronously raise *exc_type* in thread *tid* (CPython only)."""
    try:
        res = ctypes.pythonapi.PyThreadState_SetAsyncExc(
            ctypes.c_ulong(tid), ctypes.py_object(exc_type))
        if res == 0:
            pass  # thread already finished
        elif res > 1:
            # reset if more than one thread was affected (shouldn't happen)
            ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(tid), None)
    except Exception:
        pass


class TaskRunner:
    """Manages a background task with:
    - stdout/stderr → embedded terminal redirection
    - Button ↔ red terminate toggle
    - Cancel support via threading.Event
    - Thread-safe done/error callbacks on the main thread
    """

    def __init__(
        self,
        *,
        button: Optional[ctk.CTkButton] = None,
        button_text: str,
        term_panel,          # duck-typed: needs _term_write, _term_text, _term_title_var, _toggle_terminal, _term_visible
        status_var: Optional[tk.StringVar] = None,
        root: Optional[tk.Tk] = None,
    ):
        self._button = button
        self._button_text = button_text
        self._term = term_panel
        self._status_var = status_var
        self._root = root

        self._running = False
        self._cancel_event = threading.Event()
        self._thread: Optional[threading.Thread] = None

        # Save original button colours for restore (button 可选：菜单化 UI 可不传).
        self._orig_btn_fg = button.cget("fg_color") if button is not None else None
        self._orig_btn_hover = button.cget("hover_color") if button is not None else None
        self._orig_btn_text_color = button.cget("text_color") if button is not None else None

    # ── public API ────────────────────────────────────────────────────

    @property
    def running(self) -> bool:
        return self._running

    @property
    def cancel_event(self) -> threading.Event:
        return self._cancel_event

    def get_term_stream(self) -> _TermStream:
        """Return a file-like stream that writes to the embedded terminal.
        Pass to tqdm(file=...) instead of replacing sys.stderr."""
        import sys
        return _TermStream(self._term._term_write, sys.stderr)

    def start(
        self,
        *,
        title: str,
        task_fn: Callable[[threading.Event, Callable], any],
        on_done: Optional[Callable] = None,
        on_error: Optional[Callable[[str], None]] = None,
        redirect_stdout: bool = True,
    ):
        """Launch *task_fn* in a daemon thread.

        *task_fn(cancel_event, term_write)* is called in the worker thread.
        It should periodically check ``cancel_event.is_set()`` and abort if True.
        It receives a ``term_write(text, tag="")`` helper for writing to the terminal.

        *on_done(result)* is called on the main thread when the task returns.
        *on_error(msg)* is called on the main thread if the task raises.
        """
        if self._running:
            # Second click → cancel.
            self._cancel()
            return

        self._running = True
        self._cancel_event.clear()
        self._set_button_running()

        # Clear and show terminal.
        try:
            self._term._term_text.delete("1.0", "end")
            if not self._term._term_visible:
                self._term._toggle_terminal()
            self._term._term_title_var.set(f"终端输出 — {title}")
        except Exception:
            pass

        if self._status_var:
            self._status_var.set(f"{title}…")

        def _worker():
            # Redirect stdout / stderr.
            orig_out, orig_err = sys.stdout, sys.stderr
            if redirect_stdout:
                sys.stdout = _TermStream(self._term._term_write, orig_out)
                sys.stderr = _TermStream(self._term._term_write, orig_err)
            try:
                result = task_fn(self._cancel_event, self._term._term_write)
                if self._cancel_event.is_set():
                    self._safe_term_write("[已终止]", "fail")
                    self._safe_set_title("终端输出 — 已终止")
                    self._safe_after(self._finish)
                else:
                    self._safe_term_write("[完成]", "ok")
                    self._safe_set_title("终端输出 — 完成")
                    if on_done:
                        self._safe_after(lambda: on_done(result))
                    else:
                        self._safe_after(self._finish)
            except TaskCancelledError:
                self._safe_term_write("[已终止]", "fail")
                self._safe_set_title("终端输出 — 已终止")
                self._safe_after(self._finish)
            except Exception as exc:
                self._safe_term_write(f"[ERROR] {exc}", "fail")
                self._safe_set_title("终端输出 — 失败")
                if on_error:
                    self._safe_after(lambda e=str(exc): on_error(e))
                else:
                    self._safe_after(self._finish)
            finally:
                if redirect_stdout:
                    sys.stdout = orig_out
                    sys.stderr = orig_err

        self._thread = threading.Thread(target=_worker, daemon=True)
        self._thread.start()

    def finish(self):
        """Public alias for _finish — call from on_done / on_error callbacks."""
        self._finish()

    # ── internal ──────────────────────────────────────────────────────

    def _safe_term_write(self, text, tag=""):
        try:
            self._term._term_write(text, tag)
        except Exception:
            pass

    def _safe_set_title(self, title):
        try:
            self._term._term_title_var.set(title)
        except Exception:
            pass

    def _safe_after(self, fn):
        try:
            if self._root:
                self._root.after(0, fn)
            else:
                fn()
        except Exception:
            pass

    def _cancel(self):
        """Signal the running task to stop and interrupt the worker thread."""
        if not self._running:
            return
        self._cancel_event.set()
        self._safe_term_write("正在终止…", "header")
        # Interrupt the worker thread immediately if it's blocked.
        if self._thread and self._thread.is_alive():
            _raise_in_thread(self._thread.ident, TaskCancelledError)

    def _finish(self):
        """Reset running state and restore button."""
        self._running = False
        try:
            if self._button is not None and self._button.winfo_exists():
                self._button.configure(
                    text=self._button_text,
                    fg_color=self._orig_btn_fg,
                    hover_color=self._orig_btn_hover,
                    text_color=self._orig_btn_text_color,
                    state="normal",
                )
        except Exception:
            pass

    def _set_button_running(self):
        """Turn button into a red terminate button."""
        try:
            if self._button is not None and self._button.winfo_exists():
                self._button.configure(
                    text="终止",
                    fg_color=CTkColors.BTN_DANGER_BG,
                    hover_color=CTkColors.BTN_DANGER_HOVER,
                    text_color=CTkColors.BTN_DANGER_TEXT,
                    state="normal",       # must be clickable to cancel
                )
        except Exception:
            pass
