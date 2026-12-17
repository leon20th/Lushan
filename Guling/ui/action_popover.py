"""应用内操作浮层：跟随主题，点击外部或 Escape 收起。"""
import tkinter as tk
import customtkinter as ctk

from Guling.ui.theme import CTkColors as C, FONT_FAMILY


class ActionPopover(ctk.CTkFrame):
    def __init__(self, owner, anchor, title, subtitle="", event=None):
        self.root = owner.winfo_toplevel()
        previous = getattr(self.root, "_action_popover", None)
        if previous is not None and previous.winfo_exists():
            previous.destroy()
        super().__init__(self.root, width=330, fg_color=C.CARD_BG, corner_radius=14,
                         border_width=1, border_color=C.BORDER_SOFT)
        self.root._action_popover = self
        self.owner, self.anchor, self.event = owner, anchor, event
        self._bindings = []
        self._owner_binding = tk.Misc.bind(owner, "<Destroy>", self._owner_destroyed, add="+")
        self._choices = None
        self._choice_key = None
        self._first_action = None
        ctk.CTkFrame(self, width=328, height=1, fg_color="transparent").pack(padx=1)
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=(14, 0))
        ctk.CTkLabel(head, text=title, text_color=C.TITLE,
                     font=(FONT_FAMILY, 16, "bold")).pack(side="left")
        ctk.CTkButton(head, text="×", width=26, height=26, fg_color="transparent",
                      text_color=C.MUTED, hover_color=C.ROW_HOVER, command=self.destroy).pack(side="right")
        if subtitle:
            ctk.CTkLabel(self, text=subtitle, text_color=C.MUTED, anchor="w", justify="left",
                         wraplength=294, font=(FONT_FAMILY, 11)).pack(fill="x", padx=18, pady=(2, 8))
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=8, pady=(0, 10))

    def section(self, text):
        ctk.CTkLabel(self.body, text=text, anchor="w", text_color=C.MUTED,
                     font=(FONT_FAMILY, 11)).pack(fill="x", padx=10, pady=(8, 2))

    def action(self, text, command, *, enabled=True, primary=False, danger=False, parent=None, close=True):
        def invoke():
            if close:
                self.destroy()
            command()
        button = ctk.CTkButton(parent or self.body, text=text, anchor="w", height=36,
                               corner_radius=8, border_width=0, font=(FONT_FAMILY, 13),
                               fg_color=C.CARD_ALT_BG if primary else "transparent",
                               text_color=C.DANGER if danger else C.ACCENT_TEXT if primary else C.TEXT,
                               text_color_disabled=C.MUTED, hover_color=C.ROW_HOVER,
                               state="normal" if enabled else "disabled", command=invoke)
        button.pack(fill="x", padx=2, pady=2)
        if enabled and self._first_action is None:
            self._first_action = button
        return button

    def setting(self, title, values, current, command):
        self.section(title)
        control = ctk.CTkSegmentedButton(self.body, values=values, command=command,
                                        height=30, font=(FONT_FAMILY, 12),
                                        fg_color=C.CARD_ALT_BG, unselected_color=C.CARD_ALT_BG,
                                        unselected_hover_color=C.ROW_HOVER, text_color=C.TEXT,
                                        selected_color=C.BTN_PRIMARY_BG, selected_hover_color=C.BTN_PRIMARY_BG)
        control.set(current)
        control.pack(fill="x", padx=4, pady=(0, 4))
        return control

    def choices(self, title, values, current, command):
        values = list(values)
        def toggle():
            same = self._choice_key == title
            if self._choices is not None:
                self._choices.destroy()
                self._choices = None
            self._choice_key = None if same else title
            if not same:
                self._choices = (ctk.CTkFrame(self.body, fg_color=C.CARD_ALT_BG, corner_radius=8)
                                 if len(values) <= 3 else
                                 ctk.CTkScrollableFrame(self.body, height=144,
                                                       fg_color=C.CARD_ALT_BG, corner_radius=8))
                self._choices.pack(fill="x", padx=4, pady=4, after=button)
                for value in values:
                    self.action(("✓  " if value == current else "    ") + value,
                                lambda v=value: command(v), parent=self._choices)
            self._position()
        button = self.action(f"{title}   {current}  ›", toggle, enabled=bool(values), close=False)

    def show(self):
        self._position()
        self.lift()
        for sequence, callback in (("<Button-1>", self._outside), ("<Button-3>", self._outside),
                                   ("<Escape>", lambda _: self.destroy())):
            self._bindings.append((sequence, self.root.bind(sequence, callback, add="+")))
        if self._first_action:
            self._first_action.focus_set()
        return self

    def _position(self):
        self.update_idletasks()
        scale = self._get_widget_scaling()
        width = max(round(330 * scale), self.winfo_reqwidth())
        height = self.winfo_reqheight()
        x = ((self.event.x_root if self.event else self.anchor.winfo_rootx() + self.anchor.winfo_width())
             - self.root.winfo_rootx() - width)
        y = ((self.event.y_root if self.event else self.anchor.winfo_rooty() + self.anchor.winfo_height() + 6)
             - self.root.winfo_rooty())
        x = max(8, min(x, self.root.winfo_width() - width - 8))
        y = max(8, min(y, self.root.winfo_height() - height - 8))
        self.place(x=x / scale, y=y / scale)

    def _outside(self, event):
        if self.event is not None and event.serial == self.event.serial and event.time == self.event.time:
            return
        widget = event.widget
        while widget is not None:
            if widget is self:
                return
            widget = getattr(widget, "master", None)
        self.destroy()

    def _owner_destroyed(self, event):
        if event.widget is self.owner:
            self.destroy()

    def destroy(self):
        for sequence, binding in self._bindings:
            self.root.unbind(sequence, binding)
        self._bindings.clear()
        if self._owner_binding:
            try:
                tk.Misc.unbind(self.owner, "<Destroy>", self._owner_binding)
            except tk.TclError:
                pass
            self._owner_binding = None
        if getattr(self.root, "_action_popover", None) is self:
            self.root._action_popover = None
        super().destroy()
