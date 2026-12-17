from types import SimpleNamespace

from Guling.app.live_detail.stock_list import StockListMixin


class StockList(StockListMixin):
    def __init__(self):
        self.rows = [{'code': code} for code in ['sz.000001', 'sz.000002', 'sz.000003', 'sz.000004']]
        self._multi_stock_codes = set()
        self._stock_select_anchor = None
        self._stock_canvas = SimpleNamespace(focus_set=lambda: None, canvasy=lambda y: y)
        self.opened = []
    def _get_filtered_rows(self): return self.rows
    def _draw_stock_list(self, **kwargs): pass
    def _select_stock(self, code): self.opened.append(code)


def click(view, idx, state=0, x=50):
    view._on_stock_click(SimpleNamespace(x=x, y=idx * 44 + 5, state=state))


def test_checkbox_ctrl_and_shift_select_without_switching_stock():
    view = StockList()
    click(view, 0)
    click(view, 1, x=12)
    click(view, 3, state=1)
    assert view._selected_stock_codes() == [row['code'] for row in view.rows]
    assert view.opened == ['sz.000001']
    click(view, 1, state=4)
    assert view._selected_stock_codes() == ['sz.000001', 'sz.000003', 'sz.000004']
    click(view, 2)
    assert view._selected_stock_codes() == ['sz.000003']
    assert view.opened[-1] == 'sz.000003'


def test_selected_codes_follow_visible_order_and_filter():
    view = StockList()
    view._select_all_stocks()
    view.rows = [view.rows[3], view.rows[0]]
    assert view._selected_stock_codes() == ['sz.000004', 'sz.000001']
    view._select_all_stocks()
    assert view._selected_stock_codes() == ['sz.000004', 'sz.000001']
    view._select_all_stocks()
    assert view._selected_stock_codes() == []


def test_context_menu_keeps_selection_and_freezes_batch_codes(monkeypatch):
    actions = {}
    def menu(*args, codes, generate, **kwargs):
        actions['生成个股报告'] = lambda: generate(codes, None)
    monkeypatch.setattr('Guling.ui.stock_actions.show_stock_actions', menu)
    view = StockList()
    view.app = SimpleNamespace()
    view.model_key = "model"
    view.parent = None
    view.show_stock_view = lambda codes, tab: None
    batches = []
    view.start_stock_reports = lambda codes, force=None, stock_kind="opportunity": batches.append(codes)
    click(view, 0, x=12)
    click(view, 2, x=12)
    view._on_stock_right_click(SimpleNamespace(y=2 * 44 + 5))
    view._multi_stock_codes.clear()
    actions['生成个股报告']()
    assert batches == [['sz.000001', 'sz.000003']]
    view._on_stock_right_click(SimpleNamespace(y=44 + 5))
    assert view._selected_stock_codes() == ['sz.000002']
