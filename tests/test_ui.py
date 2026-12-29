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
