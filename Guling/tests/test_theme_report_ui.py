"""任务跨题材/模型切换与失败恢复，不需要真实窗口或联网。"""
from copy import deepcopy
import queue
from types import SimpleNamespace

from Guling.app.theme_pool.report import ThemeReportMixin
from Guling.data.theme_report import snapshot_key
from Guling.data.theme_report_store import ThemeReportStore


class Widget:
    def __init__(self):
        self.options = {}

    def configure(self, **options):
        self.options.update(options)


class Harness(ThemeReportMixin):
    def __init__(self, tmp_path):
        self.snapshot = {"pool_key": "1", "pool_name": "电网", "model_key": "alpha::flat", "stocks": [{}], "focus_codes": ["600001"]}
        self._report_store = ThemeReportStore(tmp_path)
        self._report_cache = {}
        self._report_job = None
        self._report_context_key = None
        self._shown_report = None
        self.text = ""
        self.alive = True
        self.callbacks = []
        self.app = SimpleNamespace(root=SimpleNamespace(after=lambda delay, callback: self.callbacks.append(callback)))
        for name in ("generate", "cancel", "focus", "title", "copy", "export", "status"):
            setattr(self, "_report_" + name, Widget())

    def _report_widgets_alive(self):
        return self.alive

    def _report_snapshot(self):
        return self.snapshot

    def _set_report_text(self, text):
        self.text = text

    def _show_saved_report(self, report):
        self.text = report["markdown"]

    def _show_report_progress(self, text, status):
        self.text = text or status

    def job(self):
        self._report_job = {"key": snapshot_key(self.snapshot), "name": self.snapshot["pool_name"],
                            "events": queue.Queue(), "partial": "", "status": "生成中"}
        return self._report_job


def test_switch_pool_during_generation_never_displays_old_result_under_new_pool(tmp_path):
    h = Harness(tmp_path)
    old_snapshot = deepcopy(h.snapshot)
    job = h.job()
    h._refresh_report()
    h.snapshot = dict(h.snapshot, pool_key="2", pool_name="光伏")
    h._refresh_report()
    job["events"].put(("text", "电网报告片段"))
    h._poll_theme_report()
    assert "电网报告片段" not in h.text
    job["events"].put(("done", {"markdown": "电网完整报告", "generated_at": "2026-12-15"}))
    h._poll_theme_report()
    assert h._shown_report is None
    assert "电网完整报告" not in h.text
    assert h._report_generate.options["state"] == "normal"
    h.snapshot = old_snapshot
    h._refresh_report()
    assert h.text == "电网完整报告"


def test_model_switch_same_pool_keeps_report_context_isolated(tmp_path):
    h = Harness(tmp_path)
    job = h.job()
    h.snapshot = dict(h.snapshot, model_key="alpha::continuous")
    h._refresh_report()
    job["events"].put(("done", {"markdown": "空仓模型报告", "generated_at": "2026-12-15"}))
    h._poll_theme_report()
    assert h._shown_report is None
    assert "空仓模型报告" not in h.text


def test_failed_regeneration_restores_saved_report_and_controls(tmp_path):
    h = Harness(tmp_path)
    h._report_cache[snapshot_key(h.snapshot)] = {"markdown": "已保存报告", "generated_at": "2026-12-14"}
    job = h.job()
    h._refresh_report()
    job["events"].put(("text", "尚未完成"))
    job["events"].put(("error", "已取消"))
    h._poll_theme_report()
    assert h.text == "已保存报告"
    assert "已取消" in h._report_status.options["text"]
    assert h._report_generate.options["state"] == "normal"
    assert h._report_cancel.options["state"] == "disabled"


def test_detail_view_destroyed_widgets_do_not_lose_finished_report(tmp_path):
    h = Harness(tmp_path)
    job = h.job()
    h.alive = False
    job["events"].put(("done", {"markdown": "完整报告", "generated_at": "2026-12-15"}))
    h._poll_theme_report()
    assert h._report_job is None
    h.alive = True
    h._refresh_report()
    assert h.text == "完整报告"
