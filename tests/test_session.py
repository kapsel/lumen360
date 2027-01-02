import os
import shutil
import threading
import time

import pytest

from fake_scanner import FakeScanner
from lumen360.core import jobs as J
from lumen360.core import library as lib
from lumen360.core.config import ExportOptions, Settings
from lumen360.core.jobs import Job, JobQueue
from lumen360.core.library import Library
from lumen360.core.session import NotConnected, Session


def finish(queue, timeout=60):
    assert queue.wait_idle(timeout), "jobs did not finish"


# ---------------------------------------------------------------------------- queue
def test_queue_runs_in_order_and_reports():
    queue, seen, order = JobQueue(), [], []
    queue.listeners.append(lambda job: seen.append((job.id, job.state, job.progress)))

    def work(job):
        order.append(job.title)
        job.update(0.5, "half")
        return job.title.upper()

    a, b = queue.submit(Job("a", work)), queue.submit(Job("b", work))
    finish(queue)
    assert order == ["a", "b"] and (a.state, a.result, a.progress) == (J.DONE, "A", 1.0)
    assert (a.id, J.QUEUED, None) in seen and (b.id, J.RUNNING, 0.5) in seen


def test_queue_failure_and_cancel():
    queue = JobQueue()
    gate = threading.Event()

    def blocked(job):
        gate.wait(5)
        job.check_cancelled()

    def broken(job):
        raise RuntimeError("no luck")

    running, waiting, bad = (queue.submit(Job("r", blocked)), queue.submit(Job("w", blocked)),
                             queue.submit(Job("b", broken)))
    time.sleep(0.1)
    queue.cancel(waiting)
    queue.cancel(running)
    gate.set()
    finish(queue)
    assert (running.state, waiting.state) == (J.CANCELLED, J.CANCELLED)
    assert (bad.state, bad.error) == (J.FAILED, "no luck")
    queue.clear_finished()
    assert queue.jobs == []


# ---------------------------------------------------------------------------- session
@pytest.fixture
def world(raw_dir, tmp_path, monkeypatch):
    """A fake scanner holding sequence 14 (complete) and sequence 1 (metadata only)."""
    served = tmp_path / "scanner"
    served.mkdir()
    full = Library(raw_dir)
    for sequence, with_data in ((14, True), (1, False)):
        scan = full.scan(sequence)
        names = [lib.sequence_proto(sequence)] + [lib.entry_proto(e.number) for e in scan.entries]
        if with_data:
            names += [e.bin for e in scan.entries]
        for name in names:
            try:                                   # the FTP server refuses links out of its root
                os.link(raw_dir / name, served / name)
            except OSError:
                shutil.copyfile(raw_dir / name, served / name)
    monkeypatch.setenv("LUMEN360_CACHE", str(tmp_path / "cache"))
    with FakeScanner(str(served)) as scanner:
        settings = Settings(host="127.0.0.1", ftp_port=scanner.ftp_port,
                            home=str(tmp_path / "home"))
        session = Session(settings)
        yield session, scanner, served
        session.close()


def test_not_connected(tmp_path):
    session = Session(Settings(host="auto", candidates={}, home=str(tmp_path)))
    with pytest.raises(NotConnected, match="no scanner found"):
        session.connect()
    session.close()


def test_connect_list_preview_download(world):
    session, scanner, served = world
    assert session.connect().host == "127.0.0.1" and session.connected
    scans = {s.sequence: s for s in session.scans()}
    assert set(scans) == {1, 14} and scans[14].state == lib.ON_SCANNER

    job = session.make_preview(scans[14])
    finish(session.queue)
    assert job.state == J.DONE, job.error
    assert session.preview_paths(scans[14]).ready
    assert not session.library.path("dataentry_964.bin").exists()      # no scan data fetched

    job = session.download(scans[14], photos=False)
    finish(session.queue)
    assert job.state == J.DONE, job.error
    state = {s.sequence: s.state for s in session.scans()}
    assert state[14] == lib.DOWNLOADED


def test_missing_files_fail_the_job(world):
    session, scanner, served = world
    session.connect()
    one = next(s for s in session.scans() if s.sequence == 1)
    job = session.make_preview(one)                # photos listed in metadata, not on the scanner
    finish(session.queue)
    assert job.state == J.FAILED and "dataentry_" in job.error


def test_folder_source(raw_dir, tmp_path):
    session = Session(Settings(home=str(tmp_path)))
    session.open_folder(raw_dir)
    assert not session.connected and session.source == str(raw_dir)
    assert any(s.sequence == 14 and s.state == lib.DOWNLOADED for s in session.scans())
    session.close()


def test_export_keeps_the_converters_warnings(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from lumen360.core import session as S

    class Process:
        finished = True

        def __init__(self, *args):
            self.messages = [("log", "decoding"), ("log", "warning: halves differ"),
                             ("log", "writing"), ("done", ["a.e57"])]

        def start(self):
            return self

        def poll(self, timeout):
            return self.messages.pop(0)

    monkeypatch.setattr(S, "ExportProcess", Process)
    session = Session(Settings(home=str(tmp_path)))
    asked = []
    monkeypatch.setattr(session.library, "missing",
                        lambda scan, photos, remote=None: asked.append(photos) or [])
    monkeypatch.setattr(session, "_fetch", lambda *args, **kwargs: None)
    scan = SimpleNamespace(title="Scan 1", sequence=1, library=None, scanner="", key=("", 1))
    try:
        job = session.export(scan, ExportOptions(colour=False, fix_alignment=True), tmp_path)
        finish(session.queue, 20)
        assert job.state == J.DONE and job.warnings == ["halves differ"]
        session.export(scan, ExportOptions(colour=False), tmp_path)
        finish(session.queue, 20)
        assert asked == [True, False]       # the photos are needed to check the correction
    finally:
        session.close()


@pytest.mark.skipif(not os.environ.get("LUMEN360_SLOW"), reason="set LUMEN360_SLOW=1")
def test_export_downloads_then_converts(world):
    session, scanner, served = world
    session.connect()
    scan = next(s for s in session.scans() if s.sequence == 14)
    job = session.export(scan, ExportOptions(colour=True, thermal=False))
    finish(session.queue, 300)
    assert job.state == J.DONE, job.error
    assert [os.path.basename(f) for f in job.result] == [
        f"blk360_{scan.scanner}_seq014_scan964.e57"]
    assert next(s for s in session.scans() if s.sequence == 14).state == lib.EXPORTED
