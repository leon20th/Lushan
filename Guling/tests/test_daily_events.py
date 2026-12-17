import json
from datetime import datetime

from AshareData.datautils.daily_events import build, lookup
from Guling.data.fundamental_risks import risk_fingerprint_events
from Guling.data.material_events import SIGNAL
from Guling.data.theme_report import load_news


def test_daily_index_matches_raw_and_invalidates(tmp_path):
    now = datetime(2026, 12, 16)
    today = now.date()
    folder = tmp_path / "scrap_data/news_cls"
    folder.mkdir(parents=True)
    path = folder / f"{today}.json"
    words = ["600001", "测试公司"]
    path.write_text(json.dumps([{"title": "测试公司600001被立案调查", "id": 1},
                                {"content": "项目进展", "subjects": ["测试公司"]}]))
    def read():
        return (load_news(tmp_path, [], words, today, [], priority=SIGNAL.search),
                risk_fingerprint_events(*words, now, tmp_path))
    calls = []
    def predict(rows, semantic):
        calls.append(len(rows))
    original = read()
    assert len(original[0]) == 2 and original[1]
    assert build(tmp_path, today, words, predict) == 1
    assert lookup(tmp_path, today, words) is not None
    assert lookup(tmp_path, today, ["未知"]) is None
    assert read() == original
    assert build(tmp_path, today, words, predict) == 0
    assert calls == [2]
    path.write_text("[]")
    assert lookup(tmp_path, today, words) is None
    assert read() == ([], [])
    assert build(tmp_path, today, words, predict) == 1
    assert read() == ([], [])
