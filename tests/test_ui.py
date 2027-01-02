import os
import shutil
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fake_scanner import FakeScanner
from lumen360.core import library as lib
from lumen360.core.config import Settings
from lumen360.core.library import Library
from lumen360.core.session import Session


@pytest.fixture(scope="module")
def app():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def pump(app, condition, timeout=60):
    end = time.time() + timeout
    while time.time() < end and not condition():
        app.processEvents()
        time.sleep(0.01)
    assert condition(), "timed out"


def test_window_against_fake_scanner(app, raw_dir, tmp_path, monkeypatch):
    from lumen360.ui.dialogs import ExportDialog
    from lumen360.ui.main_window import MainWindow
    monkeypatch.setenv("LUMEN360_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("LUMEN360_CONFIG", str(tmp_path / "config"))
    served = tmp_path / "scanner"
    served.mkdir()
    scan = Library(raw_dir).scan(14)
    for name in ([lib.sequence_proto(14)] + [lib.entry_proto(e.number) for e in scan.entries]
                 + [e.bin for e in scan.photos]):
        try:
            os.link(raw_dir / name, served / name)
        except OSError:
            shutil.copyfile(raw_dir / name, served / name)
    with FakeScanner(str(served)) as fake:
        settings = Settings(host="127.0.0.1", ftp_port=fake.ftp_port,
                            home=str(tmp_path / "home"))
        window = MainWindow(settings, Session(settings))
        window.show()
        try:
            pump(app, lambda: len(window.grid.scan_model.scans) == 1)
            assert "127.0.0.1" in window.source_label.text()
            assert not window.act_export.isEnabled()                  # nothing selected

            window.grid.selectAll()
            assert window.act_export.isEnabled() and window.act_download.isEnabled()
            window.do_preview()
            pump(app, lambda: window.session.preview_paths(scan).ready)
            pump(app, lambda: not any(j.active for j in window.session.queue.jobs))
            pump(app, lambda: window.detail.panorama.pixmap is not None, 5)
            assert window.grid.scan_model.thumbnail(window.grid.selected()[0]) is not None
            assert not window.grab().isNull()

            scans = window.grid.selected()
            export = ExportDialog(scans, settings.export, settings.export_dir, window)
            assert export.options().colour and export.out_dir() == settings.export_dir
        finally:
            window.session.close()


def test_window_without_scanner(app, tmp_path, monkeypatch):
    from lumen360.ui.main_window import MainWindow
    monkeypatch.setenv("LUMEN360_CACHE", str(tmp_path / "cache"))
    settings = Settings(candidates={}, home=str(tmp_path / "home"))
    window = MainWindow(settings, Session(settings))
    try:
        pump(app, lambda: window.source_label.text().startswith("Not connected"), 15)
        assert not window.act_download.isEnabled()
    finally:
        window.session.close()


def test_export_dialog_alignment_option(app, tmp_path):
    from types import SimpleNamespace
    from lumen360.core.config import ExportOptions
    from lumen360.ui.dialogs import ExportDialog
    scans = [SimpleNamespace(title="Scan 1", photos=[1], thermal_frames=[])]
    dialog = ExportDialog(scans, ExportOptions(), tmp_path)
    assert not dialog.alignment.isChecked() and not dialog.options().fix_alignment
    dialog.alignment.setChecked(True)
    assert dialog.options() == ExportOptions(fix_alignment=True)
    # remembered for the next export
    assert ExportDialog(scans, dialog.options(), tmp_path).alignment.isChecked()


def test_warnings_stay_visible_after_a_job(app):
    from lumen360.core import jobs as J
    from lumen360.ui.jobs_panel import JobsPanel
    queue = J.JobQueue()
    try:
        panel = JobsPanel(queue)
        job = J.Job("Export 1", run=None, id=1, state=J.RUNNING, message="warning: halves differ")
        job.warnings.append("halves differ")
        panel.on_job(job)
        job.update(message="writing")
        job.state = J.DONE
        panel.on_job(job)
        assert panel.table.item(0, 2).text() == "done – Halves differ"
        assert panel.table.item(0, 2).toolTip() == "Halves differ"
        one_line = panel.table.rowHeight(0)
        job.warnings[0] = "a long explanation of what is wrong and what to do about it " * 8
        panel.on_job(job)
        assert panel.table.rowHeight(0) > one_line          # not cut off
        plain = J.Job("Export 2", run=None, id=2, state=J.DONE)
        panel.on_job(plain)
        assert panel.table.item(1, 2).text() == "done" and not panel.table.item(1, 2).toolTip()
    finally:
        queue.stop()
