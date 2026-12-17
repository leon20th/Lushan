"""Run a market update with isolated logs and cooperative cancellation."""
import re
import threading


class TaskRunner:
    def __init__(self, center, root, status_var):
        self.center = center
        self.root = root
        self.status_var = status_var
        self.running = False

    def cancel(self):
        if self.running:
            self.job.cancel()

    def start(self, *, title, task_fn, on_done, on_error):
        if self.running:
            return
        self.running = True
        stop = threading.Event()
        job = self.job = self.center.start(title, stop.set)
        self.status_var.set(title + "…")
        errors = []
        completed = set()

        def write(text, tag=""):
            match = re.match(r"\[(\d+)/(\d+)\]", text) if tag == "header" else None
            fraction = None
            if match and int(match[2]) > 1:
                fraction = (int(match[1]) - 1) / int(match[2])
            # Parallel update_all steps finish out of order. Count unique results.
            result = re.match(r"\[(\d+)/(\d+)\] (?:完成|失败 rc=-?\d+)\s+用时", text)
            if result and int(result[2]):
                completed.add(result[1])
                fraction = len(completed) / int(result[2])
            job.write(text, tag, fraction=fraction)

        def worker():
            try:
                task_fn(stop, write)
            except Exception as exc:
                errors.append(str(exc))

        def poll():
            if thread.is_alive():
                self.root.after(150, poll)
                return
            try:
                if stop.is_set():
                    job.finish("已停止")
                    self.status_var.set("行情更新已停止")
                elif errors:
                    job.finish("失败", errors[0])
                    on_error(errors[0])
                else:
                    job.write("正在刷新行情数据")
                    on_done()
                    job.finish()
            except Exception as exc:
                job.finish("失败", str(exc))
                on_error(str(exc))
            finally:
                self.running = False

        thread = threading.Thread(target=worker, daemon=True, name="market-update")
        thread.start()
        self.root.after(150, poll)
