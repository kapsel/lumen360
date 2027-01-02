"""A queue of long-running work (downloads, previews, exports, deletions).

Jobs run one at a time on a worker thread: the scanner is a single slow link, and an export
needs most of the machine.  Listeners are called on that thread; a user interface forwards
them to its own.
"""
from __future__ import annotations

import itertools
import queue
import threading
import traceback
from dataclasses import dataclass, field
from typing import Callable

QUEUED, RUNNING, DONE, FAILED, CANCELLED = "queued", "running", "done", "failed", "cancelled"


class JobCancelled(Exception):
    pass


@dataclass
class Job:
    title: str
    run: Callable[["Job"], object] = field(repr=False)
    kind: str = ""
    scan: tuple[str, int] | None = None  # key of the scan it is about
    spec: dict | None = None             # how to do it again after a restart, see tasks.py
    id: int = 0
    state: str = QUEUED
    progress: float | None = None        # 0..1, or None when it cannot be measured
    message: str = ""
    error: str = ""
    warnings: list[str] = field(default_factory=list)   # kept when the job is done
    result: object = None
    cancel_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _notify: Callable[["Job"], None] = field(default=lambda job: None, repr=False)

    @property
    def active(self) -> bool:
        return self.state in (QUEUED, RUNNING)

    def update(self, progress: float | None = None, message: str | None = None) -> None:
        """Called by the job itself to report where it is."""
        if progress is not None:
            self.progress = max(0.0, min(1.0, progress))
        if message is not None:
            self.message = message
        self._notify(self)

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise JobCancelled()


class JobQueue:
    def __init__(self, cancelled_errors: tuple[type[BaseException], ...] = ()):
        self.jobs: list[Job] = []
        self.listeners: list[Callable[[Job], None]] = []
        self._cancelled_errors = (JobCancelled, *cancelled_errors)
        self._pending: queue.Queue[Job | None] = queue.Queue()
        self._ids = itertools.count(1)
        self._idle = threading.Event()
        self._idle.set()
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._work, daemon=True, name="lumen360-jobs")
        self._thread.start()

    def _emit(self, job: Job) -> None:
        for listener in list(self.listeners):
            listener(job)

    def submit(self, job: Job) -> Job:
        job.id = next(self._ids)
        job._notify = self._emit
        with self._lock:
            self.jobs.append(job)
            self._idle.clear()
        self._emit(job)
        self._pending.put(job)
        return job

    def cancel(self, job: Job) -> None:
        job.cancel_event.set()
        if job.state == QUEUED:
            job.state = CANCELLED
            self._emit(job)

    def clear_finished(self) -> None:
        with self._lock:
            self.jobs = [j for j in self.jobs if j.active]

    def wait_idle(self, timeout: float | None = None) -> bool:
        return self._idle.wait(timeout)

    def stop(self) -> None:
        for job in self.jobs:
            if job.active:
                self.cancel(job)
        self._pending.put(None)

    def _work(self) -> None:
        while True:
            job = self._pending.get()
            if job is None:
                return
            if job.state == QUEUED:
                job.state = RUNNING
                self._emit(job)
                try:
                    job.result = job.run(job)
                    job.state = DONE
                    job.progress = 1.0
                except self._cancelled_errors:
                    job.state = CANCELLED
                except Exception as err:
                    job.state = FAILED
                    job.error = str(err) or type(err).__name__
                    if not isinstance(err, (RuntimeError, OSError)):
                        job.error += "\n" + traceback.format_exc(limit=4)
                self._emit(job)
            with self._lock:
                if self._pending.empty() and not any(j.state == QUEUED for j in self.jobs):
                    self._idle.set()
