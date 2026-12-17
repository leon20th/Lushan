"""题材池研报面板：后台取证/生成，主线程消费消息并更新控件。"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import queue
import re
import threading
import time
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk

from Guling.data.theme_report import (ReportCancelled, check_cancel, collect_evidence,
                                    finite, make_snapshot, snapshot_key)
from Guling.data.theme_report_store import ThemeReportStore
from Guling.services.deepseek_report import api_key, generate_report, report_markdown
from Guling.app.theme_pool.report_reader import ReportReader
from Guling.ui.theme import CTkColors, FONT_FAMILY


class ThemeReportMixin:
    def _build_report_panel(self, parent):
        if not hasattr(self, "_report_store"):
            self._report_store = ThemeReportStore()
            self._report_job = None
            self._report_cache = {}
            self._report_focus_value = "10只"
        self._shown_report = None
        self._report_context_key = None
        head = ctk.CTkFrame(parent, fg_color="transparent")
        head.pack(fill="x", padx=12, pady=(12, 4))
        self._report_title = ctk.CTkLabel(head, text="题材研究", font=(FONT_FAMILY, 18, "bold"),
                                         text_color=CTkColors.TEXT)
        self._report_title.pack(side="left")
        ctk.CTkLabel(head, text="DeepSeek Flash · 联网研究", font=(FONT_FAMILY, 12),
                     text_color=CTkColors.MUTED).pack(side="right")
        controls = ctk.CTkFrame(parent, fg_color="transparent")
        controls.pack(fill="x", padx=12, pady=4)
        ctk.CTkLabel(controls, text="重点个股", font=(FONT_FAMILY, 12)).pack(side="left", padx=(0, 6))
        self._report_focus = ctk.CTkOptionMenu(controls, values=["10只", "20只", "全部"], width=82,
                                               command=self._report_focus_changed)
        self._report_focus.set(self._report_focus_value)
        self._report_focus.pack(side="left", padx=(0, 8))
        self._report_generate = ctk.CTkButton(controls, text="生成分析报告", width=125,
                                             fg_color=CTkColors.BTN_PRIMARY_BG,
                                             hover_color=CTkColors.BTN_PRIMARY_HOVER,
                                             text_color=CTkColors.BTN_PRIMARY_TEXT,
                                             command=self._generate_theme_report)
        self._report_generate.pack(side="left", padx=(0, 8))
        self._report_cancel = ctk.CTkButton(controls, text="取消", width=60, state="disabled",
                                           fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
                                           hover_color=CTkColors.ROW_HOVER,
                                           command=self._cancel_theme_report)
        self._report_cancel.pack(side="left", padx=(0, 8))
        self._report_export = ctk.CTkButton(controls, text="导出", width=60, state="disabled",
                                           fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
                                           hover_color=CTkColors.ROW_HOVER,
                                           command=self._export_theme_report)
        self._report_export.pack(side="right", padx=(6, 0))
        self._report_copy = ctk.CTkButton(controls, text="复制", width=60, state="disabled",
                                         fg_color=CTkColors.CARD_ALT_BG, text_color=CTkColors.TEXT,
                                         hover_color=CTkColors.ROW_HOVER,
                                         command=self._copy_theme_report)
        self._report_copy.pack(side="right")
        self._report_status = ctk.CTkLabel(parent, text="", anchor="w", justify="left",
                                          wraplength=950, text_color=CTkColors.MUTED,
                                          font=(FONT_FAMILY, 12))
        self._report_status.pack(fill="x", padx=14, pady=(2, 6))
        self._report_reader = ReportReader(parent)
        self._report_reader.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self._refresh_report()

    def _report_widgets_alive(self):
        try:
            return bool(self._report_reader.winfo_exists())
        except (AttributeError, tk.TclError):
            return False

    def _report_snapshot(self):
        if self._selected_pool is None or self._latest is None:
            return None
        from Guling.data.manager import DataManager
        live = getattr(self.app, "live_tab", None)
        key = live._record_key() if live else ""
        store = DataManager().store
        active = self._active.get(self._selected_pool, {})
        state = active.get("state")
        wave = {}
        if state is not None and len(state):
            wave = {k: finite(v) for k, v in state.iloc[-1].items() if str(k).startswith("w_")}
            wave["date"] = self.data.date_of(int(state.tdi.iloc[-1]))
        focus = self._report_focus_value
        return make_snapshot(
            pool_key=self._selected_pool, pool_name=self._pool_name(self._selected_pool),
            pool_date=self.data.date_of(self._latest), keywords=self.data.pool_keywords(self._selected_pool),
            members=self._named.get(self._selected_pool, ()), model_key=key,
            model_meta=store.model_meta(key), records=store.stock_records(key),
            live_rows=self._stock_table.rows, wave=wave,
            focus_limit=0 if focus == "全部" else int(focus.removesuffix("只")))

    def _report_focus_changed(self, value):
        self._report_focus_value = value
        self._refresh_report()

    def _refresh_report(self):
        if not self._report_widgets_alive():
            return
        try:
            snapshot = self._report_snapshot()
        except Exception as exc:
            self._report_status.configure(text=f"报告快照读取失败：{exc}")
            self._report_generate.configure(state="disabled")
            return
        self._report_context_key = snapshot_key(snapshot) if snapshot else None
        job = self._report_job
        busy = job is not None
        self._report_generate.configure(state="disabled" if busy or not snapshot or not snapshot["stocks"] else "normal")
        self._report_cancel.configure(state="normal" if busy else "disabled")
        self._report_focus.configure(state="disabled" if busy else "normal")
        self._report_title.configure(text="题材研究")
        if not snapshot:
            self._shown_report = None
            self._set_report_text("请先选择左侧题材池，再生成分析报告。")
        else:
            key = self._report_context_key
            if key not in self._report_cache:
                self._report_cache[key] = self._report_store.latest(snapshot)
            self._shown_report = self._report_cache[key]
            if job and job["key"] == key:
                self._show_report_progress(job.get("partial", ""), job["status"])
            elif self._shown_report:
                self._show_saved_report(self._shown_report)
            else:
                self._set_report_text("点击「生成分析报告」，综合分析题材驱动、行业基本面、个股业绩与估值、本地模型买卖建议。\n\n"
                    f"全池 {len(snapshot['stocks'])} 只均纳入估值/信号快照，重点分析 {len(snapshot['focus_codes'])} 只。\n\n"
                    "使用 DeepSeek Flash 内置联网搜索，并结合本地财联社/东方财富新闻、巨潮业绩公告和PE/PE-TTM。"
                    "本次资料会发送给 DeepSeek，按 API 用量计费。生成后可复制、导出，切换题材或模型会显示对应报告。")
        for button in (self._report_copy, self._report_export):
            button.configure(state="normal" if self._shown_report else "disabled")
        self._report_generate.configure(text="重新生成" if self._shown_report else "生成分析报告")
        if job:
            status = f"{job['name']}：{job['status']}"
        elif self._shown_report:
            status = "已保存 · 正文引用可点击查看证据 · 重新生成可更新新闻和估值"
        else:
            status = "DeepSeek Flash · 当前题材 / 当前实盘模型 · 保留资料日期与来源"
        self._report_status.configure(text=status)

    def _set_report_text(self, text):
        self._report_reader.show_message(text)

    def _show_saved_report(self, report):
        self._report_reader.show_report(report)

    def _show_report_progress(self, text, status):
        self._report_reader.show_progress(text, status)

    def _generate_theme_report(self):
        if self._report_job:
            return
        try:
            snapshot = self._report_snapshot()
            if not snapshot or not snapshot["stocks"]:
                return
            key = api_key()  # 未配置时不下载公告、不开始后台工作。
        except Exception as exc:
            self._report_status.configure(text=str(exc))
            return
        events, cancel = queue.Queue(), threading.Event()
        job = {"key": snapshot_key(snapshot), "name": snapshot["pool_name"], "cancel": cancel,
               "events": events, "status": "正在整理本地资料…", "partial": ""}
        self._report_job = job
        self._refresh_report()

        def run():
            try:
                evidence = collect_evidence(deepcopy(snapshot), cancel=cancel,
                                            progress=lambda msg: events.put(("status", msg)))
                result = generate_report(evidence, cancel=cancel, key=key,
                                         progress=lambda msg: events.put(("status", msg)),
                                         on_text=lambda text: events.put(("text", text)))
                check_cancel(cancel)
                result["markdown"] = report_markdown(result)
                try:
                    result = self._report_store.save(snapshot, result)
                except OSError:
                    result["save_error"] = "报告已生成，但本地保存失败；可复制或导出后重试。"
                events.put(("done", result))
            except ReportCancelled:
                events.put(("error", "已取消生成；已有报告保留。"))
            except Exception as exc:
                events.put(("error", str(exc).replace(key, "[已隐藏]")))

        threading.Thread(target=run, daemon=True, name="lushan-theme-report").start()
        self.app.root.after(150, self._poll_theme_report)

    def _poll_theme_report(self):
        job = self._report_job
        if not job:
            return
        finished = None
        while True:
            try:
                kind, value = job["events"].get_nowait()
            except queue.Empty:
                break
            if kind == "status":
                job["status"] = value
                job["render_dirty"] = True
            elif kind == "text":
                job["partial"] += value
                job["render_dirty"] = True
            else:
                finished = (kind, value)
        if finished:
            kind, value = finished
            self._report_job = None
            if kind == "done":
                self._report_cache[job["key"]] = value
            self._refresh_report()
            if self._report_widgets_alive():
                if kind == "error":
                    self._report_status.configure(text=f"{job['name']}：{value}")
                elif value.get("save_error"):
                    self._report_status.configure(text=f"{job['name']}：{value['save_error']}")
                elif self._report_context_key != job["key"]:
                    self._report_status.configure(text=f"{job['name']} 的报告已保存，切回对应题材和模型即可查看。")
            return
        if self._report_widgets_alive():
            self._report_status.configure(text=f"{job['name']}：{job['status']}")
            if (job.get("render_dirty") and self._report_context_key == job["key"]
                    and time.monotonic() - job.get("paint_at", 0) >= .8):
                self._show_report_progress(job["partial"], job["status"])
                job["render_dirty"], job["paint_at"] = False, time.monotonic()
        self.app.root.after(200, self._poll_theme_report)

    def _cancel_theme_report(self):
        if self._report_job:
            self._report_job["cancel"].set()
            self._report_job["status"] = "正在取消，等待当前连接结束…"
            self._report_cancel.configure(state="disabled")

    def _copy_theme_report(self):
        if self._shown_report:
            self.app.root.clipboard_clear()
            self.app.root.clipboard_append(self._shown_report["markdown"])
            self._report_status.configure(text="报告已复制（Markdown）。")

    def _export_theme_report(self):
        if not self._shown_report:
            return
        report = self._shown_report
        name = re.sub(r"[^\w\u4e00-\u9fff.-]", "_", report["evidence"]["snapshot"]["pool_name"])
        target = filedialog.asksaveasfilename(parent=self.app.root, title="导出题材分析报告", defaultextension=".md",
                                             initialfile=f"{name}-{report['generated_at'][:10]}.md",
                                             filetypes=[("Markdown", "*.md"), ("文本", "*.txt")])
        if target:
            try:
                Path(target).write_text(report["markdown"], encoding="utf-8")
                self._report_status.configure(text=f"已导出：{target}")
            except OSError as exc:
                self._report_status.configure(text=f"导出失败：{exc}")
