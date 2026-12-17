"""Concurrency regression checks; no network or model requests."""
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from Guling.data.research_archive import ResearchArchive
from Guling.services.research_batch import ResearchRunner


def test_state_remains_readable_during_manifest_write(tmp_path, monkeypatch):
    runner = ResearchRunner(ResearchArchive(tmp_path))
    writing, release, read = threading.Event(), threading.Event(), threading.Event()
    original = Path.write_text

    def slow_write(path, *args, **kwargs):
        if path == runner.manifest.with_suffix(".tmp"):
            writing.set()
            assert release.wait(5)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", slow_write)
    writer = threading.Thread(target=lambda: runner._update(message="saving", persist=True))
    writer.start()
    assert writing.wait(2)
    reader = threading.Thread(target=lambda: (runner.state(), read.set()))
    reader.start()
    try:
        assert read.wait(1), "UI must not wait for manifest disk I/O"
    finally:
        release.set()
        writer.join(5)
        reader.join(5)


def test_local_collection_has_separate_concurrency_limit(tmp_path):
    runner = ResearchRunner(ResearchArchive(tmp_path))
    lock = threading.Lock()
    ready, release = threading.Event(), threading.Event()
    active = maximum = 0

    def collector(snapshot, **kwargs):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
            if active == 4:
                ready.set()
        assert release.wait(5)
        with lock:
            active -= 1
        return snapshot

    with ThreadPoolExecutor(max_workers=20) as pool:
        jobs = [pool.submit(runner._collect, collector, {"id": i}, lambda _: None) for i in range(20)]
        try:
            assert ready.wait(2)
            assert maximum == 4
        finally:
            release.set()
        assert len([job.result() for job in jobs]) == 20
    assert maximum == 4
