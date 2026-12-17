"""临时详情层：保留来源控件及布局，返回时逐层恢复。"""
import customtkinter as ctk


def dismiss_action_menu(widget):
    menu = getattr(widget.winfo_toplevel(), '_action_popover', None)
    if menu is not None and menu.winfo_exists():
        menu.destroy()


class PageLayer:
    def __init__(self, parent):
        dismiss_action_menu(parent)
        self.previous = [(widget, widget.pack_info()) for widget in parent.pack_slaves()]
        self.closed = False
        for widget, _ in self.previous:
            widget.pack_forget()
        self.frame = ctk.CTkFrame(parent, fg_color='transparent', corner_radius=0)
        self.frame.pack(fill='both', expand=True)

    def close(self):
        if self.closed:
            return
        self.closed = True
        dismiss_action_menu(self.frame)
        self.frame.destroy()
        for widget, options in self.previous:
            if widget.winfo_exists():
                widget.pack(**options)
        self.previous.clear()
