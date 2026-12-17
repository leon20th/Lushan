"""实盘 • 日度涨停复盘。"""
import logging
from queue import Empty, Queue
from threading import Thread

import customtkinter as ctk

from Guling.data.limit_review import load_review, review_days
from Guling.data.theme_report import finite, stock_code
from AshareData.datautils.seat_aliases import seat_aliases, seat_key
from Guling.ui.hover_kline import HoverKline
from Guling.ui.navigation import PageLayer
from Guling.ui.theme import CTkColors as C, FONT_FAMILY, ThemedText, c


def money(value, signed=False):
    if value is None:
        return "—"
    scale, unit = (1e8, "亿") if abs(value) >= 1e8 else (1e4, "万")
    return ("+" if signed and value > 0 else "") + f"{value/scale:.2f}{unit}"


def first(row):
    return row["quote"].get("首次涨停时间", "").split(" ")[-1] or "—"


def button(parent, label, action, width=74):
    return ctk.CTkButton(parent, text=label, command=action, width=width, height=32,
                         font=(FONT_FAMILY, 13, "bold"), fg_color=C.CARD_ALT_BG,
                         hover_color=C.ROW_HOVER, text_color=C.TEXT)


class LimitReview:
    def __init__(self, live):
        self.live = live
        self.layer = PageLayer(live.parent)
        frame = self.layer.frame
        self.days = review_days()
        self.groups = []
        self.active = None
        self.selected = set()
        self.rows = []
        self.pending = None
        bar = ctk.CTkFrame(frame, fg_color="transparent")
        bar.pack(fill="x", padx=16, pady=10)
        button(bar, "‹ 股票列表", self.close, 92).pack(side="left")
        ctk.CTkLabel(bar, text="涨停复盘", text_color=C.TEXT,
                     font=(FONT_FAMILY, 21, "bold")).pack(side="left", padx=16)
        button(bar, "最新", self.latest,
               56).pack(side="right")
        self.forward = button(bar, "下一日 ›", lambda: self.move(-1))
        self.forward.pack(side="right", padx=6)
        self.date = ctk.CTkComboBox(bar, values=self.days[:40] or ["无数据"], width=146,
                                    height=32, command=self.load, font=(FONT_FAMILY, 14))
        self.date.pack(side="right")
        self.date.bind("<Return>", lambda _: self.load(self.date.get().strip()))
        self.prev = button(bar, "‹ 上一日", lambda: self.move(1))
        self.prev.pack(side="right", padx=6)
        self.summary = ctk.CTkFrame(frame, fg_color=C.CARD_BG)
        self.summary.pack(fill="x", padx=16, pady=(0, 10))
        self.note = ctk.CTkLabel(frame, text="", font=(FONT_FAMILY, 12), text_color=C.MUTED)
        self.note.pack(side="bottom", padx=16, anchor="w")
        body = ctk.CTkFrame(frame, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16)
        left = ctk.CTkFrame(body, width=218, fg_color=C.CARD_BG)
        left.pack(side="left", fill="y", padx=(0, 12))
        left.pack_propagate(False)
        self.search = ctk.CTkEntry(left, placeholder_text="搜索题材 / 股票 / 代码", height=34)
        self.search.pack(fill="x", padx=10, pady=10)
        self.search.bind("<KeyRelease>", lambda _: self.filter())
        self.nav = ctk.CTkScrollableFrame(left, fg_color="transparent")
        self.nav.pack(fill="both", expand=True, padx=4, pady=(0, 8))
        main = ctk.CTkFrame(body, fg_color=C.CARD_BG)
        main.pack(fill="both", expand=True)
        toolbar = ctk.CTkFrame(main, fg_color="transparent")
        toolbar.pack(fill="x", padx=16, pady=(12, 4))
        self.sort = ctk.CTkSegmentedButton(toolbar, fg_color=C.CARD_ALT_BG, text_color=C.TEXT,
                                           selected_color=("#d1e3fb", "#3f577d"), selected_hover_color=("#d1e3fb", "#3f577d"),
                                           unselected_color=C.CARD_ALT_BG, unselected_hover_color=C.ROW_HOVER,
                                           values=["连板优先", "首封时间", "主力净额"],
                                           command=lambda _: self.render(), font=(FONT_FAMILY, 13))
        self.sort.set("连板优先")
        self.sort.pack(side="right")
        self.title = ctk.CTkLabel(toolbar, text="", font=(FONT_FAMILY, 20, "bold"),
                                   text_color=C.TEXT, anchor="w")
        self.title.pack(fill="x", expand=True, side="left")
        self.text = ThemedText(main, on_theme_change=self.style, wrap="char", width=1, height=1,
                               padx=16, pady=8, cursor="arrow", spacing2=5, spacing3=6)
        scroll = ctk.CTkScrollbar(main, command=self.text.yview)
        scroll.pack(side="right", fill="y", pady=6)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(fill="both", expand=True, pady=(0, 6))
        self.text.bind("<Button-3>", self.menu)
        self.text.bind("<Button-1>", self.click)
        self.preview = HoverKline(frame, self.text)
        self.expanded = set()
        self.aliases = {}
        self.style()
        self.alias_pending = None
        aliases = Queue()
        def read_aliases():
            try:
                aliases.put(seat_aliases())
            except Exception:
                aliases.put({})

        def poll_aliases():
            try:
                self.aliases = aliases.get_nowait()
            except Empty:
                self.alias_pending = frame.after(100, poll_aliases)
                return
            self.alias_pending = None
            if self.expanded and self.aliases:
                self.render(anchor=self.text.index("@0,0"))
        Thread(target=read_aliases, daemon=True).start()
        poll_aliases()
        self.load(self.days[0] if self.days else "")

    def close(self):
        self.preview.hide()
        if self.pending:
            self.layer.frame.after_cancel(self.pending)
        if self.alias_pending:
            self.layer.frame.after_cancel(self.alias_pending)
        self.live._review_page = None
        self.layer.close()

    def style(self):
        t = self.text
        scale = self.layer.frame._get_widget_scaling()
        def font(size, weight="normal"):
            return FONT_FAMILY, -round(size * scale), weight
        t.configure(font=font(15))
        for tag, color, size in [("small", C.MUTED, 13), ("positive", C.DANGER, 14),
                                 ("negative", C.SUCCESS, 14), ("topic", C.TITLE, 14),
                                 ("link", C.TEXT, 18), ("number", C.TEXT, 14),
                                 ("toggle", C.ACCENT_TEXT, 18)]:
            t.tag_configure(tag, foreground=c(color), font=font(size, "normal" if tag == "small" else "bold"))
        t.tag_configure("rank", foreground=c(C.ACCENT_TEXT), font=font(14, "bold"))
        t.tag_configure("price", underline=True)
        t.tag_configure("alias", foreground=c(C.ACCENT_TEXT), font=font(13, "bold"))
        t.tag_configure("seat", font=font(13), foreground=c(C.TEXT))
        t.tag_configure("columns", tabs=tuple(v for x in (119, 214, 309) for v in (round(x*scale), "right"))
                        + (round(330*scale), "left"), lmargin2=round(330*scale), spacing1=2, spacing3=5)
        for tag in ("toggle", "link", "rank", "price"):
            t.tag_bind(tag, "<Enter>", lambda _: t.configure(cursor="hand2"))
            t.tag_bind(tag, "<Leave>", lambda _: t.configure(cursor="arrow"))
        t.tag_configure("badge", background=c(C.DANGER), foreground="#ffffff", font=font(13, "bold"))
        t.tag_configure("strip", background=c(C.CARD_ALT_BG), spacing1=8, spacing3=8, lmargin1=6, lmargin2=6)
        t.tag_configure("space", font=font(5), spacing3=2)
        t.tag_configure("rule", font=font(1), background=c(C.BORDER_SOFT), spacing3=0)
        t.tag_configure("checked", background=c(C.ROW_HOVER))

    def latest(self):
        self.days = review_days()
        self.date.configure(values=self.days[:40] or ["无数据"])
        self.load(self.days[0] if self.days else "")

    def move(self, offset):
        if self.day in self.days:
            index = self.days.index(self.day) + offset
            if 0 <= index < len(self.days):
                self.load(self.days[index])

    def load(self, day):
        if self.pending:
            self.layer.frame.after_cancel(self.pending)
            self.pending = None
        self.day = day
        self.date.set(day)
        self.groups = []
        if self.search.get():
            self.search.delete(0, "end")
        self.filter()
        for w in self.summary.winfo_children():
            w.destroy()
        self.prev.configure(state="normal" if day in self.days[0:-1] else "disabled")
        self.forward.configure(state="normal" if day in self.days[1:] else "disabled")
        self.note.configure(text="")
        if day not in self.days:
            self.title.configure(text="本地没有该日的开盘啦数据")
            return
        self.title.configure(text="正在读取复盘数据…")
        result = Queue()
        model_key = self.live._record_key() if self.live._current_model_key else None
        store = self.live.store
        def read():
            try:
                data = load_review(day)
                rows = [r for group in data["groups"] for r in group["stocks"] if r["bars"]]
                if rows and model_key:
                    try:
                        markers = store.trade_markers(model_key, {r["code"] for r in rows},
                                                      min(r["bars"][0][0] for r in rows), day)
                        for row in rows:
                            row["markers"] = markers.get(row["code"])
                    except Exception:
                        logging.exception("复盘买卖点读取失败")
                        data["warnings"].append("买卖点读取失败")
                result.put(data)
            except Exception as exc:
                result.put(exc)

        def poll():
            self.pending = None
            try:
                data = result.get_nowait()
            except Empty:
                self.pending = self.layer.frame.after(40, poll)
                return
            if isinstance(data, Exception):
                self.title.configure(text="复盘数据读取失败")
                self.note.configure(text=str(data))
                return
            self.groups = data["groups"]
            self.overview(data["nums"])
            count = len({r["code"] for g in self.groups for r in g["stocks"]})
            if count != finite(data["nums"].get("ZT")):
                data["warnings"].append(f"含 ST 明细 {count} 股，与市场统计口径有差异")
            self.note.configure(text="   ·   ".join([
                day, "开盘啦题材与原文", "本地日线", "同花顺封板与龙虎榜", *data["warnings"],
                "悬停涨幅看 K 线，点击龙虎榜看席位，勾选后右键操作"]))
            self.filter()
        Thread(target=read, daemon=True).start()
        poll()

    def overview(self, nums):
        rows = {r["code"]: r for g in self.groups for r in g["stocks"]}.values()
        streaks = [r["streak"] for r in rows if r["streak"]]
        rate = finite(nums.get("ZBL"))
        yesterday = finite(nums.get("yestRase"))
        metrics = [("上涨", nums.get("SZJS"), C.DANGER), ("下跌", nums.get("XDJS"), C.SUCCESS),
                   ("涨停", nums.get("ZT"), C.DANGER), ("跌停", nums.get("DT"), C.SUCCESS),
                   ("最高连板", int(max(streaks)) if streaks else None, C.DANGER),
                   ("炸板率", f"{rate:.1f}%" if rate is not None else None, C.TEXT),
                   ("昨日涨停表现", f"{yesterday:+.2f}%" if yesterday is not None else None,
                    C.SUCCESS if (yesterday or 0) < 0 else C.DANGER)]
        for i, (label, value, color) in enumerate(metrics):
            self.summary.grid_columnconfigure(i, weight=1, uniform="metric")
            for j, (text, fg, size) in enumerate([(label, C.MUTED, 12), (value, color, 20)]):
                ctk.CTkLabel(self.summary, text=text if text is not None else "—", height=22,
                             text_color=fg, font=(FONT_FAMILY, size, "bold")).grid(
                                 row=j, column=i, pady=(7, 0) if not j else (0, 9))

    def filter(self):
        for child in self.nav.winfo_children():
            child.destroy()
        self.nav._parent_canvas.yview_moveto(0)
        self.buttons = []
        key = self.search.get().strip().lower()
        for group in self.groups:
            rows = group["stocks"]
            if key not in group["name"].lower() and not any(
                    key in (r["name"] + r["code"]).lower() for r in rows):
                continue
            top = max(rows, key=lambda r: r["streak"] or 0)
            item = ctk.CTkFrame(self.nav, cursor="hand2", corner_radius=8)
            item.pack(fill="x", pady=2)
            count = ctk.CTkLabel(item, text=f'{len(rows)} 股', font=(FONT_FAMILY, 13, "bold"),
                                 text_color=C.DANGER, width=42, height=22)
            count.pack(side="right", padx=(0, 8))
            name = ctk.CTkLabel(item, text=group["name"], font=(FONT_FAMILY, 15, "bold"),
                                anchor="w", height=22, justify="left", wraplength=123)
            name.pack(anchor="w", padx=(12, 0), pady=(8, 0))
            sub = ctk.CTkLabel(item, text=f'{top["name"]}  ·  {top["board"]}',
                               font=(FONT_FAMILY, 12), text_color=C.MUTED, height=20)
            sub.pack(anchor="w", padx=(12, 0), pady=(0, 8))
            for widget in (item, name, count, sub):
                widget.bind("<Button-1>", lambda _, g=group: self.select(g))
            self.buttons.append((group, item, name))
        self.select(self.buttons[0][0] if self.buttons else None)

    def select(self, group):
        self.active = group
        self.selected.clear()
        self.expanded.clear()
        for g, item, name in self.buttons:
            name.configure(text_color=C.ACCENT_TEXT if g is group else C.TEXT)
            item.configure(fg_color=C.CARD_ALT_BG if g is group else "transparent",
                           border_color=C.ACCENT, border_width=1 if g is group else 0)
        self.render()

    def render(self, anchor=None):
        t = self.text
        t.configure(state="normal")
        t.delete("1.0", "end")
        self.rows = []
        group = self.active
        if group:
            sort = {"连板优先": lambda r: (-(r["streak"] or 0), first(r)),
                    "首封时间": first,
                    "主力净额": lambda r: (r["flow"] is None, -(r["flow"] or 0))}
            self.rows = sorted(group["stocks"], key=sort[self.sort.get()])
            self.title.configure(text=f'{group["name"]}   /   {len(self.rows)} 股涨停')
            self.header(group)
            for row in self.rows:
                self.card(row)
        else:
            self.title.configure(text="无匹配题材" if self.groups else "暂无涨停明细")
        t.configure(state="disabled")
        self.preview.reset(self.rows)
        if anchor:
            t.yview(anchor)
            return
        t.yview_moveto(0)
        key = self.search.get().strip().lower()
        if group and key and key not in group["name"].lower():
            for row in self.rows:
                if key in (row["name"] + row["code"]).lower():
                    t.yview(t.tag_ranges("row" + row["code"])[0])
                    break

    def put(self, text, *tags):
        self.text.insert("end", text, tags)

    def header(self, group):
        rows = group["stocks"]
        self.put("首板  ", "small")
        self.put(str(sum(r["board"] == "首板" for r in rows)), "number")
        self.put("     连板  ", "small")
        self.put(str(sum((r["streak"] or 0) >= 2 for r in rows)), "positive")
        if any(r["streak"] is None for r in rows):
            self.put("  (已知)", "small")
        for field, label in [("flow", "涨停股主力净额"), ("amount", "成交额")]:
            if all(r[field] is not None for r in rows):
                total = sum(r[field] for r in rows)
                self.put("      " + label + "  ", "small")
                self.put(money(total, field == "flow"), "number" if field == "amount" else
                         ("positive" if total >= 0 else "negative"))
        self.put("\n")
        if group["explanation"]:
            self.put("  题材说明   ", "strip", "topic")
            self.put(group["explanation"] + "\n", "strip")

    def card(self, row):
        t = self.text
        start = t.index("end-1c")
        code, q = row["code"], row["quote"]
        self.put("\n", "rule")
        self.put("\n", "space")
        self.put("☑  " if code in self.selected else "☐  ", "toggle")
        self.put(row["name"], "link")
        self.put("  " + code + "     ", "small")
        self.put(" " + row["board"] + " ", "badge")
        change = row["change"]
        if change is not None:
            price = f'{row["close"]:.2f}' if row["close"] is not None else ""
            color = "positive" if change >= 0 else "negative"
            self.put(f"    {price}   ", color)
            self.put(f"{change:+.2f}%", color, "price" if row["bars"] else "no_chart")
        self.put("   " + q.get("涨停类型", "").strip("【】") + "\n", "small")
        tags = dict.fromkeys(x for x in [row["branch"], *row["tags"].split("、"),
                                          *q.get("涨停原因", "").split("+")] if x)
        if tags:
            self.put("  ·  ".join(tags) + "\n", "topic")
        if row["reason"]:
            reason = row["reason"].replace("\r", "").replace("\n\n", "\n")
            self.put(reason + "\n")
        if q:
            last = q.get("最终涨停时间", "").split(" ")[-1] or "—"
            self.put(f'首封 {first(row)}     末封 {last}     开板 {q.get("涨停开板次数(次)") or "—"} 次'
                     f'     封单 {q.get("涨停封单额(元)") or "—"}', "small")
            ratio = finite(q.get("封成比(%)"))
            self.put((f"     封成比 {ratio:g}%" if ratio is not None else "") + "\n", "small")
        self.put("主力净额 ", "small")
        flow = row["flow"]
        self.put(money(flow, True), "small" if flow is None else ("positive" if flow >= 0 else "negative"))
        turnover = row["turnover"]
        turn = f"{turnover:.2f}%" if turnover is not None else "—"
        self.put(f'     成交 {money(row["amount"])}     换手 {turn}     流通市值 {money(row["cap"])}\n', "small")
        for i, rank in enumerate(row["rankings"]):
            key = f'lhb{code}_{i}'
            available = bool(rank["buy"] or rank["sell"])
            tags = (key,) if available else ()
            arrow = ("▾ " if key in self.expanded else "▸ ") if available else ""
            title = row["name"] + " · 龙虎榜  " if key in self.expanded else "龙虎榜  "
            self.put(arrow + title, "rank" if available else "topic", *tags)
            net = rank["net"]
            color = "small" if net == "—" else "negative" if net.startswith("-") else "positive"
            self.put("净买 " + net, color, *tags)
            self.put("    " + rank["reason"] + "    ", "small", *tags)
            self.put(("收起" if key in self.expanded else "买卖前五") if available else "暂无席位",
                     "rank" if available else "small", *tags)
            self.put("\n")
            if key in self.expanded:
                self.seats(rank)
        self.put("\n", "space")
        t.tag_add("row" + code, start, "end-1c")
        if code in self.selected:
            t.tag_add("checked", start, "end-1c")

    def seats(self, rank):
        for side, label in (("buy", "买入"), ("sell", "卖出")):
            self.put(label + "榜", "columns", "topic")
            self.put("\t买入（万）\t卖出（万）\t净买（万）\t营业部 / 席位标签\n", "columns", "small")
            if not rank[side]:
                self.put("该侧未披露席位\n", "small")
            for i, seat in enumerate(rank[side], 1):
                self.put(str(i).zfill(2), "columns", "small")
                for field in ("buy", "sell", "net"):
                    value = seat[field]
                    color = "seat"
                    if value is None:
                        amount, color = "—", "small"
                    elif field == "net":
                        amount = f"{value:+,.2f}"
                        color = "positive" if value > 0 else "negative" if value < 0 else "small"
                    else:
                        amount = f"{value:,.2f}"
                    self.put("\t" + amount, "columns", color)
                self.put("\t" + seat["name"], "columns", "seat")
                if seat["tags"]:
                    self.put("  " + " / ".join(seat["tags"]), "columns", "alias")
                names = self.aliases.get(seat_key(seat["name"]), [])
                if names and not seat["name"].endswith("专用"):
                    self.put("  关联游资 · " + "、".join(names), "columns", "alias")
                self.put("\n", "columns")
        self.put("金额单位为万元。关联游资依据 Tushare 当前席位名录，无法确认当日交易人。\n", "small")

    def target(self, event):
        tags = self.text.tag_names(f"@{event.x},{event.y}")
        return next((tag[3:] for tag in tags if tag.startswith("row")), None), tags

    def mark(self, codes):
        self.selected = set(codes)
        t = self.text
        t.configure(state="normal")
        t.tag_remove("checked", "1.0", "end")
        for row in self.rows:
            code = row["code"]
            start, end = t.tag_ranges("row" + code)
            if code in self.selected:
                t.tag_add("checked", start, end)
            index = t.tag_nextrange("toggle", start, end)[0]
            t.replace(index, f"{index}+1c", "☑" if code in self.selected else "☐", t.tag_names(index))
        t.configure(state="disabled")

    def click(self, event):
        code, tags = self.target(event)
        if code and ("toggle" in tags or event.state & 4):
            self.mark(self.selected ^ {code})
            return "break"
        key = next((tag for tag in tags if tag.startswith("lhb")), None)
        if code and key:
            self.expanded.symmetric_difference_update({key})
            self.render(anchor=self.text.index("@0,0"))
            if key in self.expanded and event.y > self.text.winfo_height() * .45:
                self.text.yview(self.text.tag_ranges(key)[0])
            return "break"
        if code and "link" in tags:
            self.open_detail([code], "K线", whole_group=True)
            return "break"

    def open_detail(self, codes, tab, whole_group=False, report=None):
        from Guling.ui.dialogs import show_alert
        live = self.live
        key = live._record_key()
        mapping = {stock_code(k): k for k in live.store.stock_records(key)} if key and live.store.has_model(key) else {}
        missing = [code for code in codes if code not in mapping]
        if missing:
            show_alert(live.app.root, "无实盘记录", "当前模型没有以下股票的实盘记录，请先更新实盘或调整选择。\n"
                       + "、".join(missing), level="warn")
            return
        selected = [mapping[code] for code in codes]
        scope = [mapping[r["code"]] for r in self.rows if r["code"] in mapping] if whole_group else selected
        live._open_detail_for_stock(selected[0], selected_codes=scope)
        if live._detail_view and not whole_group:
            live._detail_view.show_stock_view(selected, tab)
            if report:
                live._detail_view.start_stock_reports(selected, force=report[0], stock_kind=report[1])

    def menu(self, event):
        from Guling.ui.stock_actions import show_stock_actions
        code, _ = self.target(event)
        if not code:
            return
        if code not in self.selected:
            self.mark([code])
        live = self.live
        codes = [r["code"] for r in self.rows if r["code"] in self.selected]
        show_stock_actions(self.layer.frame, event, app=live.app, codes=codes,
                           open_view=self.open_detail, model_key=live._record_key(), market_parent=live.parent,
                           generate=lambda ids, force, kind="opportunity": self.open_detail(
                               ids, "报告", report=(force, kind)),
                           select_all=lambda: self.mark(r["code"] for r in self.rows),
                           clear_selection=lambda: self.mark([]), watch_changed=live._watchlists_changed)
