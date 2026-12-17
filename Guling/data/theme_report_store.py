"""单份压缩档案包含正文、可导出的 Markdown 和完整证据，兼容历史 JSON。"""
from datetime import datetime
import gzip
import json
import os
from pathlib import Path
import uuid
import zlib

from Guling.data.theme_report import ROOT, snapshot_key


def read_report(path):
    path = Path(path)
    if path.suffix == ".json" and not path.exists():
        path = path.with_suffix(".json.gz")
    try:
        with (gzip.open if path.suffix == ".gz" else open)(path, "rt", encoding="utf-8") as source:
            report = json.load(source)
    except (EOFError, zlib.error) as exc:
        raise ValueError("压缩报告不完整") from exc
    if not isinstance(report, dict):
        raise ValueError("报告结构无效")
    report["archive_path"] = str(path)
    return report


class ThemeReportStore:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else ROOT / "Guling" / ".user_data" / "theme_reports"

    def latest(self, snapshot):
        key = snapshot_key(snapshot)
        folder = self.root / key
        for path in sorted([*folder.glob("*.json"), *folder.glob("*.json.gz")], reverse=True):
            try:
                report = read_report(path)
                if report.get("snapshot_key") == key and report.get("markdown"):
                    return report
            except (OSError, ValueError):
                continue
        return None

    def save(self, snapshot, report):
        key = snapshot_key(snapshot)
        folder = self.root / key
        folder.mkdir(parents=True, exist_ok=True)
        stem = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-" + uuid.uuid4().hex
        path = folder / f"{stem}.json.gz"
        report = dict(report, snapshot_key=key, archive_path=str(path))
        raw = json.dumps(report, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
        temp = path.with_suffix(".tmp")
        try:
            temp.write_bytes(gzip.compress(raw, compresslevel=4))
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)
        return report
