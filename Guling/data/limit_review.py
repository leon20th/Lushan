"""按交易日读取开盘啦原文，补充同日同花顺封板、龙虎榜。"""
import json
import logging
import re
from collections import defaultdict

from Guling.data.preview_bars import PREVIEW_HISTORY, daily_bars as _daily_bars, preview_window
from Guling.data.theme_report import DATASET, finite

SOURCE = DATASET / "scrap_data"


def review_days(root=SOURCE):
    return sorted((p.stem for p in (root / "kaipanla").glob("????-??-??.json")
                   if re.fullmatch(r"\d{4}-\d\d-\d\d", p.stem)), reverse=True)


def _text(value):
    text = str(value or "").strip()
    return "" if text in ("无", "--", "-", "暂无") else text


def _quotes(path):
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = iter(book.active.values)
        aliases = {"涨停原因类别": "涨停原因", "涨停封成比(%)": "封成比(%)"}
        keys = [aliases.get(key, key) for key in next(rows)]
        quotes = {}
        for values in rows:
            row = dict(zip(keys, values))
            code = str(row["股票代码"]).split(".")[0].zfill(6)
            quotes[code] = {k: _text(v) if v != 0 else "0" for k, v in row.items()}
        return quotes
    finally:
        book.close()


def _seats(detail, side):
    rows = (detail.get(side + "_top5_departments") or {}).get("rows") or []
    result = []
    for row in rows[:5]:
        buy, sell, net = [finite(str(row.get(k + "_amount_wan")).replace(",", ""))
                          for k in ("buy", "sell", "net")]
        if net is None and buy is not None and sell is not None:
            net = round(buy - sell, 2)
        tags = row.get("tags") or []
        result.append(dict(name=row.get("name") or "—", tags=[tags] if isinstance(tags, str) else tags,
                           buy=buy, sell=sell, net=net))
    return result


def _rankings(path):
    data = json.loads(path.read_text(encoding="utf8"))
    result = defaultdict(list)
    for item in data.get("stocks", []):
        detail = item.get("detail") or {}
        reason = detail.get("reason") or item.get("tag") or "上榜"
        result[item["code"]].append(dict(reason=reason, net=str(item.get("net_buy") or "—"),
                                         buy=_seats(detail, "buy"), sell=_seats(detail, "sell")))
    return result


def _stock(raw, quotes, rankings):
    raw = raw + [None] * max(0, 18 - len(raw))
    code = str(raw[0]).zfill(6)
    quote = quotes.get(code, {})
    board = _text(raw[9])
    match = re.fullmatch(r"(\d+)连板", board)
    # KPL 第 10 项会把 7天5板记成 5，不能直接作为连续涨停天数。
    streak = finite(quote.get("连续涨停天数(天)"))
    if not streak:
        streak = int(match[1]) if match else (1 if board == "首板" else None)
    return dict(code=code, name=raw[1] or quote.get("股票简称") or code,
                board=board or quote.get("几天几板") or "涨停", streak=streak,
                tags=_text(raw[11]), flow=finite(raw[12]), amount=finite(raw[13]),
                turnover=finite(raw[14]), cap=finite(raw[15]), branch=_text(raw[16]),
                reason=_text(raw[17]), quote=quote, rankings=rankings.get(code, []))


def load_review(day, root=SOURCE):
    if not re.fullmatch(r"\d{4}-\d\d-\d\d", day):
        raise ValueError("请输入 YYYY-MM-DD 格式的交易日")
    data = json.loads((root / "kaipanla" / (day + ".json")).read_text(encoding="utf8"))
    if data.get("_fallback") or any(str(data.get(k) or day).replace("-", "") != day.replace("-", "")
                                    for k in ("date", "_actual_date")):
        raise ValueError("开盘啦返回的是其他日期的数据，请切换交易日")
    warnings = []
    def optional(name, loader, path):
        try:
            return loader(path)
        except FileNotFoundError:
            warnings.append(name + "未同步")
        except Exception:
            logging.exception("复盘补充数据读取失败 %s", path)
            warnings.append(name + "读取失败")
        return {}

    quotes = optional("封板明细", _quotes, root / "zhangtingban" / (day.replace("-", "") + "涨停板.xlsx"))
    rankings = optional("龙虎榜", _rankings, root / "longhu" / (day + ".json"))
    daily = root.parent / "kline_data" / "daily_kline_ts"
    groups = []
    for group in data.get("list") or []:
        stocks = {}
        for raw in group.get("StockList") or []:
            if isinstance(raw, list) and len(raw) >= 2 and raw[0]:
                row = _stock(raw, quotes, rankings)
                history, row["close"], row["change"] = _daily_bars(
                    daily, day, row["code"], limit=PREVIEW_HISTORY)
                row["bars"], row["averages"] = preview_window(history)
                stocks[row["code"]] = row
        if stocks:
            rows = list(stocks.values())
            groups.append(dict(name=group.get("ZSName") or "未分类", stocks=rows,
                               explanation=_text(group.get("TCExplain"))))
    groups.sort(key=lambda g: (g["name"] in ("其他", "ST板块"), -len(g["stocks"])))
    return dict(groups=groups, nums=data.get("nums") or {}, warnings=warnings)
