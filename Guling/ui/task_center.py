"""Non-modal task overview and incremental log viewer."""
import customtkinter as ctk
from Guling.ui.theme import CTkColors as C, FONT_FAMILY


class TaskWindow(ctk.CTkToplevel):
    def __init__(self, root, center):
        super().__init__(root)
        self.title("Lushan · 任务进度总览")
        self.geometry(f"980x610+{max(0, root.winfo_rootx()+(root.winfo_width()-980)//2)}+{max(0, root.winfo_rooty()+70)}")
        self.minsize(770, 450)
        self.configure(fg_color=C.SHELL_BG)
        self.center = center
        self.selected = None
        self.cards = {}
        self.cursor = 0
        self.bind("<Escape>", lambda e: self.destroy())
        header = ctk.CTkFrame(self, fg_color="transparent")
        header.pack(fill="x", padx=22, pady=(16, 12))
        self.label(header, "任务进度总览", 20, True).pack(side="left")
        self.count = self.label(header, "", 13, color=C.MUTED)
        self.count.pack(side="right")
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.left = ctk.CTkScrollableFrame(body, width=264, fg_color=C.TOPBAR_BG)
        self.left.pack(side="left", fill="y", padx=(0, 12))
        pane = ctk.CTkFrame(body, fg_color=C.CARD_BG, corner_radius=12)
        pane.pack(fill="both", expand=True)
        top = ctk.CTkFrame(pane, fg_color="transparent")
        top.pack(fill="x", padx=17, pady=(16, 4))
        self.heading = self.label(top, "暂无后台任务", 17, True)
        self.heading.pack(side="left")
        self.stop = ctk.CTkButton(top, text="停止任务", width=86, height=30,
                                 fg_color=C.BTN_DANGER_BG, hover_color=C.BTN_DANGER_HOVER,
                                 command=lambda: self.selected.cancel())
        self.info = self.label(pane, "启动行情更新、实盘预测或报告后，可在这里查看进度。", 12, color=C.MUTED)
        self.info.pack(anchor="w", padx=17)
        self.bar = ctk.CTkProgressBar(pane, height=6, progress_color=C.ACCENT_TEXT)
        self.bar.set(0)
        self.bar.pack(fill="x", padx=17, pady=(10, 12))
        self.message = self.label(pane, "", 13)
        self.message.pack(fill="x", padx=17)
        self.label(pane, "运行日志  ·  最近 2500 条", 12, True, C.MUTED).pack(anchor="w", padx=17, pady=(10, 4))
        self.log = ctk.CTkTextbox(pane, wrap="word", font=("Consolas", 13),
                                  fg_color=C.SHELL_BG, text_color=C.TEXT, state="disabled")
        self.log.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.tick()

    @staticmethod
    def label(parent, text, size, bold=False, color=C.TEXT):
        return ctk.CTkLabel(parent, text=text, anchor="w", text_color=color,
                            font=(FONT_FAMILY, size, "bold" if bold else "normal"))

    def select(self, task):
        self.selected = task
        self.cursor = 0
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.render()

    def tick(self):
        jobs = self.center.tasks()
        running = sum(t.end_time is None for t in jobs)
        self.count.configure(text=f"运行中 {running}    ·    本次会话 {len(jobs)} 项")
        if list(self.cards) != jobs:
            for card in self.cards.values():
                card.destroy()
            self.cards.clear()
            for job in jobs:
                card = ctk.CTkButton(self.left, text="", height=68, anchor="w", corner_radius=8,
                                     font=(FONT_FAMILY, 13, "bold"), text_color=C.TEXT,
                                     hover_color=C.CARD_ALT_BG, command=lambda t=job: self.select(t))
                card.pack(fill="x", padx=4, pady=3)
                self.cards[job] = card
        if jobs and self.selected not in jobs:
            self.select(jobs[0])
        else:
            self.render()
        self.after(500, self.tick)

    def render(self):
        for job, card in self.cards.items():
            status, _, ratio, _, elapsed = job.snapshot()
            progress = f"  {ratio:.0%}" if ratio is not None else ""
            color = C.DANGER if status in ("失败", "部分失败") else C.ACCENT_TEXT if job is self.selected else C.TEXT
            card.configure(text=f"{job.title[:18]}\n{status}{progress}   ·   {elapsed//60:02}:{elapsed%60:02}",
                           text_color=color, fg_color=C.CARD_BG if job is self.selected else "transparent")
        job = self.selected
        if not job:
            return
        status, msg, ratio, can_stop, elapsed = job.snapshot()
        self.heading.configure(text=job.title[:22])
        self.info.configure(text=f"{status}    ·    {job.started} 开始    ·    耗时 {elapsed//60} 分 {elapsed%60} 秒")
        self.message.configure(text=msg.splitlines()[0][:64], wraplength=max(310, self.log.winfo_width()-20))
        if can_stop:
            self.stop.pack(side="right")
        else:
            self.stop.pack_forget()
        if ratio is None and job.end_time is None:
            if self.bar.cget("mode") != "indeterminate":
                self.bar.configure(mode="indeterminate")
                self.bar.start()
        else:
            self.bar.stop()
            if self.bar.cget("mode") != "determinate":
                self.bar.configure(mode="determinate")
            self.bar.set(ratio or 0)
        lines = job.lines(self.cursor)
        if lines:
            follow = not self.cursor or self.log.yview()[1] > .98
            self.log.configure(state="normal")
            self.log.insert("end", "".join(f"{ts}   {line}\n" for _, ts, line, _ in lines))
            self.cursor = lines[-1][0]
            extra = int(self.log.index("end-1c").split(".")[0]) - 2501
            if extra > 0:
                self.log.delete("1.0", f"{extra+1}.0")
            if follow:
                self.log.see("end")
            self.log.configure(state="disabled")
