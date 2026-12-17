import io
import os
import sys
from types import SimpleNamespace
import threading
import time

import pytest

from Guling.pipelines import data


class Process:
    def __init__(self, returncode=0):
        self.returncode = returncode
        self.stdout = io.BytesIO(b'updating\n')
        self.pid = 12345
        self.waited = False

    def wait(self, **kwargs):
        self.waited = True
        return self.returncode


def test_intraday_pipeline_pins_date_across_close(monkeypatch):
    from AshareData.utils.exchanges_utils import a_open
    monkeypatch.setattr(a_open, 'get_target_trade_date', lambda **kwargs: '20261215')
    calls, processes = [], []

    def start(cmd, **kwargs):
        calls.append((cmd, kwargs))
        proc = Process()
        processes.append(proc)
        return proc

    monkeypatch.setattr(data.subprocess, 'Popen', start)
    data.update_market_data('/project', 'python', threading.Event(), lambda *a: None, c1430=True)
    assert len(calls) == 2
    assert calls[1][0][-2:] == ['--today', '20261215']
    assert all(p.stdout.closed and p.waited for p in processes)


def test_failure_does_not_continue_or_report_success(monkeypatch):
    procs = []

    def start(*args, **kwargs):
        proc = Process(2)
        procs.append(proc)
        return proc

    monkeypatch.setattr(data.subprocess, 'Popen', start)
    with pytest.raises(RuntimeError, match='行情更新失败'):
        data.update_market_data('/project', 'python', threading.Event(), lambda *a: None, c1430=True)
    assert len(procs) == 1
    assert procs[0].stdout.closed


def test_missing_script_is_failure(tmp_path):
    with pytest.raises(FileNotFoundError):
        data.update_market_data(str(tmp_path), 'python', threading.Event(), lambda *a: None)


def test_cancellation_stops_workers_and_closes_stdout(monkeypatch):
    event = threading.Event()
    proc = Process()
    stopped = []

    def start(*args, **kwargs):
        event.set()
        return proc

    monkeypatch.setattr(data.subprocess, 'Popen', start)
    monkeypatch.setattr(data.os, 'killpg', lambda pid, sig: stopped.append(pid))
    data.update_market_data('/project', 'python', event, lambda *a: None, c1430=True)
    assert stopped == [proc.pid, proc.pid]
    assert proc.waited and proc.stdout.closed


@pytest.mark.skipif(os.name != 'posix', reason='POSIX process-group cancellation')
def test_real_cancellation_stops_descendant_writes(tmp_path):
    script = tmp_path / 'AshareData/datautils/kline_scripts/m15/update_m15.py'
    script.parent.mkdir(parents=True)
    heartbeat = tmp_path / 'heartbeat.txt'
    child = tmp_path / 'worker.py'
    child.write_text(
        'from pathlib import Path\nimport time\n'
        f'p = Path({str(heartbeat)!r})\n'
        'while True:\n'
        '    p.write_text(str(time.time_ns()))\n'
        '    print("heartbeat", flush=True)\n'
        '    time.sleep(.02)\n')
    script.write_text('import subprocess, sys, time\n'
                      f'subprocess.Popen([sys.executable, "-u", {str(child)!r}])\n'
                      'time.sleep(30)\n')
    event = threading.Event()

    def output(text, tag=''):
        if text == 'heartbeat':
            event.set()

    start = time.monotonic()
    data.update_market_data(str(tmp_path), sys.executable, event, output, c1430=True)
    assert time.monotonic() - start < 10
    last = heartbeat.read_text()
    time.sleep(.15)
    assert heartbeat.read_text() == last


@pytest.mark.parametrize('market_running,prediction_running', [(True, False), (False, True)])
def test_ui_blocks_market_and_prediction_from_running_together(monkeypatch, market_running, prediction_running):
    from Guling.app.live import predict
    alerts = []
    monkeypatch.setattr(predict, 'show_alert', lambda *a, **kw: alerts.append(a))
    fake = SimpleNamespace(_prediction_running=prediction_running,
                           _market_runner=SimpleNamespace(running=market_running),
                           app=SimpleNamespace(root=None))
    if market_running:
        predict.LivePredictMixin._on_update_clicked(fake)
    else:
        predict.LivePredictMixin._on_update_market_data_clicked(fake)
    assert len(alerts) == 1


def test_save_failure_is_not_reported_as_success(monkeypatch):
    from Guling.app.live import predict
    messages = []
    monkeypatch.setattr(predict, 'show_alert', lambda *a, **kw: messages.append(str(a)))

    def fail(*a, **kw):
        raise OSError('disk full')

    fake = SimpleNamespace(
        _record_key=lambda model: model,
        store=SimpleNamespace(stock_count=lambda key: 0, update_model=fail),
        _prediction_job=SimpleNamespace(prediction=lambda message, tag: messages.append(message),
                                        finish=messages.append),
        status_var=SimpleNamespace(set=messages.append), app=SimpleNamespace(root=None))
    predict.LivePredictMixin._on_update_done(fake, 'model', '2026-12-15', {}, 60)
    assert any('保存失败' in message for message in messages)
    assert not any('[OK]' in message for message in messages)


def test_snapshot_publication_waits_for_all_features_and_allows_retry(monkeypatch, tmp_path):
    import json
    from datetime import datetime
    import numpy as np
    from AshareData.datautils.dataloaders.feature_build import update_c1430 as u, vp15_rank
    from Guling.pipelines import live_dates

    monkeypatch.setattr(u, 'ROOT', str(tmp_path))
    monkeypatch.setattr(live_dates, 'get_trade_date_list', lambda: ['20261211', '20261214', '20261215'])
    root = tmp_path / 'market_c1430'
    root.mkdir()
    np.save(root / 'keys.npy', np.array([0, 100000], dtype=np.int64))
    np.save(root / 'vals.npy', np.ones((2, 1), dtype=np.float32))
    target = lambda: live_dates.get_live_prediction_target(
        '2026-12-11', loader_root=str(tmp_path), now=datetime(2026, 12, 15, 15))

    def partial(*a, **kw):
        np.save(root / 'keys.npy', np.array([0, 100000, 200000], dtype=np.int64))
        np.save(root / 'vals.npy', np.ones((3, 1), dtype=np.float32))
        assert target() == ('2026-12-14', True)

    def fail(**kw):
        raise RuntimeError('vp15 failed')

    monkeypatch.setattr(u, 'update_today', partial)
    monkeypatch.setattr(vp15_rank, 'build', fail)
    with pytest.raises(RuntimeError, match='vp15 failed'):
        u.run_today_update('20261215')
    assert json.loads((tmp_path / 'c1430_status.json').read_text())['state'] == 'failed'
    assert target() == ('2026-12-14', True)
    monkeypatch.setattr(vp15_rank, 'build', lambda **kw: None)
    u.run_today_update('20261215')
    assert target() == ('2026-12-15', True)
