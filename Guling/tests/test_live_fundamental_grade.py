from types import SimpleNamespace

from Guling.app.live import common
from Guling.data import research_archive


def test_grade_sort_and_refresh(monkeypatch):
    rows = [{"code": code} for code in ("sh.600001", "000002", "000003")]
    monkeypatch.setattr(common, "_base_rows", lambda *args: rows)
    grades = {"600001": "S", "000003": "A"}
    monkeypatch.setattr(research_archive, "fundamental_grades", lambda: grades)
    store = SimpleNamespace(has_model=lambda key: True)
    def read(reverse):
        result = common.build_live_rows(store, "test", None, sort_column="fundamental_grade", sort_reverse=reverse)
        return [r["fundamental_grade"] for r in result]
    assert read(True) == ["S", "A", "--"]
    grades["600001"] = "B"
    assert read(False) == ["B", "A", "--"]
