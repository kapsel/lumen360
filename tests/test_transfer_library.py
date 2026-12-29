import os
import shutil
import threading

import pytest

from fake_scanner import FakeScanner, free_port
from lumen360.core import library as lib
from lumen360.core.library import Library
from lumen360.core.transfer import Cancelled, ScannerFiles, TransferError

MODES = [False] + ([True] if shutil.which("curl") else [])


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "scanner"
    root.mkdir()
    (root / "a.bin").write_bytes(os.urandom(300_000))
    (root / "b.bin").write_bytes(b"small")
    (root / "empty.bin").write_bytes(b"")
    with FakeScanner(str(root)) as scanner:
        yield scanner, root, tmp_path / "local"


@pytest.mark.parametrize("curl", MODES)
def test_list_and_download(store, curl):
    scanner, root, local = store
    files = ScannerFiles("127.0.0.1", scanner.ftp_port, 5, use_curl=curl)
    assert sorted(files.listdir()) == ["a.bin", "b.bin", "empty.bin"]
    seen = []
    got = files.download(["a.bin", "b.bin", "empty.bin"], local,
                         lambda name, done, size: seen.append((name, done, size)))
    assert got == ["a.bin", "b.bin", "empty.bin"]
    for name in got:
        assert (local / name).read_bytes() == (root / name).read_bytes()
    assert ("a.bin", 300_000, 300_000) in seen or ("a.bin", 300_000, None) in seen
    assert not list(local.glob("*.part"))
    assert files.download(["a.bin"], local) == []            # already there


@pytest.mark.parametrize("curl", MODES)
def test_resume_from_part_file(store, curl):
    scanner, root, local = store
    local.mkdir()
    whole = (root / "a.bin").read_bytes()
    (local / "a.bin.part").write_bytes(whole[:123_456])
    seen = []
    ScannerFiles("127.0.0.1", scanner.ftp_port, 5, use_curl=curl).download(
        ["a.bin"], local, lambda name, done, size: seen.append(done), sizes={"a.bin": 300_000})
    assert (local / "a.bin").read_bytes() == whole
    assert min(seen) >= 123_456                               # did not start over


def test_cancel_keeps_the_part_file(store):
    scanner, root, local = store
    cancel = threading.Event()
    files = ScannerFiles("127.0.0.1", scanner.ftp_port, 5, use_curl=False)
    with pytest.raises(Cancelled):
        files.download(["a.bin", "b.bin"], local, lambda *a: cancel.set(), cancel)
    assert not (local / "a.bin").exists() and not (local / "b.bin").exists()
    assert (local / "a.bin.part").exists()
    files.download(["a.bin"], local)
    assert (local / "a.bin").read_bytes() == (root / "a.bin").read_bytes()


def test_missing_file_and_unreachable(store):
    scanner, root, local = store
    with pytest.raises(TransferError):
        ScannerFiles("127.0.0.1", scanner.ftp_port, 5, use_curl=False).download(["nope.bin"], local)
    with pytest.raises(TransferError):
        ScannerFiles("127.0.0.1", free_port(), 1, use_curl=False).listdir()


def test_temporary_refusal_is_retried(store, monkeypatch):
    import ftplib
    from lumen360.core import transfer
    scanner, root, local = store
    monkeypatch.setattr(transfer, "RETRY_WAITS", (0.01, 0.01, 0.01))
    real, calls = ftplib.FTP.retrbinary, []

    def flaky(self, cmd, *args, **kwargs):
        calls.append(cmd)
        if len(calls) in (2, 3):
            raise ftplib.error_temp("425 Unable to identify the local data socket: Address already in use")
        return real(self, cmd, *args, **kwargs)

    monkeypatch.setattr(ftplib.FTP, "retrbinary", flaky)
    files = ScannerFiles("127.0.0.1", scanner.ftp_port, 5, use_curl=False)
    assert files.download(["b.bin", "a.bin"], local) == ["b.bin", "a.bin"]
    assert (local / "a.bin").read_bytes() == (root / "a.bin").read_bytes() and len(calls) == 4
    calls.clear()
    monkeypatch.setattr(ftplib.FTP, "retrbinary", lambda self, cmd, *a, **k: (_ for _ in ()).throw(
        ftplib.error_temp("425 still busy")))
    with pytest.raises(TransferError, match="425"):
        files.download(["empty.bin"], local)


def test_size_mismatch_is_an_error(store):
    scanner, root, local = store
    with pytest.raises(TransferError, match="of 999"):
        ScannerFiles("127.0.0.1", scanner.ftp_port, 5, use_curl=False).download(
            ["b.bin"], local, sizes={"b.bin": 999})
    assert not (local / "b.bin").exists()


# ---------------------------------------------------------------------------- library
def test_index_of_real_data(raw_dir):
    scans = Library(raw_dir).scans()
    by = {s.sequence: s for s in scans}
    assert scans[0].sequence > scans[-1].sequence
    one, fourteen = by[1], by[14]
    assert [e.number for e in one.scans] == [96] and [e.number for e in fourteen.scans] == [964]
    assert (len(one.photos), len(one.thermal_frames), one.hdr) == (84, 10, True)
    assert (len(fourteen.photos), len(fourteen.thermal_frames), fourteen.hdr) == (28, 10, False)
    assert one.usable and one.when.year >= 2020 and one.scanlines > 2000 and one.name
    assert one.state == lib.DOWNLOADED and one.serial
    assert 40e6 < one.size < 60e6 and "dataentry_96.bin" in one.files(photos=False)
    assert len(one.files()) == 96 and Library(raw_dir).missing(one) == []
    assert len(one.files(photos=False)) == 2
    assert any(not s.usable for s in scans)                   # the incomplete sequences are listed


def copy_sequence(raw, dest, sequence, data=()):
    dest.mkdir(exist_ok=True)
    scan = Library(raw).scan(sequence)
    names = [lib.sequence_proto(sequence)] + [lib.entry_proto(e.number) for e in scan.entries]
    names += [lib.entry_bin(n) for n in data]
    for name in names:
        shutil.copy(raw / name, dest / name)
    return scan


def test_states(raw_dir, tmp_path):
    root, out = tmp_path / "lib", tmp_path / "e57"
    scan = copy_sequence(raw_dir, root, 14)
    library = Library(root, out)
    remote = {e.bin for e in scan.entries}
    assert library.scan(14, remote).state == lib.ON_SCANNER
    assert library.scan(14, set()).state == lib.LOCAL_ONLY
    assert library.scan(14).state == lib.ON_SCANNER            # folder source: no listing
    imu = scan.of_type(lib.IMU)[0].number
    shutil.copy(raw_dir / lib.entry_bin(imu), root)
    assert library.scan(14, remote).state == lib.PARTIAL
    shutil.copy(raw_dir / "dataentry_964.bin", root)
    assert library.scan(14, remote).state == lib.DOWNLOADED
    assert set(library.missing(library.scan(14))) == {e.bin for e in scan.photos + scan.thermal_frames}
    assert library.missing(library.scan(14), remote={"dataentry_926.bin"}) == ["dataentry_926.bin"]
    out.mkdir()
    (out / lib.export_name(14, 964)).write_bytes(b"x")
    done = library.scan(14, remote)
    assert done.state == lib.EXPORTED and [p.name for p in done.exports] == ["blk360_seq014_scan964.e57"]


def test_sync_metadata(raw_dir, tmp_path):
    served = tmp_path / "scanner"
    copy_sequence(raw_dir, served, 14, data=[964])
    (served / "dataentry_5.proto").write_bytes(b"\x08")        # truncated: must not break the index
    with FakeScanner(str(served)) as scanner:
        library = Library(tmp_path / "lib")
        remote = library.sync_metadata(ScannerFiles("127.0.0.1", scanner.ftp_port, 5, use_curl=False))
        assert "dataentry_964.bin" in remote
        scans = library.scans(remote)
        assert [s.sequence for s in scans] == [14] and scans[0].state == lib.ON_SCANNER
        assert not library.path("dataentry_964.bin").exists()
