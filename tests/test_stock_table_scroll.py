import tkinter as tk

import customtkinter as ctk
import pytest

from Lushan.ui.stock_table import StockTable


def test_header_tracks_horizontal_offset_after_scroll_and_resize():
    try:
        root = ctk.CTk()
    except tk.TclError as exc:
        pytest.skip(str(exc))
    try:
        root.geometry("960x500")
        table = StockTable(root, selection_column=True)
        table.set_rows([{"code": "600000", "name": "测试"}])
        root.update()
        table._on_table_resized()
        header, body = table._header_canvas, table._data_canvas
        root.update()
        assert header.winfo_width() == body.winfo_width()
        assert header.cget("scrollregion").split()[2] == body.cget("scrollregion").split()[2]
        for fraction in (0, .25, 1, .15):
            body.xview_moveto(fraction)
            root.update()
            assert header.canvasx(0) == body.canvasx(0)
        assert body.canvasx(0) > 0
        root.geometry("1150x500")
        root.update()
        table._on_table_resized()
        root.update()
        assert header.canvasx(0) == body.canvasx(0)
    finally:
        root.destroy()
