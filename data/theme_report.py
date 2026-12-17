"""题材研报的数据快照与本地证据；只读抓取库，不改变训练/实盘数据。"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import hashlib
import html
import json
import math
import threading
from functools import lru_cache
from bisect import bisect_right
import re

import polars as pl
import requests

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


def stock_code(value):
    match = re.search(r"(?<!\d)\d{6}(?!\d)", str(value))
    if not match:
        raise ValueError(f"无效股票代码：{value}")
    return match.group()


def finite(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def clean_text(value, limit=2000):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", str(value or ""))).split())[:limit]


def date_text(value):
    raw = str(value or "").replace("-", "")[:8]
    if len(raw) == 8 and raw.isdigit():
        return f"{raw[:4]}-{raw[4:6]}-{raw[6:]}"
    return ""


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


_NEWS_LOCK = threading.Lock()


@lru_cache(maxsize=128)
def _news_day(path, mtime_ns, size, body_limit):
    items = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        raise ValueError("非新闻列表")
    rows, starts, corpus = [], [], []
    offset = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        title = clean_text(item.get("title"))
        body = clean_text(item.get("content") or item.get("summary") or item.get("brief"), body_limit)
        tags = clean_text([item.get("subjects"), item.get("plate_list"), item.get("stock_list"), item.get("stockList")])
        text = title + body + tags
        starts.append(offset)
        offset += len(text) + 1
        corpus.append(text)
        rows.append((title, body, str(item.get("id") or item.get("code") or "")))
    return rows, starts, "\0".join(corpus)


def _news_matches(path, kws, body_limit):
    stamp = path.stat()
    with _NEWS_LOCK:
        rows, starts, text = _news_day(path, stamp.st_mtime_ns, stamp.st_size, body_limit)
    hits = set()
    for word in kws:
        pos = text.find(word)
        while pos >= 0:
            index = bisect_right(starts, pos) - 1
            hits.add(index)
            if index + 1 == len(rows):
                break
            pos = text.find(word, starts[index + 1])
    return [rows[i] for i in sorted(hits)]


def load_news(dataset, keywords, names, today, warnings, limit=60, *, priority=None):

    kws = [str(k) for k in [*keywords, *names] if len(str(k)) >= 2]
    from AshareData.datautils.event_model import signature
    from Lushan.data.daily_events import lookup
    indexed = lookup(dataset, today, kws) if priority else None
    out, seen = [], set()
    for folder, source in (("news_cls", "财联社"), ("news_em724", "东方财富")):
        directory = dataset / "scrap_data" / folder
        files = [directory / f"{today - timedelta(days=i)}.json" for i in range(29, -1, -1)]
        files = [path for path in files if path.is_file()]
        if not files:
            warnings.append(f"{source}近30天本地新闻文件缺失")
        elif files[-1].stem < today.isoformat():
            warnings.append(f"{source}本地新闻最新文件：{files[-1].stem}")
        for path in reversed(files):
            try:
                matches = indexed[path] if indexed is not None and path in indexed else _news_matches(path, kws, 10000 if priority else 1800)
            except (OSError, ValueError):
                warnings.append(f"新闻文件无法读取：{folder}/{path.name}")
                continue
            for title, body, item_id in matches:
                identity = (title, body) if priority else signature(body or title)
                if identity in seen:
                    continue
                seen.add(identity)
                out.append({"date": path.stem, "publisher": source, "title": title, "text": body,
                            "local_file": str(path.relative_to(dataset)), "item_id": item_id})
    out.sort(key=lambda item: item["date"], reverse=True)
    if priority and len(out) > limit:
        out.sort(key=lambda item: not priority(item["title"] + "\n" + item["text"]))
    return out[:limit]


def load_valuations(dataset, codes, today, warnings):
    path = dataset / "kline_data" / "daily_kline_ts" / "_aux" / "pe.parquet"
    try:
        aliases = [alias for c in codes for alias in (c, f"sh.{c}", f"sz.{c}", f"bj.{c}", f"{c}.SH", f"{c}.SZ", f"{c}.BJ")]
        frame = (pl.scan_parquet(path).filter(pl.col("code").is_in(aliases)
                 & (pl.col("date") <= int(today.strftime("%Y%m%d"))))
                 .select("code", "date", "pe", "pe_ttm").sort("date")
                 .group_by("code").last().collect())
        result = {}
        for row in frame.to_dicts():
            result[stock_code(row["code"])] = {
                "date": date_text(row["date"]), "pe": finite(row["pe"]), "pe_ttm": finite(row["pe_ttm"]),
                "source": "Tushare daily_basic / daily_kline_ts/_aux/pe.parquet",
            }
        return result
    except Exception as exc:
        warnings.append(f"本地市盈率读取失败（{type(exc).__name__}）")
        return {}


def load_announcements(dataset, code, today, warnings):
    path = dataset / "scrap_data" / "cninfo" / "stock" / f"{code}.json"
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise ValueError("非公告列表")
    except (OSError, ValueError):
        warnings.append(f"{code} 本地公告索引缺失或无法读取")
        return []
    out, seen = [], set()
    for item in items:
        if not isinstance(item, dict):
            continue
        title = clean_text(item.get("announcementTitle"))
        if not FINANCIAL.search(title):
            continue
        try:
            day = datetime.fromtimestamp(float(item["announcementTime"]) / 1000, CN_TZ).date()
        except (KeyError, ValueError, TypeError, OverflowError, OSError):
            continue
        if day > today or day < today - timedelta(days=550):
            continue
        identity = str(item.get("announcementId") or title)
        if identity in seen:
            continue
        seen.add(identity)
        adjunct = str(item.get("adjunctUrl") or "")
        # 只从已知巨潮域读取公告；新闻/模型文本不能指定任意下载地址。
        url = "https://static.cninfo.com.cn/" + adjunct if re.fullmatch(r"finalpage/[\w./-]+\.pdf", adjunct, re.I) else ""
        out.append({"id": identity, "date": day.isoformat(), "title": title, "url": url,
                    "evidence_level": "公告标题与原文链接，尚未读取正文"})
    out.sort(key=lambda a: (a["date"], a["id"]), reverse=True)
    substantive = [a for a in out if not FINANCIAL_NOTICE.search(a["title"])]
    other = [a for a in out if FINANCIAL_NOTICE.search(a["title"])]
    return sorted(substantive[:3] + other[:1], key=lambda a: (a["date"], a["id"]), reverse=True)


def fetch_announcement(announcement, cancel):
    """取最新业绩披露正文的前8页（财务摘要通常在前部）；有界下载与文本长度。"""
    check_cancel(cancel)
    try:
        import pymupdf
    except ImportError:
        return {"body_error": "未安装 pymupdf，正文未读取"}
    try:
        with requests.get(announcement["url"], timeout=(10, 20), stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                return {"body_error": f"公告原文 HTTP {response.status_code}"}
            chunks, size = [], 0
            for chunk in response.iter_content(65536):
                check_cancel(cancel)
                size += len(chunk)
                if size > 12 * 1024 * 1024:
                    return {"body_error": "公告超过12MB，正文未读取"}
                chunks.append(chunk)
        with pymupdf.open(stream=b"".join(chunks), filetype="pdf") as doc:
            pages = min(8, len(doc))
            body = "\n".join(doc[i].get_text() for i in range(pages)).strip()
            if not body:
                return {"body_error": "公告为扫描件，未提取到正文"}
            return {"text": body[:10000], "pages_read": pages, "pages_total": len(doc),
                    "evidence_level": f"已读原文前{pages}页（共{len(doc)}页），正文摘录最多10000字"}
    except ReportCancelled:
        raise
    except Exception as exc:
        return {"body_error": f"公告正文读取失败（{type(exc).__name__}）"}


def collect_evidence(snapshot, *, dataset=DATASET, cancel=None, progress=lambda _: None, now=None,
                     fetch_pdf=False):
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
    downloads = []
    for stock in stocks:
        check_cancel(cancel)
        stock["valuation"] = valuations.get(stock["code"])
        stock["announcements"] = load_announcements(dataset, stock["code"], today, warnings)
        if stock["code"] in focus:
            from Lushan.data.event_insights import attach_sina
            attach_sina(dataset, stock["announcements"], today, warnings)
            candidates = [a for a in stock["announcements"] if not a.get("text") and a["url"] and not FINANCIAL_NOTICE.search(a["title"])]
            if candidates:
                downloads.append((stock["code"], candidates[0]))
    # 每次最多读取20份，范围写入报告；全池公告索引仍保留。
    downloads.sort(key=lambda pair: snapshot["focus_codes"].index(pair[0]))
    if fetch_pdf and downloads:
        progress(f"读取重点个股业绩公告原文（最多 {min(20, len(downloads))} 份）…")
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = [(code, ann, executor.submit(fetch_announcement, ann, cancel)) for code, ann in downloads[:20]]
            for code, ann, future in futures:
                check_cancel(cancel)
                ann.update(future.result())
                if ann.get("body_error"):
                    warnings.append(f"{code} {ann['body_error']}")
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
