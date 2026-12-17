"""Lushan 原生研报阅读器：章节卡片、目录、估值对照和可追溯引用。"""
from __future__ import annotations

import math
import re
import tkinter as tk
import webbrowser

import customtkinter as ctk

from Lushan.app.theme_pool.report_content import PARSER, inline_spans, sections, source_catalog, stock_rows, diagnostic_summary, diagnostic_tone
from Lushan.services.deepseek_report import safe_url
from Lushan.ui.hover_kline import StockHoverKline
from Lushan.ui.helpers import bind_wheel, wheel_units, daily_change_display
from Lushan.ui.theme import CTkColors as C, FONT_FAMILY, ThemedText, c

LINK = ("#176c9b", "#7cc9ef")
SIGNAL_COLORS = {"positive": ("#08776c", "#61dac3"), "risk": ("#b93847", "#ff8d9a"),
                 "attention": ("#946009", "#edc173")}
from Lushan.ui.grade_colors import GRADE_COLORS
NOTE = ("#fff8eb", "#29251e")
ACTION_COLORS = {"买入": C.DANGER, "卖出": C.SUCCESS, "ST强平": C.SUCCESS, "持股": C.WARN, "观望": C.MUTED}
ACTION_BG = {"买入": ("#fff0f0", "#3a252c"), "卖出": ("#e9f7f0", "#20382f"),
             "ST强平": ("#e9f7f0", "#20382f"), "持股": ("#fff6e6", "#3b3022")}


def label(parent, text, size=14, color=None, bold=False, **kwargs):
    return ctk.CTkLabel(parent, text=text, font=(FONT_FAMILY, size, "bold" if bold else "normal"),
                        text_color=color or C.TEXT, **kwargs)


class WrapLabel(ctk.CTkLabel):
    def __init__(self, parent, text, **kwargs):
        super().__init__(parent, text=text, width=1, anchor="w", justify="left",
                         font=(FONT_FAMILY, 14), wraplength=720, **kwargs)
        self._wrap_job = None
        self.bind("<Configure>", self._wrap)

    def _wrap(self, event):
        if self._wrap_job is not None:
            self.after_cancel(self._wrap_job)
        self._wrap_job = self.after(35, self._apply_wrap)

    def _apply_wrap(self):
        self._wrap_job = None
        width = max(30, round(self.winfo_width() / self._get_widget_scaling()) - 8)
        if self.cget("wraplength") != width:
            self.configure(wraplength=width)

    def destroy(self):
        if self._wrap_job is not None:
            self.after_cancel(self._wrap_job)
        super().destroy()


class RichBlock(ctk.CTkFrame):
    """可选中文字的自适应段落，段内加粗/链接；滚轮交给外层阅读器。"""
    def __init__(self, parent, tokens, *, scroll=None, open_source=None, bg_key="CARD_BG", size=16):
        super().__init__(parent, fg_color=getattr(C, bg_key), height=32, corner_radius=0)
        self.pack_propagate(False)
        self._fit_job = None
        self._width = 0
        self._open_source = open_source or (lambda _: None)
        px = -round(size * 1.3 * self._get_widget_scaling())
        self.text = ThemedText(self, bg_key=bg_key, wrap="word", width=1, height=1,
                               font=(FONT_FAMILY, px), padx=0, pady=0, spacing1=2, spacing2=7, spacing3=5,
                               cursor="xterm", takefocus=True, on_theme_change=self._restyle)
        self.text.pack(fill="both", expand=True)
        for name, style in (("bold", "bold"), ("italic", "italic"), ("bold_italic", "bold italic")):
            self.text.tag_configure(name, font=(FONT_FAMILY, px, style))
        self.text.tag_configure("code", font=("DejaVu Sans Mono", px + 1))
        self.text.tag_configure("citation", font=(FONT_FAMILY, px + 3))
        self.text.bind("<Configure>", self._on_size)
        self.text.bind("<Control-a>", self._select_all)
        if scroll is not None:
            def wheel(event, horizontal=False):
                if not horizontal:
                    scroll._parent_canvas.yview_scroll(wheel_units(event), "units")
                return "break"
            bind_wheel(self.text, wheel, add="")
        self.set_tokens(tokens)

    def _select_all(self, _):
        self.text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _restyle(self):
        self.text.tag_configure("link", foreground=c(LINK), underline=False)
        self.text.tag_configure("citation", foreground=c(LINK))
        self.text.tag_configure("code", background=c(C.CARD_ALT_BG))
        for tone, color in SIGNAL_COLORS.items():
            self.text.tag_configure(tone, foreground=c(color))

    def set_tokens(self, tokens):
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        for tag in self.text.tag_names():
            if tag.startswith("href_"):
                self.text.tag_delete(tag)
        for index, (text, style, href) in enumerate(inline_spans(tokens)):
            tags = [style]
            if href:
                tag = f"href_{index}"
                tags.extend(("link", tag))
                self.text.tag_bind(tag, "<Button-1>", lambda _, target=href: self._follow(target))
                self.text.tag_bind(tag, "<Enter>", lambda _: self.text.configure(cursor="hand2"))
                self.text.tag_bind(tag, "<Leave>", lambda _: self.text.configure(cursor="xterm"))
            self.text.insert("end", text, tags)
        self._restyle()
        plain = self.text.get("1.0", "end-1c")
        tone = diagnostic_tone(plain)
        if tone:
            self.text.tag_add(tone, "1.0", "end-1c")
            self.text.tag_raise("link")
            self.text.tag_raise("citation")
        self.text.configure(state="disabled")
        self._schedule_fit()

    def _follow(self, target):
        if target.startswith("source:"):
            self._open_source(target[7:])
        elif safe_url(target):
            webbrowser.open(target)

    def _on_size(self, event):
        if event.width != self._width:
            self._width = event.width
            self._schedule_fit()

    def _schedule_fit(self):
        if self._fit_job is None:
            self._fit_job = self.after_idle(self._fit)

    def _fit(self):
        self._fit_job = None
        if self.text.winfo_width() < 20:
            return
        pixels = self.text.tk.call(self.text._w, "count", "-update", "-ypixels", "1.0", "end")
        height = math.ceil(int(pixels) / self._get_widget_scaling()) + 4
        if self.cget("height") != height:
            self.configure(height=max(28, height))

    def destroy(self):
        if self._fit_job is not None:
            self.after_cancel(self._fit_job)
        super().destroy()


class ReportReader(ctk.CTkFrame):
    def __init__(self, parent):
        super().__init__(parent, fg_color=C.SHELL_BG, corner_radius=12)
        self._price_preview = StockHoverKline(self)
        self._identity = None
        self._related_rows = None
        self._related_status = ""
        self._related_callback = None
        self._related_host = None
        self.on_open_leader = None
        self._decision_card = None
        self._catalog = {}
        self._section_widgets = []
        self.chapter_names = []
        self._mode = "message"
        self._source_dialog = None
        self._source_category = None
        self._source_filter = "全部"
        self._source_query = ""
        self._source_limit = 30
        self._source_job = None
        self._scroll_job = None
        self._scroll_updates = {}
        self._aux_job = None
        self._render_job = None
        self._built_views = set()
        self._nav = tk.StringVar(self, value="研究报告")
        self._back = ctk.CTkButton(self, command=lambda: self.open_view("研究报告"),
                                   fg_color="transparent", hover_color=C.ROW_HOVER,
                                   text_color=LINK, height=28, anchor="w")
        self._body = ctk.CTkFrame(self, fg_color="transparent")
        self._body.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        self._body.grid_rowconfigure(0, weight=1)
        self._body.grid_columnconfigure(0, weight=1)
        self.article = ctk.CTkScrollableFrame(self._body, fg_color="transparent", corner_radius=0)
        self.article.grid(row=0, column=0, sticky="nsew")
        self.stocks = ctk.CTkScrollableFrame(self._body, fg_color="transparent", corner_radius=0)
        self.sources = ctk.CTkScrollableFrame(self._body, fg_color="transparent", corner_radius=0)
        for pane in (self.article, self.stocks, self.sources):
            pane._parent_canvas.configure(yscrollcommand=lambda first, last, p=pane: self._queue_scroll(p, first, last))

    @staticmethod
    def _clear(parent):
        for widget in parent.winfo_children():
            widget.destroy()

    def _card(self, parent, *, highlighted=False):
        card = ctk.CTkFrame(parent, fg_color=C.CARD_BG, corner_radius=12, border_width=1,
                            border_color=C.ACCENT_HOVER if highlighted else C.BORDER_SOFT)
        card.pack(fill="x", padx=6, pady=(6, 8))
        return card

    def _paragraph(self, parent, text=None, tokens=None, *, scroll=None, size=16, bg_key="CARD_BG", padx=20):
        if tokens is None:
            parsed = PARSER.parseInline(text or "")
            tokens = parsed[0].children if parsed else []
        block = RichBlock(parent, tokens, scroll=scroll or self.article, open_source=self._open_source,
                           size=size, bg_key=bg_key)
        block.pack(fill="x", padx=padx, pady=(4, 10))
        return block

    def _reset(self, identity, mode):
        if self._identity == identity:
            return False
        if self._render_job is not None:
            self.after_cancel(self._render_job)
            self._render_job = None
        self._identity, self._mode = identity, mode
        self._source_category = None
        self._decision_card = None
        if self._aux_job is not None:
            self.after_cancel(self._aux_job)
            self._aux_job = None
        if self._source_job is not None:
            self.after_cancel(self._source_job)
            self._source_job = None
        if hasattr(self, "_progress_bar") and self._progress_bar.winfo_exists():
            self._progress_bar.stop()
        self._built_views.clear()
        self._catalog = {}
        if self._source_dialog is not None and self._source_dialog.winfo_exists():
            self._source_dialog.destroy()
        self._source_dialog = None
        for widget in (self.article, self.stocks, self.sources):
            self._clear(widget)
        self._section_widgets, self.chapter_names = [], []
        self.open_view("研究报告")
        self.article._parent_canvas.yview_moveto(0)
        self._related_host = None
        self._render_related()
        return True

    def set_related_themes(self, rows, callback=None, status=""):
        if rows == self._related_rows and status == self._related_status:
            return
        self._related_rows, self._related_status, self._related_callback = rows, status, callback
        self._render_related()

    def _render_related(self):
        if self._related_host is not None and self._related_host.winfo_exists():
            self._related_host.destroy()
        self._related_host = None
        if self._related_rows is None:
            return
        before = self.article.winfo_children()
        host = self._related_host = self._card(self.article)
        if before:
            host.pack_configure(before=before[0])
        label(host, "关联题材 · 辅助判断", 15, C.TITLE, True).pack(anchor="w", padx=18, pady=(14, 4))
        if self._related_status:
            WrapLabel(host, self._related_status, text_color=C.MUTED).pack(fill="x", padx=18, pady=(0, 8))
        rows = self._related_rows
        for row in rows:
            card = ctk.CTkFrame(host, fg_color=C.CARD_ALT_BG, corner_radius=9)
            card.pack(fill="x", padx=12, pady=5)
            head = ctk.CTkFrame(card, fg_color="transparent")
            head.pack(fill="x", padx=12, pady=(8, 3))
            label(head, row['name'] + (" · 来源题材" if row['origin'] else ""), 15, bold=True).pack(side="left")
            label(head, "题材 " + row['grade'], 17, GRADE_COLORS.get(row['grade'], C.MUTED), True).pack(side="left", padx=12)
            ctk.CTkButton(head, text="查看题材报告 →", width=130, height=28, fg_color=C.CARD_BG,
                          text_color=C.TEXT, hover_color=C.ROW_HOVER,
                          command=lambda item=row: self._related_callback(item)).pack(side="right")
            dates = f"报告 {row['report_date'] or '尚未生成'} · 行情 {row['market_date'] or '未记录'} · {row['phase']}"
            label(card, dates, 11, C.MUTED).pack(anchor="w", padx=12)
            if row['advice']:
                WrapLabel(card, row['advice'], text_color=C.TEXT).pack(fill="x", padx=12, pady=3)
            self._render_related_leaders(card, row)

    def _bind_change(self, widget, stock, day, key, pattern=None):
        if not stock.get("code") or not day:
            return
        target = dict(code=stock["code"], name=stock.get("name") or "", day=day, key=key or "", daily=True)
        tag = None
        if pattern:
            tag = "stock_change"
            for match in re.finditer(pattern, widget.get("1.0", "end-1c")):
                widget.tag_add(tag, f"1.0+{match.start()}c", f"1.0+{match.end()}c")
            if not widget.tag_ranges(tag):
                return
            widget.tag_configure(tag, underline=True)
        self._price_preview.bind_value(widget, lambda: target, tag)

    def _render_related_leaders(self, parent, row):
        stocks = row.get('leader_cards', [])
        if not stocks:
            WrapLabel(parent, "报告尚未记录龙头状态", text_color=C.MUTED).pack(
                fill="x", padx=12, pady=(6, 12))
            return
        label(parent, "龙头快照 · 报告时点", 12, C.MUTED).pack(anchor="w", padx=12, pady=(8, 4))
        host = ctk.CTkFrame(parent, fg_color="transparent", height=1)
        host.pack(fill="x", padx=8, pady=(0, 10))
        cards = []
        for index, stock in enumerate(stocks):
            tile = ctk.CTkFrame(host, fg_color=C.CARD_BG, corner_radius=8, width=1)
            cards.append(tile)
            head = ctk.CTkFrame(tile, fg_color="transparent")
            head.pack(fill="x", padx=10, pady=(6, 0))
            label(head, f"{index + 1}  {stock['name']}", 14, bold=True).pack(side="left")
            change = stock['change_pct']
            text, color = daily_change_display(change / 100 if change is not None else None)
            change_label = label(head, text, 15, color, True)
            change_label.pack(side="right", padx=(6, 0))
            if change is not None:
                self._bind_change(change_label, stock, stock.get("market_date") or row.get("market_date"),
                                  stock.get("model_key"))
            rank = stock['rank']
            rank_text = f"全市场 {rank:g} 名" if rank is not None and math.isfinite(rank) else '名次未记录'
            label(tile, f"{stock['code'] or '代码未记录'}  ·  {rank_text}", 11, C.MUTED).pack(anchor="w", padx=10)
            state = stock['state']
            if stock.get('boards'):
                state += f" · {stock['boards']}板"
            color = {0: C.DANGER, 1: C.SUCCESS, 2: C.WARN}.get(stock['channel'], C.MUTED)
            foot = ctk.CTkFrame(tile, fg_color="transparent")
            foot.pack(fill="x", padx=10, pady=(0, 5))
            label(foot, state, 11, color).pack(side="left")
            if self.on_open_leader is not None and stock.get('code'):
                label(foot, "详情 ↗", 11, LINK).pack(side="right")
                def bind_click(widget, item=stock):
                    widget.configure(cursor="hand2")
                    widget.bind('<Button-1>', lambda event, selected=item: self.on_open_leader(row, selected['code']))
                    for child in widget.winfo_children():
                        if isinstance(child, (ctk.CTkFrame, ctk.CTkLabel)):
                            bind_click(child, item)
                bind_click(tile)

        layout = [None]
        def arrange(event):
            columns = min(len(cards), max(1, int(event.width / self._get_widget_scaling()) // 240))
            if columns == layout[0]:
                return
            layout[0] = columns
            for col in range(len(cards)):
                host.grid_columnconfigure(col, weight=1 if col < columns else 0, uniform='leaders' if col < columns else '')
            for index, tile in enumerate(cards):
                tile.grid(row=index // columns, column=index % columns, sticky="nsew", padx=4, pady=4)
        host.bind('<Configure>', arrange)

    def show_message(self, text):
        if not self._reset(("message", text), "message"):
            return
        card = self._card(self.article)
        label(card, "暂无研究报告", 21, bold=True).pack(anchor="w", padx=24, pady=(22, 6))
        WrapLabel(card, text, text_color=C.MUTED).pack(fill="x", padx=24, pady=(0,24))

    def show_progress(self, text, status):
        if self._mode != "progress":
            self._reset(("progress",), "progress")
            card = self._card(self.article, highlighted=True)
            label(card, "正在生成研究报告", 22, bold=True).pack(anchor="w", padx=22, pady=(20, 4))
            self._progress_label = WrapLabel(card, "", text_color=C.MUTED)
            self._progress_label.pack(fill="x", padx=22, pady=(0, 12))
            self._progress_bar = ctk.CTkProgressBar(card, height=4, mode="indeterminate",
                                                   progress_color=C.ACCENT_HOVER, fg_color=C.BORDER_SOFT)
            self._progress_bar.pack(fill="x", padx=22, pady=(0, 18))
            self._progress_bar.start()
            preview = self._card(self.article)
            label(preview, "正文预览", 12, C.MUTED).pack(anchor="w", padx=20, pady=(14, 0))
            self._preview = self._paragraph(preview, "正在汇总资料…")
        self._progress_label.configure(text=status)
        # 流式期间保持同一控件和阅读位置；结束后再构建完整章节与表格。
        if text:
            children = []
            for token in PARSER.parse(text):
                if token.type == "inline":
                    children.extend(token.children or [])
                    from markdown_it.token import Token
                    children.extend([Token("hardbreak", "", 0), Token("hardbreak", "", 0)])
            self._preview.set_tokens(children)

    def show_report(self, report):
        identity = ("report", report.get("snapshot_key"), report.get("generated_at"), report.get("markdown_path"), report.get("body"))
        if not self._reset(identity, "report"):
            return
        self._report = report
        self._catalog = {source["id"]: source for source in source_catalog(report)}
        evidence = report.get("evidence") or {}
        snapshot = evidence.get("snapshot") or {}
        self._diagnostic(report)
        if report.get("rule_result"):
            self._risk_alert(report["rule_result"], compact=any(e.get("cap") for e in report["rule_result"].get("risk_watchlist", [])) and bool(evidence.get("impact",{}).get("risk")))
            self._rule_overview(report["rule_result"])
        signals = evidence.get("event_summary", {})
        if signals.get("highlights"):
            card = self._card(self.article)
            label(card, f"事件线索   ·   {signals['classified']} 条已分析    {signals['signals']} 条重点",
                  16, C.TITLE, True).pack(anchor="w", padx=20, pady=(14, 6))
            for signal in signals["highlights"][:4]:
                tone = signal["tone"]
                color = {"偏正面": SIGNAL_COLORS["positive"], "偏负面": SIGNAL_COLORS["risk"]}.get(tone, C.MUTED)
                key = signal["source_id"]
                line = f"{signal['date'][5:]}   {signal.get('band','')}  {signal['kind']}  {signal['confidence']:.0%}   ·   {tone}     {signal['headline']}"
                link = WrapLabel(card, line, text_color=color, cursor="hand2")
                link.bind("<Button-1>", lambda _, k=key: self._open_source(k))
                link.pack(fill="x", padx=20, pady=2)
            engine = "本地双模型" if signals.get("version", "").endswith("-fusion") else "本地轻量模型"
            label(card, engine + "分类置信度 · 点击查看出处，方向需结合主体核实", 12, C.MUTED).pack(
                anchor="w", padx=20, pady=(4, 12))
        self._data_notes(report, snapshot, evidence)
        self._render_related()
        label(self.article, "详细分析 · 论据与推演", 16, C.TITLE, True).pack(anchor="w", padx=22, pady=(18, 4))
        chapters = sections(report.get("body") or report.get("markdown") or "")
        if report.get("engine") == "rules":
            chapters = [section for section in chapters if section.title not in ("综合判断与基本面体检", "六类评分总览", "完整评级规则与本次判定过程")]
        self.chapter_names = ["评级与核心结论"]
        def build_chapters():
            for index, section in enumerate(chapters):
                card = self._card(self.article)
                self._section_widgets.append(card)
                head = ctk.CTkFrame(card, fg_color="transparent")
                head.pack(fill="x", padx=20, pady=(20, 8))
                label(head, f"{index + 1:02d}", 13, C.ACCENT_TEXT, True, width=28).pack(side="left", padx=(0, 10))
                title = WrapLabel(head, section.title, text_color=C.TITLE)
                title.configure(font=(FONT_FAMILY, 22, "bold"))
                title.pack(side="left", fill="x", expand=True)
                if section.subtitle:
                    subtitle = WrapLabel(card, section.subtitle, text_color=C.MUTED)
                    subtitle.configure(font=(FONT_FAMILY, 12))
                    subtitle.pack(fill="x", padx=20, pady=(0, 10))
                self._render_blocks(card, section.tokens)
                label(card, "", 2, height=2).pack()
                self.chapter_names.append(f"{index+1:02d}  {section.title[:16]}")
                yield

        pending = build_chapters()
        def render_next():
            self._render_job = None
            if self._identity != identity:
                return
            try:
                next(pending)
            except StopIteration:
                return
            self._render_job = self.after(1, render_next)
        self._render_job = self.after(1, render_next)

    def _diagnostic(self, report):
        from Lushan.data.report_grades import SCALE, RISK, CATALYST, GRADES
        summary = diagnostic_summary(report.get("body") or report.get("markdown") or "")
        evidence = report.get("evidence", {})
        snapshot = evidence.get("snapshot", {})
        result = report.get("rule_result") or {}
        grade = result.get("grade") or summary["grade"]
        current = report.get("rating_scale") == SCALE
        color = GRADE_COLORS.get(grade, C.MUTED)
        card = self._card(self.article)
        self._decision_card = card
        meta = ctk.CTkFrame(card, fg_color="transparent")
        meta.pack(fill="x", padx=22, pady=(14, 6))
        title = snapshot.get("title") or snapshot.get("pool_name") or "研究报告"
        stamp = str(report.get("generated_at","")).replace("T"," ")[:16]
        label(meta, stamp + ("" if current else "   ·   旧版评级"), 12, C.MUTED).pack(side="right")
        name = WrapLabel(meta, title, text_color=C.TITLE)
        name.configure(font=(FONT_FAMILY, 18, "bold"))
        name.pack(side="left", fill="x", expand=True)
        top = ctk.CTkFrame(card, fg_color="transparent")
        top.pack(fill="x", padx=22, pady=(2, 9))
        grade_box = ctk.CTkFrame(top, corner_radius=12, fg_color=C.CARD_ALT_BG)
        grade_box.pack(side="left", padx=(0,18))
        label(grade_box, grade, 46 if len(grade)==1 else 21, color, True, width=88, height=56).pack(pady=(4,0))
        kind = {"fundamental":"基本面", "opportunity":"交易机会", "theme":"题材", "stock":"历史综合"}.get(snapshot.get("report_kind"), "综合")
        label(grade_box, kind+"评级", 12, C.MUTED, height=20).pack(pady=(0,8))
        info = ctk.CTkFrame(top, fg_color="transparent")
        info.pack(side="left", fill="x", expand=True)
        metrics = []
        if result:
            if result["score"] is not None:
                metrics.append(f"{'暂定' if result['provisional'] else '综合'} {result['score']:.1f} 分")
                if result.get("raw_grade") and result["raw_grade"]!=grade:
                    metrics.append(f"原始 {result['raw_grade']}  →  最终 {grade}")
            metrics.append(f"覆盖 {result['coverage']}%")
            metrics.append("可信度"+result.get("confidence","待核"))
        if report.get("grade_trend"):
            metrics.append(report["grade_trend"])
        if metrics:
            WrapLabel(info,"    ·    ".join(metrics), text_color=C.MUTED).pack(fill="x")
        advice = result.get("opinion") or summary.get("关注建议") or "请核对报告正文与资料覆盖"
        if result:
            advice = advice.split("另有")[0]
            if current and any(e.get("cap") for e in result.get("risk_watchlist", [])):
                advice = "重大事件限制评级，先核实后续进展。"
        lead = WrapLabel(info, advice, text_color=C.TITLE)
        lead.configure(font=(FONT_FAMILY, 18, "bold"))
        lead.pack(fill="x", pady=(2,4))
        if result:
            caps = result.get("caps",[])
            if caps:
                cap = max(caps,key=lambda item: GRADES.index(item["grade"]))
                if cap["grade"] == grade:
                    reason = f"评级上限 {grade}   ·   {cap['reason']}"
                    event = next((e for e in result.get("risk_watchlist",[]) if e.get("source_id")==cap.get("source")),None)
                    if current and event:
                        reason = f"评级上限 {grade}   ·   {event['status']}"
                    if "未满足A门槛" in reason and current:
                        limits = {"growth":50, "safety":60}
                        reason = "A 档门槛    " + ("综合分需达 80 分   ·   " if (result.get("score") or 0)<80 else "") + "  ·  ".join(
                            f"{c['name']} {c['score']:.1f} 分，门槛 {limits[c['key']]} 分"
                            for c in result["categories"] if c["key"] in limits and c["score"] is not None
                            and c["score"] < limits[c["key"]])
                    WrapLabel(card, reason, text_color=SIGNAL_COLORS["risk"]).pack(fill="x",padx=22,pady=(0,6))
        elif summary.get("评级依据"):
            self._paragraph(card, summary["评级依据"], size=15, padx=22)
        impact = evidence.get("impact") or result.get("impact", {})
        grid = ctk.CTkFrame(card, fg_color="transparent", height=1)
        grid.pack(fill="x", padx=16, pady=(0, 6))
        tiles = []
        for field, tone, key, prefix, scale in (("重点风险","risk","risk","R",RISK),
                                                   ("积极信号","positive","catalyst","P",CATALYST)):
            item = impact.get(key)
            detail = summary.get(field)
            if not detail and not item:
                continue
            tile = ctk.CTkFrame(grid, fg_color=C.CARD_ALT_BG, corner_radius=9)
            tiles.append(tile)
            level = item["level"] if item else None
            heading = (f"{prefix}{level}   {scale[level]}" if level else "")
            if result and not level:
                field = "主要短板" if key == "risk" else "主要支撑"
                detail = result.get("weakness" if key == "risk" else "strength") or detail
            label(tile, f"{field}     {heading}", 15, SIGNAL_COLORS[tone], True).pack(anchor="w", padx=14, pady=(9,2))
            if item and level:
                text = item["reason"]
                source_id = item.get("source_id")
                if source_id in self._catalog:
                    text += f"  [出处](source:{source_id})"
            else:
                text = detail or item["reason"]
                if not result and len(text) > 110:
                    text = text[:108]+"…"

            if not result and item and level and detail:
                text += "  ·  " + detail[:86] + ("…" if len(detail)>86 else "")
            if result:
                block = WrapLabel(tile, text.split("  [出处]")[0], text_color=C.TEXT)
                block.configure(font=(FONT_FAMILY,15))
                block.pack(fill="x",padx=14,pady=(0,10))
                if item and item.get("source_id") in self._catalog:
                    link=label(tile, "查阅依据  ↗",12,LINK,cursor="hand2")
                    link.pack(anchor="w",padx=14,pady=(0,6))
                    link.bind("<Button-1>",lambda _, key=item["source_id"]: self._open_source(key))
            else:
                self._paragraph(tile,text,size=14,bg_key="CARD_ALT_BG",padx=14)
        layout = [None]
        def arrange(event):
            columns = 2 if event.width / self._get_widget_scaling() >= 720 else 1
            if layout[0] == columns:
                return
            layout[0] = columns
            grid.grid_columnconfigure(0, weight=1, uniform='signals')
            grid.grid_columnconfigure(1, weight=1 if columns == 2 else 0, uniform='signals' if columns == 2 else '')
            for index, tile in enumerate(tiles):
                tile.grid(row=index // columns, column=index % columns, sticky="nsew", padx=4, pady=4)
        grid.bind('<Configure>', arrange)
        if not tiles:
            grid.pack_forget()
        if current:
            from Lushan.data.report_grades import grade_text
            text = "本地事件    " + grade_text(impact) + "    ·    强度 0–4 级"
            foot = WrapLabel(card, text, text_color=C.MUTED)
            foot.configure(font=(FONT_FAMILY,13))
            foot.pack(fill="x",padx=22,pady=(0,9))
            if result and result.get("follow_up"):
                follow=WrapLabel(card, "下次核验    " + result["follow_up"][0], text_color=C.ACCENT_TEXT)
                follow.pack(fill="x",padx=22,pady=(0,10))

    def _risk_alert(self, result, compact=False):
        watchlist = result.get("risk_watchlist", [])
        events = [e for e in watchlist if e.get("cap")] or [e for e in watchlist if e.get("priority") == 1]
        if not events:
            return
        color = SIGNAL_COLORS["risk"]
        card = self._card(self.article)
        label(card, "重大事件  /  潜在影响" if compact else "重大风险 · 优先阅读",
              17, color, True).pack(anchor="w", padx=20, pady=(14, 4))
        for index,event in enumerate(events[:2]):
            if not compact or index:
                title = WrapLabel(card, event["title"], text_color=color)
                title.configure(font=(FONT_FAMILY, 16, "bold"))
                title.pack(fill="x", padx=20, pady=(4, 6))
                status = event["status"] + (f'  ·  评级上限 {event["cap"]}' if event.get("cap") else "  ·  尚未自动扣分")
                WrapLabel(card, status, text_color=C.TEXT).pack(fill="x", padx=20, pady=(0, 6))
            self._paragraph(card, event.get("impact") or event["details"], size=15)
            if event.get("reviewed_on"):
                WrapLabel(card, "核验于 " + event["reviewed_on"] + (" · 已超过7天，须重新核验最新进展" if event.get("review_overdue") else " · 指控不等于定罪"),
                          text_color=C.MUTED).pack(fill="x", padx=20, pady=(0, 6))
            sources = event.get("sources") or [{"id": ref, "kind": ref} for ref in event.get("references", [event["source_id"]])[:4]]
            self._paragraph(card, " · ".join(f'[{s["kind"]}](source:{s["id"]})' for s in sources), size=14)
        if len(events) > 2:
            WrapLabel(card, f'另有 {len(events)-2} 条风险线索，见下方「重大事项与风险核验」。', text_color=C.MUTED).pack(fill="x", padx=20, pady=(0, 12))

    def _rule_overview(self, result):
        card = self._card(self.article)
        head = ctk.CTkFrame(card, fg_color="transparent")
        head.pack(fill="x",padx=20,pady=(12,6))
        label(head,"六项体检",18,C.TITLE,True).pack(side="left")
        label(head,"点击指标查看资料",12,C.MUTED).pack(side="left",padx=12)
        if result.get("rating_policy"):
            link = label(head, "评分依据  ↗", 13, LINK, cursor="hand2")
            link.pack(side="right")
            link.bind("<Button-1>", lambda _: self._show_rating_policy(result))
        host = ctk.CTkFrame(card, fg_color="transparent")
        host.pack(fill="x", padx=12, pady=(0, 12))
        tiles = []
        for category in result["categories"]:
            tile = ctk.CTkFrame(host, fg_color=C.CARD_ALT_BG, corner_radius=9)
            tiles.append(tile)
            line = ctk.CTkFrame(tile, fg_color="transparent")
            line.pack(fill="x", padx=14, pady=(10,3))
            color = GRADE_COLORS.get(category["grade"], C.MUTED)
            value = "—" if category["score"] is None else f'{category["score"]:.1f}'
            label(line,value,21,color,True).pack(side="right")
            label(line,category["name"],15,bold=True).pack(side="left")
            bar = ctk.CTkProgressBar(tile, height=5, progress_color=color, fg_color=C.BORDER_SOFT)
            bar.pack(fill="x",padx=14,pady=(4,3))
            bar.set((category["score"] or 0)/100)
            label(tile, f'权重 {category["weight"]}%   ·   覆盖 {category["coverage"]}%   ·   {len(category["materials"])} 条',
                  12, C.MUTED).pack(anchor="w", padx=14, pady=(0,6))
            for widget in [tile,*tile.winfo_children(),*line.winfo_children()]:
                widget.configure(cursor="hand2")
                widget.bind("<Button-1>", lambda _, key=category["key"]: self._open_rule_sources(key))
        layout = [None]
        def arrange(event):
            width = event.width / self._get_widget_scaling()
            columns = 3 if width >= 850 else 2 if width >= 540 else 1
            if layout[0] == columns:
                return
            layout[0] = columns
            for i in range(3):
                host.grid_columnconfigure(i, weight=1 if i < columns else 0, uniform="rule" if i < columns else "")
            for i, tile in enumerate(tiles):
                tile.grid(row=i // columns, column=i % columns, sticky="nsew", padx=4, pady=4)
        host.bind("<Configure>", arrange)


    def _show_rating_policy(self, result):
        if self._source_dialog is not None and self._source_dialog.winfo_exists():
            self._source_dialog.destroy()
        dialog = self._source_dialog = ctk.CTkToplevel(self)
        dialog.title("详细评级规则 · " + result["version"])
        dialog.geometry("940x780")
        dialog.minsize(560, 420)
        dialog.transient(self.winfo_toplevel())
        label(dialog, "评分规则、经济含义与本次评级过程", 21, C.TITLE, True).pack(padx=20, pady=16)
        box = ctk.CTkTextbox(dialog, wrap="word", font=(FONT_FAMILY, 16), fg_color=C.CARD_BG)
        box.pack(fill="both", expand=True, padx=18, pady=(0, 18))
        box.insert("1.0", result["rating_policy"])
        box.configure(state="disabled")

    def _open_rule_sources(self, category):
        self._source_category = category
        self._source_filter, self._source_query, self._source_limit = "全部", "", 30
        self._nav.set("资料来源")
        self._switch("资料来源")
        if "资料来源" in self._built_views:
            self._source_tabs.set("全部")
            self._search.delete(0, "end")
            self._category_menu.set(self._category_labels.get(category, "全部分类"))
            self._render_sources()

    def _data_notes(self, report, snapshot, evidence):
        card = self._card(self.article)
        kind = snapshot.get("report_kind")
        meta = f"题材池 {snapshot.get('pool_date') or '日期缺失'}    /    模型信号 {snapshot.get('model_date') or '日期缺失'}"
        if snapshot.get("model_mode"):
            meta += " · " + snapshot["model_mode"]
        if snapshot.get("model_intraday_1430"):
            meta += " · 14:30 快照"
        if kind == "theme":
            meta += "    /    特征波 " + str(snapshot.get("pool_summary", {}).get("wave_date") or "缺失")
        if kind == "fundamental":
            meta = ("六类规则体检 · 无大模型费用 · " + report.get("rule_version", "") if report.get("engine") == "rules" else "历史模型基本面报告") + " · 财报与公告日期详见正文"
        metadata = WrapLabel(card, meta, text_color=C.MUTED)
        metadata.configure(font=(FONT_FAMILY, 12))
        metadata.pack(fill="x", padx=22, pady=(10, 10))
        warnings = evidence.get("warnings") or []
        if warnings:
            note = ctk.CTkFrame(card, fg_color=NOTE, corner_radius=8)
            note.pack(fill="x", padx=20, pady=(0, 18))
            details = ctk.CTkFrame(note, fg_color="transparent")
            for warning in warnings:
                WrapLabel(details, "• " + warning, text_color=C.TEXT).pack(fill="x", padx=12, pady=4)
            def toggle():
                if details.winfo_manager():
                    details.pack_forget()
                    button.configure(text=f"＋  数据时点与缺口 · {len(warnings)} 项")
                else:
                    details.pack(fill="x", pady=(0, 10))
                    button.configure(text=f"－  数据时点与缺口 · {len(warnings)} 项")
            button = ctk.CTkButton(note, text=f"＋  数据时点与缺口 · {len(warnings)} 项", anchor="w", height=34,
                                   font=(FONT_FAMILY, 12), text_color=C.WARN, fg_color="transparent", hover_color=NOTE, command=toggle)
            button.pack(fill="x", padx=4, pady=2)
            # 摘要始终可见，不把数据过期隐藏在折叠区。
            WrapLabel(note, warnings[0], text_color=C.MUTED).pack(fill="x", padx=12, pady=(0, 9))

    def _render_blocks(self, parent, tokens):
        i, depth, ordinal = 0, 0, []
        pending, pending_style = [], None
        def flush():
            nonlocal pending
            if pending:
                self._paragraph(parent, tokens=pending, padx=pending_style[0])
                pending = []
        while i < len(tokens):
            token = tokens[i]
            if token.type == "heading_open":
                flush()
                title = tokens[i + 1].content
                frame = ctk.CTkFrame(parent, fg_color=C.CARD_ALT_BG, corner_radius=7)
                frame.pack(fill="x", padx=20, pady=(14, 8))
                WrapLabel(frame, title, text_color=C.TEXT).pack(fill="x", padx=12, pady=8)
                i += 3
                continue
            if token.type in ("bullet_list_open", "ordered_list_open"):
                depth += 1
                ordinal.append(int(token.attrGet("start") or 1) if token.type == "ordered_list_open" else None)
            elif token.type in ("bullet_list_close", "ordered_list_close"):
                depth -= 1
                ordinal.pop()
            elif token.type == "inline":
                children = list(token.children or [])
                if depth and i >= 2 and tokens[i - 2].type == "list_item_open":
                    from markdown_it.token import Token
                    prefix = Token("text", "", 0)
                    prefix.content = f"{ordinal[-1]}.  " if ordinal[-1] is not None else "•  "
                    if ordinal[-1] is not None:
                        ordinal[-1] += 1
                    children.insert(0, prefix)
                style = (20 + max(0, depth - 1) * 12, diagnostic_tone(token.content))
                if pending and style != pending_style:
                    flush()
                if pending:
                    from markdown_it.token import Token
                    pending.extend([Token("hardbreak", "br", 0), Token("hardbreak", "br", 0)])
                pending_style = style
                pending.extend(children)
            elif token.type == "table_open":
                flush()
                rows, row = [], []
                i += 1
                while i < len(tokens) and tokens[i].type != "table_close":
                    if tokens[i].type == "tr_open":
                        row = []
                    elif tokens[i].type == "inline":
                        row.append(tokens[i].children or [])
                    elif tokens[i].type == "tr_close":
                        rows.append(row)
                    i += 1
                self._table(parent, rows)
            elif token.type in ("fence", "code_block"):
                flush()
                self._paragraph(parent, token.content, size=13)
            i += 1
        flush()

    def _table(self, parent, rows):
        if not rows:
            return
        table = ctk.CTkFrame(parent, fg_color=C.BORDER_SOFT, corner_radius=8)
        table.pack(fill="x", padx=20, pady=(6, 16))
        cols = max(map(len, rows))
        for col in range(cols):
            table.grid_columnconfigure(col, weight=1, uniform="table")
        snapshot = (self._report.get("evidence") or {}).get("snapshot") or {}
        stocks = snapshot.get("stocks") or []
        headers = ["".join(t.content for t in cell) for cell in rows[0]]
        date_col = next((i for i, title in enumerate(headers) if title.strip() in ("行情日期", "交易日", "日期")), None)
        changes = {i for i, title in enumerate(headers) if re.search(r"涨幅|涨跌幅|日涨跌", title)}
        for r, row in enumerate(rows):
            stock = None
            if r and changes:
                cells = ["".join(t.content for t in cell) for cell in row]
                matches = [s for s in stocks if any(
                    (s.get("code") and s["code"] in cell) or (s.get("name") and s["name"] == cell)
                    for cell in cells)]
                if len(matches) == 1:
                    stock = matches[0]
            for col in range(cols):
                bg = "CARD_ALT_BG" if r == 0 or r % 2 == 0 else "CARD_BG"
                cell = ctk.CTkFrame(table, fg_color=getattr(C, bg), corner_radius=0)
                cell.grid(row=r, column=col, sticky="nsew", padx=1, pady=1)
                block = RichBlock(cell, row[col] if col < len(row) else [], scroll=self.article,
                                   open_source=self._open_source, bg_key=bg, size=13)
                block.pack(fill="x", padx=8, pady=8)
                if stock and col in changes:
                    day = (stock.get("market") or {}).get("date")
                    if date_col is not None and date_col < len(cells):
                        explicit = re.search(r"\d{4}-?\d{2}-?\d{2}", cells[date_col])
                        if explicit:
                            day = explicit.group()
                    self._bind_change(block.text, stock, day,
                                      snapshot.get("model_key"), r"[+-]?\d+(?:\.\d+)?%?")
                if r == 0:
                    block.text.configure(font=(FONT_FAMILY, -round(13 * 1.3 * self._get_widget_scaling()), "bold"))

    def _build_stocks(self, report):
        card = self._card(self.stocks)
        snapshot = (report.get("evidence") or {}).get("snapshot") or {}
        is_theme = snapshot.get("report_kind") == "theme"
        is_basic = snapshot.get("report_kind") == "fundamental"
        title = "公司估值快照" if is_basic else ("池内量价与策略状态" if is_theme else "估值、量价与模型信号")
        label(card, title, 22, bold=True).pack(anchor="w", padx=20, pady=(20, 6))
        self._paragraph(card, "估值为生成时的本地快照，财报与公告的时点详见正文。" if is_basic else "所有数字均为生成时的本地快照。彩色标签是本地模型的原始动作，综合判断见研究报告。", scroll=self.stocks, size=13)
        self._paragraph(card, "公司基本面档案 · 跨模型共享" if snapshot.get("report_kind") == "fundamental" else f"**本地模型**  {snapshot.get('model_key') or '未选择'}", scroll=self.stocks, size=12)
        def fmt(value, suffix="", scale=1):
            return "—" if value is None else f"{value * scale:.2f}{suffix}"
        if snapshot.get("report_kind") in ("stock", "opportunity"):
            market = snapshot["stocks"][0].get("market") or {}
            quote = self._paragraph(card, f"**行情 {market.get('date') or '缺失'}**  日涨跌 {fmt(market.get('day_change_pct'), '%')}  ·  "
                            f"5日涨跌 {fmt(market.get('return_5d_pct'), '%')}  ·  换手 {fmt(market.get('turnover_pct'), '%')}  ·  "
                            f"成交额 {fmt(market.get('amount_cny'), '亿元', 1e-8)}  ·  较此前5日均额 {fmt(market.get('amount_vs_previous_5d'), '倍')}",
                            scroll=self.stocks, size=13)
            self._bind_change(quote.text, snapshot["stocks"][0], market.get("date"), snapshot.get("model_key"),
                              r"(?:日涨跌|5日涨跌)\s*[+-]?\d+(?:\.\d+)?%")
        headers = ["股票", "涨跌 / 换手", "成交额(亿)", "行情日期", "模型信号", "信号日期"] if is_theme else ["股票", "PE", "PE-TTM", "估值日期", "模型信号", "信号日期"]
        table = ctk.CTkFrame(card, fg_color=C.BORDER_SOFT, corner_radius=8)
        table.pack(fill="x", padx=16, pady=(10, 16))
        for col in range(4 if is_basic else 6):
            table.grid_columnconfigure(col, weight=2 if col == 0 else 1, uniform="stocks")
            label(table, headers[col], 12, C.MUTED, anchor="w" if col == 0 else "center").grid(row=0, column=col, sticky="ew", padx=8, pady=10)
        rows, raw_by_code = stock_rows(report), {s["code"]: s for s in snapshot.get("stocks", [])}
        shown = 0
        def more_rows():
            nonlocal shown
            end = min(shown + 40, len(rows))
            for index in range(shown + 1, end + 1):
                stock = rows[index - 1]
                values = [f"{stock['name']}\n{stock['code']}", stock["pe"], stock["pe_ttm"],
                          stock["valuation_date"], stock["action"], stock["signal_date"]]
                if is_theme:
                    market = raw_by_code[stock["code"]].get("market") or {}
                    values[1:4] = [fmt(market.get("day_change_pct"), "%") + " / " + fmt(market.get("turnover_pct"), "%"),
                                   fmt(market.get("amount_cny"), scale=1e-8), market.get("date") or "—"]
                for col, value in enumerate(values[:4] if is_basic else values):
                    cell = ctk.CTkFrame(table, fg_color=C.CARD_BG if index % 2 else C.CARD_ALT_BG, corner_radius=0)
                    cell.grid(row=index, column=col, sticky="nsew", padx=0, pady=(0, 1))
                    if col == 4:
                        label(cell, value, 12, ACTION_COLORS.get(value, C.MUTED), True, width=58, height=28,
                               fg_color=ACTION_BG.get(value, C.CARD_ALT_BG), corner_radius=8).pack(expand=True, pady=12)
                        continue
                    text = WrapLabel(cell, value, text_color=C.TEXT)
                    text.configure(font=(FONT_FAMILY, 13, "bold" if col == 0 else "normal"), anchor="w" if col == 0 else "center",
                                   justify="left" if col == 0 else "center")
                    text.pack(fill="both", expand=True, padx=8, pady=12)
                    if is_theme and col == 1 and market.get("day_change_pct") is not None:
                        self._bind_change(text, stock, market.get("date"), snapshot.get("model_key"))
            shown = end
            more.configure(text=f"继续显示 · 已显示 {shown}/{len(rows)} 只", state="normal" if shown < len(rows) else "disabled")
        more = ctk.CTkButton(card, text="继续显示", command=more_rows, fg_color=C.CARD_ALT_BG, text_color=C.TEXT)
        if len(rows) > 40:
            more.pack(pady=(0, 10))
        more_rows()
        self._paragraph(card, "— 表示数据缺失。成交额不是资金净流入；策略概率不等于盈利概率。" if is_theme else
                        "— 表示数据缺失；空值或非正 PE 不代表低估。策略概率不等于盈利概率。", scroll=self.stocks, size=12)

    def _build_sources(self):
        head = self._card(self.sources)
        label(head, "资料来源", 22, bold=True).pack(anchor="w", padx=20, pady=(20, 6))
        self._paragraph(head, "正文引用可直接打开对应证据。这里保留资料日期、新闻摘录与公告正文，便于复核。", scroll=self.sources, size=13)
        filters = ctk.CTkSegmentedButton(head, values=["全部", "结构化数据", "联网资料", "本地新闻", "公司公告"],
                                         font=(FONT_FAMILY, 12), command=self._filter_sources,
                                         fg_color=C.CARD_BG, unselected_color=C.CARD_BG,
                                         unselected_hover_color=C.ROW_HOVER,
                                         selected_color=C.CARD_ALT_BG, selected_hover_color=C.ROW_HOVER,
                                         text_color=C.TEXT)
        filters.pack(fill="x", padx=20, pady=(0, 10))
        self._source_tabs = filters
        filters.set("全部")
        if self._report.get("rule_result"):
            self._category_labels = {cat["key"]: cat["name"] for cat in self._report["rule_result"]["categories"]}
            def category_changed(value):
                self._source_category = next((key for key, name in self._category_labels.items() if name == value), None)
                self._source_limit = 30
                self._render_sources()
            self._category_menu = ctk.CTkOptionMenu(head, values=["全部分类", *self._category_labels.values()],
                                                   command=category_changed, fg_color=C.CARD_ALT_BG,
                                                   button_color=C.CARD_ALT_BG, text_color=C.TEXT)
            self._category_menu.pack(fill="x", padx=20, pady=(0, 10))
            self._category_menu.set(self._category_labels.get(self._source_category, "全部分类"))
        self._search = ctk.CTkEntry(head, placeholder_text="搜索标题、公司或引用编号", height=34)
        self._search.pack(fill="x", padx=20, pady=(0, 16))
        self._search.bind("<KeyRelease>", self._search_sources)
        self._source_list = ctk.CTkFrame(self.sources, fg_color="transparent")
        self._source_list.pack(fill="x")
        self._source_filter, self._source_query, self._source_limit = "全部", "", 30
        self._render_sources()

    def _filter_sources(self, value):
        self._source_filter, self._source_limit = value, 30
        self._source_tabs.set(value)
        self._render_sources()

    def _search_sources(self, _):
        if self._source_job is not None:
            self.after_cancel(self._source_job)
        self._source_job = self.after(180, self._apply_search)

    def _apply_search(self):
        self._source_job = None
        self._source_query, self._source_limit = self._search.get().strip().lower(), 30
        self._render_sources()

    def _render_sources(self):
        self._clear(self._source_list)
        matches = [s for s in self._catalog.values() if (self._source_filter == "全部" or s["kind"] == self._source_filter)
                   and (self._source_category is None or s.get("category") == self._source_category)
                   and self._source_query in (s["title"] + s["id"] + s["publisher"]).lower()]
        label(self._source_list, f"{len(matches)} 条资料", 12, C.MUTED).pack(anchor="w", padx=12, pady=8)
        for source in matches[:self._source_limit]:
            card = self._card(self._source_list)
            label(card, f"{source['id']}  ·  {source['kind']}  ·  {str(source['date'])[:10]}", 11, C.MUTED).pack(anchor="w", padx=16, pady=(12, 2))
            title = WrapLabel(card, source["title"], text_color=LINK, cursor="hand2")
            title.configure(font=(FONT_FAMILY, 15, "bold"))
            title.pack(fill="x", padx=16, pady=(0, 4))
            title.bind("<Button-1>", lambda _, key=source["id"]: self._open_source(key))
            label(card, source["publisher"], 11, C.MUTED).pack(anchor="w", padx=16, pady=(0, 12))
        if len(matches) > self._source_limit:
            ctk.CTkButton(self._source_list, text=f"显示更多（剩余 {len(matches) - self._source_limit} 条）",
                           fg_color=C.CARD_ALT_BG, text_color=C.TEXT, command=self._more_sources).pack(pady=12)

    def _more_sources(self):
        self._source_limit += 30
        self._render_sources()

    def _open_source(self, key):
        source = self._catalog.get(key)
        if not source:
            return
        if self._source_dialog is not None and self._source_dialog.winfo_exists():
            self._source_dialog.destroy()
        dialog = self._source_dialog = ctk.CTkToplevel(self)
        dialog.title(f"{key} · 资料详情")
        dialog.geometry("760x600")
        dialog.minsize(480, 360)
        dialog.transient(self.winfo_toplevel())
        label(dialog, f"{key}  /  {source['kind']}", 12, C.ACCENT_TEXT, True).pack(anchor="w", padx=24, pady=(22, 8))
        heading = WrapLabel(dialog, source["title"], text_color=C.TITLE)
        heading.configure(font=(FONT_FAMILY, 21, "bold"))
        heading.pack(fill="x", padx=24, pady=(0, 10))
        WrapLabel(dialog, f"{source['date']} · {source['publisher']}", text_color=C.MUTED).pack(fill="x", padx=24, pady=(0, 10))
        if source.get("note"):
            WrapLabel(dialog, source["note"], text_color=C.WARN).pack(fill="x", padx=24, pady=(0, 8))
        text = ctk.CTkTextbox(dialog, wrap="word", font=(FONT_FAMILY, 15), fg_color=C.CARD_BG)
        text.pack(fill="both", expand=True, padx=20, pady=(0, 14))
        text.insert("1.0", source["text"])
        text.configure(state="disabled")
        if source["url"]:
            ctk.CTkButton(dialog, text="打开原文 ↗", command=lambda: webbrowser.open(source["url"])).pack(anchor="e", padx=24, pady=(0, 20))
        elif source.get("local_file"):
            WrapLabel(dialog, f"本地来源：{source['local_file']}  ·  {source.get('item_id', '')}", text_color=C.MUTED).pack(fill="x", padx=24, pady=(0, 20))

    def open_view(self,value):
        self._nav.set(value)
        self._switch(value)

    def _switch(self, value):
        if value=="研究报告":
            self._back.pack_forget()
        else:
            self._back.configure(text="←  返回正文     /     "+value)
            self._back.pack(fill="x", before=self._body, padx=12, pady=3)
        for widget in (self.article, self.stocks, self.sources):
            widget.grid_remove()
        selected = {"研究报告": self.article, "本地快照": self.stocks, "资料来源": self.sources}[value]
        selected.grid(row=0, column=0, sticky="nsew")
        if self._mode == "report" and value != "研究报告" and value not in self._built_views:
            if self._aux_job is not None:
                self.after_cancel(self._aux_job)
            self._aux_job = self.after_idle(lambda: self._build_aux_view(value))

    def _build_aux_view(self, value):
        self._aux_job = None
        if self._mode != "report" or self._nav.get() != value or value in self._built_views:
            return
        if value == "本地快照":
            self._build_stocks(self._report)
        else:
            self._build_sources()
        self._built_views.add(value)

    def goto_chapter(self,name):
        self.open_view("研究报告")
        if name not in self.chapter_names:
            return
        index = self.chapter_names.index(name)-1
        if index < 0:
            self.article._parent_canvas.yview_moveto(0)
            return
        self.update_idletasks()
        widget = self._section_widgets[index]
        self.article._parent_canvas.yview_moveto(max(0, widget.winfo_y() - 8) / max(1, self.article.winfo_height()))

    def _queue_scroll(self, pane, first, last):
        # CTkScrollbar.set 内会 update_idletasks；延迟合并防止布局回调重入。
        self._scroll_updates[pane] = (first, last)
        if self._scroll_job is None:
            self._scroll_job = self.after(20, self._flush_scroll)

    def _flush_scroll(self):
        updates, self._scroll_updates = self._scroll_updates, {}
        for pane, (first, last) in updates.items():
            pane._scrollbar.set(first, last)
        self._scroll_job = None
        if self._scroll_updates:
            self._scroll_job = self.after(20, self._flush_scroll)

    def destroy(self):
        if self._render_job is not None:
            self.after_cancel(self._render_job)
        if self._aux_job is not None:
            self.after_cancel(self._aux_job)
        if self._scroll_job is not None:
            self.after_cancel(self._scroll_job)
        if self._source_job is not None:
            self.after_cancel(self._source_job)
        if self._source_dialog is not None and self._source_dialog.winfo_exists():
            self._source_dialog.destroy()
        super().destroy()
