import json

import pytest
from openpyxl import Workbook

from Guling.data.limit_review import load_review, review_days


DAY = "2026-01-08"


def write_day(root, **extra):
    reason = "共同出现的长句不能替代独立的题材说明。" * 40
    rows = [[code, name, *([None] * 7), board, 5, "", 0, 100, 1, 200, "分支", reason]
            for code, name, board in [("000001", "甲", "7天5板"), ("000002", "乙", "2连板")]]
    data = {"date": DAY, "list": [
        {"ZSName": "A", "TCExplain": "", "StockList": rows},
        {"ZSName": "B", "TCExplain": "独立说明", "StockList": rows[:1]}], **extra}
    folder = root / "kaipanla"
    folder.mkdir()
    (folder / f"{DAY}.json").write_text(json.dumps(data), encoding="utf8")
    return reason


def test_original_only_and_missing_supplements(tmp_path):
    reason = write_day(tmp_path)
    assert review_days(tmp_path) == [DAY]
    data = load_review(DAY, tmp_path)
    a, b = data["groups"]
    assert not a["explanation"] and b["explanation"] == "独立说明"
    assert a["stocks"][0]["reason"] == reason
    assert [r["streak"] for r in a["stocks"]] == [None, 2]
    assert a["stocks"][0]["flow"] == 0
    assert len(data["warnings"]) == 2


def test_same_day_join_retains_each_ranking(tmp_path):
    write_day(tmp_path)
    (tmp_path / "zhangtingban").mkdir()
    (tmp_path / "longhu").mkdir()
    book = Workbook()
    book.active.append(["股票代码", "连续涨停天数(天)", "涨停开板次数(次)"])
    book.active.append(["000001", 1, 0])
    book.save(tmp_path / "zhangtingban/20260108涨停板.xlsx")
    ranks = [{"code": "000001", "net_buy": value, "detail": {"reason": reason}}
             for reason, value in [("单日", "-1亿"), ("三日", "2亿")]]
    (tmp_path / "longhu" / f"{DAY}.json").write_text(json.dumps({"stocks": ranks}))
    data = load_review(DAY, tmp_path)
    row = data["groups"][0]["stocks"][0]
    assert row["board"] == "7天5板" and row["streak"] == 1
    assert row["quote"]["涨停开板次数(次)"] == "0"
    assert [(r["reason"], r["net"]) for r in row["rankings"]] == [("单日", "-1亿"), ("三日", "2亿")]
    assert not data["warnings"]


def test_does_not_use_other_dates(tmp_path):
    write_day(tmp_path, _actual_date="2026-01-07")
    with pytest.raises(ValueError, match="其他日期"):
        load_review(DAY, tmp_path)


def test_quotes_use_only_matching_daily_bar(tmp_path):
    root = tmp_path / "scrap_data"
    root.mkdir()
    write_day(root)
    daily = tmp_path / "kline_data/daily_kline_ts"
    daily.mkdir(parents=True)
    (daily / "sz.000001.csv").write_text("date,close,pctChg\n2026-01-07,10,-1\n2026-01-08,11,10\n")
    (daily / "sz.000002.csv").write_text("date,close,pctChg\n2026-01-09,5,0\n")
    a, b = load_review(DAY, root)["groups"][0]["stocks"]
    assert (a["close"], a["change"]) == (11, 10)
    assert (b["close"], b["change"]) == (None, None)


def test_seats_keep_sides_order_and_missing_values():
    from Guling.data.limit_review import _seats
    rows = [{"name": "甲", "tags": ["一线游资"], "buy_amount_wan": "1,030.25", "sell_amount_wan": "50"},
            {"name": "乙", "net_amount_wan": "-19.90"},
            {"name": "机构专用"}] + [{"name": "机构专用"}] * 4
    detail = {"buy_top5_departments": {"rows": rows}}
    seats = _seats(detail, "buy")
    assert len(seats) == 5
    assert seats[0] == dict(name="甲", tags=["一线游资"], buy=1030.25, sell=50.0, net=980.25)
    assert seats[1]["net"] == -19.9 and seats[1]["buy"] is None
    assert seats[2]["net"] is None
    assert not _seats(detail, "sell")


def test_seat_aliases_exact_match_only():
    from AshareData.datautils.seat_aliases import alias_index, seat_key
    index = alias_index([("甲", '["某证券上海路"]'), ("乙", ["某证券上海路", "某证券上海路"])])
    assert index[seat_key("某证券股份有限公司上海路证券营业部")] == ["甲", "乙"]
    assert seat_key("某证券上海路第二营业部") not in index


def test_preview_excludes_future_bars_and_bounds_window(tmp_path):
    from datetime import date, timedelta
    from Guling.data.limit_review import _daily_bars
    dates = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(90)]
    (tmp_path / "sz.000001.csv").write_text("date,open,high,low,close,volume,pctChg\n" +
        "".join(f"{day},10,12,9,11,500,10\n" for day in dates))
    bars, close, change = _daily_bars(tmp_path, dates[70], "000001")
    assert len(bars) == 60 and bars[0][0] == dates[11]
    assert bars[-1] == (dates[70], 10, 12, 9, 11, 500)
    assert close == 11 and change == 10


def test_trade_markers_filter_model_history():
    import polars as pl
    from Guling.data.live_store import ACTION_CODE, LiveTradingStore
    store = LiveTradingStore.__new__(LiveTradingStore)
    store._hist = {"model": pl.DataFrame(dict(
        code=["sz.000001"]*3 + ["sz.000002", "sz.000003"],
        date_int=[20260101, 20260102, 20260103, 20260101, 20260101],
        action=[ACTION_CODE[k] for k in ("buy", "sell", "buy", "hold", "buy")]))}
    assert store.trade_markers("model", ["000001", "000002"], "2026-01-01", "2026-01-02") == {
        "000001": {"2026-01-01": "buy", "2026-01-02": "sell"}, "000002": {}}


def test_preview_reads_pages_backwards_without_later_dates(tmp_path, monkeypatch):
    import numpy as np
    from datetime import date, timedelta
    from Guling.data import preview_bars
    days = [(date(2026, 1, 1) + timedelta(days=i)).strftime("%Y%m%d") for i in range(90)]
    monkeypatch.setattr(preview_bars, "get_trade_date_list", lambda: days)
    (tmp_path / "columns.json").write_text(json.dumps({
        "cols": ["trade_date_idx", "open", "close", "low", "high", "volume"]}))
    folder = tmp_path / "sz.000001"
    folder.mkdir()
    for i in range(3):
        np.save(folder / f"part_{i:05}.npy",
                np.array([[j, 10, 11, 9, 12, 100] for j in range(i * 30, i * 30 + 30)]))
    bars = preview_bars.recent_bars("sz.000001", days[69], root=tmp_path)
    assert len(bars) == 60
    assert bars[0] == ("2026-01-11", 10, 12, 9, 11, 100)
    assert bars[-1][0] == "2026-03-11"


def test_moving_averages_use_hidden_closes_and_align_to_visible_window():
    from Guling.data.preview_bars import preview_window
    history = [(i, 1, 2, 3, i, 0) for i in range(1, 121)]
    bars, averages = preview_window(history)
    assert bars == history[-60:]
    for n in (5, 10, 20, 60):
        assert averages[n] == [i - (n - 1) / 2 for i in range(61, 121)]
    bars, averages = preview_window(history[:10])
    assert averages == {5: [3, 4, 5, 6, 7, 8], 10: [5.5], 20: [], 60: []}
