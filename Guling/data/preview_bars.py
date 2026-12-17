"""悬浮 K 线的数据窗口，分别沿用实盘、历史复盘和训练的行情来源。"""
from collections import deque
import csv
from datetime import date
from functools import lru_cache
from itertools import accumulate
import json
from pathlib import Path
import re

import numpy as np

from AshareData.paths import BUILT_DATA_DIR
from AshareData.utils.exchanges_utils.a_open import get_trade_date_list

from Guling.data.theme_report import DATASET, finite

KLINE = Path(BUILT_DATA_DIR) / "loader_npy" / "kline"


VISIBLE_BARS = 60
MA_PERIODS = (5, 10, 20, 60)
PREVIEW_HISTORY = VISIBLE_BARS + max(MA_PERIODS)


def preview_window(history):
    """按收盘价计算简单均线，保留可见段；不足周期的序列向右对齐。"""
    sums = list(accumulate((bar[4] for bar in history), initial=0.0))
    start = max(0, len(history) - VISIBLE_BARS)
    averages = {
        n: [(sums[i] - sums[i-n]) / n for i in range(max(n, start+1), len(sums))]
        for n in MA_PERIODS
    }
    return history[start:], averages


def daily_bars(folder, day, code, *, limit=VISIBLE_BARS):
    # 日线与复盘共用一次读取；按复盘日截断，均线预热需要额外历史。
    if not re.fullmatch(r"\d{6}", code):
        return [], None, None
    exchange = "sh" if code.startswith("6") else "sz" if code.startswith(("0", "3")) else "bj"
    path = folder / f"{exchange}.{code}.csv"
    bars = []
    close = change = None
    try:
        with path.open(encoding="utf-8-sig") as source:
            fields = source.readline()
            lines = deque(maxlen=limit)
            for line in source:
                if line[:10] > day:
                    break
                lines.append(line)
        for record in csv.DictReader(lines, fieldnames=fields.strip().split(",")):
            date = record["date"]
            if date == day:
                close, change = finite(record.get("close")), finite(record.get("pctChg"))
            prices = tuple(finite(record.get(k)) for k in ("open", "high", "low", "close"))
            if record.get("tradestatus") != "0" and all(p and p > 0 for p in prices):
                bars.append((date, *prices, finite(record.get("volume")) or 0))
    except (OSError, UnicodeError, csv.Error, KeyError):
        pass
    return bars, close, change


def recent_bars(code, day, root=KLINE, *, limit=VISIBLE_BARS):
    if not re.fullmatch(r"(sh|sz|bj)\.\d{6}", code):
        return []
    dates = get_trade_date_list()
    end = int(day.replace("-", "")[:8])
    columns = json.loads((root / "columns.json").read_text(encoding="utf8"))["cols"]
    fields = [columns.index(k) for k in ("trade_date_idx", "open", "high", "low", "close", "volume")]
    bars = []
    for path in sorted((root / code).glob("part_*.npy"), reverse=True):
        page = np.load(path, mmap_mode="r")
        for row in page[::-1]:
            index = int(row[fields[0]])
            if not 0 <= index < len(dates) or int(dates[index]) > end:
                continue
            values = row[fields[1:]]
            if not np.isfinite(values).all() or min(values[:4]) <= 0:
                continue
            bars.append((date.fromisoformat(str(dates[index])).isoformat(), *values.tolist()))
            if len(bars) == limit:
                return bars[::-1]
    return bars[::-1]


@lru_cache(maxsize=128)
def stock_preview(store, key, updated_at, code, name, day, daily=False):
    """updated_at 隔离同日模型重算前后的缓存。"""
    try:
        day = date.fromisoformat(day[:10]).isoformat()
    except ValueError:
        return None
    if daily:
        folder = DATASET / "kline_data" / "daily_kline_ts"
        history, _, _ = daily_bars(folder, day, code[-6:], limit=PREVIEW_HISTORY)
    else:
        history = recent_bars(code, day, limit=PREVIEW_HISTORY)
    bars, averages = preview_window(history)
    if not bars:
        return None
    bare = code[-6:]
    markers = store.trade_markers(key, [bare], bars[0][0], bars[-1][0]) if key else {}
    return dict(code=bare, name=name, bars=bars, averages=averages,
                markers=markers.get(bare), caliber="不复权日线" if daily else "实盘日线")


def training_preview(frame, actions, *, finished, code, name, day=None):
    """只用调用方已揭晓的行情和本局买卖点，不访问其他行情或模型。"""
    if frame.empty:
        return None
    if day:
        frame = frame.loc[frame["date"] <= day]
    if frame.empty:
        return None
    history = [(str(r.date)[:10], r.open, r.high, r.low, r.close, r.volume)
               for r in frame.tail(PREVIEW_HISTORY).itertuples()]
    bars, averages = preview_window(history)
    markers = {d: a.lower() for d, a, _ in actions
               if a in ("BUY", "SELL") and bars[0][0] <= d <= bars[-1][0]}
    return dict(code=code if finished else "training", name=name if finished else "",
                bars=bars, averages=averages, markers=markers, blind=not finished,
                caliber="训练日线", marker_label="本局操作")
