"""可审计的六类基本面评分；纯函数，使用已冻结的事件分类、不以标题猜测事实。"""
from datetime import datetime, date
import json

from Guling.data.fundamental_inputs import CATEGORIES, _day
from Guling.data.theme_report import finite
from Guling.data.report_grades import GRADES, SCALE, score_grade as _grade

RULE_VERSION = "fundamental-rules-v8-tushare"
SOURCE_LABELS = {"财务-growth": "盈利财务指标", "财务-safety": "现金流与偿债指标", "财务-business": "经营效率指标"}


def _fresh(day, asof, days):
    try:
        return 0 <= (date.fromisoformat(asof) - date.fromisoformat(_day(day))).days <= days
    except ValueError:
        return False


def _num(value, unit=""):
    value = finite(value)
    if value is not None and unit == "元":
        if abs(value) >= 1e8:
            value, unit = value / 1e8, "亿元"
        elif abs(value) >= 1e4:
            value, unit = value / 1e4, "万元"
    return "缺失" if value is None else f"{value:,.2f}{unit}"


def _step(value, thresholds):
    if value is None:
        return None
    for upper, score in thresholds:
        if value <= upper:
            return score
    return 100


def _source_text(identity, row):
    fields = {
        "REPORT_DATE": "财报报告期", "NOTICE_DATE": "披露日期", "UPDATE_DATE": "数据修订日期",
        "TOTALOPERATEREVE": "营业总收入（元）", "KCFJCXSYJLR": "扣非归母净利润（元）",
        "TOTALOPERATEREVETZ": "营收同比（%）", "KCFJCXSYJLRTZ": "扣非利润同比（%）",
        "NETCASH_OPERATE_PK": "经营现金流净额（元）", "ZCFZL": "资产负债率（%）", "LD": "流动比率（倍）",
        "XSMLL": "销售毛利率（%）", "TOAZZL": "总资产周转率（倍）", "YSZKZZTS": "应收周转天数",
        "ann_date": "披露日期", "end_date": "报告期/统计日期", "audit_result": "审计意见",
        "audit_agency": "审计机构", "audit_sign": "签字会计师", "audit_fees": "审计费用（元）",
        "pledge_ratio": "质押占总股本比例（%）", "total_share": "总股本（万股）",
        "div_proc": "分红实施进度", "cash_div_tax": "税前每股分红（元）", "pay_date": "派息日",
        "imp_ann_date": "实施公告日", "ex_date": "除权除息日", "type": "预告类型",
        "p_change_min": "预告利润同比下限（%）", "p_change_max": "预告利润同比上限（%）",
        "net_profit_min": "预告净利润下限（万元）", "net_profit_max": "预告净利润上限（万元）",
        "summary": "预告摘要", "change_reason": "业绩变动原因",
        "pb": "PB（市净率）", "ps_ttm": "PS-TTM（滚动市销率）", "alternative_date": "替代估值日期",
        "date": "估值日期", "pe": "静态PE", "pe_ttm": "PE-TTM", "history_count": "历史正值样本数（天）",
        "history_percentile": "历史估值分位（%）", "industry": "行业", "peer_count": "正值同行样本数",
        "industry_percentile": "同行估值分位（%）",
    }
    rows = row if isinstance(row, list) else [row]
    lines = []
    for item in rows:
        if "current" in item:
            for key, name in (("current", "本期"), ("same_period_previous_year", "上年同期")):
                lines.append(name)
                lines.extend(f"{label}：{item[key][field]}" for field, label in fields.items() if field in item[key])
        else:
            lines.extend(f"{label}：{item[field]}" for field, label in fields.items() if field in item)
        lines.append("")
    return "\n".join(lines) + "\n原始字段（用于复核）\n" + json.dumps(row, ensure_ascii=False, indent=2)


def score_evidence(evidence):
    data = evidence.get("rule_inputs") or {}
    asof = data.get("asof") or evidence["generated_at"][:10]
    categories = {key: {"key": key, "name": name, "weight": weight, "factors": [], "materials": []}
                  for key, name, weight in CATEGORIES}
    sources = []

    def source(identity, category, title, row, day, url, note="结构化数据；单位和字段保留供复核"):
        sources.append({"id": identity, "kind": "结构化数据", "category": category, "title": title,
                        "date": _day(day), "publisher": latest.get("SOURCE", "东方财富") if identity.startswith("财务") else "本地估值" if identity == "估值" else "Tushare",
                        "url": url, "text": _source_text(identity, row), "note": note})
        categories[category]["materials"].append(identity)
        return identity

    def factor(category, name, weight, value, score, rule, source_ids, missing="缺少可核验数据"):
        categories[category]["factors"].append({
            "name": name, "weight": weight, "value": value, "score": score, "rule": rule,
            "sources": source_ids, "status": "未评分" if score is None else "积极" if score >= 75 else "风险" if score < 40 else "中性",
            "reason": missing if score is None else f"按规则得到 {score:.1f} 分",
        })

    rows = data.get("financial") or []
    latest = rows[0] if rows else {}
    period = _day(latest.get("REPORT_DATE"))
    eligible = _fresh(period, asof, 200) and bool(_day(latest.get("NOTICE_DATE"))) and _day(latest.get("NOTICE_DATE")) <= asof
    prev_period = str(int(period[:4]) - 1) + period[4:] if period else ""
    previous = next((r for r in rows if _day(r.get("REPORT_DATE")) == prev_period), {})
    finance_url = "https://data.eastmoney.com/stockdata/" + evidence["snapshot"]["stock_code"] + ".html"
    if latest.get("SOURCE") == "Tushare":
        finance_url = "https://tushare.pro/document/2?doc_id=79"
    for category in ("growth", "safety", "business"):
        if latest:
            source("财务-" + category, category, f"{period} 财务指标", {"current": latest, "same_period_previous_year": previous},
                   latest.get("NOTICE_DATE"), finance_url)
    def f(field):
        return finite(latest.get(field)) if eligible else None
    def delta(field):
        current, old = f(field), finite(previous.get(field))
        return current - old if current is not None and old is not None else None
    financial_sector = latest.get("ORG_TYPE") not in (None, "", "通用", "一般企业", "非金融")
    profit = f("KCFJCXSYJLR")
    score = None if profit is None else 90 if profit > 0 else 40 if profit == 0 else 10
    factor("growth", "扣非利润是否为正", 40, _num(profit, "元"), score,
           ">0：90；=0：40；<0：10", ["财务-growth"], "最新扣非利润缺失或财报期距研究日超过200天")
    rev = f("TOTALOPERATEREVETZ")
    factor("growth", "营收同比", 30, _num(rev, "%"), _step(rev, [(-20, 10), (0, 40), (10, 60), (30, 80)]),
           "≤−20%：10；≤0%：40；≤10%：60；≤30%：80；>30%：100", ["财务-growth"])
    growth = f("KCFJCXSYJLRTZ")
    grow_score = _step(growth, [(-30, 10), (0, 40), (15, 60), (40, 80)])
    if profit is None:
        grow_score = None
    elif profit <= 0 and grow_score is not None:
        grow_score = min(40, grow_score)
    factor("growth", "扣非利润同比", 30, _num(growth, "%"), grow_score,
           "≤−30%：10；≤0%：40；≤15%：60；≤40%：80；>40%：100；仍亏损/盈亏平衡最高40", ["财务-growth"])
    forecast = (data.get("forecast") or [{}])[0]
    if forecast:
        source("业绩预告", "growth", "业绩预告（未实现，不与实际财报重复计分）", forecast, forecast.get("ann_date"),
               "https://tushare.pro/document/2?doc_id=45")
    safety_missing = "金融企业不套用一般企业偿债阈值，需行业专用规则" if financial_sector else "财务数据缺失、过期或分母非正"
    revenue, ocf = f("TOTALOPERATEREVE"), f("NETCASH_OPERATE_PK")
    cash_margin = 100 * ocf / revenue if revenue is not None and revenue > 0 and ocf is not None and not financial_sector else None
    factor("safety", "经营现金流/营收", 30, _num(cash_margin, "%"),
           _step(cash_margin, [(-10, 0), (0, 25), (5, 60), (15, 80)]),
           "≤−10%：0；≤0%：25；≤5%：60；≤15%：80；>15%：100", ["财务-safety"], safety_missing)
    debt = f("ZCFZL") if not financial_sector else None
    debt_score = None if debt is None or debt < 0 else 100 if debt <= 30 else 80 if debt <= 50 else 55 if debt <= 65 else 25 if debt <= 80 else 0
    factor("safety", "资产负债率", 35, _num(debt, "%"), debt_score,
           "≤30%：100；≤50%：80；≤65%：55；≤80%：25；>80%：0；金融企业不适用", ["财务-safety"], safety_missing)
    current = f("LD") if not financial_sector else None
    factor("safety", "流动比率", 35, _num(current, "倍"),
           _step(current, [(.5, 0), (1, 25), (1.5, 60), (2, 80)]),
           "≤0.5：0；≤1：25；≤1.5：60；≤2：80；>2：100；金融企业不适用", ["财务-safety"], safety_missing)
    valuation = data.get("valuation") or {}
    if valuation:
        source("估值", "valuation", "PE历史分位与PS/PB替代估值", valuation, valuation.get("alternative_date") or valuation.get("date"), "",
               "负PE不表示低估；历史样本仅包含正值，至少120个交易日")
    pe = finite(valuation.get("pe_ttm"))
    percentile = finite(valuation.get("history_percentile"))
    val_ok = _fresh(valuation.get("date"), asof, 10) and pe is not None and pe > 0
    if pe is None or pe <= 0:
        for key, name, weight, bands, description in (
            ("ps_ttm", "PS-TTM替代估值", 60, [(1, 80), (3, 65), (5, 50), (10, 30)],
             "≤1倍80；≤3倍65；≤5倍50；≤10倍30；>10倍10"),
            ("pb", "PB替代估值", 40, [(1, 80), (2, 65), (4, 50), (8, 30)],
             "≤1倍80；≤2倍65；≤4倍50；≤8倍30；>8倍10"),
        ):
            value = finite(valuation.get(key))
            score = None
            if value is not None and value > 0 and _fresh(valuation.get("alternative_date"), asof, 10):
                score = next((points for upper, points in bands if value <= upper), 10)
            factor("valuation", name, weight, _num(value, "倍"), score,
                   description + "；仅在无正值PE时替代；通用保守区间，未经行业校准，最高80；日期超过10天不计",
                   ["估值"], "未取得有效且未过期的替代估值；不能按低估处理")
        valuation_mode = "无有效正值PE，使用PS-TTM/PB替代；不是同行或历史分位"
    else:
        factor("valuation", "自身历史 PE-TTM 分位", 80,
               f"PE-TTM {_num(pe)}；分位 {_num(percentile, '%')}；样本 {valuation.get('history_count', 0)} 天",
               round(max(0, min(100, 100 - percentile)), 1) if val_ok and percentile is not None else None,
               "得分=100−近三年正值PE-TTM分位；至少120个交易日；估值超过10天或PE非正时不评分", ["估值"],
               "缺少足量历史样本、估值过期或PE非正；不视作低估")
        peer_percentile = finite(valuation.get("industry_percentile"))
        factor("valuation", "行业相对估值", 20,
               f'行业 {valuation.get("industry") or "缺失"}；正值同行 {valuation.get("peer_count", 0)} 只；分位 {_num(peer_percentile, "%")}',
               round(max(0, min(100, 100 - peer_percentile)), 1) if val_ok and peer_percentile is not None else None,
               "得分=100−同日同行正值PE-TTM分位；排除本股，至少10只；行业分类为当前口径", ["估值"],
               "行业分类、同日足量正值估值样本缺失或本股PE非正")
        valuation_mode = "正值PE历史/行业分位"
    for field, name, weight, reverse in (("XSMLL", "毛利率同比变化", 35, False),
                                        ("TOAZZL", "总资产周转率同比变化", 35, False),
                                        ("YSZKZZTS", "应收周转天数同比变化", 30, True)):
        diff = delta(field) if not financial_sector else None
        thresholds = [(-5, 10), (-1, 40), (1, 60), (5, 80)] if field == "XSMLL" else [(-.1, 10), (-.02, 40), (.02, 60), (.1, 80)]
        if reverse:
            score = None if diff is None else 100 if diff <= -30 else 80 if diff < -5 else 60 if diff <= 5 else 35 if diff <= 30 else 10
            rule = "同比≤−30天：100；<−5天：80；≤5天：60；≤30天：35；>30天：10"
        else:
            score = _step(diff, thresholds)
            rule = "同比变化" + "；".join(f"≤{limit}：{points}" for limit, points in thresholds) + "；更高：100"
        unit = "个百分点" if field == "XSMLL" else "天" if reverse else "倍"
        factor("business", name, weight, f"本期 {_num(f(field))} / 去年同期 {_num(previous.get(field))}；变化 {_num(diff, unit)}",
               score, rule + "；金融企业不适用", ["财务-business"],
               "缺少同报告期上年数据、财报过期，或金融企业需专用规则")
    audit = (data.get("audit") or [{}])[0]
    audit_result = str(audit.get("audit_result") or "")
    caps = []
    audit_score = None
    if audit and _fresh(audit.get("end_date"), asof, 550) and _day(audit.get("ann_date")) and _day(audit["ann_date"]) <= asof:
        if audit_result in ("标准无保留意见", "标准的无保留意见"):
            audit_score = 100
        elif "否定意见" in audit_result or "无法表示意见" in audit_result:
            audit_score = 0
            caps.append({"grade": "D", "reason": "最新审计为" + audit_result, "source": "审计"})
        elif "保留意见" in audit_result and "无保留" not in audit_result:
            audit_score = 20
            caps.append({"grade": "D", "reason": "最新审计为保留意见", "source": "审计"})
        elif "无保留" in audit_result:
            audit_score = 60
            caps.append({"grade": "B", "reason": "非标准无保留审计意见需关注附加事项", "source": "审计"})
    if audit:
        source("审计", "governance", "最近审计意见", audit, audit.get("ann_date"), "https://tushare.pro/document/2?doc_id=80")
    factor("governance", "审计意见", 70, audit_result or "缺失", audit_score,
           "标准无保留100；其他无保留60且总评级最高B；保留20、否定/无法表示0且最高D", ["审计"],
           "缺少有效审计记录、审计期超过550天或意见类型未识别")
    factor("governance", "处罚、诉讼及资金占用核验", 30, "公告线索见本类资料", None,
           "事件单独限制综合评级，未量化的损失不计入财务分", [], "具体事件和限级依据见重大事项，未发现线索不代表没有风险")
    pledge = (data.get("pledge") or [{}])[0]
    pledge_ratio = finite(pledge.get("pledge_ratio"))
    if pledge:
        source("质押", "shareholder", "最近股权质押统计", pledge, pledge.get("end_date"), "https://tushare.pro/document/2?doc_id=110")
    pledge_score = None
    if pledge_ratio is not None and 0 <= pledge_ratio <= 100 and _fresh(pledge.get("end_date"), asof, 30):
        pledge_score = 100 if pledge_ratio <= 5 else 80 if pledge_ratio <= 15 else 55 if pledge_ratio <= 30 else 25 if pledge_ratio <= 50 else 0
    factor("shareholder", "总股本质押比例", 50, _num(pledge_ratio, "%"), pledge_score,
           "≤5%：100；≤15%：80；≤30%：55；≤50%：25；>50%：0；统计超过30天不评分", ["质押"])
    annual = next((r for r in rows if _day(r.get("REPORT_DATE")).endswith("12-31")), {})
    annual_period = _day(annual.get("REPORT_DATE"))
    divs = data.get("dividend") or []
    if divs:
        source("分红", "shareholder", "分红记录（仅已实施且已到派息日计分）", divs, max((_day(r.get("ann_date")) for r in divs), default=""),
               "https://tushare.pro/document/2?doc_id=103")
    implemented = {}
    for row in divs:
        pay = _day(row.get("pay_date"))
        if (_day(row.get("end_date")) == annual_period and row.get("div_proc") == "实施"
                and pay and pay <= asof and _day(row.get("imp_ann_date")) and _day(row["imp_ann_date"]) <= asof):
            key = (annual_period, _day(row.get("ex_date")))
            if key not in implemented or _day(row["imp_ann_date"]) > _day(implemented[key]["imp_ann_date"]):
                implemented[key] = row
    cash = sum(finite(r.get("cash_div_tax")) or 0 for r in implemented.values()) if implemented else None
    eps = finite(annual.get("EPSJB"))
    payout = cash / eps * 100 if cash is not None and eps and eps > 0 else None
    div_score = None
    if implemented and all(finite(r.get("cash_div_tax")) is not None for r in implemented.values()) and _fresh(annual_period, asof, 550):
        div_score = (90 if 20 <= payout <= 80 else 60 if 0 < payout < 20 else 40) if payout is not None else 20 if cash and eps is not None and eps <= 0 else None
    factor("shareholder", "已实施年末方案现金分红/年度每股收益", 50,
           f"年度 {annual_period or '缺失'}；税前每股分红 {_num(cash, '元')}；EPS {_num(eps)}；比例 {_num(payout, '%')}",
           div_score, "20%–80%：90；0%–20%：60；0%或>80%：40；亏损仍分红20；仅年末报告期方案，不含中期；预案/未到派息日不计", ["分红"],
           "缺少同年度已实施分红及可比EPS；没有记录不等于不分红")
    # Keep all announcement/news records, but never turn keyword classification into points.
    for stock in evidence["snapshot"].get("stocks", []):
        for ann in stock.get("announcements") or []:
            categories[ann.get("category", "business")]["materials"].append(ann["source_id"])
    for item in evidence.get("news", []):
        categories[item.get("category", "business")]["materials"].append(item["source_id"])
    positive, risks = [], []
    for category in categories.values():
        available = [f for f in category["factors"] if f["score"] is not None]
        weight = sum(f["weight"] for f in available)
        category["coverage"] = weight
        category["score"] = round(sum(f["weight"] * f["score"] for f in available) / weight, 1) if weight else None
        category["grade"] = _grade(category["score"])
        category["status"] = "完整" if weight == 100 else "部分资料" if weight else "资料不足"
        for fct in available:
            fct["contribution"] = round(fct["score"] * fct["weight"] / weight, 2)
            if fct["score"] >= 75:
                positive.append(category["name"] + "：" + fct["name"] + "（" + fct["value"] + "）")
            elif fct["score"] < 40:
                risks.append(category["name"] + "：" + fct["name"] + "（" + fct["value"] + "）")
    from Guling.data.fundamental_risks import risk_watchlist
    watchlist = risk_watchlist(evidence)
    for event in watchlist:
        for source in event.get("sources", []):
            if source["id"] not in {s["id"] for s in sources}:
                sources.append(dict(source, category="governance"))
                categories["governance"]["materials"].append(source["id"])
        if event.get("cap"):
            caps.append({"grade": event["cap"], "reason": event["title"] + "（" + event["status"] + "）",
                         "source": event["source_id"]})
    event_risks = [('' if event.get('automatic') else event['kind'] + '：') +
                   f'{event["title"]}（{event["date"]}；{event["status"]}）'
                   for event in watchlist if "结束/解除" not in event["status"]]
    from Guling.data.event_insights import earnings_cap
    event_cap = earnings_cap(evidence["snapshot"]["stocks"][0].get("announcements", []), asof)
    if event_cap:
        caps.append(event_cap)
        event_risks.append(event_cap["reason"] + "（" + event_cap["source"] + "）")
    from Guling.data.report_grades import impact_summary
    impact = impact_summary(evidence, watchlist, event_cap)
    risks = event_risks + risks
    source_ids = {s["id"] for s in sources}
    for cat in categories.values():
        for fct in cat["factors"]:
            fct["sources"] = [key for key in fct["sources"] if key in source_ids]
    included = [cat for cat in categories.values() if cat["score"] is not None]
    denominator = sum(cat["weight"] for cat in included)
    raw_score = round(sum(cat["weight"] * cat["score"] for cat in included) / denominator, 1) if denominator else None
    coverage = round(sum(cat["weight"] * cat["coverage"] for cat in categories.values()) / 100, 1)
    formal = (coverage >= 80 and all(cat["coverage"] >= 50 for cat in categories.values())
              and categories["growth"]["coverage"] >= 70 and categories["safety"]["coverage"] >= 70)
    def cap(grade, reason):
        caps.append({"grade": grade, "reason": reason, "source": "规则质量门槛"})
    if profit is not None and profit < 0:
        cap("C", "扣非利润仍为负")
    if categories["growth"]["score"] is not None and categories["growth"]["score"] < 40:
        cap("C", "盈利与成长分类低于40分")
    if categories["safety"]["score"] is not None and categories["safety"]["score"] < 40:
        cap("D", "现金流与财务安全分类低于40分")
    if all(c["score"] is not None for c in categories.values()):
        if (categories["growth"]["score"] < 75 or categories["safety"]["score"] < 75
                or any(c["score"] < 60 for c in categories.values())):
            cap("A", "未满足S门槛：盈利与安全均≥75、六类均≥60")
        if categories["growth"]["score"] < 50 or categories["safety"]["score"] < 60:
            cap("B", "未满足A门槛：盈利≥50、安全≥60")
    core = categories["growth"]["coverage"] >= 40 and categories["safety"]["coverage"] >= 30
    if not formal:
        cap("B", "资料覆盖未达到高评级条件，保守观察，最高B；不把缺失计作风险事实")
    if raw_score is None and caps:
        grade = max((c["grade"] for c in caps if c["source"] != "规则质量门槛" and c["grade"] in "CDE"), key=GRADES.index, default="待评级")
    else:
        grade = _grade(raw_score)
    confidence = "高" if formal else "中" if coverage >= 60 and core else "低"
    for cap in caps:
        if grade != "待评级" and GRADES.index(grade) < GRADES.index(cap["grade"]):
            grade = cap["grade"]
    reasons = ([] if formal else ["资料不完整，按已核验指标给出保守评级；可信度" + confidence + "，缺失项不计0分"])
    reasons.extend(cap["reason"] + "，评级最高" + cap["grade"] for cap in caps)
    from Guling.services.fundamental_opinion import enrich_result
    return enrich_result({"impact": impact, "raw_grade": _grade(raw_score), "version": RULE_VERSION, "categories": list(categories.values()), "score": raw_score,
            "grade": grade, "coverage": coverage, "provisional": not formal, "confidence": confidence, "valuation_mode": valuation_mode, "caps": caps, "reasons": reasons,
            "positive": positive, "risks": risks, "sources": sources, "risk_watchlist": watchlist,
            "method": "分类分=有效指标分×类内权重÷有效权重；综合分=分类分×类别权重÷有分数类别权重之和。缺失不记0；覆盖不足给暂定分及最高B的保守评级，可信度单列。S≥90、A≥80、B≥70、C≥60、D≥40、E<40；审计及重大事件风险另设评级上限。数值覆盖不代表法律/经营风险已排除。阈值为初始规则，未经收益回测验证。"})
    

def render_body(result):
    score = _num(result["score"])
    status = "暂定综合分" if result["provisional"] else "综合评分"
    positives = "；".join(result["positive"][:3]) or "暂无满足积极阈值的已核验指标"
    risks = "；".join(result["risks"][:3]) or "暂无满足风险阈值的已核验指标；不代表不存在风险"
    lines = ["## 综合判断与基本面体检", "",
             f"综合评级：{result['grade']}", "",
             f"评级依据：{status} {score}/100；分数档位 {result['raw_grade']}；最终评级 {result['grade']}；可信度 {result['confidence']}；资料覆盖率 {result['coverage']}%。" + "；".join(result["reasons"]), "",
             "关注建议：" + result["opinion"], "",
             "主要支撑：" + result["strength"], "", "主要短板：" + result["weakness"], "",
             "升级条件：" + "；".join(result["follow_up"] or ["维持有效指标表现并补足未核验事项"]), "",
             "积极信号：" + positives, "", "重点风险：" + risks, "",
             "## 六类评分总览", "", "| 类别 | 权重 | 分类分 | 覆盖率 | 状态 |", "| --- | ---: | ---: | ---: | --- |"]
    for cat in result["categories"]:
        lines.append(f"| {cat['name']} | {cat['weight']}% | {_num(cat['score'])} | {cat['coverage']}% | {cat['status']} |")
    lines += ["", result["method"], ""]
    if result.get("risk_watchlist"):
        lines += ["## 重大事项与风险核验", "", "此处独立展示风险线索，不由财务高分抵消；未核验事项不认定为已发生损失。", ""]
        for event in result["risk_watchlist"]:
            lines += [f'**{event["kind"]} · {event["date"]} · {event["title"]}**', "",
                      event["status"], "", event["details"], "",
                      " · ".join(f'[{ref}](source:{ref})' for ref in event.get("references", [event["source_id"]])), ""]
            if event.get("cap"):
                lines += [f'**评级影响：最高 {event["cap"]}；保留财务原始分，不用平均分冲抵事件风险。**', "",
                          "后续核验：" + event["follow_up"], "",
                          " · ".join(f'[{s["kind"]}](source:{s["id"]})' for s in event.get("sources", [])), ""]
    for cat in result["categories"]:
        lines += [f"## {cat['name']}", "", f"分类分：{_num(cat['score'])}/100 · 综合权重 {cat['weight']}% · 资料覆盖 {cat['coverage']}%", "", "分类意见：" + cat["opinion"], ""]
        for factor in cat["factors"]:
            title = "积极信号" if factor["status"] == "积极" else "重点风险" if factor["status"] == "风险" else "待补齐" if factor["score"] is None else "评分依据"
            lines += [f"**{title}：{factor['name']}**", "",
                      f"实际值：{factor['value']}。指标得分：{_num(factor['score'])}/100；类内权重 {factor['weight']}%。",
                      "", "规则：" + factor["rule"] + "。", "", "判断：" + factor["interpretation"], "",
                      "后续核验：" + factor["follow_up"], "",
                      f"对本类得分的贡献：{factor.get('contribution', '未计分')}。" , ""]
            if factor["sources"]:
                lines += ["资料：" + " · ".join(f"[{SOURCE_LABELS.get(key, key)}](source:{key})" for key in factor["sources"]), ""]
        lines += [f"本类资料共 {len(cat['materials'])} 条，完整列表可通过分类卡片的「查看资料」打开。", ""]
    lines += ["## 完整评级规则与本次判定过程", "", result["rating_policy"].replace("# 评级如何形成", "").replace("## ", "### ")]
    return "\n".join(lines)


def generate_rule_report(evidence, **_):
    result = score_evidence(evidence)
    evidence["impact"] = result["impact"]
    body = render_body(result)
    sources = result.pop("sources")
    evidence["structured_sources"] = sources
    report = {"rating_scale": SCALE, "generated_at": evidence["generated_at"], "body": body, "evidence": evidence, "rule_result": result,
              "engine": "rules", "rule_version": RULE_VERSION, "sources": [], "search_count": 0, "usage": {}}
    title = evidence["snapshot"]["title"]
    from Guling.data.event_insights import markdown_events
    appendix = markdown_events(evidence) + ["", "## 分类资料索引", ""]
    for cat in result["categories"]:
        appendix += ["### " + cat["name"], ""]
        by_id = {s["id"]: s for s in sources}
        for stock in evidence["snapshot"]["stocks"]:
            by_id.update({a["source_id"]: a for a in stock.get("announcements", [])})
        by_id.update({n["source_id"]: n for n in evidence.get("news", [])})
        for key in cat["materials"]:
            item = by_id[key]
            text = str(item.get("title") or item.get("text", "")[:100]).replace("\n", " ")
            link = f"[{text}](<{item['url']}>)" if item.get("url") else text
            appendix.append(f"- {key} · {item.get('date', '')} · {link}")
        appendix.append("")
    metadata = ["## 数据范围与缺口", "", *["- " + w for w in evidence.get("warnings", [])],
                *["- " + note for note in evidence.get("data_notes", [])], ""]
    report["markdown"] = f"# {title}\n\n规则基本面 · {RULE_VERSION} · {evidence['generated_at']}\n\n" + body + "\n".join(metadata + appendix)
    return report
