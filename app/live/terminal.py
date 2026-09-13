#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实盘嵌入式终端 mixin."""

import tkinter as tk
from tkinter import BOTH, BOTTOM, LEFT, RIGHT, X, Y, StringVar
import customtkinter as ctk

from Lushan.ui.theme import CTkColors, FONT_FAMILY, ThemedText, get_current_colors, register_theme_callback
from AshareData.utils.log_util import get_logger

logger = get_logger("Lushan.live.terminal")


class LiveTerminalMixin:
	"""终端输出面板：日志追加 / tqdm 进度行替换 / 主题。"""

	def _build_terminal_panel(self):
		"""Embedded terminal panel for market data update logs."""
		self._term_visible = False
		self._term_frame = ctk.CTkFrame(self.parent, fg_color=CTkColors.SHELL_BG)

		# Header bar with title and close button.
		term_header = ctk.CTkFrame(self._term_frame, fg_color=CTkColors.TOPBAR_BG, height=34)
		term_header.pack(fill=X, pady=(4, 0))
		term_header.pack_propagate(False)

		self._term_title_var = StringVar(value="终端输出")
		ctk.CTkLabel(
			term_header, textvariable=self._term_title_var,
			fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.ACCENT_TEXT,
			font=("Consolas", 11, "bold")).pack(side=LEFT)

		ctk.CTkButton(
			term_header, text="x", fg_color=CTkColors.TOPBAR_BG, text_color=CTkColors.MUTED,
			hover_color=CTkColors.CARD_BG, width=30, height=24,
			font=(FONT_FAMILY, 11, "bold"), cursor="hand2",
			command=self._toggle_terminal).pack(side=RIGHT)

		# Text area with scrollbar.
		term_body = ctk.CTkFrame(self._term_frame, fg_color=CTkColors.CARD_BG, corner_radius=10)
		term_body.pack(fill=BOTH, expand=True, padx=24, pady=(0, 4))

		self._term_text = ThemedText(
			term_body, bg_key="TERM_BG", fg_key="TERM_FG",
			font=("Consolas", 12), wrap="word",
			bd=0, relief="flat", height=12,
			on_theme_change=self._apply_terminal_theme_tags)
		self._apply_terminal_theme_tags()
		term_scroll = ctk.CTkScrollbar(term_body, orientation="vertical", command=self._term_text.yview)
		self._term_text.configure(yscrollcommand=term_scroll.set)
		self._term_text.pack(side=LEFT, fill=BOTH, expand=True, padx=(10, 0))
		term_scroll.pack(side=RIGHT, fill=Y, padx=(0, 10))

		register_theme_callback(self._apply_terminal_theme_tags)

	def _toggle_terminal(self):
		if self._term_visible:
			self._term_frame.pack_forget()
			self._term_visible = False
		else:
			self._term_frame.pack(side=BOTTOM, fill=X, pady=(0, 4))
			self._term_visible = True

	def _apply_terminal_theme_tags(self):
		"""Update terminal text tag colours to match the current theme.
		bg/fg are handled automatically by ThemedText."""
		tc = get_current_colors()
		try:
			self._term_text.tag_configure("ok", foreground=tc["TERM_OK"])
			self._term_text.tag_configure("fail", foreground=tc["TERM_FAIL"])
			self._term_text.tag_configure("header", foreground=tc["TERM_HEADER"])
			self._term_text.tag_configure("step", foreground=tc["TERM_STEP"])
		except Exception:
			pass

	def _term_write(self, text: str, tag: str = ""):
		"""Append or update text in the embedded terminal (thread-safe via after).

		Lines containing \\r (tqdm-style) replace the last line instead of appending.
		"""
		def _do():
			try:
				if "\r" in text:
					# tqdm progress: keep only the final segment after the last \r.
					clean = text.split("\r")[-1].rstrip("\n")
					if not clean:
						return
					# Delete the last line in the text widget and replace it.
					self._term_text.delete("end-2l linestart", "end-1c")
					self._term_text.insert("end", clean + "\n", tag)
				else:
					self._term_text.insert("end", text + "\n", tag)
				self._term_text.see("end")
			except tk.TclError:
				pass
		self.app.root.after(0, _do)
