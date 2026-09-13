#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""涨跌停索引 Builder.

扫描 ``scrap_data/zhangtingimgs/`` 下所有日期的 ``uplimit_flatten.csv``，
为每只股票构建**最近一次涨停**的本地索引。

索引字段（per code）:
    - last_uplimit_date:     上次涨停日期 (YYYY-MM-DD)
    - last_uplimit_conception: 上次涨停概念（板块）
    - last_uplimit_sub_conception: 上次涨停子概念（细分题材）
    - last_uplimit_reason:    上次涨停原因（详细分析）
    - last_uplimit_days:      上次涨停连板天数
    - last_uplimit_time:      上次涨停封板时间
    - last_uplimit_amount:    上次涨停封单金额
    - last_uplimit_descs:     上次涨停板块描述

If a stock appears on multiple dates, only the **latest** record is kept.

Usage::

    python -m Lushan.data.index.zhangdieting_index

    # or from code:
    from Lushan.data.index.zhangdieting_index import (
        build_uplimit_index, load_uplimit_index, query_uplimit,
    )
    index = build_uplimit_index()
    info = query_uplimit("000001", index)   # 查平安银行最近涨停信息
"""

from __future__ import annotations

import csv
import json
import pickle
from pathlib import Path
from typing import Any

import pandas as pd

from env_setting import ROOT

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------
_ZHANGTING_IMGS_DIR = Path(ROOT) / "RegimeFramework/dataset/scrap_data/zhangtingimgs"
_INDEX_CACHE_DIR = Path(ROOT) / "Lushan/.built_index"
_INDEX_CACHE_FILE = _INDEX_CACHE_DIR / "zhangdieting_index.pkl"


# ---------------------------------------------------------------------------
# Core: build index from CSV files
# ---------------------------------------------------------------------------
def _collect_uplimit_records(
    data_dir: Path = _ZHANGTING_IMGS_DIR,
) -> list[dict[str, Any]]:
    """Scan all date folders and collect all uplimit records from CSVs.

    Returns:
        List of dicts, one per CSV row.
    """
    records: list[dict[str, Any]] = []

    # Date folders are named YYYY-MM-DD
    date_dirs = sorted(
        [d for d in data_dir.iterdir() if d.is_dir()],
    )

    for date_dir in date_dirs:
        csv_path = date_dir / "uplimit_flatten.csv"
        if not csv_path.exists():
            continue

        date_str = date_dir.name  # e.g. "2026-07-31"

        try:
            df = pd.read_csv(csv_path, dtype=str)
        except Exception:
            # Fallback: try with csv reader
            try:
                with open(csv_path, "r", encoding="utf-8") as f:
                    reader = csv.DictReader(f)
                    rows = list(reader)
            except Exception:
                continue
            for row in rows:
                code = (row.get("code") or "").strip()
                if not code:
                    continue
                records.append({
                    "date": date_str,
                    "code": code,
                    "name": (row.get("name") or "").strip(),
                    "conception": (row.get("conception") or "").strip(),
                    "sub_conception": (row.get("sub_conception") or "").strip(),
                    "uplimit_reason": (row.get("uplimit_reason") or "").strip(),
                    "uplimit_days": (row.get("uplimit_days") or "").strip(),
                    "last_uplimit_time": (row.get("last_uplimit_time") or "").strip(),
                    "amount": (row.get("amount") or "").strip(),
                    "descs": (row.get("descs") or "").strip(),
                })
            continue

        # pd.read_csv succeeded
        for _, row in df.iterrows():
            code = str(row.get("code", "")).strip()
            if not code:
                continue
            records.append({
                "date": date_str,
                "code": code,
                "name": str(row.get("name", "")).strip(),
                "conception": str(row.get("conception", "")).strip(),
                "sub_conception": str(row.get("sub_conception", "")).strip(),
                "uplimit_reason": str(row.get("uplimit_reason", "")).strip(),
                "uplimit_days": str(row.get("uplimit_days", "")).strip(),
                "last_uplimit_time": str(row.get("last_uplimit_time", "")).strip(),
                "amount": str(row.get("amount", "")).strip(),
                "descs": str(row.get("descs", "")).strip(),
            })

    return records


def build_uplimit_index(
    data_dir: Path | str | None = None,
    force_rebuild: bool = False,
) -> dict[str, dict[str, str]]:
    """Build (or load cached) the uplimit latest-record index.

    Args:
        data_dir:  Path to ``zhangtingimgs/``.  Defaults to the standard location.
        force_rebuild:  If True, rescan all CSVs even if cache exists.

    Returns:
        A dict mapping ``code`` → latest uplimit info dict::

            {
                "last_uplimit_date": "2026-07-31",
                "name": "平安银行",
                "last_uplimit_conception": "AI应用",
                "last_uplimit_sub_conception": "...",
                "last_uplimit_reason": "...",
                "last_uplimit_days": "5连板",
                "last_uplimit_time": "09:32:03",
                "last_uplimit_amount": "3.59亿",
                "last_uplimit_descs": "...",
            }
    """
    if data_dir is None:
        data_dir = _ZHANGTING_IMGS_DIR
    data_dir = Path(data_dir)

    # Return cache if fresh enough
    if not force_rebuild and _INDEX_CACHE_FILE.exists():
        try:
            with open(_INDEX_CACHE_FILE, "rb") as f:
                cached = pickle.load(f)
            if isinstance(cached, dict) and cached:
                return cached
        except Exception:
            pass

    records = _collect_uplimit_records(data_dir)
    print(f"[zhangdieting_index] Collected {len(records)} uplimit records from {data_dir}")

    # Keep only the latest record per code (date is YYYY-MM-DD, lex sort works)
    latest: dict[str, dict[str, Any]] = {}
    for rec in records:
        code = rec["code"]
        if code not in latest or rec["date"] > latest[code]["date"]:
            latest[code] = rec

    # Build the final index dict
    index: dict[str, dict[str, str]] = {}
    for code, rec in sorted(latest.items()):
        index[code] = {
            "last_uplimit_date": rec["date"],
            "name": rec["name"],
            "last_uplimit_conception": rec["conception"],
            "last_uplimit_sub_conception": rec["sub_conception"],
            "last_uplimit_reason": rec["uplimit_reason"],
            "last_uplimit_days": rec["uplimit_days"],
            "last_uplimit_time": rec["last_uplimit_time"],
            "last_uplimit_amount": rec["amount"],
            "last_uplimit_descs": rec["descs"],
        }

    # Persist cache
    _INDEX_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with open(_INDEX_CACHE_FILE, "wb") as f:
        pickle.dump(index, f, protocol=pickle.HIGHEST_PROTOCOL)
    print(f"[zhangdieting_index] Built index for {len(index)} stocks → {_INDEX_CACHE_FILE}")

    return index


# ---------------------------------------------------------------------------
# Query helpers
# ---------------------------------------------------------------------------
def load_uplimit_index() -> dict[str, dict[str, str]]:
    """Load the cached uplimit index (raises if not built yet)."""
    if not _INDEX_CACHE_FILE.exists():
        raise FileNotFoundError(
            f"Index cache not found at {_INDEX_CACHE_FILE}. "
            f"Run build_uplimit_index() first."
        )
    with open(_INDEX_CACHE_FILE, "rb") as f:
        return pickle.load(f)


def query_uplimit(
    code: str,
    index: dict[str, dict[str, str]] | None = None,
) -> dict[str, str] | None:
    """Get the latest uplimit info for a stock code.

    Args:
        code:  Stock code, e.g. ``"000001"`` or ``"600000"``.
        index:  Pre-loaded index.  If None, loads from cache.

    Returns:
        Dict of uplimit info, or ``None`` if the stock has no uplimit record.
    """
    if index is None:
        index = load_uplimit_index()
    return index.get(code)


def query_uplimit_batch(
    codes: list[str],
    index: dict[str, dict[str, str]] | None = None,
) -> dict[str, dict[str, str] | None]:
    """Batch query uplimit info for multiple stock codes.

    Returns:
        Dict mapping code → uplimit info (or None if not found).
    """
    if index is None:
        index = load_uplimit_index()
    return {code: index.get(code) for code in codes}


# ---------------------------------------------------------------------------
# Convenience: DataFrame export
# ---------------------------------------------------------------------------
def uplimit_index_to_dataframe(
    index: dict[str, dict[str, str]] | None = None,
) -> pd.DataFrame:
    """Convert the index to a pandas DataFrame for inspection."""
    if index is None:
        index = load_uplimit_index()
    rows = []
    for code, info in index.items():
        row = {"code": code}
        row.update(info)
        rows.append(row)
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main():
    import argparse
    parser = argparse.ArgumentParser(description="涨跌停索引构建工具")
    parser.add_argument(
        "--rebuild", action="store_true",
        help="强制重建索引（忽略缓存）",
    )
    parser.add_argument(
        "--query", type=str, default=None,
        help="查询指定股票代码的最近涨停信息",
    )
    parser.add_argument(
        "--export-csv", type=str, default=None,
        help="将索引导出为 CSV 文件",
    )
    parser.add_argument(
        "--limit", type=int, default=10,
        help="展示前 N 条记录",
    )
    args = parser.parse_args()

    index = build_uplimit_index(force_rebuild=args.rebuild)

    if args.query:
        info = query_uplimit(args.query, index)
        if info:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            print(f"未找到 {args.query} 的涨停记录")
        return

    if args.export_csv:
        df = uplimit_index_to_dataframe(index)
        df.to_csv(args.export_csv, index=False, encoding="utf-8-sig")
        print(f"已导出到 {args.export_csv}")
        return

    # Default: print summary
    df = uplimit_index_to_dataframe(index)
    print(f"共 {len(df)} 只股票有涨停记录\n")
    print(df.head(args.limit).to_string(index=False))


if __name__ == "__main__":
    main()
