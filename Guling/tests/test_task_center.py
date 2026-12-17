from types import SimpleNamespace
import threading
import time

from Guling.data.research_archive import ResearchArchive
from Guling.services.tasks import tasks_for
from Guling.services.research_batch import ResearchRunner
from Guling.ui.task_runner import TaskRunner


def test_logs_are_separate_and_stop_is_scoped():
    app = SimpleNamespace()
    center = tasks_for(app)
    stopped = []
    a = center.start("预测", lambda: stopped.append(1))
    b = tasks_for(app).start("行情")
    a.prediction("批次 12/20")
    assert a.snapshot()[2] == .6
    assert b.snapshot()[2] is None
    a.cancel()
    a.cancel()
    assert stopped == [1]
    a.finish("已停止")
    a.finish()
    assert a.snapshot()[0] == "已停止"
    assert center.tasks() == [b, a]
    for i in range(3000):
        b.write(str(i))
    assert len(b.lines()) == 2500
    assert b.lines(b.lines()[-1][0]) == []


def test_market_counts_finished_steps_and_waits_for_refresh():
    callbacks = []
    center = tasks_for(SimpleNamespace())
    runner = TaskRunner(center, SimpleNamespace(after=lambda ms, f: callbacks.append(f)),
                        SimpleNamespace(set=lambda _: None))
    def run(stop, write):
        write("[1/1] run.sh", "header")
        write("[5/6] 完成  用时 7s")
        write("[2/6] 完成  用时 8s")
        write("[5/6] 完成  用时 7s")
    def refresh():
        assert center.tasks()[0].snapshot()[2] == 2/6
        raise RuntimeError("刷新失败")
    errors = []
    runner.start(title="更新行情", task_fn=run, on_done=refresh, on_error=errors.append)
    while callbacks:
        time.sleep(.01)
        callbacks.pop(0)()
    assert errors == ["刷新失败"]
    assert center.tasks()[0].snapshot()[0] == "失败"
    assert not runner.running


def test_report_one_task_with_failure_and_cancellation(tmp_path):
    center = tasks_for(SimpleNamespace())
    runner = ResearchRunner(ResearchArchive(tmp_path), center=center)
    runner.start(lambda _: [dict(report_kind="fundamental", subject_id=c, stock_code=c,
                                 title=c, model_key="rules", report_date="2026-12-16",
                                 prepare_error="缺少数据") for c in ("600001", "600002")], label="基本面")
    runner._thread.join(5)
    job, = center.tasks()
    assert job.snapshot()[0] == "失败"
    assert any("600002" in line[2] for line in job.lines())
    def wait_for_cancel(stop):
        from Guling.data.theme_report import check_cancel
        stop.wait(3)
        check_cancel(stop)
    runner.start(wait_for_cancel, label="日报")
    second = center.tasks()[0]
    second.cancel()
    runner._thread.join(5)
    assert second.snapshot()[0] == "已停止"
    assert job.snapshot()[0] == "失败"


def test_quiet_market_child_can_be_stopped(tmp_path):
    import sys
    from Guling.pipelines import data
    script = tmp_path / "AshareData/datautils/kline_scripts/m15/update_m15.py"
    script.parent.mkdir(parents=True)
    script.write_text("import time; time.sleep(10)")
    stop = threading.Event()
    timer = threading.Timer(.4, stop.set)
    started = time.monotonic()
    timer.start()
    data.update_market_data(str(tmp_path), sys.executable, stop, lambda *args: None, c1430=True)
    assert time.monotonic() - started < 5
