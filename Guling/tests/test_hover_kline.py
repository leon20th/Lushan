from unittest.mock import Mock

import pandas as pd

from Guling.data import preview_bars


def test_report_quote_stops_at_snapshot_date_and_uses_report_model(tmp_path, monkeypatch):
    folder = tmp_path / "kline_data/daily_kline_ts"
    folder.mkdir(parents=True)
    monkeypatch.setattr(preview_bars, "DATASET", tmp_path)
    (folder / "sz.000001.csv").write_text(
        "date,open,high,low,close,volume\n"
        "2026-04-01,10,11,9,11,100\n"
        "2026-04-02,12,15,11,13,100\n")
    store = Mock()
    store.trade_markers.return_value = {"000001": {"2026-04-01": "buy"}}
    row = preview_bars.stock_preview(store, "archive", "v1", "000001", "A", "20260401", True)
    assert row["bars"][-1][0] == "2026-04-01"
    assert row["markers"] == {"2026-04-01": "buy"}
    store.trade_markers.assert_called_once_with("archive", ["000001"], "2026-04-01", "2026-04-01")
    assert preview_bars.stock_preview(store, "", "", "000001", "A", "2026-04-02", True)["markers"] is None
    assert preview_bars.stock_preview(store, "", "", "000001", "A", "缺失", True) is None


def test_training_uses_only_revealed_bars_and_own_orders():
    frame = pd.DataFrame(dict(date=pd.date_range("2026-01-01", periods=4),
                              open=10, high=12, low=9, close=11, volume=120))
    actions = [("2026-01-01", "BUY", 10), ("2026-01-02", "HOLD", 10), ("2026-01-04", "SELL", 11)]
    row = preview_bars.training_preview(frame.iloc[:3], actions, finished=False,
                                        code="sz.000001", name="A", day="2026-01-02")
    assert row["blind"] and row["code"] == "training" and row["name"] == ""
    assert len(row["bars"]) == 2
    assert row["markers"] == {"2026-01-01": "buy"}
    result = preview_bars.training_preview(frame, actions, finished=True, code="sz.000001", name="A")
    assert result["markers"]["2026-01-04"] == "sell"
    assert result["name"] == "A" and not result["blind"]
