from datetime import datetime
import json
from types import SimpleNamespace

import numpy as np
import pytest

from Guling.pipelines import live_dates


@pytest.fixture
def published(monkeypatch, tmp_path):
    monkeypatch.setattr(live_dates, 'get_trade_date_list',
                        lambda: ['20261210', '20261211', '20261214', '20261215', '20261216'])
    root = tmp_path / 'market_c1430'
    root.mkdir()

    def write(tdis):
        np.save(root / 'keys.npy', np.array(tdis, dtype=np.int64) * 100000)
        np.save(root / 'vals.npy', np.ones((len(tdis), 1), dtype=np.float32))

    return tmp_path, write


@pytest.mark.parametrize('hour,minute', [(14, 45), (15, 0), (17, 0)])
def test_published_today_snapshot_remains_available_after_close(published, hour, minute):
    root, write = published
    write([1, 2, 3])
    assert live_dates.get_live_prediction_target(
        '2026-12-11', loader_root=str(root), now=datetime(2026, 12, 15, hour, minute)
    ) == ('2026-12-15', True)


def test_full_daily_data_catches_up(published):
    root, write = published
    write([1, 2, 3])
    assert live_dates.get_live_prediction_target(
        '2026-12-15', loader_root=str(root), now=datetime(2026, 12, 15, 20)
    ) == ('2026-12-15', False)


def test_intraday_clock_does_not_invent_unpublished_data(published):
    root, write = published
    write([1, 2])
    assert live_dates.get_live_prediction_target(
        '2026-12-11', loader_root=str(root), now=datetime(2026, 12, 15, 14, 45)
    ) == ('2026-12-14', True)


def test_absent_snapshot_falls_back_to_completed_daily(published):
    root, _ = published
    assert live_dates.get_live_prediction_target('20261211', loader_root=str(root)) == (
        '2026-12-11', False)


@pytest.mark.parametrize('state', ['running', 'failed'])
def test_partial_publication_does_not_advance_default_date(published, state):
    root, write = published
    write([1, 2, 3])
    status = root / 'c1430_status.json'
    status.write_text(json.dumps({'state': state, 'date': '20261215'}))
    now = datetime(2026, 12, 15, 15)
    assert live_dates.get_live_prediction_target(
        '2026-12-11', loader_root=str(root), now=now) == ('2026-12-14', True)
    status.write_text(json.dumps({'state': 'ready', 'date': '20261215'}))
    assert live_dates.get_live_prediction_target(
        '2026-12-11', loader_root=str(root), now=now) == ('2026-12-15', True)


def test_future_snapshot_is_not_selected(published):
    root, write = published
    write([1, 2, 3, 4])
    assert live_dates.get_live_prediction_target(
        '2026-12-11', loader_root=str(root), now=datetime(2026, 12, 15, 17)
    ) == ('2026-12-15', True)


def test_new_publication_is_seen_without_restarting(published):
    root, write = published
    now = datetime(2026, 12, 15, 17)
    write([1, 2])
    assert live_dates.get_live_prediction_target(
        '2026-12-11', loader_root=str(root), now=now) == ('2026-12-14', True)
    write([1, 2, 3])
    assert live_dates.get_live_prediction_target(
        '2026-12-11', loader_root=str(root), now=now) == ('2026-12-15', True)


def test_dialog_defaults_to_next_unprocessed_day_and_available_snapshot(monkeypatch):
    from Guling.app.live import predict
    from Guling.data.live_config import LIVE_MODE_FLAT

    seen = {}
    monkeypatch.setattr(live_dates, 'get_live_prediction_target',
                        lambda date: ('2026-12-15', True))

    def dialog(root, title, message, **kwargs):
        seen.update(kwargs, message=message)
        return None

    monkeypatch.setattr(predict, 'ask_date_range', dialog)
    data = SimpleNamespace(
        reload_dataset_meta=lambda: seen.update(reloaded=True),
        get_dataset_meta=lambda: {'latest_date': '2026-12-11'},
        get_trade_date_list=lambda: ['20261211', '20261214', '20261215', '20261216'])
    fake = SimpleNamespace(
        _prediction_running=False, _market_runner=SimpleNamespace(running=False), _current_model_key='test',
        live_config=SimpleNamespace(profile=lambda key: {}), _model_source='基线',
        _live_mode=LIVE_MODE_FLAT, _record_key=lambda key: key, data=data,
        store=SimpleNamespace(dataset_latest_date=lambda key: '2026-12-14',
                              has_model=lambda key: True),
        app=SimpleNamespace(root=None))
    predict.LivePredictMixin._on_update_clicked(fake)
    assert seen['reloaded']
    assert seen['default_start'] == seen['default_end'] == '2026-12-15'
    assert '14:30 快照' in seen['message']
