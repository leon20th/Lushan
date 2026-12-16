"""每个题材/模型快照单独存档；取消和失败不覆盖已有研报。"""
from datetime import datetime
from pathlib import Path
import json
import os
import uuid

from Lushan.data.theme_report import ROOT, snapshot_key


class ThemeReportStore:
    def __init__(self, root=None):
        self.root = Path(root) if root is not None else ROOT / "Lushan" / ".user_data" / "theme_reports"

    def latest(self, snapshot):
        folder = self.root / snapshot_key(snapshot)
        for path in sorted(folder.glob("*.json"), reverse=True):
            try:
                report = json.loads(path.read_text(encoding="utf-8"))
                if report.get("snapshot_key") == snapshot_key(snapshot) and report.get("markdown"):
                    return report
            except (OSError, ValueError):
                continue
        return None

    def save(self, snapshot, report):
        key = snapshot_key(snapshot)
        folder = self.root / key
        folder.mkdir(parents=True, exist_ok=True)
        stem = datetime.now().strftime("%Y%m%d-%H%M%S-%f") + "-" + uuid.uuid4().hex[:6]
        report = dict(report, snapshot_key=key, markdown_path=str(folder / f"{stem}.md"))
        # JSON 是提交标志，最后原子替换；旧版本始终保留。
        for suffix, text in (("md", report["markdown"]), ("json", json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))):
            path = folder / f"{stem}.{suffix}"
            temp = path.with_suffix(f".{suffix}.tmp")
            try:
                temp.write_text(text, encoding="utf-8")
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
        return report
