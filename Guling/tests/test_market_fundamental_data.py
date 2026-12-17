from datetime import timedelta
import json
from types import SimpleNamespace
import pytest

from Guling.data import fundamental_inputs as inputs
from AshareData.datautils import market_fundamentals as build
from Guling.services.fundamental_rules import generate_rule_report


def test_pages_and_repeated_page_guard():
    client = object.__new__(build.Client)
    client.query = lambda api, params, fields: list(range(5))[params["offset"]:][:params["limit"]]
    assert client.pages("test", {}, size=2) == list(range(5))
    client.query = lambda *args: [1, 2]
    with pytest.raises(RuntimeError, match="重复分页"):
        client.pages("test", {}, size=2)


def test_statements_only_use_known_consolidated_values():
    base = dict(ts_code="600001.SH", ann_date="20260411", end_date="20251231")
    rows = list(build.financial_rows([
        ("fina_indicator_vip", [dict(base, profit_dedt=3, update_flag="1", arturn_days=40),
                                dict(base, profit_dedt=1, update_flag="0")]),
        ("income_vip", [dict(base, report_type="1", comp_type="2", total_revenue=25),
                        dict(base, report_type="2", total_revenue=1)]),
        ("cashflow_vip", [dict(base, report_type="1", f_ann_date="20260412", n_cashflow_act=10),
                          dict(base, report_type="1", f_ann_date="20260416", n_cashflow_act=99)]),
    ], "20260415"))
    row, = rows
    assert row["NOTICE_DATE"] == "20260412"
    assert row["ORG_TYPE"] == "银行"
    assert row["KCFJCXSYJLR"] == 3 and row["TOTALOPERATEREVE"] == 25
    assert row["NETCASH_OPERATE_PK"] == 10 and row["YSZKZZTS"] == 40


def test_atomic_publication_and_offline_report(tmp_path, monkeypatch):
    path = tmp_path / "built_data/fundamentals"
    path.mkdir(parents=True)
    cache = tmp_path / "cache"
    monkeypatch.setattr(build, "PARTS", path)
    monkeypatch.setattr(build, "CACHE", cache)
    monkeypatch.setattr("requests.sessions.Session.request", lambda *a, **kw: pytest.fail("报告意外访问在线财务接口"))
    ts = "600001.SH"
    day = build.TODAY.strftime("%Y%m%d")
    tables = dict(finance=[dict(REPORT_DATE=day, NOTICE_DATE=day, SOURCE="Tushare", KCFJCXSYJLR=20)],
                  daily_basic=[dict(trade_date=day, pe_ttm=None, ps_ttm=1.5, pb=2.)],
                  dividend=[], pledge_stat=[], forecast=[], fina_audit=[])
    build.publish({ts:tables})
    got = inputs.market_snapshot(tmp_path, ts[:6], build.TODAY)
    assert got[2] == tables
    assert inputs.market_snapshot(tmp_path, ts[:6], build.TODAY-timedelta(days=1)) is None
    with pytest.raises(RuntimeError):
        build.publish({ts:dict(tables, finance=[])})
    assert inputs.market_snapshot(tmp_path, ts[:6], build.TODAY) == got
    snapshot = dict(title="测试", stock_code=ts[:6], stocks=[{"name":"测试"}], refresh_rule_inputs=True)
    evidence = inputs.collect_rule_evidence(snapshot, dataset=tmp_path, local=([], "", [], []))
    assert evidence["rule_inputs"]["valuation"]["pb"] == 2.
    assert evidence["market_digest"] == got[1]
    sources = generate_rule_report(evidence)["evidence"]["structured_sources"]
    assert next(s for s in sources if s["id"]=="财务-growth")["publisher"] == "Tushare"


def test_partition_reuses_history_and_resume_only_same_day(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "CACHE", tmp_path)
    calls = []
    client = SimpleNamespace(resume=False, pages=lambda *a: calls.append(a) or [dict(ts_code="600001.SH")])
    args = client, "test", {"period":"20251231"}, ""
    build.partition(*args)
    build.partition(*args)
    assert len(calls) == 1
    build.partition(*args, refresh=True)
    client.resume = True
    build.partition(*args, refresh=True)
    assert len(calls) == 2
    target, = tmp_path.glob("*/*.json")
    target.write_text(json.dumps({"date":"2020-01-01", "rows":[]}))
    build.partition(*args, refresh=True)
    assert len(calls) == 3


def test_parquet_history_retains_revisions_and_excludes_same_day(tmp_path):
    from AshareData.datautils.dataloaders import fundamentals as store
    import polars as pl
    from datetime import date
    path = tmp_path / "built_data/fundamentals"
    tables = {k:[] for k in store.TABLES}
    tables["finance"] = [dict(REPORT_DATE="20250930", NOTICE_DATE="20251031", KCFJCXSYJLR=500.)]
    stock = {"600001.SH":tables}
    store.publish(path, stock, "2026-01-01", {})
    for v in [300., 200., 200.]:
        tables["finance"][0]["KCFJCXSYJLR"] = v
        store.publish(path, stock, "2026-01-02", {})
    hist = pl.read_parquet(path/"finance.parquet")
    assert hist["observed_until"].to_list() == ["2026-01-02", None]
    assert hist["KCFJCXSYJLR"].to_list() == [500., 200.]
    assert store.scan_features(tmp_path, before=date(2026,1,2)).collect()["profit_dedt"].to_list()==[500.]
    assert store.scan_features(tmp_path).collect()["profit_dedt"].to_list()==[500.,200.]
    assert store.market_snapshot(tmp_path, "600001", date(2026,1,2))[2] == tables
    with pytest.raises(ValueError):
        store.publish(path, stock, "2025-12-31", {})
