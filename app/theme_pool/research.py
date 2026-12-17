"""研报工作台：统一生成，按当前题材及其个股查看综合判断。"""
from copy import deepcopy
from collections import Counter
from datetime import datetime
from pathlib import Path
import re
import json
import threading
import time
import tkinter as tk
from tkinter import filedialog

import customtkinter as ctk

from Lushan.app.theme_pool.report_reader import ReportReader, WrapLabel, label
from Lushan.data.research_data import ResearchData
from Lushan.data.theme_report import CN_TZ, ReportCancelled, check_cancel, stock_code
from Lushan.services.research_batch import runner_for
from Lushan.ui.theme import CTkColors as C, FONT_FAMILY


def model_context(app, model_key=None, pool_key=None):
    """主线程只冻结研报所需的末条信号，不复制完整实盘回测历史。"""
    from Lushan.data.manager import DataManager
    store = DataManager().store
    live = getattr(app, "live_tab", None)
    key = model_key if model_key is not None else (live._record_key() if live else "")
    records = {}
    for code, record in store.stock_records(key).items():
        records[code] = {k: deepcopy(record.get(k)) for k in ("name", "position", "last_action", "last_action_probs")}
        records[code]["history"] = deepcopy((record.get("history") or [])[-1:])
    return {"model_key": key, "model_meta": deepcopy(store.model_meta(key)), "records": records, "pool_key": pool_key}


def task_factory(context, *, all_themes=False, codes=(), stock_kind="opportunity"):
    """闭包仅包含冻结数据；工作线程不读取 Tk 控件或当前选择。"""
    def prepare(cancel):
        if codes and stock_kind == "fundamental":
            from Lushan.data.fundamental_research import fundamental_snapshot
            from Lushan.data.theme_report import make_snapshot
            from AshareData.utils.exchanges_utils.stock_utils import stock_code_to_name
            today = datetime.now(CN_TZ).date().isoformat()
            for code in dict.fromkeys(stock_code(value) for value in codes):
                check_cancel(cancel)
                name = stock_code_to_name(code) or code
                snap = make_snapshot(pool_key="fundamental", pool_name="公司基本面", pool_date=today,
                                     keywords=[], members=[(code, name)], model_key="", model_meta={}, records={}, focus_limit=1)
                snap.update(stock_code=code, report_date=today, report_kind="fundamental", report_format="diagnostic_v2")
                yield fundamental_snapshot(snap)
            return
        data = ResearchData(context["model_key"], context["model_meta"], context["records"], cancel=cancel)
        pool = context.get("pool_key")
        targets = list(dict.fromkeys(stock_code(code) for code in codes)) if codes else (
            sorted(data.active_pools()) if all_themes else [pool])
        for target in targets:
            check_cancel(cancel)
            try:
                snap = data.stock_snapshot(target, pool) if codes else data.theme_snapshot(target)
                if codes:
                    if stock_kind == 'fundamental':
                        from Lushan.data.fundamental_research import fundamental_snapshot
                        snap = fundamental_snapshot(snap)
                    else:
                        snap.update(report_kind='opportunity', title=snap['title'].replace('个股研究', '交易机会报告'))
                yield snap
            except ReportCancelled:
                raise
            except Exception as exc:
                # 一只股票/一个题材的坏数据不能阻断其他报告。
                from Lushan.data.fundamental_research import SHARED_MODEL
                basic = bool(codes and stock_kind == "fundamental")
                yield {"subject_id": target if basic else (f"{pool or 'stock'}:{target}" if codes else str(target)),
                       "pool_key": "fundamental" if basic else str(pool if codes else target), "report_kind": stock_kind if codes else "theme",
                       "report_date": data.report_date, "model_key": SHARED_MODEL if basic else context["model_key"],
                       "title": f"{target} · 数据准备失败", "prepare_error": str(exc)}
    return prepare


def latest_subjects(entries):
    seen, result = set(), []
    for entry in entries:
        if entry["subject"] not in seen:
            result.append(entry)
            seen.add(entry["subject"])
    return result


def matches_view(current, *, kind, subject, date, model_key):
    return bool(current and current.get("kind") == kind and current.get("subject") == subject
                and current.get("report_date") == date and current.get("model_key") == model_key)


def number(value, digits=2, suffix="", scale=1):
    return "—" if value is None else f"{value * scale:.{digits}f}{suffix}"


class ResearchPanel(ctk.CTkFrame):
    def __init__(self, parent, app, context_provider, *, stock_only=False, initial_code=None, on_open_theme=None, on_open_leader=None):
        super().__init__(parent, fg_color="transparent")
        self.app, self.context_provider, self.stock_only = app, context_provider, stock_only
        self.on_open_theme = on_open_theme
        self.on_open_leader = on_open_leader
        self._related_key = None
        self._related_job = None
        self._related_next = 0
        self._related_data = None
        self.runner = runner_for(app)
        self.archive = self.runner.archive
        self.today = datetime.now(CN_TZ).date().isoformat()
        self.model_key, self.pool_key = "", None
        self.stock_code = stock_code(initial_code) if initial_code else None
        self.subject = None
        self.shown = None
        self._version_map = {}
        self._subject_map = {}
        self._poll_job = None
        self._last_state = None
        self._notice = ""
        self._report_notice = ""
        self._version_pinned = False
        self._preview_enabled = False
        self._view = "交易机会" if stock_only else "题材日报"
        self._build()
        self.refresh_context()
        self._poll()

    def _build(self):
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(4, 3))
        self.menu_button = ctk.CTkButton(head, text="报告操作  ···", width=100, height=30,
            command=self._open_menu, fg_color="transparent", text_color=C.MUTED, hover_color=C.ROW_HOVER)
        self.menu_button.pack(side="right")
        self.read_button = ctk.CTkButton(head, text="阅读  ▾", width=68, height=30, command=self._read_menu,
            fg_color="transparent", text_color=C.MUTED, hover_color=C.ROW_HOVER)
        self.read_button.pack(side="right")
        self.title_label = label(head, "题材研判", 15, bold=True)
        self.tabs = {}
        if self.stock_only:
            for title in ("基本面", "交易机会"):
                tab = ctk.CTkFrame(head, fg_color="transparent")
                tab.pack(side="left", padx=(0, 12))
                title_label = label(tab, title, 15, bold=True, cursor="hand2")
                title_label.pack(padx=6)
                title_label.bind("<Button-1>", lambda _, t=title: self._change_view(t))
                line = ctk.CTkFrame(tab, height=2, corner_radius=1)
                line.pack(fill="x")
                self.tabs[title] = (title_label, line)
            self.fund_grade, self.trade_grade = (item[0] for item in self.tabs.values())
        else:
            self.title_label.pack(side="left")
        self.date_menu = tk.StringVar(self, value=self.today)
        self.version_menu = tk.StringVar(self, value="暂无版本")
        self.dates = [self.today]
        self.fund_note = ""
        self.status = WrapLabel(self, "", text_color=C.MUTED)
        self.status.configure(font=(FONT_FAMILY, 12))
        self.content = ctk.CTkFrame(self, fg_color="transparent")
        self.content.pack(fill="both", expand=True)
        self.reader = ReportReader(self.content)
        self.reader.on_open_leader = self.on_open_leader
        self.reader.bind("<Button-3>", self._open_menu)
        self.reader.article.bind("<Button-3>", self._open_menu)

    def _read_menu(self):
        from Lushan.ui.action_popover import ActionPopover
        menu = ActionPopover(self, self.read_button, "阅读与回看", self.fund_note[:100])
        if self.shown:
            menu.action("报告正文", lambda: self.reader.open_view("研究报告"))
            if self.reader.chapter_names:
                menu.choices("跳到章节", self.reader.chapter_names, "目录", self.reader.goto_chapter)
            menu.action("资料来源", lambda: self.reader.open_view("资料来源"))
            menu.action("本地快照", lambda: self.reader.open_view("本地快照"))
            result = self.shown.get("rule_result") or {}
            if result.get("rating_policy"):
                menu.action("评分规则与限级依据", lambda: self.reader._show_rating_policy(result))
        menu.section("历史报告")
        menu.choices("研究日期", self.dates, self.date_menu.get(), self._menu_date)
        menu.choices("版本", self._version_map, self.version_menu.get(), self._menu_version)
        if self.stock_only:
            menu.action("历史综合报告", lambda: self._change_view("历史综合"))
        menu.show()

    def _open_menu(self, event=None):
        from Lushan.ui.action_popover import ActionPopover
        busy = self.runner.state(summary=True).get("running")
        menu = ActionPopover(self, self.menu_button, "报告操作", "基本面本地计算 · 联网研判按 DeepSeek 用量计费", event)
        if self.stock_only:
            menu.action("生成交易机会报告", lambda: self.start(codes=[self.stock_code]), enabled=not busy,
                        primary=self._kind() != "fundamental")
            menu.action("检查并更新基本面", lambda: self.start(codes=[self.stock_code], stock_kind='fundamental', force=False),
                        enabled=not busy, primary=self._kind() == "fundamental")
            menu.action("重新计算基本面", lambda: self.start(codes=[self.stock_code], stock_kind='fundamental', force=True), enabled=not busy)
        else:
            menu.action("更新当前题材报告", self._update_current, enabled=not busy, primary=True)
            menu.action("生成全部题材日报", lambda: self.start(all_themes=True), enabled=not busy)
        if busy:
            menu.action("停止生成", self.runner.cancel, danger=True)
        menu.setting("更新范围 · 当天 / 当前模型", ["只补缺失", "重新生成"],
                     "只补缺失" if getattr(self.app, "_report_only_missing", True) else "重新生成",
                     lambda value: setattr(self.app, "_report_only_missing", value == "只补缺失"))
        menu.choices("并发数", ["1", "5", "10", "20", "30", "50", "100", "200", "500"],
                     str(getattr(self.app, "_report_concurrency", 500)),
                     lambda value: setattr(self.app, "_report_concurrency", int(value)))
        menu.section("分享与记录")
        menu.action("复制报告", self._copy, enabled=bool(self.shown))
        menu.action("导出 Markdown", self._export, enabled=bool(self.shown))
        menu.action("查看任务记录", self._show_tasks)
        menu.show()

    def _menu_date(self, value):
        self.date_menu.set(value)
        self._change_date(value)

    def _menu_version(self, value):
        self.version_menu.set(value)
        self._select_version(value)

    def select_stock(self, code):
        code = stock_code(code)
        if code == self.stock_code:
            return
        self.stock_code, self.subject = code, None
        self._version_pinned = self._preview_enabled = False
        self._notice = ""
        self.version_menu.set("暂无版本")
        self.refresh_context()

    def refresh_context(self):
        context = self.context_provider(False)
        model, pool = context.get("model_key", ""), context.get("pool_key")
        if (model, pool) != (self.model_key, self.pool_key):
            self.model_key, self.pool_key, self.subject = model, pool, None
            self._version_pinned = self._preview_enabled = False
            if not self.stock_only:
                self.stock_code = None
            self._notice = ""
            self.version_menu.set("暂无版本")
        if not self.stock_only:
            self.title_label.configure(text=(context.get("pool_name") or "当前题材") + " · 综合研判")
        self.refresh()

    def _change_view(self, value):
        self._view = value
        self.subject = None
        self._version_pinned = self._preview_enabled = False
        self.version_menu.set("暂无版本")
        self.refresh()

    def _change_date(self, _value):
        self._version_pinned = self._preview_enabled = False
        self.version_menu.set("暂无版本")
        self.refresh()

    def _kind(self):
        return {"基本面": "fundamental", "交易机会": "opportunity", "历史综合": "stock", "个股研究": "stock"}.get(self._view, 'theme')

    def _lookup_model(self):
        from Lushan.data.fundamental_research import SHARED_MODEL
        return SHARED_MODEL if self._kind() == 'fundamental' else self.model_key

    def _refresh_dual(self):
        if not self.stock_only or not self.stock_code:
            return
        from Lushan.data.fundamental_research import check_fundamental, latest_fundamental
        from Lushan.app.theme_pool.report_content import diagnostic_summary
        from Lushan.app.theme_pool.report_reader import GRADE_COLORS
        date = self.date_menu.get()
        basic = latest_fundamental(self.archive, self.stock_code, date)
        trades = self.archive.list(kind='opportunity', model_key=self.model_key, subject=f"{self.pool_key or 'stock'}:{self.stock_code}")
        trade = next((self.archive.read(e) for e in trades if e['report_date'] <= date), None)
        for widget, title, report in ((self.fund_grade, '基本面', basic), (self.trade_grade, '交易机会', trade)):
            grade = diagnostic_summary((report or {}).get('body', ''))['grade'] if report else '暂无'
            self.tabs[title][1].configure(fg_color=C.ACCENT if title == self._view else "transparent")
            if report and report.get("rating_scale") != "six-v1":
                grade_text = grade + " · 旧版"
            else:
                grade_text = grade
            widget.configure(text=f'{title}   {grade_text}', text_color=GRADE_COLORS.get(grade, C.MUTED))
        if date == self.today:
            _, _, check = check_fundamental(self.archive, self.stock_code, datetime.now(CN_TZ))
            status = '基本面：' + check['status'] + (' · ' + '；'.join(check['reasons']) if check['reasons'] else '')
            try:
                last = json.loads((self.archive.root / 'fundamental_checks' / f'{self.stock_code}.json').read_text(encoding='utf-8'))
                if last.get('error') and str(last.get('checked_at', '')) >= str((basic or {}).get('generated_at', '')):
                    status += ' · 上次更新失败：' + last['error']
            except (OSError, ValueError, TypeError):
                pass
            self.fund_note = status
        else:
            self.fund_note = '历史回看 · 基本面采用截至所选日期的最新档案'

    def refresh(self):
        kind = self._kind()
        lookup_subject = None
        if self.stock_only and self.stock_code:
            lookup_subject = self.stock_code if kind == 'fundamental' else f"{self.pool_key or 'stock'}:{self.stock_code}"
        entries = self.archive.list(kind=kind, model_key=self._lookup_model(), subject=lookup_subject,
            pool_key='fundamental' if kind == 'fundamental' else self.pool_key if self.pool_key is not None else 'stock')
        today = datetime.now(CN_TZ).date().isoformat()
        # 跨午夜自动跟随今天；用户主动查看的历史日期保持不变。
        if self.date_menu.get() == self.today:
            self.date_menu.set(today)
        self.today = today
        self.dates = sorted({today, *(e["report_date"] for e in entries)}, reverse=True)
        date = self.date_menu.get()
        self.read_button.configure(text="阅读  ▾" if date == today else date[5:]+"  ▾")
        self.reader.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        candidates = [e for e in entries if (e["report_date"] <= date if kind == "fundamental" else e["report_date"] == date) and e["kind"] == kind]
        if kind != "theme":
            candidates = [e for e in candidates if e["pool_key"] == ("fundamental" if kind == "fundamental" else str(self.pool_key if self.pool_key is not None else "stock"))
                          and (not self.stock_only or e["stock_code"] == self.stock_code)]
        else:
            # 当前池可以无当天报告，不借用其他池的报告填空。
            self.subject = str(self.pool_key) if self.subject is None and self.pool_key is not None else self.subject
        subjects = latest_subjects(candidates)
        title_counts = Counter(e["title"] for e in subjects)
        self._subject_map = {e["title"].removesuffix(" · 题材日报").removesuffix(" · 个股研究") +
                             (f" · {e['subject']}" if title_counts[e["title"]] > 1 else ""): e["subject"] for e in subjects}
        if kind != "theme" and not self.subject:
            self.subject = ((self.stock_code if kind == "fundamental" else f"{self.pool_key or 'stock'}:{self.stock_code}") if self.stock_code else
                            next(iter(self._subject_map.values()), None))
        versions = [e for e in candidates if e["subject"] == self.subject]
        self._version_map = {f"{str(e['generated_at'])[:19].replace('T', ' ')} · v{len(versions)-i}": e for i, e in enumerate(versions)}
        previous = self.version_menu.get()
        self.version_menu.set(previous if previous in self._version_map else next(iter(self._version_map), "暂无版本"))
        self._select_version(self.version_menu.get(), manual=False)
        self._refresh_dual()
        self._refresh_related()

    def _refresh_related(self):
        if self._kind() == "fundamental":
            self.reader.set_related_themes(None)
            self._related_key = None
            return
        if not self.stock_only or not self.stock_code or self.on_open_theme is None:
            return
        key = (self.stock_code, self.model_key, self.date_menu.get(), self.pool_key)
        if key != self._related_key:
            self._related_key = key
            self._related_next = 0
            self.reader.set_related_themes([], self.on_open_theme, "正在读取关联题材报告…")
        if self._related_job is not None:
            job = self._related_job
            if not job['done']:
                return
            self._related_job = None
            if job.get('data') is not None:
                self._related_data = job['data']
            if job['key'] == key:
                self.reader.set_related_themes(job.get('rows', []), self.on_open_theme, job.get('status', ''))
                self._related_next = time.monotonic() + 8
                return
        if time.monotonic() < self._related_next:
            return
        job = self._related_job = {'key': key, 'done': False}
        archive, data = self.archive, self._related_data
        def load():
            try:
                from Lushan.data.related_research import related_theme_reports
                if data is None:
                    from Lushan.app.theme_pool.data import ThemePoolData
                    local = ThemePoolData()
                else:
                    local = data
                rows = related_theme_reports(archive, key[0], key[1], key[2], origin_pool=key[3], theme_data=local)
                job.update(rows=rows, data=local, status="同一模型 · 报告截至所选研究日期；龙头状态取自题材报告快照。" if rows else "当前股票暂无关联的有效题材池。")
            except Exception as exc:
                job.update(rows=[], status=f"关联题材读取失败：{exc}")
            finally:
                job['done'] = True
        threading.Thread(target=load, daemon=True, name="related-theme-reports").start()

    def _select_subject(self, value):
        self.subject = self._subject_map.get(value)
        if self._kind() != "theme" and self.subject:
            self.stock_code = self.subject.rsplit(":", 1)[-1]
        self._version_pinned = self._preview_enabled = False
        self.version_menu.set("暂无版本")
        self.refresh()

    def _select_version(self, value, manual=True):
        if manual:
            self._version_pinned, self._preview_enabled = True, False
        entry = self._version_map.get(value)
        self.shown = self.archive.read(entry) if entry else None
        self._report_notice = ""
        if self.shown:
            from Lushan.app.theme_pool.report_content import diagnostic_summary
            grade = diagnostic_summary(self.shown.get("body") or self.shown.get("markdown") or "")["grade"]
            if grade == "未评级":
                stamp = str(self.shown.get("generated_at", "")).replace("T", " ")[:16]
                action = "切换最新版本查看。" if value != next(iter(self._version_map), None) else "可选择「只补缺失」更新当前报告。"
                self._report_notice = f"当前显示 {stamp} 的报告，缺少评级字段；{action}"
            render_key = (self.shown.get("markdown_path"), self.shown.get("generated_at"), self._kind())
            if render_key != getattr(self, "_rendered_report_key", None):
                self.reader.show_report(self.shown)
                self._rendered_report_key = render_key
        else:
            self._rendered_report_key = None
            self.reader.show_message(f"{self.date_menu.get()}  ·  {self._view}暂无报告。\n\n通过右上角「报告操作」生成，或在「阅读」中选择历史日期。")

    def start(self, *, all_themes=False, codes=(), force=None, stock_kind="opportunity"):
        self._notice = ""
        try:
            context = self.context_provider(stock_kind != "fundamental" or not codes)
            codes = [stock_code(code) for code in codes if code]
            if not all_themes and not codes and self._view == "题材日报" and self.subject and self.subject.isdigit():
                context["pool_key"] = int(self.subject)
            if not all_themes and not codes and (self.stock_only or context.get("pool_key") is None):
                raise ValueError("请先选择题材或股票。")
            self.runner.start(task_factory(context, all_themes=all_themes, codes=codes, stock_kind=stock_kind),
                              label=("基本面检查与更新" if stock_kind == "fundamental" else "交易机会研究") if codes else "题材日报",
                              force=not getattr(self.app, "_report_only_missing", True) if force is None else force,
                              only_missing=getattr(self.app, "_report_only_missing", True) if force is None else False,
                              concurrency=1 if stock_kind == "fundamental" else getattr(self.app, "_report_concurrency", 500))
            self._version_pinned, self._preview_enabled = False, True
            self.model_key, self.pool_key = context["model_key"], context.get("pool_key")
            self.date_menu.set(datetime.now(CN_TZ).date().isoformat())
            self._view = ("基本面" if stock_kind == "fundamental" else "交易机会") if codes else "题材日报"
            if codes:
                self.stock_code = codes[0]
                self.subject = codes[0] if stock_kind == "fundamental" else f"{self.pool_key or 'stock'}:{codes[0]}"
            else:
                self.subject = str(self.pool_key) if self.pool_key is not None else None
            self.version_menu.set("暂无版本")
            self.refresh()
            self.status.configure(text=self.runner.state(summary=True)["message"])
        except Exception as exc:
            self._notice = str(exc)
            self.status.configure(text=self._notice)

    def _update_current(self):
        if self.stock_only or self._kind() != "theme":
            code = self.subject.rsplit(":", 1)[-1] if self.subject else self.stock_code
            if not code:
                self._notice = "请先从列表选择要研究的股票，或选择一份个股历史报告。"
                self.status.configure(text=self._notice)
                return
            self.start(codes=[code], stock_kind="fundamental" if self._kind() == "fundamental" else "opportunity",
                       force=False if self._kind() == "fundamental" else None)
        else:
            self.start()

    def _poll(self):
        self._poll_job = None
        callback = getattr(self, "on_archive_poll", None)
        if callback:
            callback()
        # 页面隐藏时保留阅读状态，不重复重绘长报告；生成队列独立继续运行。
        if not self.winfo_ismapped():
            self._poll_job = self.after(800, self._poll)
            return
        state = self.runner.state(summary=True)
        signature = (state.get("running"), state.get("completed"), state.get("failed"), state.get("skipped"), state.get("started_at"))
        if signature != self._last_state and (not state.get("running") or time.monotonic() >= getattr(self, "_next_archive_refresh", 0)):
            self._next_archive_refresh = time.monotonic() + 5
            self._last_state = signature
            if not state.get("running") or state.get("completed"):
                if not self._version_pinned:
                    self.version_menu.set("暂无版本")
                self.refresh()
        if not state.get("running") and "研报任务正在运行" in self._notice:
            self._notice = ""
        failure = next((item.get("error", "") for item in state.get("items", [])
                        if item.get("status") == "failed" and matches_view(item,
                        kind=self._kind(), subject=self.subject,
                        date=self.date_menu.get(), model_key=self._lookup_model())), "")
        notice = self._notice or (f"本次更新失败：{failure}；下方保留已存档报告。" if failure else self._report_notice)
        self.status.configure(text=notice or state.get("message", ""))
        if state.get("running") or notice:
            self.status.pack(fill="x", padx=16, pady=(0, 4), before=self.content)
        else:
            self.status.pack_forget()
        self._refresh_related()
        current = next((item for item in state.get("active", {}).values() if matches_view(item,
                        kind=self._kind(), subject=self.subject,
                        date=self.date_menu.get(), model_key=self._lookup_model())), None)
        if state.get("running") and (self._preview_enabled or self.shown is None) and current:
            self.reader.show_progress(current.get("partial", ""), current.get("message", ""))
        self._poll_job = self.after(800, self._poll)

    def _show_tasks(self):
        dialog = ctk.CTkToplevel(self)
        dialog.title("研究任务记录")
        dialog.geometry("720x520")
        box = ctk.CTkTextbox(dialog, wrap="word", font=(FONT_FAMILY, 14))
        box.pack(fill="both", expand=True, padx=18, pady=18)
        state = self.runner.state()
        names = {"done": "已保存", "skipped": "已复用", "failed": "失败", "running": "生成中", "pending": "待补齐"}
        text = state["message"] + "\n\n" + "\n\n".join(f"{names.get(i['status'], i['status'])} · {i['title']}" +
                    (f"\n{i['error']}" if i.get("error") else "") for i in state.get("items", []))
        box.insert("1.0", text)
        box.configure(state="disabled")

    def _copy(self):
        if self.shown:
            self.clipboard_clear()
            self.clipboard_append(self.shown["markdown"])

    def _export(self):
        if self.shown:
            title = self.shown["evidence"]["snapshot"].get("title", "研究报告")
            name = re.sub(r"[^\w\u4e00-\u9fff.-]", "_", title)
            target = filedialog.asksaveasfilename(parent=self, title="导出研究报告", defaultextension=".md",
                                                initialfile=f"{name}-{self.date_menu.get()}.md", filetypes=[("Markdown", "*.md")])
            if target:
                try:
                    Path(target).write_text(self.shown["markdown"], encoding="utf-8")
                except OSError as exc:
                    self._notice = f"导出失败：{exc}"
                    self.status.configure(text=self._notice)

    def destroy(self):
        if self._poll_job is not None:
            self.after_cancel(self._poll_job)
        super().destroy()


def open_stock_research(app, code, model_key, pool_key=None):
    dialog = ctk.CTkToplevel(app.root)
    dialog.title("Lushan · 个股研究")
    dialog.geometry("1180x880")
    dialog.minsize(620, 620)
    def context(freeze):
        return model_context(app, model_key, pool_key) if freeze else {"model_key": model_key, "pool_key": pool_key}
    panel = ResearchPanel(dialog, app, context, stock_only=True, initial_code=code)
    panel.pack(fill="both", expand=True)
    panel.start(codes=[code])
    return panel


def open_market_research(parent, app, model_key, stock_kind="opportunity"):
    """全市场独立研究：取模型完整股票集合，不继承筛选或来源题材。"""
    from Lushan.data.manager import DataManager
    from Lushan.app.live_detail import LiveDetailView
    from Lushan.ui.theme import current_chart_theme_key
    from Lushan.ui.dialogs import show_alert
    store = DataManager().store
    codes = list(store.stock_records(model_key))
    if not codes:
        show_alert(app.root, "无数据", "当前模型没有可研究的股票记录。", level="warn")
        return
    detail = LiveDetailView(parent, app, store=store, model_key=model_key,
        chart_theme_key=current_chart_theme_key(), initial_code=codes[0],
        filtered_stock_codes=codes, research_pool_key=None, back_label="上一级")
    detail.start_stock_reports(codes, stock_kind=stock_kind)
    return detail


class ThemeResearchMixin:
    def _build_report_panel(self, parent):
        self._research_panel = ResearchPanel(parent, self.app, self._research_context)
        self._research_panel.on_archive_poll = self._refresh_pool_grades
        self._research_panel.pack(fill="both", expand=True)

    def _research_context(self, freeze):
        live = getattr(self.app, "live_tab", None)
        key = live._record_key() if live else ""
        pool = self._selected_pool
        if pool is not None and not str(pool).isdigit():
            pool = None
        return model_context(self.app, key, pool) if freeze else {"model_key": key, "pool_key": pool, "pool_name": self._pool_name(pool) if pool is not None else "请选择题材"}

    def _refresh_report(self):
        try:
            if self._research_panel.winfo_exists():
                self._research_panel.refresh_context()
        except (AttributeError, tk.TclError):
            pass

    def _start_all_theme_reports(self):
        self._switch_view("report")
        self._research_panel.start(all_themes=True)

    def _start_stock_research(self, codes=None, force=None, stock_kind="opportunity"):
        codes = self._stock_table.selected_codes() if codes is None else list(codes)
        if codes:
            self._open_selected_stock_view(codes, "报告")
            detail = getattr(self, "_detail_view", None)
            if detail:
                detail.start_stock_reports(codes, force=force, stock_kind=stock_kind)
        else:
            self._switch_view("report")
            self._research_panel._notice = "请先在股票列表勾选要研究的股票，也支持 Ctrl / Shift 多选。"
            self._research_panel.status.configure(text=self._research_panel._notice)

    def _detail_stock_research(self, code):
        context = self._research_context(False)
        detail = getattr(self, "_detail_view", None)
        return open_stock_research(self.app, code, detail.model_key if detail else context["model_key"], context["pool_key"])
