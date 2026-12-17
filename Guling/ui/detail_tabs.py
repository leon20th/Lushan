"""股票详情导航：宽标签、选中底色与下划线，内容保持独立。"""
import customtkinter as ctk
from Guling.ui.theme import CTkColors as C, FONT_FAMILY


class DetailTabs(ctk.CTkFrame):
    def __init__(self, parent, command=None):
        super().__init__(parent, fg_color=C.SHELL_BG, corner_radius=0)
        self.command = command
        self._tab_dict, self._buttons, self._lines = {}, {}, {}
        self._selected = None
        self._header = ctk.CTkFrame(self, fg_color=C.CARD_BG, corner_radius=12)
        self._header.pack(fill="x", padx=12, pady=(10, 8))
        self._body = ctk.CTkFrame(self, fg_color="transparent")
        self._body.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    def add(self, name):
        slot = ctk.CTkFrame(self._header, fg_color="transparent")
        slot.pack(side="left", fill="x", expand=True, padx=5, pady=(5, 0))
        button = ctk.CTkButton(slot, text={"K线": "K 线走势", "报告": "研究报告"}.get(name, name),
                              height=40, corner_radius=9, font=(FONT_FAMILY, 15, "bold"),
                              text_color=C.TEXT, command=lambda: self._choose(name))
        button.pack(fill="x")
        line = ctk.CTkFrame(slot, height=3, corner_radius=1)
        line.pack(fill="x", padx=22, pady=(4, 0))
        self._buttons[name], self._lines[name] = button, line
        self._tab_dict[name] = ctk.CTkFrame(self._body, fg_color=C.CHART_WRAP_BG, corner_radius=10)
        if self._selected is None:
            self.set(name)
        else:
            self._style()
        return self._tab_dict[name]

    def tab(self, name):
        return self._tab_dict[name]

    def get(self):
        return self._selected

    def set(self, name):
        if name not in self._tab_dict:
            raise ValueError(name)
        for key, pane in self._tab_dict.items():
            if key == name:
                pane.pack(fill="both", expand=True)
            else:
                pane.pack_forget()
        self._selected = name
        self._style()

    def _style(self):
        for name, button in self._buttons.items():
            selected = name == self._selected
            button.configure(fg_color=("#e1effb", "#203c56") if selected else "transparent",
                             hover_color=C.ROW_HOVER,
                             text_color=("#16598d", "#9dd6ff") if selected else C.MUTED)
            self._lines[name].configure(fg_color=("#3285c2", "#79bff0") if selected else C.CARD_BG)

    def _choose(self, name):
        self.set(name)
        if self.command:
            self.command()
