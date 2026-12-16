import io
import json
import threading
from types import SimpleNamespace

import pytest

from Lushan.data import other_config


def _fake_gpus():
    return [
        {"index": 0, "name": "RTX 5070 Ti", "total_gb": 15.9,
         "uuid": "GPU-aaaa", "device": "cuda:0"},
        {"index": 1, "name": "RTX 3070 Ti", "total_gb": 8.0,
         "uuid": "GPU-bbbb", "device": "cuda:1"},
    ]


def test_gpu_choice_persist_and_resolve(monkeypatch, tmp_path):
    monkeypatch.setattr(other_config, "OTHER_CONFIG_FILE",
                        tmp_path / "other_config.json")
    monkeypatch.setattr(other_config, "list_gpus", _fake_gpus)
    assert other_config.gpu_choice() == other_config.GPU_AUTO
    assert other_config.resolve_inference_device() is None
    assert other_config.subprocess_gpu_env() == {}

    other_config.set_gpu_choice("GPU-bbbb")
    assert other_config.gpu_choice() == "GPU-bbbb"
    assert other_config.resolve_inference_device() == "cuda:1"
    assert other_config.subprocess_gpu_env() == {
        "CUDA_VISIBLE_DEVICES": "GPU-bbbb"}
    assert other_config.resolve_inference_device("bbbb") == "cuda:1"

    # 不存在的卡 → 回退 auto（None / 空 env）
    assert other_config.resolve_inference_device("GPU-dead") is None
    assert other_config.subprocess_gpu_env("GPU-dead") == {}

    other_config.set_gpu_choice(other_config.GPU_AUTO)
    assert json.loads((tmp_path / "other_config.json").read_text())["gpu"] == "auto"


def test_gpu_options_contains_auto_and_all_gpus(monkeypatch):
    monkeypatch.setattr(other_config, "list_gpus", _fake_gpus)
    opts = other_config.gpu_options()
    assert [o["value"] for o in opts] == [
        other_config.GPU_AUTO, "GPU-aaaa", "GPU-bbbb"]
    assert "默认" in opts[0]["label"] and "RTX 5070 Ti" in opts[0]["label"]


def test_machine_set_device_resets_inference_and_predictors(monkeypatch):
    from Lushan.pipelines import predict as lp
    m = lp.MachineAssistant.__new__(lp.MachineAssistant)
    m.device = "cuda:0"
    m._inference_config = object()
    m._predictors = {("x", "cuda:0", "scanned"): object()}
    monkeypatch.setattr(lp, "pick_device",
                        lambda d=None: d if d and d != "auto" else "cuda:1")
    monkeypatch.setattr(lp, "release_gpu_cache", lambda: None)
    assert m.set_device("cuda:1") == "cuda:1"
    assert m.device == "cuda:1"
    assert m._inference_config is None
    assert m._predictors == {}


def test_market_update_injects_gpu_env(monkeypatch, tmp_path):
    from Lushan.pipelines import data
    from AshareData.utils.exchanges_utils import a_open

    class Proc:
        def __init__(self):
            self.returncode = 0
            self.stdout = io.BytesIO(b"ok\n")
            self.pid = 123

        def wait(self, **kw):
            return 0

    calls = []

    def start(cmd, **kwargs):
        calls.append((cmd, kwargs))
        return Proc()

    monkeypatch.setattr(a_open, "get_target_trade_date",
                        lambda **kw: "20261215")
    monkeypatch.setattr(data, "subprocess_gpu_env",
                        lambda: {"CUDA_VISIBLE_DEVICES": "GPU-bbbb"})
    monkeypatch.setattr(data, "describe_choice", lambda: "RTX 3070 Ti（cuda:1）")
    monkeypatch.setattr(data.subprocess, "Popen", start)
    lines = []
    data.update_market_data(str(tmp_path), "python",
                            threading.Event(), lambda *a: lines.append(a),
                            c1430=True)
    assert len(calls) == 2
    assert all(kw["env"]["CUDA_VISIBLE_DEVICES"] == "GPU-bbbb"
               for _, kw in calls)
    assert any("GPU 指定" in a[0] for a in lines)


def test_other_config_blocked_while_tasks_running(monkeypatch):
    from Lushan.app.live import tab
    alerts = []
    monkeypatch.setattr(tab, "show_alert", lambda *a, **kw: alerts.append(a))
    fake = SimpleNamespace(_prediction_running=True,
                           _market_runner=SimpleNamespace(running=False),
                           app=SimpleNamespace(root=None))
    tab.LiveTab._open_other_config(fake)
    assert len(alerts) == 1
