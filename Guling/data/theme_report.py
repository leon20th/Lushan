"""题材研报的数据快照与本地证据；只读抓取库，不改变训练/实盘数据。"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import hashlib
import json
import re

from AshareData.datautils.dataloaders.valuation import load_valuations
from AshareData.datautils.dataloaders.announcements import announcement_index, attach_sina
from AshareData.datautils.daily_events import load_news
from AshareData.datautils.dataloaders.market_values import stock_code, finite, date_text

from env_setting import ROOT as TRADINGMAN_ROOT

CN_TZ = ZoneInfo("Asia/Shanghai")
ROOT = Path(TRADINGMAN_ROOT)
DATASET = ROOT / "AshareData" / "dataset"
ACTION_NAMES = {"buy": "买入", "sell": "卖出", "hold": "持股", "observe": "观望", "st_exit": "ST强平"}
FINANCIAL = re.compile(r"业绩|年度报告|半年度报告|季度报告|一季报|半年报|三季报|年报|盈利预测")
FINANCIAL_NOTICE = re.compile(r"取消|董事会|监事会|提示|预约|披露时间|英文|说明会|沟通会|交流会")


class ReportCancelled(Exception):
    pass


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise ReportCancelled("已取消报告生成")


def make_snapshot(*, pool_key, pool_name, pool_date, keywords, members, model_key,
                  model_meta, records, live_rows=(), wave=None, focus_limit=10):
    """在主线程冻结当前池、模型/空仓桶和逐股信号，后台不再读 GUI 状态。"""
    by_code = {stock_code(c): r for c, r in records.items()}
    row_map = {stock_code(r["code"]): r for r in live_rows}
    stocks = []
    for code, name in members:
        code = stock_code(code)
        rec, row = by_code.get(code), row_map.get(code, {})
        signal = None
        if rec is not None:
            history = rec.get("history") or []
            signal = {
                "date": date_text(history[-1].get("date") or history[-1].get("date_int")) if history else "",
                "action": ACTION_NAMES.get(rec.get("last_action"), rec.get("last_action")),
                "position": rec.get("position"),
                "action_probabilities": {a: finite((rec.get("last_action_probs") or {}).get(a)) for a in ACTION_NAMES if a != "st_exit"},
            }
        stocks.append({"code": code, "name": str(name), "local_signal": signal,
                       "leader_rank": finite(row.get("_vp15_rank")),
                       "day_change": finite(row.get("_day_change"))})
    stocks.sort(key=lambda s: (s["leader_rank"] is None, s["leader_rank"] or 0, s["code"]))
    limit = len(stocks) if focus_limit == 0 else min(focus_limit, len(stocks))
    # 龙头优先，随后覆盖本地买卖信号；明确是报告抽样规则，不是投资排名。
    focus = stocks[:min(3, limit)]
    candidates = sorted(stocks, key=lambda s: (
        (s["local_signal"] or {}).get("action") not in ("买入", "卖出", "ST强平"),
        s["leader_rank"] is None, s["leader_rank"] or 0, s["code"]))
    for item in candidates:
        if len(focus) >= limit:
            break
        if item not in focus:
            focus.append(item)
    return {
        "pool_key": str(pool_key), "pool_name": str(pool_name), "pool_date": date_text(pool_date),
        "keywords": list(keywords), "model_key": model_key,
        "model_mode": ("空仓模式（每天空仓起始、不承接前日）" if "flat" in model_key.split("::") else "连续实盘") if model_key else "未选择",
        "model_date": date_text(model_meta.get("dataset_latest_date")),
        "model_updated_at": model_meta.get("updated_at", ""),
        "model_intraday_1430": bool(model_meta.get("c1430")),
        "focus_limit": focus_limit, "focus_codes": [s["code"] for s in focus],
        "focus_rule": "先取池内当日龙头排名前三，再优先覆盖本地买入/卖出信号，其余按龙头排名；全池均附估值与信号",
        "wave": wave or {}, "stocks": stocks,
    }


def snapshot_key(snapshot):
    raw = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def load_announcements(dataset, code, today, warnings):
    rows, error = announcement_index(dataset, code, today)
    if error:
        warnings.append(f"{code} 本地公告索引缺失或无法读取")
    out = [row for row in rows if FINANCIAL.search(row["title"])]
    for row in out:
        row["evidence_level"] = "公告标题与原文链接，尚未读取正文"
        row.pop("source_id", None)
    substantive = [a for a in out if not FINANCIAL_NOTICE.search(a["title"])]
    other = [a for a in out if FINANCIAL_NOTICE.search(a["title"])]
    return sorted(substantive[:3] + other[:1], key=lambda a: (a["date"], a["id"]), reverse=True)


def collect_evidence(snapshot, *, dataset=DATASET, cancel=None, progress=lambda _: None, now=None):
    now = now or datetime.now(CN_TZ)
    today = now.date()
    snapshot = json.loads(json.dumps(snapshot, ensure_ascii=False, allow_nan=False))
    warnings = []
    progress("整理本地行业新闻、业绩公告和市盈率…")
    check_cancel(cancel)
    stocks = snapshot["stocks"]
    valuations = load_valuations(dataset, [s["code"] for s in stocks], today, warnings)
    news = load_news(dataset, snapshot["keywords"], [s["name"] for s in stocks], today, warnings)
    focus = set(snapshot["focus_codes"])
    for stock in stocks:
        check_cancel(cancel)
        stock["valuation"] = valuations.get(stock["code"])
        stock["announcements"] = load_announcements(dataset, stock["code"], today, warnings)
        if stock["code"] in focus:
            attach_sina(dataset, stock["announcements"], today, warnings)
    check_cancel(cancel)
    if snapshot["pool_date"] != today.isoformat():
        warnings.append(f"题材池成员/波状态截至 {snapshot['pool_date']}；新闻和估值按生成日可得数据整理")
    if not snapshot["model_key"]:
        warnings.append("尚未选择本地模型，报告无本地买卖建议")
    elif snapshot["model_date"] != today.isoformat():
        warnings.append(f"本地模型信号数据日：{snapshot['model_date'] or '未知'}，不等于生成日")
    coverage = {
        "pool_stocks": len(stocks), "focus_stocks": len(focus), "news": len(news),
        "pe_records": sum(s["valuation"] is not None for s in stocks),
        "pe_ttm_usable": sum((s["valuation"] or {}).get("pe_ttm") is not None and s["valuation"]["pe_ttm"] > 0 for s in stocks),
        "model_signals": sum(s["local_signal"] is not None for s in stocks),
        "announcement_stocks": sum(bool(s["announcements"]) for s in stocks),
        "announcement_bodies": sum(bool(a.get("text")) for s in stocks for a in s["announcements"]),
    }
    return {"generated_at": now.isoformat(timespec="seconds"), "snapshot": snapshot,
            "coverage": coverage, "news": news, "warnings": warnings,
            "data_notes": ["报告为生成时点研究，非历史回测；逐项保留数据日期。",
                           "PE/PE-TTM空值或非正值不能视为低估；空值原因未核实，可能亏损或缺数据。",
                           "本地动作概率是策略输出，不是上涨概率/盈利概率；仓位是模型模拟状态。",
                           "公告标题只能证明公告存在；仅text字段是已读取正文，截断内容不能代表整份公告。"]}
