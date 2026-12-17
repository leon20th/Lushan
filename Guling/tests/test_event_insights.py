from AshareData.datautils.dataloaders.announcements import attach_sina
import gzip
import json
import sqlite3
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from AshareData.datautils import event_model
from AshareData.datautils.dataloaders.feature_build import event_features as features
from Guling.app.theme_pool import news
from Guling.data import event_insights as events
from Guling.services.fundamental_rules import generate_rule_report
from Guling.tests.test_fundamental_rules import evidence


def loss():
    return dict(
        date="2026-12-10",
        title="年度业绩预告",
        category="growth",
        source_id="公告-002771-1",
        text="公司预计归母净利润亏损2,500万元。",
        event=dict(kind="业绩恶化", confidence=0.87, tone="偏负面", direction_score=0.90),
    )


def test_cap_requires_fresh_body_and_two_heads():
    ev = evidence()
    raw = generate_rule_report(ev)["rule_result"]
    a = loss()
    ev["snapshot"]["stocks"][0]["announcements"] = [a]
    result = generate_rule_report(ev)["rule_result"]
    assert result["grade"] == "B" and result["score"] == raw["score"]
    assert result["caps"][0]["source"] == a["source_id"]
    for change in (
        dict(date="2026-01-01"),
        dict(text=""),
        dict(date="2026-12-20"),
        dict(text="本期预计扭亏，去年预计归母净利润亏损500万元。"),
        dict(event=dict(a["event"], confidence=0.7)),
        dict(event=dict(a["event"], direction_score=0.7)),
    ):
        assert events.earnings_cap([dict(a, **change)], "2026-12-16") is None
    assert (
        events.earnings_cap([a, dict(a, title="业绩预告修正公告", date="2026-12-15")], "2026-12-16")
        is None
    )


def test_local_body_no_future_and_no_pdf(tmp_path):
    folder = tmp_path / "scrap_data/sina_ann/history_20200101"
    folder.mkdir(parents=True)
    db = sqlite3.connect(folder / "ann.sqlite")
    db.executescript("create table base(id,day);create table docs(id,error,chars,body);")
    for i, day in enumerate(("2026-12-10", "2026-12-20")):
        db.execute("insert into base values(?,?)", (i, day))
        db.execute(
            "insert into docs values(?,?,?,?)", (i, "", 4000, gzip.compress(("文" * 4000).encode()))
        )
    db.commit()
    db.close()
    rows = [dict(id=i, date="2026-12-10") for i in range(2)]
    attach_sina(tmp_path, rows, date(2026, 12, 16), [])
    assert len(rows[0]["text"]) == 3500 and "text" not in rows[1]


def test_clarification_cannot_imply_risk_closed(monkeypatch):
    class Stub:
        def predict(self, texts):
            return np.eye(9)[[2, 2]], np.eye(3)[[2, 2]]

    monkeypatch.setattr(event_model, "load", lambda: Stub())
    monkeypatch.setattr(event_model, "semantic_head", lambda: None)
    row = dict(source_id="新闻1", date="2026-12-15", title="", text="澄清公告")
    ev = dict(snapshot={"stocks": []}, warnings=[], news=[row, dict(row)])
    events.summarize(ev)
    assert ev["event_summary"]["signals"] == 1
    assert ev["event_summary"]["version"].endswith("sparse")
    assert row["event"]["tone"] == "待核实"


def test_two_feeds_dedup(tmp_path, monkeypatch):
    monkeypatch.setattr(news, "NEWS_DIR", tmp_path / "news_cls")
    monkeypatch.setattr(news, "annotate", lambda *a: None)
    for folder, items in [
        ("news_cls", [{"content": "财联社2月1日电，算力扩张"}]),
        ("news_em724", [{"summary": "算力扩张"}, {"summary": "算力合作"}]),
    ]:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "2026-02-01.json").write_text(json.dumps(items))
    assert [r["tags"][0] for r in news.pool_news(["算力"])] == ["财联社", "东财"]


def test_close_and_session_lag(tmp_path, monkeypatch):
    fri = datetime(2026, 12, 11, 15)
    mon = datetime(2026, 12, 14, 15)
    assert features.assign_close(fri, [fri, mon]) == fri
    assert features.assign_close(fri.replace(second=1), [fri, mon]) == mon
    assert features.assign_close(datetime(2026, 12, 13), [fri, mon]) == mon
    path = tmp_path / "panel.parquet"
    monkeypatch.setattr(features, "EVENT_PATH", path)
    pd.DataFrame([[10, 5] + [0.5] * 13], columns=features.KEYS + features.EVENT_COLUMNS).to_parquet(path)
    panel = pd.DataFrame([[10, 5], [11, 5]], columns=features.KEYS)
    assert features.join_event_features(panel).ev_pos.tolist() == [0, 0.5]
    with pytest.raises(ValueError):
        features.join_event_features(panel, lag=-1)


@pytest.mark.parametrize("kind", ["theme", "opportunity"])
def test_paid_report_includes_local_signals_without_paid_requests(tmp_path, monkeypatch, kind):
    from Guling.services.deepseek_report import generate_report, report_markdown
    from Guling.tests.test_theme_report import Session, chunks
    from Guling.tests.test_theme_report import evidence as fixture

    ev = fixture(tmp_path)
    ev["snapshot"]["report_kind"] = kind
    ev["news"] = [
        dict(
            date="2026-12-15",
            title="中标项目",
            text="公司中标项目",
            publisher="财联社",
            local_file="sample.json",
            item_id="n1",
        )
    ]

    def local(rows, **kwargs):
        rows[0]["event"] = dict(kind="业务进展", confidence=0.87, tone="偏正面", direction_score=0.80)
        return "event-v1-fusion"

    monkeypatch.setattr(events, "classify", local)
    session = Session(chunks())
    report = generate_report(ev, session=session, key="fake")
    assert "event_summary" in session.kwargs["json"]["messages"][1]["content"]
    assert report["evidence"]["event_summary"]["highlights"][0]["source_id"] == "新闻1"
    assert "业务进展 87%" in report_markdown(report)
