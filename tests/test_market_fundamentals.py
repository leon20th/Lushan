from copy import deepcopy

from AshareData.datautils import event_batch, event_model
from Lushan.data import event_insights, fundamental_inputs, fundamental_research
from Lushan.tests.test_fundamental_research import setup_pipeline, snap


def test_market_single_job_and_reuse(tmp_path, monkeypatch):
    runner, _, _, calls = setup_pipeline(tmp_path, monkeypatch)
    first = fundamental_research.fundamental_snapshot(snap())
    other = deepcopy(first)
    other["stock_code"] = other["subject_id"] = other["stocks"][0]["code"] = "600000"
    batches = []

    def materials(snapshot, *args):
        return [], None, [{"text": snapshot["stock_code"]}], []

    def annotate(rows, warnings, *, semantic):
        batches.append([row["text"] for row in rows])
        return "test-fusion"

    def collect(snapshot, *, local, engine, now, **kw):
        assert local[2][0]["text"] == snapshot["stock_code"]
        assert engine == "test-fusion"
        return dict(snapshot=snapshot, generated_at=now.isoformat(), warnings=[])

    monkeypatch.setattr(fundamental_inputs, "local_materials", materials)
    monkeypatch.setattr(fundamental_inputs, "collect_rule_evidence", collect)
    monkeypatch.setattr(event_insights, "annotate", annotate)
    runner.execute([first, other, first], key="", concurrency=500)
    state = runner.state()
    assert state["concurrency"] == 1 and state["completed"] == 2
    assert len(runner.archive.list(kind="fundamental")) == 2
    runner.execute([first, other], key="")
    assert runner.state()["skipped"] == 2
    assert len(calls) == 2
    assert batches == [["002771", "600000"]]


def test_fusion_cache_isolated_and_versioned(tmp_path, monkeypatch):
    monkeypatch.setattr(event_model, "OUT", tmp_path)
    monkeypatch.setattr(event_batch, "_namespace", lambda: b"one")
    calls = []

    def predict(rows, texts, semantic):
        calls.append(texts)
        for row in rows:
            row["event"] = {"kind": "业务进展", "tone": "中性", "confidence": .9, "direction_score": .8}
        return event_model.VERSION + "-fusion"

    monkeypatch.setattr(event_model, "_predict", predict)
    rows = [{"text": "相同新闻"}, {"text": "相同新闻"}]
    event_model.classify(rows, semantic=True)
    rows[0]["event"]["band"] = "R2"
    assert "band" not in rows[1]["event"]
    event_model.classify(rows, semantic=True)
    assert "band" not in rows[0]["event"]
    assert calls == [["相同新闻"]]
    monkeypatch.setattr(event_batch, "_namespace", lambda: b"two")
    event_model.classify(rows, semantic=True)
    assert len(calls) == 2


def test_market_stop_before_classification(tmp_path, monkeypatch):
    import pytest
    from Lushan.data.theme_report import ReportCancelled

    runner, _, _, calls = setup_pipeline(tmp_path, monkeypatch)
    first = fundamental_research.fundamental_snapshot(snap())
    other = dict(first, stock_code="600000", subject_id="600000")

    def materials(*args):
        runner.cancel()
        return [], None, [{"text": "不应推理"}], []

    monkeypatch.setattr(fundamental_inputs, "local_materials", materials)
    monkeypatch.setattr(event_insights, "annotate", lambda *a, **k: pytest.fail("任务已停止"))
    with pytest.raises(ReportCancelled):
        runner.execute([first, other], key="")
    assert not calls
    assert all(i["status"] == "pending" for i in runner.state()["items"])


def test_sparse_fallback_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setattr(event_model, "OUT", tmp_path)
    monkeypatch.setattr(event_batch, "_namespace", lambda: b"unit")
    calls = []

    def predict(rows, texts, semantic):
        calls.append(texts)
        for row in rows:
            row["event"] = {"kind": "一般", "tone": "中性", "confidence": .7, "direction_score": .9}
        return event_model.VERSION + ("-sparse" if len(calls) == 1 else "-fusion")

    monkeypatch.setattr(event_model, "_predict", predict)
    for engine in ("sparse", "fusion", "fusion"):
        assert event_model.classify([{"text": "公告"}], semantic=True).endswith(engine)
    assert len(calls) == 2
