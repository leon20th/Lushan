from types import SimpleNamespace
from unittest.mock import Mock

from Guling.app.live.table import LiveTableMixin
from Guling.app.theme_pool.tab import ThemePoolTab
from Guling.data.manager import DataManager
from Guling.data.watchlist_store import WatchlistStore
from Guling.ui import stock_picker


def test_watchlist_identity_and_reload(tmp_path):
    path = tmp_path / "watchlists.json"
    store = WatchlistStore(path)
    key = store.create("持仓", ["sz.000001", "000001"])["id"]
    external = WatchlistStore(path)
    assert external.add_codes(key, ["000001", "sh.600000", "600000.SH"]) == 1
    manager = object.__new__(DataManager)
    manager._watchlist_store = store
    manager.reload_watchlist()
    assert manager.get_watchlist_store() is store
    assert store.get(key)["codes"] == ["sz.000001", "sh.600000"]
    assert store.add_codes(key, ["600000"]) == 0
    store.remove_codes(key, ["000001"])
    assert WatchlistStore(path).get(key)["codes"] == ["sh.600000"]


def test_watchlist_add_row_does_not_pollute_filter_cache():
    table = LiveTableMixin()
    table._active_category = "wl_test"
    table._all_rows = [{"code": "sz.000001"}]
    table._col_filter_states = {}
    for _ in range(3):
        table._table_rows = table._apply_column_filters(table._all_rows)
        table._append_add_row_if_needed()
        assert len(table._table_rows) == 2
        assert len(table._all_rows) == 1


def test_theme_pool_refreshes_live_watchlist():
    live = Mock()
    ThemePoolTab._refresh_sidebar_categories(SimpleNamespace(app=SimpleNamespace(live_tab=live)))
    live._watchlists_changed.assert_called_once_with()


def test_picker_cancel_after_selection(monkeypatch):
    dialog = Mock()
    def select_then_cancel(**kwargs):
        if kwargs.get("on_confirm"):
            kwargs["on_confirm"]("sz.000001")
        return Mock()
    monkeypatch.setattr(stock_picker, "create_styled_dialog", lambda *a, **kw: (dialog, Mock()))
    monkeypatch.setattr(stock_picker, "StockPickerPanel", lambda *a, **kw: select_then_cancel(**kw))
    for name in ("finalize_styled_dialog", "make_ghost_button", "make_primary_button"):
        monkeypatch.setattr(stock_picker, name, Mock())
    monkeypatch.setattr(stock_picker.ctk, "CTkFrame", Mock())
    confirmed = Mock()
    assert stock_picker.open_stock_picker_dialog(Mock(), [], initial_code="", on_confirm=confirmed) is None
    confirmed.assert_not_called()
