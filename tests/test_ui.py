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


# -- overview, joining and tasks; no scan data needed
@pytest.fixture
def house(tmp_path, monkeypatch):
    """A library with scans of two scanners, and its settings."""
    import json
    from pathlib import Path
    monkeypatch.setenv("LUMEN360_CACHE", str(tmp_path / "cache"))
    monkeypatch.setenv("LUMEN360_CONFIG", str(tmp_path / "config"))

    def read(path, *_):
        return json.loads(Path(path).read_text())
    monkeypatch.setattr(lib._parse, "parse_dataentry_proto", read)
    monkeypatch.setattr(lib._parse, "parse_datasequence_proto", read)
    settings = Settings(candidates={}, home=str(tmp_path / "home"))
    for serial, count in (("111", 3), ("222", 2)):
        folder = settings.library_dir / serial
        folder.mkdir(parents=True)
        for k in range(1, count + 1):
            when = 1_790_000_000 + 1000 * k + int(serial)
            (folder / f"datasequence_{k}.proto").write_text(json.dumps(
                {"device": {"serial": serial}, "setup": f"Room {serial}-{k}"}))
            (folder / f"dataentry_{k}.proto").write_text(json.dumps(
                {"sequence": k, "timestamp": when, "kind": "scan", "size": 3, "scan": {"rows": 5}}))
            (folder / f"dataentry_{k}.bin").write_bytes(b"abc")
    return settings


@pytest.fixture
def window(app, house):
    from lumen360.ui.main_window import MainWindow
    window = MainWindow(house, Session(house), auto_connect=False)
    window.show_scans()
    yield window
    window.timer.stop()
    window.session.close()


def test_overview_filters_and_keeps_the_selection(window, house):
    from lumen360.ui.main_window import MainWindow
    browser, model = window.browser, window.grid.scan_model
    assert [s.key for s in model.scans][:2] == [("111", 3), ("222", 2)]
    assert browser.count.text() == "5 scans" and not browser.scanner.isHidden()
    window.grid.setCurrentIndex(model.index(1))
    browser.scanner.setCurrentIndex(browser.scanner.findData("222"))
    assert [s.key for s in model.scans] == [("222", 2), ("222", 1)]
    assert browser.count.text() == "2 of 5"
    assert [s.key for s in window.grid.selected()] == [("222", 2)]
    browser.search.setText("222-1")
    assert [s.key for s in model.scans] == [("222", 1)] and window.grid.selected() == []
    browser.search.clear()
    browser.scanner.setCurrentIndex(0)
    browser.order.setCurrentText(lib.OLDEST)
    assert model.scans[0].key == ("111", 1)
    browser.show_only.setCurrentText("Exported")
    assert model.scans == [] and not window.grab().isNull()
    assert Settings.load().order == lib.OLDEST                   # remembered
    again = MainWindow(Settings.load(), auto_connect=False)
    assert again.browser.order.currentText() == lib.OLDEST
    again.session.close()


def test_one_scanner_needs_no_choice(window, house):
    import shutil as sh
    sh.rmtree(house.library_dir / "222")
    window.show_scans()
    assert window.browser.scanner.isHidden() and window.grid.scan_model.scanners == 1


def test_join_and_panorama_windows(window, house, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from lumen360.ui.dialogs import JoinDialog, PanoramaDialog, file_name
    window.grid.setCurrentIndex(window.grid.scan_model.index(0))
    assert not window.act_join.isEnabled()                       # one scan is not enough
    window.grid.selectAll()
    assert window.act_join.isEnabled() and not window.act_panorama.isEnabled()   # no photos
    scans = window.grid.selected()
    dialog = JoinDialog(scans, house.export_dir)
    assert dialog.out_path().parent == house.export_dir and dialog.out_path().suffix == ".e57"
    dialog.name.setText("My house: 1/2.e57")
    assert dialog.out_path().name == "My house- 1-2.e57" and not dialog.partial.isChecked()
    assert file_name(" ../x ") == "-x" and file_name("..") == ""
    answers, asked = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes], []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a: asked.append(a[2]) or answers.pop(0))
    house.export_dir.mkdir(parents=True)
    dialog.out_path().write_bytes(b"x")
    dialog.accept()
    assert dialog.result() == 0 and "exists already" in asked[0]
    dialog.accept()
    assert dialog.result() == 1
    pictures = PanoramaDialog(scans, 4096, house.export_dir)
    assert pictures.picture_width() == 4096
    assert pictures.out_path(scans[0]).name == "blk360_111_seq003_panorama.jpg"
    pictures.kind.setCurrentIndex(1)
    assert pictures.out_path(scans[0]).suffix == ".png"


def test_join_starts_from_the_window(app, window, house, monkeypatch):
    from lumen360.ui import main_window
    from lumen360.ui.dialogs import JoinDialog
    monkeypatch.setattr(JoinDialog, "exec", lambda self: 1)
    asked = []
    monkeypatch.setattr(window.session, "join", lambda *args: asked.append(args))
    window.grid.selectAll()
    window.act_join.trigger()
    scans, path, partial = asked[0]
    assert len(scans) == 5 and path.parent == house.export_dir and partial is False
    opened = []
    monkeypatch.setattr(window, "_launch_viewer", opened.append)
    monkeypatch.setattr(main_window.QDesktopServices, "openUrl", lambda url: opened.append(url))
    window.jobs.open_requested.emit("/x/model.e57")
    window.jobs.open_requested.emit("/x/p.jpg")
    assert opened[0] == "/x/model.e57" and opened[1].toLocalFile() == "/x/p.jpg"


def test_finished_tasks_open_what_they_made(app, tmp_path):
    from lumen360.core import jobs as J
    from lumen360.ui.jobs_panel import JobsPanel
    made = tmp_path / "a.e57"
    made.write_bytes(b"x")
    queue = J.JobQueue()
    try:
        panel, opened = JobsPanel(queue), []
        panel.open_requested.connect(opened.append)
        for k, result in enumerate(([str(made)], [], None, [str(tmp_path / "gone.e57")])):
            panel.on_job(J.Job("Export", run=None, id=k, state=J.DONE, result=result))
        buttons = [panel.table.cellWidget(k, 3) for k in range(4)]
        assert [b.isEnabled() for b in buttons] == [True, False, False, False]
        assert buttons[0].text() == "Open"
        buttons[0].click()
        assert opened == [str(made)]
    finally:
        queue.stop()


def test_waiting_tasks_are_shown(window, house):
    import json
    (house.library_dir / "111" / "dataentry_1.bin").unlink()
    window.session.waiting = [{"kind": "download", "photos": True,
                               "scans": [[str(house.library_dir / "111"), 1]]}]
    window._resume()
    assert window.waiting_label.text().startswith("1 unfinished task will go on")
    assert json.loads((house.library_dir / "tasks.json").read_text())
    window._forget_waiting()
    assert not window.waiting_label.text() and not (house.library_dir / "tasks.json").exists()


def test_new_scans_show_up_without_refresh(app, window, monkeypatch):
    from lumen360.core.session import CHANGED, LOST, SAME
    found, shown = [CHANGED, SAME, LOST], []
    monkeypatch.setattr(window.session, "poll", lambda: found.pop(0))
    monkeypatch.setattr(window, "show_scans", lambda: shown.append(len(found)))
    for _ in range(3):
        window.look_for_changes()
        window.look_for_changes()                                # one look at a time
        pump(app, lambda: not window.looking, 5)
    assert shown == [2, 0] and "does not answer" in window.source_label.text()


def test_export_window_offers_the_panorama(app, tmp_path):
    from types import SimpleNamespace
    from lumen360.core.config import ExportOptions
    from lumen360.ui.dialogs import ExportDialog
    scans = [SimpleNamespace(title="Scan 1", photos=[1], thermal_frames=[])]
    dialog = ExportDialog(scans, ExportOptions(), tmp_path)
    assert not dialog.options().panorama
    dialog.panorama.setChecked(True)
    assert dialog.options() == ExportOptions(panorama=True)
    scans[0].photos = []
    assert not ExportDialog(scans, dialog.options(), tmp_path).options().panorama
