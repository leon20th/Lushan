"""双层研报的真实边界：数据时点、跨波口径、队列部分成功和历史隔离。"""
from copy import deepcopy
from datetime import datetime
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from Lushan.data import research_data as data
from Lushan.data.research_archive import ResearchArchive
from Lushan.data.theme_report import CN_TZ, ReportCancelled, make_snapshot
from Lushan.services.research_batch import ResearchRunner
from Lushan.services.deepseek_report import ReportAPIError, report_markdown
from Lushan.app.theme_pool.research import ThemeResearchMixin, latest_subjects, matches_view, task_factory
from Lushan.ui.stock_table import StockTableMixin

NOW = datetime(2026, 12, 15, 17, tzinfo=CN_TZ)


class ThemeData:
    def ensure_base(self):
        pass

    def latest_tdi(self):
        return 9

    def date_of(self, tdi):
        return f"2026-12-{tdi + 6:02d}"

    def display_pools(self, upto):
        return {1: 8}

    def wave_pool(self, pool, start, latest):
        return [("600001", 8), ("000002", 9)]

    def pool_name(self, pool):
        return "测试题材"

    def pool_keywords(self, pool):
        return ["测试题材"]

    def pool_names_of(self, code):
        return ["测试题材", "其他关联"]

    def state(self, pool):
        return pd.DataFrame([dict(tdi=8, w_idx=4, w_ratio=.5, w_age=4, w_decay=0, m00=.2),
                             dict(tdi=9, w_idx=4, w_ratio=.7, w_age=5, w_decay=0, m00=.3)])

    def amt_share(self, pool, start, end):
        return pd.DataFrame([dict(tdi=8, amt_share=.02), dict(tdi=9, amt_share=.025)])

    def theme_pos(self, pool):
        return pd.DataFrame([dict(tdi=9, code="600001", p_lu=1, p_in_pool=1, p_board=2)])


def research_data(tmp_path, theme=None):
    directory = tmp_path / "kline_data/daily_kline_ts"
    directory.mkdir(parents=True)
    pd.DataFrame([dict(date=f"2026-12-{day:02d}", close=10, amount=1e8 if day < 15 else 2e8,
                       turn=3, pctChg=1 if day < 16 else 99, tradestatus=1) for day in range(10, 17)]).to_csv(directory / "sh.600001.csv", index=False)
    service = data.ResearchData("model::flat::profile", {"dataset_latest_date": "2026-12-15"},
                               {"sh.600001": {"last_action": "buy", "history": [{"date": "2026-12-14"}]}},
                               theme_data=theme or ThemeData(), dataset=tmp_path, now=NOW)
    service._ranks = {"600001": {"percentile": .9, "score": 5, "market_rank": 100}, "000002": {"percentile": .4, "score": 1, "market_rank": 2000}}
    service._events = {"available": True, "stocks": {"600001": {"date": "2026-12-15", "ch": 0, "n_boards": 2}}}
    return service


def test_theme_contains_all_states_and_sparse_events_are_not_missing_quotes(tmp_path):
    service = research_data(tmp_path)
    snapshot = service.theme_snapshot(1)
    summary = snapshot["pool_summary"]
    assert summary["phase"] == "增强"
    assert summary["leader_rank_mean"] == 1050
    assert summary["leader_rank_count"] == 2
    assert summary["amount_share_delta_pp"] == pytest.approx(.5)
    assert summary["market_coverage"] == 1
    assert summary["event_coverage"] == 2
    assert summary["limit_up"] == 1 and summary["limit_down"] == 0
    assert summary["new_entries"] == 1
    assert snapshot["focus_codes"] == []
    leader = snapshot["leaders"][0]
    assert leader["code"] == "600001"
    assert leader["market"]["date"] == "2026-12-15"
    assert leader["market"]["day_change_pct"] == 1
    assert leader["market"]["amount_vs_previous_5d"] == 2
    assert leader["market"]["return_5d_pct"] == pytest.approx((1.01 ** 5 - 1) * 100)
    assert leader["local_signal"]["date"] == "2026-12-14"
    assert "recent" not in leader["market"]
    json.dumps(snapshot, allow_nan=False)


@pytest.mark.parametrize("reason", ["different_wave", "gap", "missing_wave"])
def test_amount_share_delta_requires_contiguous_same_wave(tmp_path, reason):
    theme = ThemeData()
    original = theme.state(1)
    shares = theme.amt_share(1, 0, 9)
    if reason == "different_wave":
        original.loc[1, "w_idx"] = 5
    elif reason == "gap":
        shares.loc[0, "tdi"] = 7
    else:
        original = original.iloc[1:]
    theme.state = lambda _: original
    theme.amt_share = lambda *_: shares
    assert research_data(tmp_path, theme).theme_snapshot(1)["pool_summary"]["amount_share_delta_pp"] is None


def test_stale_wave_is_not_labeled_as_fresh_hotspot(tmp_path):
    theme = ThemeData()
    frame = theme.state(1).iloc[:1].copy()
    frame.loc[0, "w_age"] = 1
    theme.state = lambda _: frame
    snapshot = research_data(tmp_path, theme).theme_snapshot(1)
    assert snapshot["pool_summary"]["phase"] == "静默续池"
    assert snapshot["pool_summary"]["wave_gap_days"] == 1
    evidence = data.research_evidence(snapshot, dataset=tmp_path, now=NOW)
    assert any("旧波状态不是当天强度" in w for w in evidence["warnings"])


def test_theme_evidence_does_not_load_company_financials(tmp_path, monkeypatch):
    snapshot = research_data(tmp_path).theme_snapshot(1)
    monkeypatch.setattr(data, "collect_evidence", lambda *a, **kw: pytest.fail("题材日报不得读取逐股财务"))
    evidence = data.research_evidence(snapshot, dataset=tmp_path, now=NOW)
    assert evidence["coverage"]["focus_stocks"] == 0
    assert all(s["valuation"] is None and s["announcements"] == [] for s in evidence["snapshot"]["stocks"])
    assert any("同日行情覆盖 1/2" in w for w in evidence["warnings"])


def test_stock_snapshot_only_researches_one_company_and_restores_recent_prices(tmp_path):
    service = research_data(tmp_path)
    snapshot = service.stock_snapshot("sh.600001", 1)
    assert snapshot["report_kind"] == "stock"
    assert [s["code"] for s in snapshot["stocks"]] == ["600001"]
    assert snapshot["pool_context"]["pool_summary"]["members"] == 2
    assert snapshot["stocks"][0]["market"]["recent"][-1]["date"] == "2026-12-15"
    assert "recent" not in service.theme_snapshot(1)["stocks"][-1]["market"]


def snapshot(subject="1", kind="theme", date="2026-12-15", model="alpha::flat"):
    s = make_snapshot(pool_key=1, pool_name="测试题材", pool_date="2026-12-15", keywords=["测试"],
                      members=[("600001", "甲公司")], model_key=model, model_meta={}, records={})
    s.update(subject_id=subject, report_kind=kind, report_date=date, title=subject + "研究",
             pool_summary={"phase": "增强", "amount_share": .02}, stock_code="600001" if kind == "stock" else None)
    return s


def collector(snapshot, **kwargs):
    s = deepcopy(snapshot)
    for stock in s["stocks"]:
        stock.update(announcements=[], valuation=None)
    return {"snapshot": s, "generated_at": snapshot["report_date"] + "T17:00:00+08:00", "news": [], "warnings": [],
            "coverage": {k: 0 for k in ("pool_stocks", "focus_stocks", "news", "pe_records", "pe_ttm_usable", "model_signals", "announcement_stocks", "announcement_bodies")}}


def analyzer(evidence, **kwargs):
    return {"evidence": evidence, "body": "## 一眼看懂\n\n证据与条件。", "sources": [], "search_count": 1,
            "generated_at": evidence["generated_at"], "report_kind": evidence["snapshot"]["report_kind"]}


def saved(archive, snap):
    report = analyzer(collector(snap))
    report["markdown"] = report_markdown(report)
    return archive.save(snap, report)


def test_archive_keeps_versions_and_isolates_date_model_kind_and_subject(tmp_path):
    archive = ResearchArchive(tmp_path)
    original = snapshot()
    first = saved(archive, original)
    second = saved(archive, original)
    assert first["markdown_path"] != second["markdown_path"]
    saved(archive, snapshot(kind="stock", subject="1:600001"))
    saved(archive, snapshot(model="alpha::continuous"))
    saved(archive, snapshot(date="2026-12-16"))
    assert len(archive.list(kind="theme", date="2026-12-15", model_key="alpha::flat")) == 2
    assert archive.completed(original)["markdown_path"] == second["markdown_path"]
    assert len(latest_subjects(archive.list(kind="theme", date="2026-12-15", model_key="alpha::flat"))) == 1
    assert archive.previous(original) is None
    assert archive.previous(snapshot(date="2026-12-16"))["date"] == "2026-12-15"
    assert archive.previous(snapshot(date="2026-12-16", model="missing")) is None


def test_corrupted_report_is_not_treated_as_completed(tmp_path):
    archive = ResearchArchive(tmp_path)
    report = saved(archive, snapshot())
    Path(report["markdown_path"]).with_suffix(".json").write_text("broken")
    assert archive.completed(snapshot()) is None


def test_batch_saves_partial_success_and_retry_skips_completed(tmp_path):
    runner = ResearchRunner(ResearchArchive(tmp_path))
    inputs = [snapshot("1"), snapshot("2"), snapshot("3")]
    seen = []
    def fail_one(evidence, **kwargs):
        subject = evidence["snapshot"]["subject_id"]
        seen.append(subject)
        if subject == "2":
            raise RuntimeError("暂时失败 secret")
        return analyzer(evidence)
    runner.execute(inputs, key="secret", collector=collector, analyzer=fail_one)
    assert runner.state()["completed"] == 2 and runner.state()["failed"] == 1
    assert len(runner.archive.list()) == 2
    assert "secret" not in runner.manifest.read_text()
    def retry(evidence, **kwargs):
        seen.append(evidence["snapshot"]["subject_id"])
        return analyzer(evidence)
    runner.execute(inputs, key="secret", collector=collector, analyzer=retry)
    assert seen == ["1", "2", "3", "2"]
    assert runner.state()["skipped"] == 2
    assert len(runner.archive.list()) == 3


def test_cancel_retains_finished_reports_and_pending_item(tmp_path):
    runner = ResearchRunner(ResearchArchive(tmp_path))
    def stop_second(evidence, **kwargs):
        if evidence["snapshot"]["subject_id"] == "2":
            runner.cancel_event.set()
        return analyzer(evidence)
    with pytest.raises(ReportCancelled):
        runner.execute([snapshot("1"), snapshot("2")], key="key", collector=collector, analyzer=stop_second)
    assert len(runner.archive.list()) == 1
    assert runner.state()["items"][1]["status"] == "pending"


@pytest.mark.parametrize("status", [401, 402, 403, 429])
def test_account_failure_pauses_remaining_requests(tmp_path, status):
    runner = ResearchRunner(ResearchArchive(tmp_path))
    seen = []
    def denied(evidence, **kwargs):
        seen.append(evidence)
        raise ReportAPIError(status)
    runner.execute([snapshot("1"), snapshot("2")], key="key", collector=collector, analyzer=denied)
    assert len(seen) == 1
    assert [item["status"] for item in runner.state()["items"]] == ["failed", "pending"]
    assert not runner.archive.list()


def test_previous_report_is_supplied_only_as_dated_comparison(tmp_path):
    runner = ResearchRunner(ResearchArchive(tmp_path))
    saved(runner.archive, snapshot(date="2026-12-14"))
    def compare(evidence, **kwargs):
        assert evidence["previous_report"]["date"] == "2026-12-14"
        return analyzer(evidence)
    runner.execute([snapshot()], key="key", collector=collector, analyzer=compare)
    assert runner.state()["completed"] == 1


def test_task_preparation_failure_does_not_drop_other_subjects(monkeypatch):
    class BrokenData:
        report_date = "2026-12-15"
        def __init__(self, *args, **kwargs):
            pass
        def active_pools(self):
            return {1: 1, 2: 2}
        def theme_snapshot(self, pool):
            if pool == 1:
                raise ValueError("题材文件缺失")
            return snapshot("2")
    monkeypatch.setattr("Lushan.app.theme_pool.research.ResearchData", BrokenData)
    factory = task_factory({"model_key": "alpha", "records": {}, "model_meta": {}}, all_themes=True)
    results = list(factory(None))
    assert results[0]["prepare_error"] == "题材文件缺失"
    assert results[1]["subject_id"] == "2"


@pytest.mark.parametrize("field,value", [("kind", "stock"), ("subject", "2"), ("date", "2026-12-14"), ("model_key", "alpha::continuous")])
def test_progress_is_never_shown_under_a_different_view(field, value):
    current = {"kind": "theme", "subject": "1", "report_date": "2026-12-15", "model_key": "alpha::flat"}
    view = {"kind": "theme", "subject": "1", "date": "2026-12-15", "model_key": "alpha::flat"}
    assert matches_view(current, **view)
    view[field] = value
    assert not matches_view(current, **view)


def test_selection_column_toggles_without_ctrl_and_supports_select_all():
    class Table(StockTableMixin):
        def _draw_rows(self):
            pass
    table = Table()
    table._data_canvas = SimpleNamespace(focus_set=lambda: None, canvasy=lambda y: y, canvasx=lambda x: x)
    table._col_ids, table._col_widths = ["__select__", "code"], [64, 100]
    table._page, table._page_size, table._row_height = 0, 100, 50
    table._table_rows = [{"code": "600001"}, {"code": "000002"}]
    table._selected_rows, table._last_clicked_row = set(), -1
    for y in (10, 60):
        table._on_table_click(SimpleNamespace(x=20, y=y, state=0))
    assert table._selected_rows == {0, 1}
    table._on_table_click(SimpleNamespace(x=20, y=10, state=0))
    assert table._selected_rows == {1}
    table._toggle_research_selection()
    assert table._selected_rows == {0, 1}
    table._toggle_research_selection()
    assert not table._selected_rows


def test_detail_research_keeps_displayed_model_when_global_selection_changes(monkeypatch):
    class Page(ThemeResearchMixin):
        def _research_context(self, freeze):
            return {"model_key": "new-global-model", "pool_key": 63}
    page = Page()
    page.app = object()
    page._detail_view = SimpleNamespace(model_key="displayed-model::flat")
    seen = []
    monkeypatch.setattr("Lushan.app.theme_pool.research.open_stock_research", lambda *args: seen.append(args))
    page._detail_stock_research("603396")
    assert seen == [(page.app, "603396", "displayed-model::flat", 63)]


def test_missing_only_reuses_same_day_despite_changed_snapshot(tmp_path):
    runner = ResearchRunner(ResearchArchive(tmp_path))
    original = snapshot()
    saved(runner.archive, original)
    changed = deepcopy(original)
    changed['feature_version'] = 'newer-local-features'
    assert runner.archive.completed(changed) is None
    runner.execute([changed], key='key', only_missing=True, collector=collector,
                   analyzer=lambda *a, **kw: pytest.fail('已有同日完整报告不应调用 API'))
    assert runner.state()['skipped'] == 1
    changed['model_key'] = 'different-model'
    assert runner.archive.available_today(changed) is None
    changed['model_key'] = original['model_key']
    changed['report_date'] = '2026-12-16'
    assert runner.archive.available_today(changed) is None
    runner.execute([original], key='key', force=True, collector=collector, analyzer=analyzer)
    assert runner.state()['completed'] == 1
    assert len(runner.archive.list()) == 2


def test_concurrent_reports_have_isolated_previews_and_all_results_saved(tmp_path):
    import threading
    runner = ResearchRunner(ResearchArchive(tmp_path))
    barrier = threading.Barrier(2)
    seen = []
    def parallel(evidence, on_text, **kwargs):
        subject = evidence['snapshot']['subject_id']
        on_text('only-' + subject)
        barrier.wait(timeout=5)
        active = runner.state()['active']
        assert active['1']['partial'] == 'only-1'
        assert active['2']['partial'] == 'only-2'
        seen.append(subject)
        barrier.wait(timeout=5)
        return analyzer(evidence)
    runner.execute([snapshot('1'), snapshot('2')], key='key', concurrency=2, collector=collector, analyzer=parallel)
    assert sorted(seen) == ['1', '2']
    assert runner.state()['completed'] == 2
    assert len(runner.archive.list()) == 2
    assert not runner.state()['active']


def test_heat_priority_and_missing_heat_last(tmp_path):
    runner = ResearchRunner(ResearchArchive(tmp_path))
    inputs = [snapshot(str(i)) for i in range(4)]
    for row, heat in zip(inputs, [None, 30, 1, 20]):
        row['leaders'] = [] if heat is None else [{'leader': {'market_rank': heat}, 'name': '龙头'}]
    seen = []
    def analyze(evidence, **kwargs):
        seen.append(evidence['snapshot']['subject_id'])
        return analyzer(evidence)
    runner.execute(inputs, key='key', collector=collector, analyzer=analyze)
    assert seen == ['2', '3', '1', '0']


def test_parallel_rate_limit_stops_dispatch_but_preserves_inflight_success(tmp_path):
    import threading
    runner = ResearchRunner(ResearchArchive(tmp_path))
    barrier = threading.Barrier(2)
    seen = []
    def analyze(evidence, **kwargs):
        subject = evidence['snapshot']['subject_id']
        seen.append(subject)
        barrier.wait(timeout=5)
        if subject == '1':
            raise ReportAPIError(429)
        # Wait for failure to be published before finishing the other in-flight report.
        import time
        deadline = time.monotonic() + 5
        while not runner.state()['failed'] and time.monotonic() < deadline:
            time.sleep(.01)
        assert runner.state()['failed'] == 1
        return analyzer(evidence)
    runner.execute([snapshot('1'), snapshot('2'), snapshot('3')], key='key', concurrency=2,
                   collector=collector, analyzer=analyze)
    assert sorted(seen) == ['1', '2']
    assert [i['status'] for i in runner.state()['items']] == ['failed', 'done', 'pending']
    assert len(runner.archive.list()) == 1
    assert '暂停' in runner.state()['message']


def test_parallel_cancel_leaves_unfinished_reports_pending(tmp_path):
    import threading
    runner = ResearchRunner(ResearchArchive(tmp_path))
    barrier = threading.Barrier(2)
    def analyze(evidence, **kwargs):
        barrier.wait(timeout=5)
        runner.cancel_event.set()
        return analyzer(evidence)
    with pytest.raises(ReportCancelled):
        runner.execute([snapshot('1'), snapshot('2'), snapshot('3')], key='key', concurrency=2,
                       collector=collector, analyzer=analyze)
    assert [i['status'] for i in runner.state()['items']] == ['pending', 'pending', 'pending']
    assert not runner.state()['active']
    assert not runner.archive.list()


def test_diagnostic_missing_only_treats_absent_grade_as_incomplete(tmp_path):
    archive = ResearchArchive(tmp_path)
    snap = snapshot()
    snap['report_format'] = 'diagnostic_v2'
    saved(archive, snap)
    assert archive.available_today(snap) is None
    report = analyzer(collector(snap))
    report['body'] = '## 综合判断与关注建议\n\n**综合评级：B。** 信号分化。\n\n评级依据：催化待验证。'
    report['markdown'] = report_markdown(report)
    archive.save(snap, report)
    assert archive.available_today(snap) is not None


def test_queue_priority_uses_top_three_mean_instead_of_best_member(tmp_path):
    runner = ResearchRunner(ResearchArchive(tmp_path))
    inputs = [snapshot('1'), snapshot('2')]
    for item, ranks in zip(inputs, ([1, 500, 600], [10, 20, 30])):
        item['leaders'] = [{'name': str(rank), 'leader': {'market_rank': rank}} for rank in ranks]
    seen = []
    def analyze(evidence, **kwargs):
        seen.append(evidence['snapshot']['subject_id'])
        return analyzer(evidence)
    runner.execute(inputs, key='key', collector=collector, analyzer=analyze)
    assert seen == ['2', '1']
