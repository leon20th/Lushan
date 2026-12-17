"""轻量日 K 预览。绘制和定位只用内存数据，不在鼠标事件中读取文件。"""
import logging
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor

from customtkinter import ScalingTracker

from Guling.ui.theme import CTkColors as C, FONT_FAMILY, c


MA_COLORS = {
    5: ("#b57800", "#f6c344"),
    10: ("#9047bd", "#ce90fc"),
    20: ("#2564ce", "#65b2ff"),
    60: ("#64748b", "#a0aec0"),
}


class HoverKline:
    def __init__(self, parent, text=None):
        self.parent = parent
        self.text = text
        self.canvas = tk.Canvas(parent, bd=0, highlightthickness=1, takefocus=False)
        self.pending = self.current = self.drawn = None
        self.rows = {}
        self.source = None
        if text is not None:
            text.bind("<Motion>", self.motion, add="+")
            self._watch(text)

    def _watch(self, widget):
        def cancel(_):
            if self.source is widget:
                self.hide()

        for event in ("<Unmap>", "<Destroy>", "<Configure>"):
            tk.Misc.bind(widget, event, cancel, add="+")
        for event in ("<Leave>", "<ButtonPress>", "<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(event, cancel, add="+")

    def bind_value(self, widget, resolve, tag=None):
        """共享同一个浮层。标签可动态换股，富文本只响应指定范围。"""
        def enter(event):
            if tag and tag not in widget.tag_names(f"@{event.x},{event.y}"):
                if self.source is widget:
                    self.hide()
                return
            if self.source is widget:
                return
            self.hide()
            self.source = widget
            self.pending = self.parent.after(85, self._resolve, resolve)

        self._watch(widget)
        widget.bind("<Motion>", enter, add="+")

    def _resolve(self, resolve):
        self.pending = None
        row = resolve()
        if row and row.get("bars"):
            self.current = row["code"]
            self.rows = {self.current: row}
            self.show()
        else:
            self.hide()

    def reset(self, rows):
        self.hide()
        self.drawn = None
        self.rows = {r["code"]: r for r in rows if r["bars"]}

    def hide(self, *_):
        self.source = None
        if self.pending:
            self.parent.after_cancel(self.pending)
            self.pending = None
        if self.current and self.canvas.winfo_exists():
            self.canvas.place_forget()
        self.current = None

    def motion(self, event):
        tags = self.text.tag_names(f"@{event.x},{event.y}")
        code = next((tag[3:] for tag in tags if tag.startswith("row")), None)
        if "price" not in tags or code not in self.rows:
            self.hide()
        elif self.current != code:
            self.hide()
            self.source = self.text
            self.current = code
            self.pending = self.parent.after(85, self.show)

    def show(self):
        self.pending = None
        if not self.current or not self.source or not self.source.winfo_ismapped():
            self.hide()
            return
        x, y = self.parent.winfo_pointerxy()
        x -= self.parent.winfo_rootx()
        y -= self.parent.winfo_rooty()
        pw, ph = self.parent.winfo_width(), self.parent.winfo_height()
        scale = min(ScalingTracker.get_widget_scaling(self.parent), (pw - 20) / 520, (ph / 2 - 18) / 300)
        if scale <= 0:
            self.hide()
            return
        w, h = round(520 * scale), round(300 * scale)
        left = min(max(5, x - w // 3), pw - w - 8)
        top = y + 12 if y + h + 16 < ph else y - h - 14
        key = (self.current, id(self.rows[self.current]), scale, c(C.CARD_BG))
        if key != self.drawn:
            self.draw(self.rows[self.current], scale)
            self.drawn = key
        self.canvas.place(x=left, y=top, width=w, height=h)
        self.canvas.tk.call("raise", self.canvas._w)

    def draw(self, row, scale):
        canvas = self.canvas
        canvas.delete("all")
        canvas.configure(bg=c(C.CARD_BG), highlightbackground=c(C.ACCENT))
        bars, markers = row["bars"], row.get("markers")
        up, down, grid = c(C.DANGER), c(C.SUCCESS), c(C.BORDER_SOFT)

        def label(x, y, value, color, anchor="w", size=12):
            canvas.create_text(x*scale, y*scale, text=value, fill=color, anchor=anchor,
                               font=(FONT_FAMILY, -round(size*scale), "bold"))

        def line(x, y, x2, y2, color, width=1):
            canvas.create_line(x*scale, y*scale, x2*scale, y2*scale, fill=color,
                               width=max(1, width*scale))

        blind = row.get("blind")
        label(14, 19, "训练行情" if blind else f'{row["name"]}  {row["code"]}', c(C.TEXT), size=15)
        label(504, 19, "已揭晓区间" if blind else f'{bars[0][0]}  —  {bars[-1][0]}    日 K', c(C.MUTED), "e")
        high, low = max(b[2] for b in bars), min(b[3] for b in bars)
        averages = row["averages"]
        for i, (period, values) in enumerate(averages.items()):
            color = c(MA_COLORS[period])
            x = 15 + i * 125
            line(x, 41, x+12, 41, color, 2)
            latest = f"{values[-1]:.2f}" if values else "—"
            label(x+17, 41, f"MA{period}  {latest}", color)
            if values:
                high = max(high, max(values))
                low = min(low, min(values))
        span = max(high - low, high * .005)
        top = (high + low + span) / 2
        peak = max(1, max(b[5] for b in bars))
        step = 441 / max(20, len(bars))
        for i in range(5):
            y = 68 + i * 34
            label(58, y, f"{top-span*i/4:.2f}", c(C.MUTED), "e", 11)
            line(66, y, 507, y, grid)
        line(66, 225, 507, 225, grid)
        label(58, 246, "成交量", c(C.MUTED), "e", 11)

        def price(p):
            return 68 + 136 * (top - p) / span

        def center(i):
            return 66 + (i + .5) * step

        for i, (date, op, hi, lo, close, vol) in enumerate(bars):
            x = center(i)
            color = up if close >= op else down
            line(x, price(hi), x, price(lo), color)
            width = step * .65
            y = price(max(op, close))
            canvas.create_rectangle((x-width/2)*scale, y*scale, (x+width/2)*scale,
                                    max(y*scale+1, price(min(op, close))*scale), outline="", fill=color)
            if vol:
                line(x, 265, x, 265-36*vol/peak, color, width)

        for period, values in averages.items():
            if not values:
                continue
            points = [(center(i)*scale, price(value)*scale)
                      for i, value in enumerate(values, len(bars)-len(values))]
            color = c(MA_COLORS[period])
            if len(points) > 1:
                canvas.create_line(*points, fill=color, width=max(1, scale))
            else:
                x, y = points[0]
                canvas.create_oval(x-2, y-2, x+2, y+2, fill=color, outline="")

        # 买卖点最后绘制，避免均线盖住信号。
        for i, (date, _, hi, lo, _, _) in enumerate(bars):
            x = center(i)
            action = markers.get(date) if markers else None
            if action:
                buy = action == "buy"
                label(x, price(lo)+10 if buy else price(hi)-10, "B" if buy else "S",
                      up if buy else down, "center", 10)
        label(14, 282, f"{len(bars)} 根  ·  {row.get('caliber', '不复权日线')}", c(C.MUTED))
        if markers is None:
            label(504, 282, "当前模型无对应实盘记录", c(C.MUTED), "e")
        else:
            label(320, 282, row.get("marker_label", "实盘模型"), c(C.MUTED))
            label(392, 282, "B 买入", up)
            label(458, 282, "S 卖出", down)


class StockHoverKline(HoverKline):
    """实盘大表按需加载。每次只等待当前目标，快速划过不触发读取。"""

    def __init__(self, parent, canvas=None, store=None, model_key=None):
        super().__init__(parent, canvas)
        self.store = store
        self.model_key = model_key
        self.future = None

    def _resolve(self, resolve):
        self.pending = None
        target = resolve()
        if not target:
            self.hide()
            return
        self.load(**target)

    def hide(self, *_):
        super().hide()
        if self.future:
            self.future.cancel()
            self.future = None

    def motion(self, event):
        x, y = self.text.canvasx(event.x), self.text.canvasy(event.y)
        for item in self.text.find_overlapping(x, y, x, y):
            tags = self.text.gettags(item)
            if tags and tags[0] in ("day_change", "gain5"):
                _, code, name, *_ = tags
                if self.current != code:
                    self.hide()
                    self.source = self.text
                    self.current = code
                    self.pending = self.parent.after(85, self.load, code, name)
                return
        self.hide()

    def load(self, code, name, day=None, key=None, daily=False):
        self.pending = None
        if self.store is None:
            from Guling.data.manager import DataManager
            self.store = DataManager().store
        self.current = code
        if key is None:
            key = self.model_key() if self.model_key else ""
        meta = self.store.model_meta(key)
        if day is None:
            day = meta.get("dataset_latest_date")
        if not day:
            self.hide()
            return
        from Guling.data.preview_bars import stock_preview
        self.future = _workers.submit(stock_preview, self.store, key, meta.get("updated_at"),
                                      code, name, str(day), daily)
        self.poll()

    def poll(self):
        self.pending = None
        if not self.future.done():
            self.pending = self.parent.after(10, self.poll)
            return
        try:
            row = self.future.result()
        except Exception:
            logging.exception("K 线预览加载失败")
            row = None
        self.future = None
        if not row:
            self.hide()
            return
        self.rows = {self.current: row}
        self.show()


_workers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="kline-preview")


class ChartReadout:
    """允许鼠标从主图蜡烛移向上方行情栏，短暂保留刚选中的交易日。"""

    def __init__(self, widget, variable, preview, target, fallback=str):
        self.widget = widget
        self.variable = variable
        self.fallback = fallback
        self.pending = None
        self.day = None
        self.inside = False
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        preview.bind_value(widget, lambda: target(self.day) if self.day else None)

    def _enter(self, _):
        self.inside = True

    def _leave(self, _):
        self.inside = False
        if self.day:
            self.update(None)

    def update(self, text):
        if self.pending:
            self.widget.after_cancel(self.pending)
            self.pending = None
        if text:
            self.day = text[:10]
            self.variable.set(text)
        elif self.day:
            self.pending = self.widget.after(350, self._restore)

    def reset(self):
        if self.pending:
            self.widget.after_cancel(self.pending)
            self.pending = None
        self.day = None
        self.variable.set(self.fallback())

    def _restore(self):
        self.pending = None
        if not self.inside:
            self.day = None
            self.variable.set(self.fallback())
