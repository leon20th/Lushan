#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Startup splash screen with a cosmic starfield effect, now using CTkProgressBar."""

import math
import random
import threading
import tkinter as tk
import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, c


class StartupOverlay:
    """Full-window splash overlay that runs a loader in a background thread."""

    def __init__(self, root):
        self.root = root
        self._frame = None
        self._progress_bar = None
        self._status_var = None
        self._detail_var = None

        self._lock = threading.Lock()
        self._progress = 0.0
        self._status = "准备中..."
        self._detail = ""
        self._done = False
        self._error = None
        self._loader_thread = None
        self._stars = []
        self._canvas = None
        self._anim_id = None

    # ---------- Public API ----------
    def show(self):
        # Use plain tk.Frame (not CTkFrame) so it properly overlays CTk widgets
        self._frame = tk.Frame(self.root, bg=c(CTkColors.SPLASH_BG))
        self._frame.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._frame.lift()
        self._frame.tkraise()  # Force to absolute top of stacking order

        self.root.update_idletasks()
        w = self.root.winfo_width() or 1920
        h = self.root.winfo_height() or 1080

        # Starfield canvas (pure tk.Canvas — CTk has no canvas).
        self._canvas = tk.Canvas(
            self._frame, width=w, height=h,
            bg=c(CTkColors.SPLASH_BG), highlightthickness=0, bd=0,
        )
        self._canvas.place(relx=0, rely=0, relwidth=1, relheight=1)

        # Generate stars.
        rng = random.Random(20260729)
        for _ in range(300):
            x = rng.uniform(0, w)
            y = rng.uniform(0, h)
            r = rng.uniform(0.4, 1.8)
            brightness = rng.randint(100, 255)
            speed = rng.uniform(0.003, 0.015)
            phase = rng.uniform(0, math.tau)
            self._stars.append((x, y, r, brightness, speed, phase))

        # Nebula glow patches.
        self._nebulae = []
        for _ in range(6):
            nx = rng.uniform(w * 0.15, w * 0.85)
            ny = rng.uniform(h * 0.15, h * 0.85)
            nr = rng.uniform(80, 200)
            cr = rng.randint(20, 60)
            cg = rng.randint(10, 40)
            cb = rng.randint(50, 120)
            self._nebulae.append((nx, ny, nr, cr, cg, cb))

        # Title text centered.
        self._title_id = self._canvas.create_text(
            w // 2, h // 2 - 40,
            text="庐山",
            fill=c(CTkColors.SPLASH_TITLE),
            font=("Noto Serif CJK SC", 72, "bold"),
        )

        # Status text below title.
        self._status_id = self._canvas.create_text(
            w // 2, h // 2 + 40,
            text="正在初始化...",
            fill=c(CTkColors.SPLASH_STATUS),
            font=(FONT_FAMILY, 14),
        )

        # CTk progress bar at the bottom.
        self._progress_bar = ctk.CTkProgressBar(
            self._frame,
            width=520,
            height=10,
            corner_radius=5,
            fg_color=c(CTkColors.SPLASH_PROGRESS_BG),
            progress_color=CTkColors.ACCENT,
        )
        self._progress_bar.place(relx=0.5, rely=0.85, anchor="center")
        self._progress_bar.set(0.0)

        # Start animation.
        self._tick = 0
        self._animate_starfield()

    def set_progress(self, pct: float, status: str = ""):
        """Update progress bar and status text (main-thread safe)."""
        if self._progress_bar:
            self._progress_bar.set(max(0.0, min(1.0, pct)))
        if self._canvas and status:
            try:
                self._canvas.itemconfigure(self._status_id, text=status)
            except Exception:
                pass
        self._keep_on_top()

    def _keep_on_top(self):
        """遮罩必须始终在 root 最顶层（2026-12-13 白屏真凶）。

        Tk 同父兄弟窗口按**创建顺序**堆叠：遮罩先建，之后 _build_ui 建的 tab 栏/
        内容帧（浅色主题下是纯白）都是它的上位兄弟 → 建界面的那一刻起遮罩就被
        盖住，用户看到的是“白屏”，直到遮罩销毁才露出内容。所以每次进度更新/
        动画帧都要重新置顶（lift 只是一个 restack 请求，代价可忽略）。
        """
        if self._frame is not None:
            try:
                self._frame.lift()
            except Exception:
                pass

    def _animate_starfield(self):
        """Redraw stars with twinkling effect."""
        if self._canvas is None:
            return
        self._keep_on_top()
        self._canvas.delete("star")
        self._canvas.delete("nebula")
        self._tick += 1

        # Draw nebulae.
        for nx, ny, nr, cr, cg, cb in self._nebulae:
            pulse = 0.6 + 0.4 * math.sin(self._tick * 0.008 + nx * 0.01)
            alpha = int(12 * pulse)
            for ring in range(3, 0, -1):
                rr = nr * ring / 3
                a = max(0, min(255, alpha * (4 - ring) // 3))
                r_scaled = int(cr * pulse)
                g_scaled = int(cg * pulse)
                b_scaled = int(cb * pulse)
                if a > 0:
                    color = f"#{r_scaled:02x}{g_scaled:02x}{b_scaled:02x}"
                    self._canvas.create_oval(
                        nx - rr, ny - rr, nx + rr, ny + rr,
                        fill="", outline=color, width=1, tags="nebula",
                    )

        # Draw stars.
        for x, y, r, brightness, speed, phase in self._stars:
            twinkle = 0.4 + 0.6 * abs(math.sin(self._tick * speed + phase))
            alpha = int(brightness * twinkle)
            alpha = max(40, min(255, alpha))
            rv = min(255, alpha + 10)
            gv = min(255, alpha + 5)
            bv = alpha
            color = f"#{rv:02x}{gv:02x}{bv:02x}"
            cr = r * (0.6 + 0.4 * twinkle)
            self._canvas.create_oval(
                x - cr, y - cr, x + cr, y + cr,
                fill=color, outline="", tags="star",
            )
            if r > 1.0 and twinkle > 0.7:
                ray_len = r * 3 * twinkle
                ray_color = f"#{min(255, rv):02x}{min(255, gv):02x}{min(255, bv):02x}"
                self._canvas.create_line(
                    x - ray_len, y, x + ray_len, y,
                    fill=ray_color, width=1, tags="star",
                )
                self._canvas.create_line(
                    x, y - ray_len, x, y + ray_len,
                    fill=ray_color, width=1, tags="star",
                )

        self._canvas.tag_raise(self._title_id)
        self._canvas.tag_raise(self._status_id)

        self._anim_id = self.root.after(50, self._animate_starfield)

    def _update_status_text(self):
        """Update the canvas status text (main thread only)."""
        if self._canvas is None:
            return
        with self._lock:
            pct = int(self._progress)
            status = self._status
        try:
            self._canvas.itemconfigure(self._status_id, text=f"{status} ({pct}%)")
        except tk.TclError:
            pass

    def show_error(self, message):
        """在启动页上显示错误（而不是静默停住/白屏），并把错误文案记录到 _error。"""
        self._error = message
        if self._anim_id is not None:
            try:
                self.root.after_cancel(self._anim_id)
            except Exception:
                pass
            self._anim_id = None
        if self._canvas is not None:
            try:
                self._canvas.itemconfigure(self._status_id, text="启动失败")
                self._canvas.create_text(
                    self.root.winfo_width() // 2 or 900,
                    (self.root.winfo_height() or 1100) // 2 + 110,
                    text=str(message)[:600],
                    fill="#ff6b6b", width=1000, font=(FONT_FAMILY, 13),
                )
            except Exception:
                pass

    def destroy(self):
        if self._anim_id is not None:
            self.root.after_cancel(self._anim_id)
            self._anim_id = None
        if self._frame is not None:
            self._frame.destroy()
            self._frame = None

    def start(self, loader_fn, on_done, on_error):
        """Run ``loader_fn(update_progress)`` in a background thread and poll."""
        self._done = False
        self._error = None
        self._progress = 0.0

        def _worker():
            try:
                loader_fn(self._update_thread_safe)
                with self._lock:
                    self._done = True
            except Exception as exc:
                with self._lock:
                    self._error = str(exc)
                    self._done = True

        self._loader_thread = threading.Thread(target=_worker, daemon=True)
        self._loader_thread.start()
        self.root.after(120, lambda: self._poll(on_done, on_error))

    # ---------- Internals ----------
    def _update_thread_safe(self, progress: float, status: str, detail: str = ""):
        pct = max(0.0, min(100.0, float(progress)))
        with self._lock:
            self._progress = pct
            self._status = status
            self._detail = detail
        # Update progress bar on main thread.
        self.root.after(0, lambda: self._progress_bar.set(pct / 100.0) if self._progress_bar else None)
        self.root.after(0, self._update_status_text)

    def _poll(self, on_done, on_error):
        with self._lock:
            done = self._done
            err = self._error

        if not done:
            self.root.after(120, lambda: self._poll(on_done, on_error))
            return

        if err:
            on_error(err)
            return
        on_done()
