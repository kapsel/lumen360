"""Glue between the headless core's threads and the Qt event loop."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal


class _Signals(QObject):
    done = Signal(object, object)          # result, error


class _Task(QRunnable):
    def __init__(self, fn: Callable[[], object]):
        super().__init__()
        self.fn = fn
        self.signals = _Signals()

    def run(self):
        try:
            result, error = self.fn(), None
        except Exception as err:           # shown to the user by the caller
            result, error = None, err
        try:
            self.signals.done.emit(result, error)
        except RuntimeError:
            pass                           # the window is gone


class Background(QObject):
    """Runs blocking calls off the user-interface thread and delivers the outcome on it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(4)
        self._alive: set[_Task] = set()

    def run(self, fn: Callable[[], object], on_done: Callable[[object], None] | None = None,
            on_error: Callable[[Exception], None] | None = None) -> None:
        task = _Task(fn)
        task.setAutoDelete(False)
        self._alive.add(task)

        def finish(result, error):
            self._alive.discard(task)
            if error is not None:
                if on_error:
                    on_error(error)
            elif on_done:
                on_done(result)

        task.signals.done.connect(self._deliver(finish))
        self.pool.start(task)

    def _deliver(self, finish):
        # A slot on a QObject living in the user-interface thread, so delivery is queued there.
        relay = _Relay(finish, self)
        return relay.call


class _Relay(QObject):
    def __init__(self, fn, parent):
        super().__init__(parent)
        self.fn = fn

    def call(self, result, error):
        try:
            self.fn(result, error)
        finally:
            self.deleteLater()


class JobSignals(QObject):
    """Forwards job-queue notifications (worker thread) as a Qt signal."""
    changed = Signal(object)

    def __init__(self, queue, parent=None):
        super().__init__(parent)
        queue.listeners.append(self._emit)

    def _emit(self, job):
        try:
            self.changed.emit(job)
        except RuntimeError:
            pass
