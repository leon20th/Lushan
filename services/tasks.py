"""App-scoped task history. Workers never touch the Tk event loop."""
from collections import deque
from datetime import datetime
import re
import threading
import time


class Task:
    def __init__(self, title, cancel=None):
        self.title = title
        self.started = datetime.now().strftime("%H:%M:%S")
        self.start_time = time.monotonic()
        self.end_time = None
        self.status = "运行中"
        self.message = ""
        self.fraction = None
        self._cancel = cancel
        self._lock = threading.RLock()
        self._lines = deque(maxlen=2500)
        self._serial = 0
        self.write("开始执行 " + title)

    def write(self, text, tag="", *, fraction=None):
        text = str(text).split("\r")[-1].strip()
        if not text:
            return
        with self._lock:
            if self.end_time is not None:
                return
            if fraction is not None:
                self.fraction = max(0., min(1., fraction))
            if text == self.message:
                return
            self.message = text
            self._serial += 1
            self._lines.append((self._serial, datetime.now().strftime("%H:%M:%S"), text[:4096], tag))

    def prediction(self, text, tag=""):
        match = re.search(r"(?<!\d)(\d+)\s*/\s*(\d+)", text)
        fraction = int(match[1]) / int(match[2]) if match and int(match[2]) else None
        self.write(text, tag, fraction=fraction)

    def cancel(self):
        with self._lock:
            if self.end_time is not None or not self._cancel:
                return
            callback, self._cancel = self._cancel, None
            self.status = "停止中"
            self.write("已请求停止，等待当前步骤结束")
        callback()

    def finish(self, status="已完成", message=""):
        with self._lock:
            if self.end_time is not None:
                return
            if message or status != "失败":
                self.write(message or status, "ok" if status == "已完成" else "fail")
            if status == "已完成":
                self.fraction = 1.
            self.status = status
            self.end_time = time.monotonic()
            self._cancel = None

    def snapshot(self):
        with self._lock:
            return (self.status, self.message, self.fraction, bool(self._cancel),
                    int((self.end_time or time.monotonic()) - self.start_time))

    def lines(self, after=0):
        with self._lock:
            if after == self._serial:
                return []
            return [line for line in self._lines if line[0] > after]


class TaskCenter:
    def __init__(self):
        self._tasks = []
        self._lock = threading.Lock()
        self.window = None

    def start(self, title, cancel=None):
        task = Task(title, cancel)
        with self._lock:
            self._tasks = [task] + [t for i, t in enumerate(self._tasks)
                                    if i < 39 or t.end_time is None]
        return task

    def tasks(self):
        with self._lock:
            return sorted(self._tasks, key=lambda t: t.end_time is not None)

    def show(self, root):
        from Lushan.ui.task_center import TaskWindow
        if self.window is None or not self.window.winfo_exists():
            self.window = TaskWindow(root, self)
        self.window.deiconify()
        self.window.lift()
        self.window.focus_set()


def tasks_for(app):
    if not hasattr(app, "_task_center"):
        app._task_center = TaskCenter()
    return app._task_center
