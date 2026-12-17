"""龙头卡片：当日行情、全市场名次和独立个股研究等级。"""
import customtkinter as ctk
from Guling.ui.theme import CTkColors as C, FONT_FAMILY
from Guling.ui.helpers import daily_change_display
from Guling.app.theme_pool.report_reader import GRADE_COLORS


class LeaderCard(ctk.CTkFrame):
    def __init__(self, parent, index, color, command):
        super().__init__(parent, fg_color=C.CARD_ALT_BG, corner_radius=12,
                         border_width=1, border_color=C.BORDER_SOFT)
        self._command = command
        self._available = False
        self.preview_target = None
        head = ctk.CTkFrame(self, fg_color='transparent')
        head.pack(fill='x', padx=12, pady=(12, 0))
        ctk.CTkLabel(head, text=str(index + 1), width=24, height=24, corner_radius=12,
                     fg_color=color, text_color='#ffffff', font=(FONT_FAMILY, 12, 'bold')).pack(side='left', padx=(0, 8))
        self.name = ctk.CTkLabel(head, text='等待加载', font=(FONT_FAMILY, 16, 'bold'), text_color=C.TEXT)
        self.name.pack(side='left')
        self.code = ctk.CTkLabel(self, text='', font=(FONT_FAMILY, 11), text_color=C.MUTED)
        self.code.pack(anchor='w', padx=14)
        price = ctk.CTkFrame(self, fg_color='transparent')
        price.pack(fill='x', padx=12, pady=(5, 2))
        self.change = ctk.CTkLabel(price, text='—', font=(FONT_FAMILY, 25, 'bold'))
        self.change.pack(side='left')
        self.status = ctk.CTkLabel(price, text='', font=(FONT_FAMILY, 12, 'bold'), corner_radius=7,
                                   width=50, fg_color=C.CARD_BG)
        self.status.pack(side='right')
        self.rank = ctk.CTkLabel(self, text='', font=(FONT_FAMILY, 14, 'bold'), text_color=C.ACCENT_TEXT)
        self.rank.pack(anchor='w', padx=14)
        self.integral = ctk.CTkLabel(self, text='', font=(FONT_FAMILY, 11), text_color=C.MUTED)
        self.integral.pack(anchor='w', padx=14)
        ctk.CTkFrame(self, height=1, fg_color=C.BORDER_SOFT).pack(fill='x', padx=12, pady=(6, 4))
        self.rating = ctk.CTkLabel(self, text='暂无个股报告', font=(FONT_FAMILY, 14, 'bold'), text_color=C.MUTED)
        self.rating.pack(anchor='w', padx=14)
        self.fundamental_rating = ctk.CTkLabel(self, text='基本面 暂无', font=(FONT_FAMILY, 13, 'bold'), text_color=C.MUTED)
        self.fundamental_rating.pack(anchor='w', padx=14)
        self.report_date = ctk.CTkLabel(self, text='', font=(FONT_FAMILY, 10), text_color=C.MUTED)
        self.report_date.pack(anchor='w', padx=14, pady=(0, 10))
        def bind(widget):
            if isinstance(widget, (ctk.CTkFrame, ctk.CTkLabel)):
                widget.configure(cursor='hand2')
                widget.bind('<Button-1>', lambda _: self._command() if self._available else None)
            for child in widget.winfo_children():
                bind(child)
        bind(self)

    def set_stock(self, code, name, rank, change, status, up=None, down=None):
        self._available = True
        self.name.configure(text=name)
        self.code.configure(text=code + ' · 当日涨幅')
        text, color = daily_change_display(change)
        self.change.configure(text=text, text_color=color)
        self.status.configure(text=status or '未记录', text_color=C.DANGER if status == '涨停' else C.SUCCESS if status == '跌停' else C.MUTED)
        self.rank.configure(text=f'全市场 第 {rank:,.0f} 名')
        import math
        integral = f'上行积分 {up:,.0f} / 下行积分 {down:,.0f}' if up is not None and down is not None and math.isfinite(up) and math.isfinite(down) else '积分数据缺失'
        self.integral.configure(text=integral)

    def set_rating(self, grade=None, date='', generic=False):
        self.rating.configure(text=f'交易机会  {grade}' if grade else '交易机会 暂无',
                              text_color=GRADE_COLORS.get(grade, C.MUTED))
        self.report_date.configure(text=f"报告 {date} · {'独立研究' if generic else '本题材研究'}" if date else '点击查看股票详情')

    def set_fundamental_rating(self, grade=None, date=''):
        self.fundamental_rating.configure(text=f"基本面  {grade or '暂无'}  {date}",
                                          text_color=GRADE_COLORS.get(grade, C.MUTED))
