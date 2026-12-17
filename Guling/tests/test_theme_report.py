from copy import deepcopy
from pathlib import Path
from datetime import datetime
import json
import threading

import polars as pl
import pytest

from Guling.data import theme_report as data
from Guling.data.theme_report_store import ThemeReportStore
from Guling.services import deepseek_report as service


NOW = datetime(2026, 12, 15, 16, tzinfo=data.CN_TZ)


def snapshot():
    return data.make_snapshot(
        pool_key=123, pool_name="电网", pool_date="20261214", keywords=["电网"],
        members=[("sh.600001", "甲公司"), ("000002.SZ", "乙公司"), ("000003", "丙公司")],
        model_key="model::flat::profile", model_meta={"dataset_latest_date": "2026-12-15", "c1430": True},
        records={"sh.600001": {"last_action": "buy", "position": 1,
                              "last_action_probs": {"buy": .6, "observe": .4},
                              "history": [{"date": "2026-12-14"}]}},
        live_rows=[{"code": "600001", "_vp15_rank": 3}, {"code": "sz.000002", "_vp15_rank": 1}],
        focus_limit=2)


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def test_snapshot_preserves_per_stock_dates_model_mode_and_missing_signals():
    s = snapshot()
    by_code = {x["code"]: x for x in s["stocks"]}
    assert s["focus_codes"] == ["000002", "600001"]
    assert s["model_intraday_1430"]
    assert by_code["600001"]["local_signal"]["date"] == "2026-12-14"
    assert by_code["600001"]["local_signal"]["action_probabilities"]["buy"] == .6
    assert by_code["000002"]["local_signal"] is None
    other = deepcopy(s)
    other["model_key"] = "model::profile"
    assert data.snapshot_key(s) != data.snapshot_key(other)
    other = deepcopy(s)
    other["stocks"][1]["local_signal"]["action"] = "卖出"
    assert data.snapshot_key(s) != data.snapshot_key(other)


def test_evidence_uses_latest_available_pe_without_forward_leak_and_keeps_missing(tmp_path):
    path = tmp_path / "kline_data/daily_kline_ts/_aux/pe.parquet"
    path.parent.mkdir(parents=True)
    pl.DataFrame({"code": ["sh.600001"] * 3 + ["sz.000002"],
                  "date": [20261212, 20261214, 20261216, 20261215],
                  "pe": [20., 23., 99., None], "pe_ttm": [21., -4., 100., float("nan")]}).write_parquet(path)
    news_root = tmp_path / "scrap_data/news_cls"
    write_json(news_root / "2026-12-14.json", [{"id": 1, "title": "电网招标", "content": "订单增长"}])
    write_json(news_root / "2026-12-16.json", [{"title": "电网未来消息"}])
    write_json(news_root / "2026-10-01.json", [{"title": "电网过期消息"}])
    write_json(news_root / "_state.json", {"not": "news"})
    write_json(tmp_path / "scrap_data/news_em724/2026-12-15.json",
               [{"code": "2", "title": "甲公司新订单", "summary": "建设投运"}])
    e = data.collect_evidence(snapshot(), dataset=tmp_path, now=NOW)
    stocks = {x["code"]: x for x in e["snapshot"]["stocks"]}
    assert stocks["600001"]["valuation"]["date"] == "2026-12-14"
    assert stocks["600001"]["valuation"]["pe_ttm"] == -4
    assert stocks["000002"]["valuation"]["pe_ttm"] is None
    assert stocks["000003"]["valuation"] is None
    assert e["coverage"]["pe_ttm_usable"] == 0
    assert e["coverage"]["news"] == 2
    assert {n["publisher"] for n in e["news"]} == {"财联社", "东方财富"}
    assert any("题材池成员" in w for w in e["warnings"])
    json.dumps(e, allow_nan=False)


def test_announcement_dates_and_urls_and_substantive_reports(tmp_path):
    def ann(day, title, ident, url="finalpage/2026-10-30/123.PDF"):
        timestamp = datetime.fromisoformat(day).replace(tzinfo=data.CN_TZ).timestamp() * 1000
        return dict(announcementTime=timestamp, announcementTitle=title, announcementId=ident, adjunctUrl=url)
    items = [ann("2026-10-30", "第三季度报告", "report"),
             ann("2026-12-16", "业绩预告", "future"),
             ann("2026-12-10", "年报", "bad-url", "http://127.0.0.1/private"),
             *[ann("2026-12-14", "业绩说明会", str(i)) for i in range(7)]]
    write_json(tmp_path / "scrap_data/cninfo/stock/600001.json", items)
    rows = data.load_announcements(tmp_path, "600001", NOW.date(), [])
    assert "future" not in {r["id"] for r in rows}
    assert any(r["id"] == "report" for r in rows)
    assert next(r for r in rows if r["id"] == "bad-url")["url"] == ""
    assert next(r for r in rows if r["id"] == "report")["date"] == "2026-10-30"
    assert all("尚未读取正文" in r["evidence_level"] for r in rows)


def test_cancel_stops_before_local_reads(tmp_path):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(data.ReportCancelled):
        data.collect_evidence(snapshot(), dataset=tmp_path, now=NOW, cancel=cancel)


class Response:
    def __init__(self, chunks, status=200):
        self.chunks, self.status_code = chunks, status

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def iter_lines(self):
        yield b": keep-alive"
        for chunk in self.chunks:
            yield b"data: " + (chunk.encode() if isinstance(chunk, str) else json.dumps(chunk, ensure_ascii=False).encode())


class Session:
    def __init__(self, chunks, status=200):
        self.response = Response(chunks, status)

    def post(self, url, **kwargs):
        self.url, self.kwargs = url, kwargs
        return self.response


def chunks(*, finish="stop", search=True, done=True):
    result = [{"choices": [{"delta": {"reasoning_content": "private fixture"}}]},
              {"choices": [{"delta": {"content": " 中文结论。"}}]}]
    steps = [{"reasoning_content": "private step fixture", "calls": [
        {"id": "one", "type": "deepseek_web_search", "action": {"type": "search", "queries": ["电网"]},
         "status": "completed", "sources": [{"url": "https://example.org/report", "title": "来源"}]}]}] if search else []
    result += [{"choices": [{"delta": {"annotations": [{"url_citation": {"url": "https://example.org/report",
                  "title": "来源", "start_index": 1, "end_index": 6}}], "server_tool_calls": steps},
                  "finish_reason": finish}]}, {"choices": [], "usage": {"total_tokens": 100}}]
    return result + (["[DONE]"] if done else [])


def evidence(tmp_path):
    return data.collect_evidence(snapshot(), dataset=tmp_path, now=NOW)


def test_native_search_stream_and_unicode_citations_no_reasoning_persisted(tmp_path):
    session = Session(chunks())
    texts = []
    report = service.generate_report(evidence(tmp_path), session=session, key="secret", on_text=texts.append)
    assert session.kwargs["json"]["model"] == "deepseek-flash"
    assert session.kwargs["json"]["thinking"] == {"type": "disabled"}
    assert session.kwargs["json"]["tools"][0]["type"] == "deepseek_web_search"
    assert report["body"] == "中文结论。[网络1]"
    assert report["search_count"] == 1
    assert "private" not in json.dumps(report)
    assert texts == [" 中文结论。"]
    assert report["usage"]["total_tokens"] == 100
    rendered = service.report_markdown(report)
    assert "全池 3 只" in rendered
    assert "https://example.org/report" in rendered


@pytest.mark.parametrize("opts,match", [({"finish": "length"}, "截断"), ({"done": False}, "完整报告"),
                                       ({"finish": "content_filter"}, "完整报告")])
def test_partial_output_is_not_a_completed_report(tmp_path, opts, match):
    with pytest.raises(RuntimeError, match=match):
        service.generate_report(evidence(tmp_path), key="secret", session=Session(chunks(**opts)))


@pytest.mark.parametrize("status,match", [(401, "Key"), (402, "余额"), (429, "限流")])
def test_http_errors_are_actionable_and_do_not_leak_key(tmp_path, status, match):
    with pytest.raises(RuntimeError, match=match) as exc:
        service.generate_report(evidence(tmp_path), key="secret", session=Session([], status))
    assert "secret" not in str(exc.value)


def test_http_200_error_during_generation(tmp_path):
    with pytest.raises(RuntimeError, match="生成过程中"):
        service.generate_report(evidence(tmp_path), key="secret", session=Session([{"error": {"message": "secret"}}]))


def test_store_separates_pool_model_and_changed_signal_preserves_history(tmp_path):
    store, snap = ThemeReportStore(tmp_path), snapshot()
    first = store.save(snap, {"markdown": "第一版"})
    second = store.save(snap, {"markdown": "第二版"})
    assert store.latest(snap)["markdown"] == "第二版"
    assert first["archive_path"] != second["archive_path"]
    other = deepcopy(snap)
    other["model_key"] = "different"
    assert store.latest(other) is None
    other = deepcopy(snap)
    other["pool_key"] = "456"
    assert store.latest(other) is None
    assert len(list(tmp_path.rglob("*.json.gz"))) == 2
    assert not list(tmp_path.rglob("*.md"))


def test_safe_urls_reject_local_protocols_and_credentials():
    for url in ("javascript:alert(1)", "file:///etc/passwd", "https://user:pass@example.org"):
        assert service.safe_url(url) == ""
    assert service.safe_url("https://example.org/a")


@pytest.mark.parametrize("body", ["12月15日盘中出现大幅上涨。", "12月15日盘中需观察承接。"])
def test_premarket_wording_does_not_block_storage(tmp_path, body):
    e = evidence(tmp_path)
    e["generated_at"] = "2026-12-15T01:00:00+08:00"
    stream = chunks()
    stream[1]["choices"][0]["delta"]["content"] = body
    stream[2]["choices"][0]["delta"]["annotations"] = []
    report = service.generate_report(e, key="secret", session=Session(stream))
    assert report['body'] == body
    report['markdown'] = service.report_markdown(report)
    saved = ThemeReportStore(tmp_path).save(e['snapshot'], report)
    assert Path(saved['archive_path']).exists()


def test_complete_response_without_search_records_is_accepted(tmp_path):
    report = service.generate_report(evidence(tmp_path), key="secret", session=Session(chunks(search=False)))
    assert report['body'] and report['search_count'] == 0


def test_missing_amount_stays_a_gap_in_chart():
    import numpy as np
    from Guling.app.theme_pool.chart import _smooth_line
    x, y = _smooth_line([0, 1, 2], [0.1, float("nan"), 0.2])
    assert len(x) == 3 and np.isnan(y[1])


@pytest.mark.parametrize('body', [
    ('## 综合判断与关注建议\n\n关注建议：条件关注。'),
    ('## 综合判断与关注建议\n\n综合评级：B。\n\n评级依据：信号分化，等待确认。'),
    ('## 综合判断与关注建议\n\n综合评级：待评级\n\n评级依据：关键证据缺失。'),
    ('## 综合判断与关注建议\n\n综合评级：A'),
])
@pytest.mark.parametrize('kind', ['theme', 'stock'])
def test_diagnostic_content_does_not_block_complete_response(tmp_path, body, kind):
    e = evidence(tmp_path)
    e['snapshot']['report_format'] = 'diagnostic_v2'
    e['snapshot']['report_kind'] = kind
    stream = chunks()
    stream[1]['choices'][0]['delta']['content'] = body
    stream[2]['choices'][0]['delta']['annotations'] = []
    assert service.generate_report(e, key='secret', session=Session(stream))['body'] == body

