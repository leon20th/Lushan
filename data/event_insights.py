"""Local news triage for Lushan. The model has no network or credential access."""

import gzip
import re
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from zipfile import BadZipFile

from AshareData.datautils.event_model import classify, signature


def attach_sina(dataset, announcements, asof, warnings):
    path = Path(dataset) / "scrap_data/sina_ann/history_20200101/ann.sqlite"
    if not path.exists():
        return
    try:
        with closing(sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=1)) as db:
            for ann in announcements:
                if ann.get("text") or not 0 <= (asof - date.fromisoformat(ann["date"])).days <= 180:
                    continue
                row = db.execute(
                    """select body from docs join base using(id)
                    where id=? and day<=? and error='' and chars>=100""",
                    (ann["id"], asof.isoformat()),
                ).fetchone()
                if row:
                    text = gzip.decompress(row[0]).decode()
                    ann.update(
                        text=text[:3500], evidence_level="新浪公告文本摘录 · 最多3500字，未核对附件"
                    )
    except (sqlite3.Error, OSError, ValueError) as exc:
        warnings.append("新浪正文暂不可用 · " + type(exc).__name__)


def annotate(rows, warnings, *, semantic=False):
    try:
        return classify(rows, semantic=semantic)
    except (ImportError, OSError, ValueError, KeyError, BadZipFile) as exc:
        warnings.append("本地事件分类不可用 · " + type(exc).__name__)


def impact_band(row, snapshot):
    """Screen reported developments. Active official risks are handled separately."""
    e = row["event"]
    if e["tone"] not in ("偏负面", "偏正面") or e["kind"] in ("澄清或回应", "一般"):
        return ""
    text = (row.get("title","") + " " + row.get("text",""))[:1500]
    if re.search(r"否认|不属实|不涉及|澄清|传闻|尚未收到|解除|撤销|终止调查|并未|未被|未发生", text):
        return ""
    company = snapshot.get("stock_code")
    announcement = row["source_id"].startswith("公告-")
    if company and not announcement:
        name = (snapshot.get("stocks") or [{}])[0].get("name")
        if company not in text[:80] and not (name and name in text[:80]):
            return ""
    positive = e["tone"] == "偏正面"
    prefix = "P" if positive else "R"
    if re.search("意向|框架协议|可能|计划|预计|拟|尚未|有望", text[:150]):
        return prefix+"1"
    level = 2 if e.get("intensity", 0) >= 1.7 and e.get("direction_score",0) >= .8 else 1
    if positive and e["kind"] == "业务进展" and re.search("中标|签订|签署", text):
        share = re.search(r"(?:合同|中标|订单)[^。；]{0,45}?占[^。；]{0,25}?(?:营业收入|营收)(?:的|比例为|约为)?\s*(\d+(?:\.\d+)?)%", text)
        if share:
            ratio = float(share[1])
            if ratio >= 50 and announcement and re.search("已签订|正式签署|合同生效", text):
                return "P4"
            if ratio >= 20 and (announcement or "公告" in text):
                return "P3"
    return prefix + str(level)


def summarize(evidence, *, engine=None):
    rows = list(evidence.get("news", []))
    for stock in evidence["snapshot"]["stocks"]:
        rows.extend(a for a in stock.get("announcements", []) if a.get("text"))
    if not rows:
        return
    engine = engine or annotate(rows, evidence["warnings"], semantic=True)
    selected = []
    seen = set()
    for row in sorted(rows, key=lambda r: r["date"], reverse=True):
        event = row.get("event")
        if not event or event["confidence"] < 0.60 or event["kind"] == "一般":
            continue
        key = signature(row.get("text") or row["title"])
        if not key or key in seen:
            continue
        seen.add(key)
        event["band"] = impact_band(row, evidence["snapshot"])
        selected.append(
            dict(
                event,
                source_id=row["source_id"],
                date=row["date"],
                headline=(row["title"] or row["text"])[:80],
            )
        )
    if any(r.get("event") for r in rows):
        selected.sort(key=lambda x: (int(x["band"][1:]) if x["band"] else 0, x["date"], x.get("intensity",0)), reverse=True)
        # Reserve a visible slot for adverse signals even on news-heavy days.
        priority = next(
            (
                r
                for r in selected
                if r["tone"] == "偏负面" and r["kind"] in ("经营危机", "法律监管", "业绩恶化")
            ),
            None,
        )
        if priority:
            selected.remove(priority)
            selected.insert(0, priority)
        for prefix in ("P", "R"):
            lead = next((s for s in selected if s["band"].startswith(prefix)), None)
            if lead:
                selected.remove(lead)
                selected.insert(0,lead)
        evidence["event_summary"] = dict(
            version=engine, classified=len(rows), signals=len(selected), highlights=selected[:8]
        )


    from Lushan.data.report_grades import impact_summary
    evidence["impact"] = impact_summary(evidence)


def earnings_cap(announcements, asof):
    """A fresh, explicit loss forecast. No rating change on headlines or news."""
    for a in sorted(announcements, key=lambda a: a.get("date", ""), reverse=True):
        title = a.get("title", "")
        if not re.search("业绩预告|业绩快报|年度报告|季度报告|半年报", title):
            continue
        if not a.get("date") or a["date"] > asof:
            continue
        if (date.fromisoformat(asof) - date.fromisoformat(a["date"])).days > 30:
            break
        e = a.get("event", {})
        if (
            "业绩预告" not in title
            or re.search("修正|更正|取消|说明|提示|致歉", title)
            or e.get("kind") != "业绩恶化"
            or e.get("confidence", 0) < 0.80
            or e.get("tone") != "偏负面"
            or e.get("direction_score", 0) < 0.85
        ):
            break
        text = re.sub(r"\s+", "", a.get("text", ""))
        if re.search("扭亏|不确定|否认|预计盈利|亏损收窄|同比减亏", text):
            break
        match = re.search(
            r"(?:预计|本期)[^。；]{0,60}?(?:归属于上市公司股东的净利润|归母净利润)[：:为，,]{0,3}亏损[：:]?[\d,.]+[万亿]元",
            text,
        )
        if match:
            return dict(
                grade="B",
                source=a["source_id"],
                reason="近30日业绩预告披露归母预亏，等待正式财报核实 · " + match.group()[:100],
            )
        break


def markdown_events(evidence):
    summary = evidence.get("event_summary", {})
    from Lushan.data.report_grades import grade_text
    if not summary.get("highlights") and not evidence.get("impact"):
        return []
    lines = ["## 本地事件线索", "", grade_text(evidence.get("impact",{})), "", "百分比是类别置信度，方向和主体需核实。", ""]
    for r in summary.get("highlights", []):
        lines.append(
            f"- {r['date']} · {r['kind']} {r['confidence']:.0%} · {r['tone']} · {r['headline']} [{r['source_id']}]"
        )
    return lines + [""]
