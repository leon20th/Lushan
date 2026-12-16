"""财联社与东财快讯，按最新有数据的自然日回溯，同文去重。"""

import json
from datetime import date, timedelta
from pathlib import Path

from AshareData.datautils.event_model import signature
from Lushan.data.event_insights import annotate
from Lushan.data.theme_report import DATASET

NEWS_DIR = DATASET / "scrap_data/news_cls"


def pool_news(keywords, n_days: int = 7, limit: int = 60) -> list:
    kws = [str(k) for k in (keywords or []) if len(str(k)) >= 2]
    if not kws or n_days < 1:
        return []
    folders = [(Path(NEWS_DIR), "财联社"), (Path(NEWS_DIR).parent / "news_em724", "东财")]
    last = max((p.stem for folder, _ in folders for p in folder.glob("20??-??-??.json")), default="")
    if not last:
        return []
    out, seen = [], set()
    for i in range(n_days):
        day = (date.fromisoformat(last) - timedelta(days=i)).isoformat()
        daily = []
        for folder, source in folders:
            try:
                items = json.loads((folder / f"{day}.json").read_bytes())
            except (OSError, ValueError):
                continue
            if not isinstance(items, list):
                continue
            for it in items:
                if not isinstance(it, dict):
                    continue
                tags = []
                for field in ("subjects", "plate_list"):
                    values = it.get(field) or []
                    tags.extend([values] if isinstance(values, str) else map(str, values))
                title = it.get("title") or ""
                text = it.get("content") or it.get("summary") or it.get("brief") or ""
                body = text if title in text else title + " " + text
                tagged = any(k in t for k in kws for t in tags)
                if not tagged and not any(k in body for k in kws):
                    continue
                key = signature(text or title)
                if not key or key in seen:
                    continue
                seen.add(key)
                daily.append(
                    dict(
                        date=day,
                        tags=[source] + tags[:3],
                        text=" ".join(body.split())[:220],
                        hit="tag" if tagged else "text",
                    )
                )
        out.extend(sorted(daily, key=lambda r: r["hit"] != "tag"))
        if len(out) >= limit:
            break
    rows = out[:limit]
    annotate(rows, [])
    return rows
