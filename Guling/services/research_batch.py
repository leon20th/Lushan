"""可续跑的研报队列；有界并行请求，每份成功结果立即存档。"""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import math
from pathlib import Path
from datetime import datetime
import json
import os
import threading
import time

from Guling.data.research_archive import ResearchArchive
from Guling.data.research_data import research_evidence
from Guling.data.theme_report import CN_TZ, ReportCancelled, check_cancel
from Guling.services.deepseek_report import ReportAPIError, api_key, generate_report, report_markdown
from Guling.services.fundamental_rules import generate_rule_report


class ResearchRunner:
    def __init__(self, archive=None, center=None):
        self.center = center
        self.job = None
        self.archive = archive or ResearchArchive()
        self._lock = threading.RLock()
        self._fundamental_locks = {}
        self._collect_slots = threading.BoundedSemaphore(4)
        self._persist_lock = threading.Lock()
        self._last_publish = 0.0
        self.cancel_event = threading.Event()
        self._thread = None
        self._state = {"running": False, "message": "尚未启动研报任务", "items": [], "completed": 0, "failed": 0, "skipped": 0}
        self.manifest = self.archive.root / "batch_status.json"
        try:
            self._state.update(json.loads(self.manifest.read_text(encoding="utf-8")))
            if self._state.get("running"):
                self._state.update(running=False, message="上次任务已中断；点击一键补齐可继续，成功报告已保存。")
                for item in self._state.get("items", []):
                    if item["status"] == "running":
                        item["status"] = "pending"
        except (OSError, ValueError):
            pass

    def state(self, *, summary=False):
        with self._lock:
            if not summary:
                return deepcopy(self._state)
            # UI polling only needs failures, not copies of thousands of stock records.
            state = {k: v for k, v in self._state.items() if k != "items"}
            if state.get("failed"):
                state["items"] = [i for i in self._state["items"] if i["status"] == "failed"]
            return deepcopy(state)

    def _update(self, *, persist=False, **values):
        with self._lock:
            self._state.update(values)
            if self.job and "message" in values:
                total = len(self._state["items"])
                done = sum(self._state[k] for k in ("completed", "failed", "skipped"))
                self.job.write(values["message"], fraction=done / total if total else None)
        if persist:
            # Serialize writers, but never hold the UI/state lock during disk I/O.
            with self._persist_lock:
                with self._lock:
                    disk = deepcopy({k: v for k, v in self._state.items()
                                     if k not in ("partial", "active", "current")})
                    current = self._state.get("current")
                    disk["current"] = {k: v for k, v in current.items() if k != "partial"} if current else None
                temp = self.manifest.with_suffix(".tmp")
                temp.write_text(json.dumps(disk, ensure_ascii=False), encoding="utf-8")
                os.replace(temp, self.manifest)

    def _collect(self, collector, snapshot, progress):
        progress("等待本地资料处理…")
        while not self._collect_slots.acquire(timeout=0.2):
            check_cancel(self.cancel_event)
        try:
            check_cancel(self.cancel_event)
            return collector(snapshot, cancel=self.cancel_event, progress=progress)
        finally:
            self._collect_slots.release()

    def start(self, factory, *, label, force=False, only_missing=False, concurrency=500):
        concurrency = max(1, min(500, int(concurrency)))
        with self._lock:
            if self._state.get("running"):
                raise RuntimeError("研报任务正在运行，可等待完成或先停止当前队列。")
            self.cancel_event = threading.Event()
            self._state = {"running": True, "label": label, "message": "正在读取最新本地特征并准备队列…",
                           "started_at": datetime.now(CN_TZ).isoformat(timespec="seconds"), "items": [],
                           "completed": 0, "failed": 0, "skipped": 0, "partial": "", "current": None, "active": {}, "concurrency": concurrency}
        self._update(persist=True)
        self.job = self.center.start(label, self.cancel) if self.center else None
        if self.job:
            self.job.write(self._state["message"])

        def work():
            status = "已完成"
            key = ""
            try:
                requests = list(factory(self.cancel_event))
                key = api_key() if any(s["report_kind"] != "fundamental" for s in requests) else ""
                self.execute(requests, key=key, force=force, only_missing=only_missing, concurrency=concurrency)
                if self._state["message"].startswith("队列暂停"):
                    status = "已暂停"
                elif self._state["failed"]:
                    status = "部分失败" if self._state["completed"] or self._state["skipped"] else "失败"
            except ReportCancelled:
                status = "已停止"
                self._update(message="任务已停止，已完成报告保留；可再次点击一键补齐。")
            except Exception as exc:
                status = "失败"
                self._update(message=f"任务未完成：{(str(exc).replace(key, '[已隐藏]') if key else str(exc))}")
            finally:
                if self.job:
                    self.job.finish(status, self._state["message"])
                self._update(running=False, current=None, partial="", active={}, persist=True)

        self._thread = threading.Thread(target=work, daemon=True, name="lushan-research-batch")
        self._thread.start()

    def cancel(self):
        self.cancel_event.set()
        self._update(message="正在停止当前任务，已成功报告保留…")

    def ensure_fundamental(self, snapshot, *, key, collector, analyzer, progress, force=False, checked=None):
        from Guling.data.fundamental_research import check_fundamental, fundamental_snapshot
        from Guling.app.theme_pool.report_content import diagnostic_summary
        import uuid
        code = snapshot['stock_code']
        with self._lock:
            lock = self._fundamental_locks.setdefault(code, threading.Lock())
        with lock:
            check_cancel(self.cancel_event)
            now = datetime.now(CN_TZ)
            old, fingerprint, decision = checked or check_fundamental(self.archive, code, now)
            report, updated = old, False
            error = None
            try:
                if force or decision['needs_update']:
                    progress('更新基本面：' + ('手动重新生成' if force else '；'.join(decision['reasons'])))
                    fundamental = fundamental_snapshot(snapshot)
                    if checked is None:
                        evidence = self._collect(collector, fundamental, progress)
                    else:
                        # The market job already bounds its own IO pool.
                        evidence = collector(fundamental, cancel=self.cancel_event, progress=progress)
                    evidence['fundamental_baseline'] = fingerprint
                    evidence['fundamental_check'] = decision
                    report = generate_rule_report(evidence)
                    check_cancel(self.cancel_event)
                    report = self.archive.save(fundamental, report)
                    updated = True
                    decision.update(status='已更新', needs_update=False)
            except ReportCancelled:
                raise
            except Exception as exc:
                if isinstance(exc, ReportAPIError) and exc.status in (401, 402, 403, 429):
                    raise
                report = old
                error = (str(exc).replace(key, '[已隐藏]') if key else str(exc))
                decision.update(status='更新失败，使用旧资料' if old else '更新失败，无基本面报告', error=error)
            folder = self.archive.root / 'fundamental_checks'
            # 成功的检查不需要单独的历史副本，报告已包含完整检查依据。
            status_path = folder / f'{code}.json'
            if error:
                folder.mkdir(exist_ok=True)
                temp = folder / f'{code}-{uuid.uuid4().hex}.tmp'
                temp.write_text(json.dumps({k: decision.get(k) for k in ("error", "checked_at")},
                                           ensure_ascii=False), encoding='utf-8')
                os.replace(temp, status_path)
            else:
                status_path.unlink(missing_ok=True)
            reference = {'grade': diagnostic_summary((report or {}).get('body', ''))['grade'],
                         'generated_at': (report or {}).get('generated_at'), 'archive_path': (report or {}).get('archive_path'),
                         'body': (report or {}).get('body', ''), 'check': decision,
                         'engine': (report or {}).get('engine', 'legacy-model'),
                         'event_summary': (report or {}).get('evidence', {}).get('event_summary'),
                         'rule_result': (report or {}).get('rule_result')}
            if reference["engine"] == "rules" and reference["rule_result"]:
                # The full policy is for the human reader, not repeated model input.
                result = reference["rule_result"]
                reference["rule_result"] = {k: v for k, v in result.items() if k not in ("rating_policy", "categories")}
                reference["rule_result"]["categories"] = [
                    {k: v for k, v in category.items() if k not in ("materials", "factors")}
                    for category in result["categories"]]
                reference["body"] = reference["body"].split("## 完整评级规则与本次判定过程")[0]
            return report, reference, updated, error

    def _market_fundamentals(self, snapshots, items, force):
        """One market job. Only data fetching and independent writes use the IO pool."""
        from functools import partial
        from Guling.data.event_insights import annotate
        from Guling.data.fundamental_inputs import collect_rule_evidence, local_materials
        from Guling.data.fundamental_research import check_fundamental
        from Guling.data.theme_report import DATASET

        total = len(items)
        counts = dict(done=0, skipped=0, failed=0)
        last_save = time.monotonic()

        def publish(stage, persist=False):
            nonlocal last_save
            if persist or time.monotonic() - last_save >= 2:
                persist = True
                last_save = time.monotonic()
            self._update(completed=counts["done"], skipped=counts["skipped"], failed=counts["failed"],
                         message=f"规则基本面 · {stage} · {sum(counts.values())}/{total} 股 · "
                                 f"生成 {counts['done']} · 复用 {counts['skipped']} · 失败 {counts['failed']}",
                         persist=persist)

        def finish(i, status, **extra):
            with self._lock:
                items[i].update(status=status, **extra)
                counts[status] += 1
                if self.job and status == "failed":
                    self.job.write(f"{items[i]['title']} · {extra.get('error')}", "fail")

        def save(i, checked, collector):
            report, _, updated, error = self.ensure_fundamental(
                snapshots[i], key="", collector=collector, analyzer=None,
                progress=lambda _: None, force=force, checked=checked)
            if error:
                raise RuntimeError(error)
            return ("done" if updated else "skipped"), report["archive_path"]

        try:
            with ThreadPoolExecutor(max_workers=8, thread_name_prefix="fundamental-io") as pool:
                for start in range(0, total, 64):
                    publish("汇总公告与新闻")
                    batch, rows = [], []
                    now = datetime.now(CN_TZ)
                    for i in range(start, min(start + 64, total)):
                        check_cancel(self.cancel_event)
                        snapshot = snapshots[i]
                        try:
                            if snapshot.get("prepare_error"):
                                raise ValueError(snapshot["prepare_error"])
                            checked = check_fundamental(self.archive, snapshot["stock_code"], now)
                            local = None
                            if force or checked[2]["needs_update"]:
                                local = local_materials(snapshot, DATASET, now.date(),
                                                        self.cancel_event, lambda _: None)
                                anns, _, news, _ = local
                                rows.extend(news)
                                rows.extend(a for a in anns if a.get("text"))
                            batch.append((i, checked, local))
                        except ReportCancelled:
                            raise
                        except Exception as exc:
                            finish(i, "failed", error=str(exc))
                    check_cancel(self.cancel_event)
                    publish(f"联合分析 {len(rows)} 条文本")
                    notes = []
                    engine = annotate(rows, notes, semantic=True) if rows else None
                    if rows and not engine:
                        engine = "unavailable"
                    pending = {}
                    for i, checked, local in batch:
                        if self.cancel_event.is_set():
                            break
                        if local:
                            local[3].extend(notes)
                        collector = partial(collect_rule_evidence, now=now, local=local, engine=engine)
                        pending[pool.submit(save, i, checked, collector)] = i
                    publish("读取本地财务数据、评分与存档")
                    while pending:
                        completed, _ = wait(pending, timeout=1, return_when=FIRST_COMPLETED)
                        for future in completed:
                            i = pending.pop(future)
                            try:
                                status, path = future.result()
                                finish(i, status, path=path)
                            except ReportCancelled:
                                self.cancel_event.set()
                            except Exception as exc:
                                finish(i, "failed", error=str(exc))
                        publish("读取本地财务数据、评分与存档")
                    check_cancel(self.cancel_event)
        finally:
            publish("已停止" if self.cancel_event.is_set() else "已处理", persist=True)

    def execute(self, snapshots, *, key, force=False, only_missing=False, concurrency=1,
                collector=research_evidence, analyzer=generate_report):
        """优先级派发、有界并发；进度按研究对象隔离，每份结果独立存档。"""
        concurrency = max(1, min(500, int(concurrency)))
        def priority(snapshot):
            values = [(s.get("leader") or {}).get("market_rank") for s in snapshot.get("leaders", [])]
            valid = [float(v) for v in values if isinstance(v, (int, float)) and math.isfinite(v)]
            return sum(sorted(valid)[:3]) / min(3, len(valid)) if valid else float("inf")
        snapshots = sorted(snapshots, key=priority)
        market = (len(snapshots) > 1 and collector is research_evidence and
                  all(s["report_kind"] == "fundamental" for s in snapshots))
        if market:
            snapshots = list({s.get("stock_code") or s["subject_id"]: s for s in snapshots}.values())
            concurrency = 1
        items = [{"subject": s["subject_id"], "kind": s["report_kind"], "title": s["title"],
                  "status": "pending", "error": "", "model_key": s["model_key"],
                  "report_date": s["report_date"]} for s in snapshots]
        self._update(items=items, completed=0, failed=0, skipped=0, active={},
                     concurrency=concurrency, current=None, partial="", persist=True)
        if market:
            return self._market_fundamentals(snapshots, items, force)
        paused = threading.Event()
        pause_reason = []

        def publish(force=False):
            with self._lock:
                now = time.monotonic()
                if not force and now - self._last_publish < 0.5:
                    return
                self._last_publish = now
                counts = {status: sum(i["status"] == status for i in items)
                          for status in ("done", "failed", "skipped", "running")}
                self._update(items=deepcopy(items), completed=counts["done"], failed=counts["failed"],
                             skipped=counts["skipped"], message=f"并发 {counts['running']}/{concurrency} · "
                             f"完成 {counts['done']} · 已有 {counts['skipped']} · 失败 {counts['failed']} / 共 {len(items)}")

        def run(index):
            snapshot, item = snapshots[index], items[index]
            subject = snapshot["subject_id"]
            current = {k: snapshot[k] for k in ("pool_key", "title", "report_date", "model_key")}
            current.update(subject=subject, kind=snapshot["report_kind"], partial="", message="准备资料…")
            with self._lock:
                item["status"] = "running"
                self._state["active"][subject] = current
                self._state.update(current=current, partial="")
                publish()
            def progress(message):
                with self._lock:
                    current["message"] = message
                    if self.job and len(items) <= 10:
                        self.job.write(f"{item['title']} · {message.replace(key, '[已隐藏]') if key else message}")
            def text(chunk):
                with self._lock:
                    current["partial"] += chunk
                    if self._state.get("current") is current:
                        self._state["partial"] = current["partial"]
            try:
                check_cancel(self.cancel_event)
                if snapshot.get("prepare_error"):
                    raise ValueError(snapshot["prepare_error"])
                reference = None
                if snapshot['report_kind'] in ('fundamental', 'opportunity'):
                    fundamental, reference, updated, error = self.ensure_fundamental(
                        snapshot, key=key, collector=collector, analyzer=analyzer, progress=progress,
                        force=force if snapshot['report_kind'] == 'fundamental' else False)
                    if snapshot['report_kind'] == 'fundamental':
                        if error:
                            raise RuntimeError(error)
                        item.update(status='done' if updated else 'skipped', path=fundamental['archive_path'])
                        return
                    available = self.archive.available_today(snapshot) if only_missing else None
                    previous_reference = (available or {}).get('evidence', {}).get('fundamental_reference', {})
                    previous_path = previous_reference.get('archive_path')
                    if not previous_path and previous_reference.get('markdown_path'):
                        previous_path = str(Path(previous_reference['markdown_path']).with_suffix('.json.gz'))
                    if available and not error and previous_path and previous_path == reference.get('archive_path'):
                        item.update(status='skipped')
                        return
                evidence = self._collect(collector, snapshot, progress)
                if reference is not None:
                    evidence['fundamental_reference'] = reference
                    if reference['check'].get('error'):
                        evidence['warnings'].append('基本面更新失败：' + reference['check']['error'])
                previous = self.archive.previous(snapshot)
                if previous:
                    evidence["previous_report"] = previous
                report = analyzer(evidence, key=key, cancel=self.cancel_event, on_text=text, progress=progress)
                check_cancel(self.cancel_event)
                report["markdown"] = report_markdown(report)
                report = self.archive.save(snapshot, report)
                with self._lock:
                    item.update(status="done", path=report["archive_path"])
            except ReportCancelled:
                with self._lock:
                    item["status"] = "pending"
                raise
            except Exception as exc:
                with self._lock:
                    item.update(status="failed", error=(str(exc).replace(key, "[已隐藏]") if key else str(exc)))
                    if isinstance(exc, ReportAPIError) and exc.status in (401, 402, 403, 429):
                        paused.set()
                        pause_reason.append(item["error"])
            finally:
                with self._lock:
                    if self.job and item["status"] in ("failed", "done"):
                        self.job.write(f"{item['title']} · {item.get('error') or '已存档'}")
                    self._state["active"].pop(subject, None)
                    if self._state.get("current") is current:
                        self._state.update(current=None, partial="")
                    publish()

        index, futures = 0, set()
        last_checkpoint = time.monotonic()
        with ThreadPoolExecutor(max_workers=concurrency, thread_name_prefix="research") as executor:
            while index < len(items) or futures:
                while (index < len(items) and len(futures) < concurrency
                       and not paused.is_set() and not self.cancel_event.is_set()):
                    snapshot = snapshots[index]
                    available = None
                    if snapshot["report_kind"] not in ("fundamental", "opportunity"):
                        available = self.archive.available_today(snapshot) if only_missing else (
                            None if force or snapshot.get("prepare_error") else self.archive.completed(snapshot))
                    if available:
                        with self._lock:
                            items[index]["status"] = "skipped"
                            publish()
                    else:
                        futures.add(executor.submit(run, index))
                    index += 1
                if not futures:
                    break
                finished, futures = wait(futures, timeout=1.0, return_when=FIRST_COMPLETED)
                publish()
                if time.monotonic() - last_checkpoint >= 2:
                    self._update(persist=True)
                    last_checkpoint = time.monotonic()
                for future in finished:
                    try:
                        future.result()
                    except ReportCancelled:
                        self.cancel_event.set()
        publish(force=True)
        self._update(current=None, partial="", active={})
        if self.cancel_event.is_set():
            self._update(message="队列已停止；已完成报告保留，剩余任务可补齐。", persist=True)
            raise ReportCancelled()
        if paused.is_set():
            self._update(message=f"队列暂停：{pause_reason[0]}。已派发任务已收尾，其余任务待补齐。", persist=True)
        else:
            state = self.state()
            self._update(message=f"本轮完成：新生成 {state['completed']}，复用 {state['skipped']}，失败 {state['failed']}。报告已逐份存档。", persist=True)


def runner_for(app):
    if not hasattr(app, "_research_runner"):
        from Guling.services.tasks import tasks_for
        app._research_runner = ResearchRunner(center=tasks_for(app))
    return app._research_runner
