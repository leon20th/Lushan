from types import SimpleNamespace

from Guling.ui import stock_actions


def test_shared_menu_freezes_selection_and_only_removes_matching_watchlist_members(monkeypatch):
    actions, choices, calls = {}, {}, []
    class Body:
        def __init__(self, *args, **kwargs): pass
        def pack(self, **kwargs): pass
        def destroy(self): pass
    class Menu:
        def __init__(self, *args, **kwargs):
            self.body = Body()
            self.root = SimpleNamespace(winfo_height=lambda: 900)
        def _get_widget_scaling(self): return 1
        def section(self, title): pass
        def action(self, title, callback, **kwargs): actions[title] = callback
        def choices(self, title, values, current, callback): choices[title] = (values, callback)
        def show(self): return self
    store = SimpleNamespace(list_all=lambda: [{'id': 'a', 'name': '自选甲', 'codes': ['sz.000001', 'sz.000002']}],
                            remove_codes=lambda key, codes: calls.append(('remove', key, codes)))
    monkeypatch.setattr(stock_actions, 'ActionPopover', Menu)
    monkeypatch.setattr(stock_actions.ctk, 'CTkScrollableFrame', Body)
    monkeypatch.setattr('Guling.data.manager.DataManager', lambda: SimpleNamespace(get_watchlist_store=lambda: store))
    monkeypatch.setattr('Guling.ui.dialogs.ask_yes_no', lambda *args: True)
    monkeypatch.setattr(stock_actions, 'export_stocks', lambda app, codes: calls.append(('export', list(codes))))
    codes = ['sz.000001', 'sh.600000', 'sz.000001']
    stock_actions.show_stock_actions(None, None, app=SimpleNamespace(root=None), codes=codes,
        open_view=lambda codes, tab: calls.append(('view', codes, tab)),
        generate=lambda codes, force: calls.append(('generate', codes, force)),
        select_all=lambda: calls.append('all'), clear_selection=lambda: calls.append('clear'),
        watch_changed=lambda: calls.append('changed'))
    codes.clear()
    actions['查看涨跌停原因']()
    actions['生成交易机会报告']()
    actions['重新生成交易机会报告']()
    actions['导出所选到同花顺']()
    targets, remove = choices['移出自选']
    remove(next(iter(targets)))
    assert calls == [('view', ['sz.000001', 'sh.600000'], '涨跌停原因'),
        ('generate', ['sz.000001', 'sh.600000'], None), ('generate', ['sz.000001', 'sh.600000'], True),
        ('export', ['sz.000001', 'sh.600000']), ('remove', 'a', ['sz.000001']), 'changed']


def test_market_reports_use_full_model_universe_without_theme_scope(monkeypatch):
    from Guling.app.theme_pool.research import open_market_research
    captured = {}
    codes = ['sz.000001', 'sh.600000', 'sz.002771']
    def records(key):
        assert key == 'selected-model'
        return dict.fromkeys(codes, {})
    monkeypatch.setattr('Guling.data.manager.DataManager', lambda: SimpleNamespace(store=SimpleNamespace(stock_records=records)))
    class Detail:
        def __init__(self, parent, app, **kwargs): captured.update(kwargs)
        def start_stock_reports(self, selected, stock_kind="opportunity"): captured['batch'] = selected
    monkeypatch.setattr('Guling.app.live_detail.LiveDetailView', Detail)
    open_market_research(None, SimpleNamespace(), 'selected-model')
    assert captured['batch'] == codes
    assert captured['filtered_stock_codes'] == codes
    assert captured['research_pool_key'] is None
    assert captured['model_key'] == 'selected-model'
