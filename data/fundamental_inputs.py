"""规则基本面资料：本地估值/全公告 + 有界、可缓存的结构化财务补采。"""
from copy import deepcopy
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid
from functools import lru_cache

import polars as pl
import requests

from Lushan.data.theme_report import DATASET, CN_TZ, ROOT, check_cancel, clean_text, date_text, finite, load_news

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
_CACHE_LOCK = threading.Lock()
_REQUEST_LOCK = threading.Lock()
_UNIVERSE_LOCK = threading.Lock()
_LAST_REQUEST = 0.0
_DISABLED = {}
_SCHEMA = 1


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


def _atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _throttle(cancel):
    global _LAST_REQUEST
    with _REQUEST_LOCK:
        while time.monotonic() - _LAST_REQUEST < .55:
            check_cancel(cancel)
            time.sleep(.05)
        check_cancel(cancel)
        _LAST_REQUEST = time.monotonic()


def _token():
    token = os.environ.get("TUSHARE_TOKEN", "").strip()
    path = ROOT / "AshareData/.keys/.tushare_token"
    if not token and path.exists():
        token = path.read_text(encoding="utf-8").strip()
    return token


def _fetch(provider, code, cancel):
    _throttle(cancel)
    if provider == "finance":
        response = requests.get("https://datacenter-web.eastmoney.com/api/data/v1/get", params={
            "reportName": "RPT_F10_FINANCE_MAINFINADATA", "columns": "ALL",
            "filter": f'(SECUCODE="{code}")', "pageSize": 24,
            "sortColumns": "REPORT_DATE", "sortTypes": "-1", "source": "WEB", "client": "WEB",
        }, timeout=(5, 15))
        response.raise_for_status()
        data = response.json()
        if not data.get("success"):
            raise ValueError("财务接口未返回成功结果")
        return (data.get("result") or {}).get("data") or []
    token = _token()
    if not token:
        raise ValueError("未配置 Tushare，相关数据待补齐")
    response = requests.post("https://api.tushare.pro", json={
        "api_name": provider, "token": token,
        "params": {"list_status": "L"} if provider == "stock_basic" else {"ts_code": code, "limit": 20 if provider == "daily_basic" else 1000},
        "fields": "ts_code,industry" if provider == "stock_basic" else "ts_code,trade_date,pe,pe_ttm,pb,ps_ttm" if provider == "daily_basic" else "",
    }, timeout=(5, 15))
    response.raise_for_status()
    data = response.json()
    if data.get("code") != 0:
        # Never persist credentials or arbitrary server payloads.
        msg = str(data.get("msg") or "")
        if any(word in msg for word in ("权限", "积分", "每分钟", "每小时", "每天", "token")):
            _DISABLED[provider] = time.monotonic() + 3600
        raise ValueError("数据接口权限或频率限制" if provider in _DISABLED else "数据接口返回失败")
    payload = data.get("data") or {}
    return [dict(zip(payload.get("fields") or [], row)) for row in payload.get("items") or []]


def cached_rows(provider, code, today, cache, cancel=None, online=True, force=False):
    path = Path(cache) / provider / f"{code}.json"
    with _CACHE_LOCK:
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            saved = {}
    now = datetime.now(CN_TZ)
    fresh = saved.get("schema") == _SCHEMA and saved.get("checked_date") == today.isoformat()
    if (force or not fresh) and online and today == now.date() and _DISABLED.get(provider, 0) <= time.monotonic():
        try:
            rows = _fetch(provider, code, cancel)
            check_cancel(cancel)
            saved = {"schema": _SCHEMA, "checked_date": today.isoformat(), "fetched_at": now.isoformat(), "rows": rows}
        except (requests.RequestException, ValueError, OSError) as exc:
            saved = dict(saved, schema=_SCHEMA, checked_date=today.isoformat(),
                         error=str(exc) if isinstance(exc, ValueError) else type(exc).__name__)
        with _CACHE_LOCK:
            _atomic(path, saved)
    rows = saved.get("rows") or []
    return rows, {"provider": provider, "cached_at": saved.get("fetched_at"), "checked_date": saved.get("checked_date"),
                  "error": saved.get("error") or ("" if rows else "暂无可用结构化记录"), "cache_file": str(path)}


def all_announcements(dataset, code, today):
    path = Path(dataset) / "scrap_data/cninfo/stock" / f"{code}.json"
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise ValueError()
    except (OSError, ValueError):
        return [], "本地全公告索引缺失"
    seen, result = set(), []
    def timestamp(item):
        return (finite(item.get("announcementTime")) or 0) if isinstance(item, dict) else 0
    for item in sorted(items, key=timestamp, reverse=True):
        if not isinstance(item, dict):
            continue
        try:
            day = datetime.fromtimestamp(float(item["announcementTime"]) / 1000, CN_TZ).date()
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        if not today - timedelta(days=550) <= day <= today:
            continue
        title = clean_text(item.get("announcementTitle"), 500)
        identity = str(item.get("announcementId") or title)
        if identity in seen:
            continue
        seen.add(identity)
        adjunct = str(item.get("adjunctUrl") or "")
        url = "https://static.cninfo.com.cn/" + adjunct if re.fullmatch(r"finalpage/[\w./-]+\.pdf", adjunct, re.I) else ""
        result.append({"id": identity, "source_id": f"公告-{code}-{identity}", "title": title, "date": day.isoformat(),
                       "url": url, "category": classify(title), "evidence_level": "公告标题与原文链接；未做正文事实核验，不直接计分"})
    return sorted(result, key=lambda r: (r["date"], r["id"]), reverse=True), ""


def valuation_history(dataset, code, today):
    path = Path(dataset) / "kline_data/daily_kline_ts/_aux/pe.parquet"
    try:
        aliases = [code, f"sh.{code}", f"sz.{code}", f"bj.{code}", f"{code}.SH", f"{code}.SZ", f"{code}.BJ"]
        rows = (pl.scan_parquet(path).filter(pl.col("code").cast(pl.String).is_in(aliases)
                & (pl.col("date") <= int(today.strftime("%Y%m%d")))
                & (pl.col("date") >= int((today - timedelta(days=1095)).strftime("%Y%m%d"))))
                .select("date", "pe", "pe_ttm").sort("date").unique(subset=["date"], keep="last", maintain_order=True).collect().to_dicts())
        if not rows:
            return {}, []
        latest = rows[-1]
        history = [finite(r["pe_ttm"]) for r in rows if finite(r["pe_ttm"]) is not None and r["pe_ttm"] > 0]
        pe = finite(latest["pe_ttm"])
        percentile = 100 * (sum(v < pe for v in history) + .5 * sum(v == pe for v in history)) / len(history) if pe and pe > 0 and len(history) >= 120 else None
        return {"date": date_text(latest["date"]), "pe": finite(latest["pe"]), "pe_ttm": pe,
                "history_count": len(history), "history_percentile": percentile,
                "source": "Tushare daily_basic / 本地 pe.parquet"}, rows
    except Exception:
        return {}, []


@lru_cache(maxsize=2)
def _market_pe(path, mtime_ns, size, cutoff):
    rows = (pl.scan_parquet(path).filter(pl.col("date") <= cutoff)
            .select(pl.col("code").cast(pl.String), "date", "pe_ttm")
            .sort("date").group_by("code").last().collect().to_dicts())
    return {re.search(r"\d{6}", r["code"]).group(): r for r in rows if re.search(r"\d{6}", r["code"])}


def add_industry_valuation(valuation, code, dataset, today, cache, cancel, online):
    with _UNIVERSE_LOCK:
        master, status = cached_rows("stock_basic", "_universe", today, cache, cancel, online)
    industry = next((r.get("industry") for r in master if str(r.get("ts_code", "")).startswith(code + ".")), None)
    valuation.update(industry=industry, peer_count=0, industry_percentile=None)
    path = Path(dataset) / "kline_data/daily_kline_ts/_aux/pe.parquet"
    try:
        stamp = path.stat()
        market = _market_pe(str(path), stamp.st_mtime_ns, stamp.st_size, int(today.strftime("%Y%m%d")))
        peers = [market.get(str(r["ts_code"])[:6]) for r in master
                 if industry and r.get("industry") == industry and not str(r["ts_code"]).startswith(code + ".")]
        values = [r["pe_ttm"] for r in peers if r and date_text(r["date"]) == valuation.get("date")
                  and finite(r.get("pe_ttm")) is not None and r["pe_ttm"] > 0]
        pe = valuation.get("pe_ttm")
        valuation["peer_count"] = len(values)
        if pe is not None and pe > 0 and len(values) >= 10:
            valuation["industry_percentile"] = round(100 * (sum(v < pe for v in values) + .5 * sum(v == pe for v in values)) / len(values), 2)
    except (OSError, ValueError, pl.exceptions.PolarsError):
        status = dict(status, error="行业估值样本无法读取")
    return status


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


def collect_rule_evidence(snapshot, *, dataset=DATASET, cache=None, cancel=None, progress=lambda _: None, now=None, online=True):
    now = now or datetime.now(CN_TZ)
    today = now.date()
    code = snapshot["stock_code"]
    ts_code = code + (".SH" if code.startswith("6") else ".BJ" if code.startswith(("4", "8", "9")) else ".SZ")
    cache = Path(cache) if cache else ROOT / "Lushan/.user_data/fundamental_data"
    warnings, providers, tables = [], {}, {}
    for provider in ("finance", "fina_audit", "dividend", "pledge_stat", "forecast"):
        check_cancel(cancel)
        progress("补齐规则基本面资料：" + provider)
        tables[provider], providers[provider] = cached_rows(provider, ts_code, today, cache, cancel, online, force=bool(snapshot.get("refresh_rule_inputs")))
        if providers[provider]["error"]:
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
    refresh_inputs = bool(snapshot.pop("refresh_rule_inputs", False))
    valuation, history = valuation_history(dataset, code, today)
    # Supplement unavailable PE with verifiable alternative valuation ratios.
    if not valuation.get("pe_ttm") or valuation["pe_ttm"] <= 0:
        daily, providers["daily_basic"] = cached_rows("daily_basic", ts_code, today, cache, cancel, online,
                                                    force=refresh_inputs)
        daily = [r for r in daily if _day(r.get("trade_date")) and _day(r["trade_date"]) <= today.isoformat()]
        row = max(daily, key=lambda r: _day(r["trade_date"]), default={})
        if row:
            valuation.update(alternative_date=_day(row["trade_date"]), pb=finite(row.get("pb")),
                             ps_ttm=finite(row.get("ps_ttm")), alternative_source="Tushare daily_basic")
        if providers["daily_basic"]["error"]:
            warnings.append("替代估值：" + providers["daily_basic"]["error"])
    providers["stock_basic"] = add_industry_valuation(valuation, code, dataset, today, cache, cancel, online)
    if providers["stock_basic"]["error"]:
        warnings.append("行业分类：" + providers["stock_basic"]["error"])
    anns, ann_error = all_announcements(dataset, code, today)
    from Lushan.data.fundamental_risks import read_risk_bodies, reviewed_events, candidate
    from Lushan.data.material_events import SIGNAL
    news = load_news(Path(dataset), [], [snapshot["stocks"][0]["name"], code], today, warnings,
                     limit=200, priority=SIGNAL.search)
    progress("核对诉讼、监管及担保专项公告…")
    from Lushan.data.event_insights import attach_sina, summarize
    read_risk_bodies(anns, cache, cancel, False, news=news)
    attach_sina(dataset, anns, today, warnings)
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
            "rule_inputs": inputs, "rule_input_hash": fingerprint, "reviewed_risk_events": events,
            "coverage": {"pool_stocks": 1, "focus_stocks": 1, "news": len(news), "pe_records": int(bool(valuation.get("date"))),
                         "pe_ttm_usable": int((valuation.get("pe_ttm") or 0) > 0), "model_signals": 0,
                         "announcement_stocks": int(bool(anns)), "announcement_bodies": sum(bool(a.get("text")) for a in anns)},
            "data_notes": ["本地事件模型仅筛查文本线索，规则体检不调用云端大模型。按主体、事件、来源和日期自动限制评级，普通关键词仅提示。规则筛查可能漏报或误报，具体进展见原文。",
                           "结构化数据按披露日和报告期过滤；数据源覆盖不是全文核验。",
                           "本地公告展示近550天，新闻近30天最多200条；每类完整资料在资料来源中查看。"]}
    summarize(evidence)
    return evidence
