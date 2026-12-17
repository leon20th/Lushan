"""规则基本面资料：本地估值/全公告 + 全市场结构化财务快照。"""
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
from AshareData.datautils.dataloaders.announcements import announcement_index, attach_sina
from AshareData.datautils.dataloaders.fundamentals import market_snapshot
from AshareData.datautils.dataloaders.valuation import valuation_history, add_industry_valuation

from Guling.data.theme_report import DATASET, CN_TZ, check_cancel, date_text, finite, load_news

CATEGORIES = (
    ("growth", "盈利与成长", 25), ("safety", "现金流与财务安全", 25),
    ("valuation", "估值水平", 15), ("business", "经营与业务发展", 15),
    ("governance", "治理与合规风险", 15), ("shareholder", "股东行为与股东回报", 5),
)
PATTERNS = (
    ("governance", r"审计|处罚|诉讼|仲裁|起诉|指控|出口管制|制裁|立案|监管|问询|担保|占用|违规|内控|内部控制|退市|风险警示|会计.*更正|董事会|董事长|辞职|监事会|独立董事|章程|制度|股东大会|股东会"),
    ("shareholder", r"分红|利润分配|权益分派|回购|增持|减持|质押|解禁|股东|股权激励|限制性股票"),
    ("safety", r"现金流|债务|借款|偿债|债券|违约|融资|授信|资产减值|坏账"),
    ("growth", r"业绩|利润|年度报告|半年度报告|季度报告|年报|半年报|一季报|三季报"),
    ("valuation", r"市盈率|市净率|估值"),
    ("business", r"合同|订单|中标|产能|项目|产品|业务|收购|出售|投资|战略"),
)


def classify(title):
    for category, pattern in PATTERNS:
        if re.search(pattern, title):
            return category
    return "business"  # 未识别资料仅供阅读，不能由默认分类触发得分。


def _day(value):
    value = date_text(value)
    try:
        datetime.fromisoformat(value)
        return value
    except ValueError:
        return ""


def all_announcements(dataset, code, today):
    rows, error = announcement_index(dataset, code, today)
    for row in rows:
        row["category"] = classify(row["title"])
    return rows, error


def known_rows(rows, today, notice="ann_date", period="end_date"):
    """Fail closed on missing disclosure dates; choose latest known revision per period."""
    cutoff = today.isoformat()
    selected = {}
    for row in rows:
        announced, end = _day(row.get(notice)), _day(row.get(period))
        if not announced or announced > cutoff or not end or end > cutoff:
            continue
        revised = _day(row.get("UPDATE_DATE")) or announced
        if revised > cutoff:
            continue
        if end not in selected or (revised, announced) > (selected[end][0], selected[end][1]):
            selected[end] = (revised, announced, row)
    return [v[2] for _, v in sorted(selected.items(), reverse=True)]


def local_materials(snapshot, dataset, today, cancel, progress):
    code = snapshot["stock_code"]
    warnings = []
    check_cancel(cancel)
    anns, ann_error = all_announcements(dataset, code, today)
    from Guling.data.fundamental_risks import read_risk_bodies
    from Guling.data.material_events import SIGNAL
    news = load_news(Path(dataset), [], [snapshot["stocks"][0]["name"], code], today, warnings,
                     limit=200, priority=SIGNAL.search)
    progress("核对诉讼、监管及担保专项公告…")
    read_risk_bodies(anns, dataset, cancel, news=news)
    attach_sina(dataset, anns, today, warnings)
    return anns, ann_error, news, warnings


def collect_rule_evidence(snapshot, *, dataset=DATASET, cancel=None, progress=lambda _: None, now=None, local=None, engine=None):
    now = now or datetime.now(CN_TZ)
    today = now.date()
    code = snapshot["stock_code"]
    if local is None:
        local = local_materials(snapshot, dataset, today, cancel, progress)
    warnings, providers, tables = [], {}, {}
    snapshot_data = market_snapshot(dataset, code, today)
    if snapshot_data:
        checked, digest, tables = snapshot_data
        if checked < today.isoformat():
            warnings.append(f"基本面数据更新至 {checked}")
    else:
        digest = None
        warnings.append("暂无全市场财务快照，请更新行情数据")
    for provider in ("finance", "fina_audit", "dividend", "pledge_stat", "forecast", "daily_basic"):
        check_cancel(cancel)
        if snapshot_data:
            providers[provider] = dict(provider=provider, checked_date=checked,
                                       error="" if tables[provider] else "本期暂无记录")
        else:
            tables[provider] = []
            providers[provider] = dict(provider=provider, error="正式快照缺失")
        if providers[provider]["error"] and provider != "daily_basic":
            warnings.append(provider + "：" + providers[provider]["error"])
    financial = known_rows(tables["finance"], today, "NOTICE_DATE", "REPORT_DATE")
    audit = known_rows(tables["fina_audit"], today)
    forecast = known_rows(tables["forecast"], today)
    # Forecasts for future fiscal periods are legitimate if already announced.
    future_forecasts = [r for r in tables["forecast"] if _day(r.get("ann_date")) and _day(r["ann_date"]) <= today.isoformat()
                        and _day(r.get("end_date")) > today.isoformat()]
    forecast = sorted(forecast + future_forecasts, key=lambda r: (_day(r["end_date"]), _day(r["ann_date"])), reverse=True)
    pledge = [r for r in tables["pledge_stat"] if _day(r.get("end_date")) and _day(r["end_date"]) <= today.isoformat()]
    pledge.sort(key=lambda r: _day(r["end_date"]), reverse=True)
    dividends = [r for r in tables["dividend"] if _day(r.get("ann_date")) and _day(r["ann_date"]) <= today.isoformat()]
    snapshot = deepcopy(snapshot)
    snapshot.pop("refresh_rule_inputs", None)
    valuation, history = valuation_history(dataset, code, today)
    daily = [r for r in tables["daily_basic"] if _day(r.get("trade_date")) and _day(r["trade_date"]) <= today.isoformat()]
    row = max(daily, key=lambda r: _day(r["trade_date"]), default={})
    if row:
        trade_day = _day(row["trade_date"])
        if trade_day > valuation.get("date", ""):
            valuation = dict(date=trade_day, pe=finite(row.get("pe")), pe_ttm=finite(row.get("pe_ttm")),
                             source="Tushare daily_basic", history_percentile=None)
        if not valuation.get("pe_ttm") or valuation["pe_ttm"] <= 0:
            valuation.update(alternative_date=trade_day, pb=finite(row.get("pb")),
                             ps_ttm=finite(row.get("ps_ttm")), alternative_source="Tushare daily_basic")
    elif not valuation.get("pe_ttm") or valuation["pe_ttm"] <= 0:
        warnings.append("替代估值：缺少 PB 和 PS-TTM")
    providers["stock_basic"] = add_industry_valuation(valuation, code, dataset, today)
    if providers["stock_basic"]["error"]:
        warnings.append("行业分类：" + providers["stock_basic"]["error"])
    from Guling.data.fundamental_risks import reviewed_events, candidate
    from Guling.data.material_events import SIGNAL
    from Guling.data.event_insights import summarize
    anns, ann_error, news, notes = local
    warnings.extend(notes)
    events = reviewed_events(code, today.isoformat())
    if ann_error:
        warnings.append(ann_error)
    if not valuation.get("date"):
        warnings.append("本地估值缺失；不按低估或零分处理")
    for i, item in enumerate(news, 1):
        content = (item.get("title") or "") + "\n" + item.get("text", "")
        item.update(source_id=f"新闻{i}", category="governance" if candidate(content) or SIGNAL.search(content) else classify(content))
    for ann in anns:
        if candidate(ann.get("text", "")):
            ann["category"] = "governance"
    if anns:
        warnings.append("本地公告索引最新日期：" + max(a["date"] for a in anns) + "；其后披露可能尚未入库")
    snapshot["stocks"][0].update(announcements=anns, valuation=valuation, local_signal=None)
    inputs = {"financial": financial, "audit": audit, "dividend": dividends, "pledge": pledge, "forecast": forecast,
              "valuation": valuation, "providers": providers, "asof": today.isoformat()}
    # Stable across repeat checks, while changes in normalized source data trigger new archives.
    fingerprint = hashlib.sha256(json.dumps({k: v for k, v in inputs.items() if k != "providers"}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    evidence = {"generated_at": now.isoformat(), "snapshot": snapshot, "news": news, "warnings": warnings,
            "rule_inputs": inputs, "market_digest": digest, "rule_input_hash": fingerprint, "reviewed_risk_events": events,
            "coverage": {"pool_stocks": 1, "focus_stocks": 1, "news": len(news), "pe_records": int(bool(valuation.get("date"))),
                         "pe_ttm_usable": int((valuation.get("pe_ttm") or 0) > 0), "model_signals": 0,
                         "announcement_stocks": int(bool(anns)), "announcement_bodies": sum(bool(a.get("text")) for a in anns)},
            "data_notes": ["本地事件模型仅筛查文本线索，规则体检不调用云端大模型。按主体、事件、来源和日期自动限制评级，普通关键词仅提示。规则筛查可能漏报或误报，具体进展见原文。",
                           "结构化数据按披露日和报告期过滤；数据源覆盖不是全文核验。",
                           "本地公告展示近550天，新闻近30天最多200条；每类完整资料在资料来源中查看。"]}
    summarize(evidence, engine=engine)
    return evidence
