#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""题材池快讯：财联社快讯库按题材关键词聚合 → 池级整体催化流（政策/产业/盘面级）。

数据源 = AshareData/dataset/scrap_data/news_cls/YYYY-MM-DD.json（每日快讯，
title/brief/content/subjects/plate_list）；命中 = 标签（subjects/plate_list）含关键词
优先，其次正文含关键词。纯展示级聚合，零特征改动。
"""
import glob
import json
import os

NEWS_DIR = "/home/leon/TradingMan/AshareData/dataset/scrap_data/news_cls"


def pool_news(keywords, n_days: int = 7, limit: int = 60) -> list:
    """最近 n_days 个自然日快讯中命中关键词的条目（日期倒序，同文去重）。

    返回 [{date, tags, text, hit}]，hit='tag'|'text'；keywords 空 → []。
    """
    kws = [str(k) for k in (keywords or []) if len(str(k)) >= 2]
    if not kws:
        return []
    files = sorted(glob.glob(f"{NEWS_DIR}/*.json"))[-n_days:]
    out = []
    for f in files:
        day = os.path.basename(f)[:10]
        try:
            items = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            subj, plate = it.get("subjects") or [], it.get("plate_list") or []
            if isinstance(subj, str):
                subj = [subj]
            if isinstance(plate, str):
                plate = [plate]
            tags = [str(t) for t in list(subj) + list(plate)]
            body = f"{it.get('title') or ''}{it.get('brief') or it.get('content') or ''}"
            hit = None
            if any(k in t for t in tags for k in kws):
                hit = "tag"
            elif any(k in body for k in kws):
                hit = "text"
            if not hit:
                continue
            out.append({"date": day, "tags": tags[:4],
                        "text": " ".join(body.split())[:220], "hit": hit})
    out.sort(key=lambda r: 0 if r["hit"] == "tag" else 1)      # 标签命中优先（稳定排序）
    out.sort(key=lambda r: r["date"], reverse=True)            # 再按日期倒序
    seen, ded = set(), []
    for r in out:
        key = r["text"][:60]
        if key in seen:
            continue
        seen.add(key)
        ded.append(r)
    return ded[:limit]
