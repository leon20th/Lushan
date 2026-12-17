import json
import sqlite3

import pytest

from AshareData.datautils import event_batch, event_model
from Guling.data.event_insights import annotate
from Guling.data.fundamental_inputs import collect_rule_evidence
from Guling.data.theme_report_store import read_report
from Guling.scripts.compact_reports import compact


def test_report_inference_only_reads_shared_cache(tmp_path, monkeypatch):
    calls = []

    def predict(rows, texts, semantic):
        calls.extend(texts)
        for row in rows:
            row["event"] = dict(kind="一般", tone="中性", confidence=.8, direction_score=0)
        return event_model.VERSION + "-fusion"

    monkeypatch.setattr(event_model, "OUT", tmp_path)
    monkeypatch.setattr(event_batch, "_namespace", lambda: b"one")
    monkeypatch.setattr(event_model, "_predict", predict)
    cache = tmp_path / "fusion_cache.sqlite"
    annotate([{"title": "旧"}], [], semantic=True)
    assert not cache.exists()
    event_model.classify([{"title": "旧"}], semantic=True)
    calls.clear()
    rows = [{"title": "旧"}, {"title": "新"}]
    annotate(rows, [], semantic=True)
    assert calls == ["新"] and all(row["event"] for row in rows)
    db = sqlite3.connect(cache)
    try:
        assert db.execute("select count(*) from events").fetchone() == (1,)
    finally:
        db.close()


def test_no_snapshot(tmp_path):
    snapshot = {"title": "A", "stock_code": "600001", "stocks": [{"name": "A"}]}
    evidence = collect_rule_evidence(snapshot, dataset=tmp_path, local=([], "", [], []))
    assert "暂无全市场财务快照，请更新行情数据" in evidence["warnings"]
    assert not list(tmp_path.iterdir())


def test_compact_preserves_edits_and_updates_index(tmp_path):
    root = tmp_path / ("a" * 24)
    root.mkdir()
    src = root / "1.json"
    src.write_text(json.dumps({"markdown": "存档"}))
    md = src.with_suffix(".md")
    md.write_text("手工修改")
    with pytest.raises(ValueError):
        compact(tmp_path)
    assert src.exists() and md.read_text() == "手工修改"
    md.write_text("存档")
    db = sqlite3.connect(tmp_path / "archive.sqlite3")
    try:
        with db:
            db.execute("create table reports(id integer, json_path text)")
            db.execute("insert into reports values(1,?)", (str(src),))
        assert compact(tmp_path) == 1 and compact(tmp_path) == 0
        path, = db.execute("select json_path from reports").fetchone()
        assert not md.exists() and not src.exists()
        assert path.endswith(".json.gz") and read_report(path) == read_report(src)
        assert read_report(path)["markdown"] == "存档"
    finally:
        db.close()
