"""按研究日、类型、题材/股票、模型与版本索引报告，成功文件落盘后才入索引。"""
from contextlib import contextmanager
import json
import re
from pathlib import Path
import sqlite3

from Lushan.data.theme_report import snapshot_key
from Lushan.data.theme_report_store import ThemeReportStore


class ResearchArchive:
    def __init__(self, root=None):
        self.store = ThemeReportStore(root)
        self.root = self.store.root
        self.root.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS reports (
                id INTEGER PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL, pool_key TEXT,
                stock_code TEXT, report_date TEXT NOT NULL, model_key TEXT NOT NULL,
                input_key TEXT NOT NULL, generated_at TEXT NOT NULL, title TEXT NOT NULL,
                json_path TEXT NOT NULL UNIQUE, summary TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS reports_lookup ON reports(kind,subject,report_date,model_key,input_key)")

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(self.root / "archive.sqlite3", timeout=15)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def save(self, snapshot, report):
        from Lushan.data.report_grades import SCALE, grade_change
        from Lushan.app.theme_pool.report_content import diagnostic_summary
        if report.get("rating_scale") == SCALE:
            grade = diagnostic_summary(report["body"])["grade"]
            previous = self.list(kind=snapshot["report_kind"], subject=snapshot["subject_id"],
                                 model_key=snapshot["model_key"], pool_key=snapshot["pool_key"])
            for entry in previous:
                if entry["report_date"] >= snapshot["report_date"]:
                    continue
                old = self.read(entry)
                if not old or old.get("rating_scale") != SCALE:
                    continue
                change = grade_change(grade, diagnostic_summary(old.get("body", ""))["grade"])
                if change:
                    trend = f"{entry['report_date']} 对比  ·  {change}"
                    report = dict(report, grade_trend=trend, markdown=report["markdown"]+"\n\n评级变化 · "+trend+"\n")
                break
        report = self.store.save(snapshot, report)
        summary = dict(snapshot.get("pool_summary") or {})
        brief = " ".join(line.strip(" -*#") for line in report["body"].splitlines() if line.strip() and not line.startswith("#"))
        brief = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", brief)
        if snapshot["report_kind"] == "fundamental":
            summary["fundamental_grade"] = (report.get("rule_result") or {}).get("grade") or diagnostic_summary(report["body"])["grade"]
        summary["brief"] = re.sub(r"[\[【]网络\d+[\]】]|\*\*", "", brief)[:340]
        summary["leaders"] = "、".join(s["name"] for s in snapshot.get("leaders", []))
        with self._connect() as db:
            db.execute("""INSERT INTO reports(kind,subject,pool_key,stock_code,report_date,model_key,input_key,
                       generated_at,title,json_path,summary) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                       (snapshot["report_kind"], snapshot["subject_id"], str(snapshot["pool_key"]), snapshot.get("stock_code"),
                        snapshot["report_date"], snapshot["model_key"], snapshot_key(snapshot), report["generated_at"], snapshot["title"],
                        str(Path(report["markdown_path"]).with_suffix(".json")), json.dumps(summary, ensure_ascii=False, allow_nan=False)))
        return report

    def list(self, *, kind=None, date=None, model_key=None, pool_key=None, subject=None):
        where, params = [], []
        for field, value in (("kind", kind), ("report_date", date), ("model_key", model_key), ("pool_key", pool_key), ("subject", subject)):
            if value is not None:
                where.append(f"{field}=?")
                params.append(str(value))
        query = "SELECT * FROM reports" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY report_date DESC,generated_at DESC,id DESC"
        with self._connect() as db:
            rows = [dict(row) for row in db.execute(query, params)]
        for row in rows:
            row["summary"] = json.loads(row["summary"])
        return rows

    def read(self, entry):
        try:
            return json.loads(Path(entry["json_path"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def available_today(self, snapshot):
        """补缺模式按研究日/模型/对象复用，不要求本地快照哈希不变。"""
        for entry in self.list(kind=snapshot["report_kind"], date=snapshot["report_date"],
                               model_key=snapshot["model_key"], subject=snapshot["subject_id"]):
            report = self.read(entry)
            if report and report.get("body") and report.get("markdown"):
                if snapshot.get("report_format") == "diagnostic_v2" and report.get("engine") != "rules":
                    from Lushan.app.theme_pool.report_content import diagnostic_summary
                    if diagnostic_summary(report["body"])["grade"] == "未评级":
                        continue
                return report
        return None

    def completed(self, snapshot):
        key = snapshot_key(snapshot)
        for entry in self.list(kind=snapshot["report_kind"], date=snapshot["report_date"], model_key=snapshot["model_key"], subject=snapshot["subject_id"]):
            if entry["input_key"] == key:
                report = self.read(entry)
                if report and report.get("markdown") and report.get("body"):
                    return report
        return None

    def previous(self, snapshot):
        for entry in self.list(kind=snapshot["report_kind"], model_key=snapshot["model_key"], subject=snapshot["subject_id"]):
            if entry["report_date"] < snapshot["report_date"]:
                report = self.read(entry)
                if report and report.get("body"):
                    old = report.get("evidence", {}).get("snapshot", {})
                    return {"date": entry["report_date"], "body": report["body"][:7000],
                            "pool_summary": old.get("pool_summary"), "market_date": old.get("pool_date")}
        return None


def fundamental_grades(root=None):
    """Latest final grade by stock, including archives predating the summary field."""
    from contextlib import closing
    from Lushan.data.fundamental_research import SHARED_MODEL

    path = (Path(root) if root else ThemeReportStore().root) / "archive.sqlite3"
    if not path.is_file():
        return {}
    grades = {}
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=.2)) as db:
            for code, raw in db.execute(
                """SELECT subject,summary FROM reports WHERE kind='fundamental' AND model_key=?
                   ORDER BY report_date DESC,generated_at DESC,id DESC""", (SHARED_MODEL,)
            ):
                if code in grades:
                    continue
                try:
                    summary = json.loads(raw)
                    grade = summary.get("fundamental_grade")
                    if "fundamental_grade" not in summary:
                        match = re.search(r"综合评级[：:]\s*([SABCDE])(?=\s|级|$|[。，；（(])", summary.get("brief", ""))
                        grade = match[1] if match else None
                    grades[code] = grade if grade in tuple("SABCDE") else None
                except (TypeError, ValueError, AttributeError):
                    grades[code] = None
    except sqlite3.Error:
        return {}
    return grades
