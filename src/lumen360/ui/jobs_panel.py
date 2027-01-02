"""The work queue: what is running, what is waiting, what failed."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QHBoxLayout, QHeaderView, QProgressBar, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import jobs as J


def written_file(job: J.Job) -> str:
    """The file a finished task has made, if it has made one that is still there."""
    files = job.result if job.state == J.DONE and isinstance(job.result, list) else []
    return next((str(f) for f in files if Path(f).exists()), "")


class JobsPanel(QWidget):
    open_requested = Signal(str)           # a file that a task has written

    def __init__(self, queue: J.JobQueue, parent=None):
        super().__init__(parent)
        self.queue = queue
        self.rows: dict[int, int] = {}
        self.table = QTableWidget(0, 4, self)
        self.table.setHorizontalHeaderLabels(["Task", "Progress", "Status", ""])
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setColumnWidth(1, 180)
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        clear = QPushButton("Clear finished")
        clear.clicked.connect(self.clear_finished)
        bar = QHBoxLayout()
        bar.addStretch(1)
        bar.addWidget(clear)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.table)
        layout.addLayout(bar)

    def clear_finished(self):
        self.queue.clear_finished()
        self.table.setRowCount(0)
        self.rows.clear()
        for job in self.queue.jobs:
            self.on_job(job)

    def on_job(self, job: J.Job) -> None:
        row = self.rows.get(job.id)
        if row is None:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.rows[job.id] = row
            self.table.setItem(row, 0, QTableWidgetItem(job.title))
            bar = QProgressBar()
            bar.setTextVisible(False)
            self.table.setCellWidget(row, 1, bar)
            self.table.setItem(row, 2, QTableWidgetItem())
            cancel = QPushButton("Cancel")
            cancel.clicked.connect(lambda _=False, j=job: self._pressed(j))
            self.table.setCellWidget(row, 3, cancel)
            self.table.scrollToBottom()
        bar: QProgressBar = self.table.cellWidget(row, 1)
        if job.state == J.RUNNING and job.progress is None:
            bar.setRange(0, 0)
        else:
            bar.setRange(0, 1000)
            bar.setValue(int(1000 * (job.progress or 0)))
        notes = [note[:1].upper() + note[1:] for note in job.warnings]
        text = {J.QUEUED: "waiting", J.RUNNING: job.message or "running",
                J.DONE: " – ".join(["done", *notes]),
                J.CANCELLED: "cancelled", J.FAILED: "failed: " + job.error.splitlines()[0]
                if job.error else "failed"}[job.state]
        item = self.table.item(row, 2)
        item.setText(text)
        item.setToolTip(job.error if job.state == J.FAILED else "\n\n".join(notes))
        if job.state == J.FAILED:
            item.setForeground(Qt.GlobalColor.red)
        elif notes:
            item.setForeground(QColor(200, 120, 0))         # readable on light and dark
            if not job.active:
                self.table.resizeRowToContents(row)         # show all of it
        button = self.table.cellWidget(row, 3)
        if button is not None:
            made = written_file(job)
            button.setText("Open" if made else "Cancel")
            button.setEnabled(job.active or bool(made))

    def _pressed(self, job: J.Job) -> None:
        if job.active:
            self.queue.cancel(job)
        elif written_file(job):
            self.open_requested.emit(written_file(job))
