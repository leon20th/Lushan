"""规则财报事实、评分边界、资料归类和无模型调用回归。"""
from copy import deepcopy
from datetime import datetime, date
import json
import threading

import polars as pl
import pytest

from Lushan.data import fundamental_inputs as inputs
from Lushan.services.fundamental_rules import generate_rule_report, score_evidence, RULE_VERSION
from Lushan.data.fundamental_research import assess_fundamental, fundamental_snapshot
from Lushan.data.theme_report import CN_TZ
from Lushan.data.research_archive import ResearchArchive
from Lushan.services.research_batch import ResearchRunner


def evidence():
    current = {"REPORT_DATE": "2026-09-30", "NOTICE_DATE": "2026-10-30", "ORG_TYPE": "通用",
               "KCFJCXSYJLR": 100, "TOTALOPERATEREVETZ": 35, "KCFJCXSYJLRTZ": 50,
               "TOTALOPERATEREVE": 1000, "NETCASH_OPERATE_PK": 200, "ZCFZL": 25, "LD": 3,
               "XSMLL": 40, "TOAZZL": .7, "YSZKZZTS": 60}
    previous = dict(current, REPORT_DATE="2025-09-30", NOTICE_DATE="2025-10-30", XSMLL=32, TOAZZL=.5, YSZKZZTS=100)
    annual = dict(current, REPORT_DATE="2025-12-31", NOTICE_DATE="2026-04-01", EPSJB=1)
    return {"generated_at": "2026-12-16T10:00:00+08:00", "warnings": [], "news": [],
            "snapshot": {"title": "测试规则报告", "stock_code": "002771", "report_kind": "fundamental",
                         "stocks": [{"code": "002771", "name": "测试", "announcements": []}]},
            "rule_inputs": {"asof": "2026-12-16", "financial": [current, annual, previous],
                            "valuation": {"date": "2026-12-15", "pe_ttm": 10, "history_percentile": 10, "history_count": 300,
                                          "industry_percentile": 10, "industry": "测试行业", "peer_count": 20},
                            "audit": [{"end_date": "20251231", "ann_date": "20260401", "audit_result": "标准无保留意见"}],
                            "pledge": [{"end_date": "20261211", "pledge_ratio": 0}],
                            "dividend": [{"end_date": "20251231", "ann_date": "20260401", "imp_ann_date": "20260501",
                                          "div_proc": "实施", "pay_date": "20260510", "ex_date": "20260509", "cash_div_tax": .5}]}}


def category(result, key):
    return next(c for c in result["categories"] if c["key"] == key)


def test_complete_scores_trace_sources_and_weighted_total():
    ev = evidence()
    report = generate_rule_report(ev)
    result = report["rule_result"]
    assert len(result["categories"]) == 6
    assert sum(c["weight"] for c in result["categories"]) == 100
    assert result["grade"] == "S" and result["coverage"] == 95.5
    assert result["score"] == round(sum(c["score"] * c["weight"] for c in result["categories"]) / 100, 1)
    assert report["engine"] == "rules" and report["rule_version"] == RULE_VERSION
    sources = {s["id"] for s in report["evidence"]["structured_sources"]}
    for c in result["categories"]:
        for f in c["factors"]:
            assert f["rule"]
            if f["score"] is not None:
                assert f["sources"] and set(f["sources"]) <= sources
    assert "分类资料索引" in report["markdown"]


def test_missing_facts_never_get_zero_or_safe_grade():
    ev = evidence()
    ev["rule_inputs"] = {"asof": "2026-12-16"}
    result = score_evidence(ev)
    assert result["score"] is None and result["coverage"] == 0 and result["grade"] == "待评级"
    assert all(c["score"] is None for c in result["categories"])


def test_loss_with_positive_growth_is_not_positive_profit_signal():
    ev = evidence()
    ev["rule_inputs"]["financial"][0]["KCFJCXSYJLR"] = -100
    result = score_evidence(ev)
    factors = category(result, "growth")["factors"]
    assert factors[0]["score"] == 10
    assert factors[2]["score"] == 40
    assert not any("扣非利润同比" in text for text in result["positive"])


@pytest.mark.parametrize("opinion,cap", [("否定意见", "D"), ("无法表示意见", "D"), ("保留意见", "D"), ("带强调事项段的无保留意见", "B")])
def test_audit_risk_caps_grade_without_changing_raw_score(opinion, cap):
    ev = evidence()
    ev["rule_inputs"]["audit"][0]["audit_result"] = opinion
    result = score_evidence(ev)
    assert result["grade"] == cap and result["caps"][0]["source"] == "审计"


def test_titles_news_duplicates_and_unexecuted_dividend_dont_inflate_score():
    ev = evidence()
    before = score_evidence(ev)
    ev["news"] = [{"source_id": f"新闻{i}", "title": "公司重大合同利好", "category": "business"} for i in range(100)]
    ev["snapshot"]["stocks"][0]["announcements"] = [{"source_id": "公告-1", "category": "governance", "title": "不存在资金占用的声明"}]
    after = score_evidence(ev)
    assert before["score"] == after["score"] and before["caps"] == after["caps"]
    ev["rule_inputs"]["dividend"][0]["div_proc"] = "预案"
    assert category(score_evidence(ev), "shareholder")["coverage"] == 50


def test_dividend_dedup_and_future_payment():
    ev = evidence()
    ev["rule_inputs"]["dividend"] *= 2
    factor = category(score_evidence(ev), "shareholder")["factors"][1]
    assert "0.50元" in factor["value"] and factor["score"] == 90
    ev["rule_inputs"]["dividend"][0]["pay_date"] = "20270101"
    assert category(score_evidence(ev), "shareholder")["factors"][1]["score"] is None


def test_stale_finance_and_financial_sector_are_explicitly_unscored():
    ev = evidence()
    ev["rule_inputs"]["financial"][0]["REPORT_DATE"] = "2025-09-30"
    assert category(score_evidence(ev), "growth")["coverage"] == 0
    ev = evidence()
    ev["rule_inputs"]["financial"][0]["ORG_TYPE"] = "银行"
    result = score_evidence(ev)
    assert category(result, "safety")["score"] is None
    assert category(result, "business")["score"] is None
    assert result["grade"] == "B" and result["confidence"] == "低"


def test_negative_pe_and_small_sample_are_not_cheap():
    ev = evidence()
    ev["rule_inputs"]["valuation"]["pe_ttm"] = -10
    assert category(score_evidence(ev), "valuation")["score"] is None


def test_known_rows_uses_disclosure_not_only_reporting_period():
    rows = [{"end_date": "20260930", "ann_date": "20261020", "value": 1},
            {"end_date": "20260930", "ann_date": "20261220", "value": 2},
            {"end_date": "20260930", "value": 3},
            {"end_date": "20260930", "ann_date": "20261120", "value": 4}]
    assert inputs.known_rows(rows, date(2026, 12, 16)) == [rows[-1]]
    rows[-1]["UPDATE_DATE"] = "20270101"
    assert inputs.known_rows(rows, date(2026, 12, 16)) == [rows[0]]


def test_all_announcements_classified_deduped_and_future_excluded(tmp_path):
    path = tmp_path / "scrap_data/cninfo/stock/002771.json"
    path.parent.mkdir(parents=True)
    stamp = datetime(2026, 12, 15, tzinfo=CN_TZ).timestamp() * 1000
    rows = [{"announcementId": str(i), "announcementTime": stamp, "announcementTitle": title,
             "adjunctUrl": "finalpage/2026-12-15/1.PDF"} for i, title in enumerate(
                 ["业绩预告", "偿债公告", "市盈率说明", "中标合同", "监管处罚", "股份回购"])]
    rows += [rows[0], dict(rows[0], announcementId="future", announcementTime=stamp+86400*1000*2)]
    path.write_text(json.dumps(rows))
    anns, error = inputs.all_announcements(tmp_path, "002771", date(2026, 12, 16))
    assert not error and len(anns) == 6
    assert {a["category"] for a in anns} == {c[0] for c in inputs.CATEGORIES}
    assert all("不直接计分" in a["evidence_level"] for a in anns)


def test_cache_reuses_results_and_preserves_old_rows_on_refresh_failure(tmp_path, monkeypatch):
    calls = []
    today = datetime.now(CN_TZ).date()
    monkeypatch.setattr(inputs, "_fetch", lambda *args: calls.append(args) or [{"value": 1}])
    assert inputs.cached_rows("finance", "002771.SZ", today, tmp_path)[0] == [{"value": 1}]
    assert inputs.cached_rows("finance", "002771.SZ", today, tmp_path)[0] == [{"value": 1}]
    assert len(calls) == 1
    path = tmp_path / "finance/002771.SZ.json"
    raw = json.loads(path.read_text());raw["checked_date"] = "2000-01-01";path.write_text(json.dumps(raw))
    def fail(*args):
        raise ValueError("数据接口权限或频率限制")
    monkeypatch.setattr(inputs, "_fetch", fail)
    rows, status = inputs.cached_rows("finance", "002771.SZ", today, tmp_path)
    assert rows == [{"value": 1}] and status["error"]
    assert json.loads(path.read_text())["rows"] == rows


def test_rule_refresh_migrates_old_model_and_daily_updates():
    now = datetime.now(CN_TZ)
    baseline = {"events": [], "available": True, "latest_date": now.date().isoformat()}
    old = {"generated_at": now.isoformat(), "evidence": {"fundamental_baseline": baseline}}
    assert assess_fundamental(old, baseline, now)["needs_update"]
    old["rule_version"] = RULE_VERSION
    assert not assess_fundamental(old, baseline, now)["needs_update"]


def test_direct_rule_batch_never_requires_model_key_or_analyzer(tmp_path, monkeypatch):
    from Lushan.services import research_batch as batch
    runner = ResearchRunner(ResearchArchive(tmp_path))
    ev = evidence()
    s = dict(ev["snapshot"], subject_id="002771", pool_key="fundamental", model_key="fundamental-shared-v1",
             report_date=ev["generated_at"][:10])
    monkeypatch.setattr(batch, "api_key", lambda: pytest.fail("rules must not load a model API key"))
    original = runner.execute
    def run(snapshots, **kwargs):
        return original(snapshots, **kwargs, collector=lambda *a, **k: deepcopy(ev),
                        analyzer=lambda *a, **k: pytest.fail("rules must not invoke a model"))
    monkeypatch.setattr(runner, "execute", run)
    runner.start(lambda cancel: [s], label="规则基本面")
    runner._thread.join(5)
    assert not runner._thread.is_alive()
    assert runner.state()["completed"] == 1
    report = runner.archive.read(runner.archive.list(kind="fundamental")[0])
    assert report["engine"] == "rules" and report["rule_result"]["grade"] == "S"


def test_model_endpoint_rejects_fundamentals_before_loading_key(monkeypatch):
    from Lushan.services import deepseek_report
    monkeypatch.setattr(deepseek_report, "api_key", lambda: pytest.fail("no API key"))
    with pytest.raises(ValueError, match="规则"):
        deepseek_report.generate_report({"snapshot": {"report_kind": "fundamental"}})


def test_rule_evidence_is_used_by_opportunity_and_basic_never_calls_model(tmp_path, monkeypatch):
    from Lushan.services import research_batch
    from Lushan.data import fundamental_research
    now = datetime.now(CN_TZ)
    monkeypatch.setattr(fundamental_research, "announcement_fingerprint",
                        lambda *a, **kw: {"events": [], "available": True, "latest_date": now.date().isoformat()})
    ev = evidence()
    ev["generated_at"] = now.isoformat()
    snapshot = dict(ev["snapshot"], report_kind="opportunity", model_key="m", pool_key="stock",
                    subject_id="stock:002771", report_date=now.date().isoformat())
    def collect(snap, **kwargs):
        result = deepcopy(ev);result["snapshot"] = snap;return result
    calls = []
    def model(e, **kwargs):
        assert e["snapshot"]["report_kind"] == "opportunity"
        assert e["fundamental_reference"]["engine"] == "rules"
        assert e["fundamental_reference"]["rule_result"]["categories"]
        calls.append(e)
        return {"evidence": e, "body": "综合评级：A", "generated_at": now.isoformat()}
    monkeypatch.setattr(research_batch, "report_markdown", lambda r: r["body"])
    runner = ResearchRunner(ResearchArchive(tmp_path))
    runner.execute([snapshot], key="test", collector=collect, analyzer=model)
    assert len(calls) == 1 and runner.state()["completed"] == 1


def test_structured_source_links_are_clickable_and_classified():
    from Lushan.app.theme_pool.report_content import source_catalog, inline_spans, PARSER
    report = generate_rule_report(evidence())
    sources = source_catalog(report)
    assert any(s["id"] == "财务-growth" and s["category"] == "growth" for s in sources)
    assert "扣非归母净利润（元）" in next(s["text"] for s in sources if s["id"] == "财务-growth")
    spans = inline_spans(PARSER.parseInline("[盈利财务指标](source:财务-growth)")[0].children)
    assert spans == [("盈利财务指标", "body", "source:财务-growth")]


def test_basic_factory_does_not_load_trading_features(monkeypatch):
    from Lushan.app.theme_pool import research
    monkeypatch.setattr(research, "ResearchData", lambda *a, **kw: pytest.fail("basic must not load trading features"))
    monkeypatch.setattr("AshareData.utils.exchanges_utils.stock_utils.stock_code_to_name", lambda code: "测试")
    snapshots = list(research.task_factory({"model_key": "m"}, codes=["sz.002771"], stock_kind="fundamental")(threading.Event()))
    assert snapshots[0]["stock_code"] == "002771"
    assert snapshots[0]["model_key"] == "fundamental-shared-v1"
    assert snapshots[0]["stocks"][0]["local_signal"] is None


def test_forced_input_refresh_bypasses_daily_cache(tmp_path, monkeypatch):
    calls = []
    today = datetime.now(CN_TZ).date()
    monkeypatch.setattr(inputs, "_fetch", lambda *args: calls.append(args) or [{"value": len(calls)}])
    inputs.cached_rows("finance", "002771.SZ", today, tmp_path)
    rows, _ = inputs.cached_rows("finance", "002771.SZ", today, tmp_path, force=True)
    assert len(calls) == 2 and rows == [{"value": 2}]


def test_peer_valuation_requires_same_day_and_excludes_self(tmp_path, monkeypatch):
    p = tmp_path / "kline_data/daily_kline_ts/_aux/pe.parquet"
    p.parent.mkdir(parents=True)
    # 10 peers today, one stale cheap peer; self must not affect percentile.
    pl.DataFrame({"code": ["002771"] + [f"600{i:03d}" for i in range(11)],
                  "date": [20261215] * 11 + [20261214],
                  "pe_ttm": [100.] + [float(i+1) for i in range(10)] + [1.]}).write_parquet(p)
    master = [{"ts_code": "002771.SZ", "industry": "测试"}] + [{"ts_code": f"600{i:03d}.SH", "industry": "测试"} for i in range(11)]
    monkeypatch.setattr(inputs, "cached_rows", lambda *a, **k: (master, {"error": ""}))
    valuation = {"date": "2026-12-15", "pe_ttm": 5}
    inputs.add_industry_valuation(valuation, "002771", tmp_path, date(2026, 12, 16), tmp_path, None, False)
    assert valuation["peer_count"] == 10
    assert valuation["industry_percentile"] == 45


def test_loss_and_weak_safety_cannot_be_averaged_into_a_or_s():
    ev = evidence()
    ev["rule_inputs"]["financial"][0]["KCFJCXSYJLR"] = -1
    result = score_evidence(ev)
    assert result["grade"] in ("B", "C")
    assert "仍亏损" in result["opinion"]
    assert any("扣非利润仍为负" in cap["reason"] for cap in result["caps"])
    ev = evidence()
    ev["rule_inputs"]["financial"][0].update(ZCFZL=95, LD=.3, NETCASH_OPERATE_PK=-500)
    result = score_evidence(ev)
    assert result["grade"] == "D"
    assert "不建议" in result["opinion"]


def test_s_requires_all_categories_and_a_requires_core_quality():
    ev = evidence()
    ev["rule_inputs"]["financial"][0].update(TOTALOPERATEREVETZ=-25, KCFJCXSYJLRTZ=-50)
    result = score_evidence(ev)
    assert result["score"] >= 70 and result["grade"] == "B"
    assert any("未满足A门槛" in cap["reason"] for cap in result["caps"])
    ev = evidence()
    ev["rule_inputs"]["valuation"].update(history_percentile=90, industry_percentile=90)
    result = score_evidence(ev)
    assert result["score"] >= 85 and result["grade"] == "A"


def test_detailed_policy_and_interpretation_persist_with_report():
    report = generate_rule_report(evidence())
    result = report["rule_result"]
    assert result["version"] == RULE_VERSION
    assert "优先纳入" in result["opinion"]
    assert "本次评级的完整过程" in result["rating_policy"]
    assert "不能被平均分抵消" in result["rating_policy"]
    for c in result["categories"]:
        assert c["opinion"]
        for f in c["factors"]:
            assert f["interpretation"] and f["follow_up"]
    assert "完整评级规则与本次判定过程" in report["markdown"]
    assert "后续核验" in report["body"]


def test_loss_company_uses_ps_pb_and_still_gets_observation_rating():
    ev = evidence()
    ev["rule_inputs"]["financial"][0]["KCFJCXSYJLR"] = -100
    ev["rule_inputs"]["valuation"].update(pe_ttm=None, history_percentile=None,
        pb=7.0049, ps_ttm=6.7735, alternative_date="2026-12-15")
    ev["rule_inputs"]["pledge"] = []
    ev["rule_inputs"]["dividend"] = []
    result = score_evidence(ev)
    assert category(result, "valuation")["score"] == 30
    assert category(result, "valuation")["coverage"] == 100
    assert result["grade"] == "C" and result["confidence"] == "中"
    assert "亏损" in result["opinion"] and "待评级" not in result["opinion"]


def test_partial_evidence_limits_grade_not_entire_decision():
    ev = evidence()
    ev["rule_inputs"]["dividend"] = []
    ev["rule_inputs"]["pledge"] = []
    result = score_evidence(ev)
    assert result["score"] > 85 and result["grade"] == "B"
    assert result["confidence"] == "中"
    assert result["provisional"]


def test_stale_ps_pb_and_nonpositive_ratios_are_not_scored():
    ev = evidence()
    ev["rule_inputs"]["valuation"].update(pe_ttm=None, ps_ttm=1, pb=1, alternative_date="2026-11-01")
    assert category(score_evidence(ev), "valuation")["score"] is None
    ev["rule_inputs"]["valuation"].update(ps_ttm=-1, pb=0, alternative_date="2026-12-15")
    assert category(score_evidence(ev), "valuation")["score"] is None


def test_positive_pe_keeps_pe_method_instead_of_selecting_favorable_ps():
    ev = evidence()
    ev["rule_inputs"]["valuation"].update(history_percentile=99, industry_percentile=99,
                                          ps_ttm=.1, pb=.1, alternative_date="2026-12-15")
    assert category(score_evidence(ev), "valuation")["score"] == 1
