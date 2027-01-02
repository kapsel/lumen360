"""Several scanners, new scans, joining, and tasks that survive a restart.

The metadata files here are JSON, read by stand-ins for blk360tool's parsers, so that no scan data
is needed and every case can be made up.
"""
import json
import time
from pathlib import Path

import pytest

from fake_scanner import FakeScanner
from lumen360.core import jobs as J
from lumen360.core import library as lib
from lumen360.core import session as S
from lumen360.core.config import ExportOptions, Settings
from lumen360.core.library import Library
from lumen360.core.session import CHANGED, FOUND, LOST, SAME, NotConnected, Session

DAY = 1_790_000_000
POINTS = b"p" * 5000


@pytest.fixture(autouse=True)
def json_metadata(monkeypatch):
    def read(path, *_):
        return json.loads(Path(path).read_text())
    monkeypatch.setattr(lib._parse, "parse_dataentry_proto", read)
    monkeypatch.setattr(lib._parse, "parse_datasequence_proto", read)


def press_button(folder, serial, sequence, first, day=0, name=None, size=len(POINTS), rows=100):
    """What a scanner stores for one scan: a scan and a photo, from entry ``first`` on."""
    folder.mkdir(parents=True, exist_ok=True)
    when = DAY + day * 86400 + sequence * 600
    entry = {"sequence": sequence, "timestamp": when}
    files = {f"datasequence_{sequence}.proto": {"device": {"serial": serial},
                                                "setup": name or f"{serial} room {sequence}"},
             f"dataentry_{first}.proto": {**entry, "kind": "scan", "size": size,
                                          "scan": {"rows": rows}},
             f"dataentry_{first + 1}.proto": {**entry, "kind": "photo", "timestamp": when + 60,
                                              "photo": {"cam_id": 1, "azimuth": 0, "exposure": 9}}}
    for file, content in files.items():
        (folder / file).write_text(json.dumps(content))
    (folder / f"dataentry_{first}.bin").write_bytes(POINTS)
    (folder / f"dataentry_{first + 1}.bin").write_bytes(serial.encode())


@pytest.fixture
def place(tmp_path):
    """Makes sessions on a home folder, connected to whichever fake scanner is asked for."""
    opened = []

    def start(scanner=None, **options):
        settings = Settings(host="127.0.0.1" if scanner else "auto", candidates={},
                            ftp_port=scanner.ftp_port if scanner else 21,
                            home=str(tmp_path / "home"), **options)
        opened.append(Session(settings))
        return opened[-1]
    yield start
    for session in opened:
        session.close()


def finish(session):
    assert session.queue.wait_idle(20)


def titles(session):
    return sorted(s.title for s in session.scans())


# ---------------------------------------------------------------------------- several scanners
def test_two_scanners_with_the_same_numbers(tmp_path, place):
    for serial in ("111", "222"):
        press_button(tmp_path / serial, serial, 1, 1, day=int(serial))
    for serial in ("111", "222"):
        with FakeScanner(str(tmp_path / serial)) as scanner:
            session = place(scanner)
            session.connect()
            assert session.library.root.name == serial
            mine = next(s for s in session.scans() if s.scanner == serial)
            job = session.download(mine)
            finish(session)
            assert job.state == J.DONE, job.error
            photo = session.library.path("dataentry_2.bin")
            assert photo.read_bytes() == serial.encode()          # not the other scanner's
            session.close()
    session = place()
    scans = session.scans()                                       # both, without a scanner
    assert [s.key for s in scans] == [("222", 1), ("111", 1)]
    assert all(s.state == lib.DOWNLOADED for s in scans)
    assert len({str(session.preview_paths(s).panorama) for s in scans}) == 2
    assert len({lib.export_name(s.sequence, 1, scanner=s.scanner) for s in scans}) == 2


def test_files_of_an_absent_scanner_are_not_taken_from_another(tmp_path, place):
    for serial in ("111", "222"):
        press_button(tmp_path / serial, serial, 1, 1)
        with FakeScanner(str(tmp_path / serial)) as scanner:
            session = place(scanner)
            session.connect()
            if serial == "222":
                other = next(s for s in session.scans() if s.scanner == "111")
                job = session.download(other)
                finish(session)
                assert job.state == J.FAILED and "not connected" in job.error
                assert not other.library.path("dataentry_1.bin").exists()


def test_a_scanner_that_was_reset_gets_another_folder(tmp_path, place):
    served = tmp_path / "scanner"
    press_button(served, "111", 1, 1, name="before")
    with FakeScanner(str(served)) as scanner:
        place(scanner).connect()
        press_button(served, "111", 1, 1, day=30, name="after")
        session = place(scanner)
        session.connect()
        assert session.library.root.name == "111-2" and titles(session) == ["after", "before"]
        again = place(scanner)                                    # and keeps it
        again.connect()
        assert again.library.root.name == "111-2" and titles(again) == ["after", "before"]


def test_an_older_library_is_sorted_into_folders(tmp_path, place):
    root = tmp_path / "home" / "library"
    press_button(root, "111", 1, 1)
    press_button(root, "222", 9, 50, day=3)
    (root / "dataentry_7.bin.part").write_bytes(b"half")
    (root / "dataentry_7.proto").write_text(json.dumps(
        {"sequence": 1, "timestamp": DAY + 600, "kind": "photo"}))
    # an entry of sequence 1 from weeks later: of another scanner with the same number
    (root / "dataentry_60.proto").write_text(json.dumps(
        {"sequence": 1, "timestamp": DAY + 40 * 86400, "kind": "photo"}))
    before = {p.name: p.read_bytes() for p in root.iterdir()}
    session = place()
    assert {p.name for p in root.iterdir()} == {"111", "222", "dataentry_60.proto"}
    assert (root / "111" / "dataentry_7.bin.part").read_bytes() == b"half"
    after = {p.name: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    assert after == before                                        # nothing lost
    assert {s.key for s in session.scans() if s.usable} == {("111", 1), ("222", 9)}


def test_older_exports_still_count_for_their_scanner_only(tmp_path, place):
    import blk360tool as b
    root, out = tmp_path / "home" / "library", tmp_path / "home" / "e57"
    for serial in ("111", "222"):
        press_button(root / serial, serial, 1, 1)
    out.mkdir()
    xml = b.default_xml_template().replace(
        b"</vectorChild>", b'<sensorSerialNumber type="String"><![CDATA[222]]></sensorSerialNumber>'
        b"</vectorChild>", 1)
    assert b"222" in xml
    b.write_points_e57(str(out / "blk360_seq001_scan1.e57"),
                       b.synthetic_points(n=50, seed=1, anomalies=False), xml_template_bytes=xml)
    state = {s.scanner: s.state for s in place().scans()}
    assert state == {"111": lib.DOWNLOADED, "222": lib.EXPORTED}


# ---------------------------------------------------------------------------- new scans
def test_new_scans_appear_by_themselves(tmp_path, place):
    served = tmp_path / "scanner"
    press_button(served, "111", 1, 1)
    with FakeScanner(str(served)) as scanner:
        session = place(scanner)
        assert session.poll() == FOUND and titles(session) == ["111 room 1"]
        assert session.poll() == SAME
        # a scan has started: its file is growing and its metadata is not final
        press_button(served, "111", 2, 3, rows=0, size=0)
        (served / "dataentry_3.bin").write_bytes(POINTS[:100])
        assert session.poll() == CHANGED
        scan = session.scans()[0]
        assert scan.sequence == 2 and not scan.usable
        assert session.poll() == SAME
        session.poll()
        press_button(served, "111", 2, 3)                         # done; the same files
        assert session.poll() == CHANGED
        assert session.scans()[0].usable
        assert session.poll() == SAME


def test_a_file_fetched_too_early_is_fetched_again(tmp_path, place):
    served = tmp_path / "scanner"
    press_button(served, "111", 1, 1)
    with FakeScanner(str(served)) as scanner:
        session = place(scanner)
        session.connect()
        session.library.path("dataentry_1.bin").write_bytes(POINTS[:700])
        scan = session.scans()[0]
        assert scan.state == lib.PARTIAL and scan.missing_data
        session.download(scan)
        finish(session)
        assert session.library.path("dataentry_1.bin").read_bytes() == POINTS
        assert session.scans()[0].state == lib.DOWNLOADED


def test_a_scanner_that_goes_and_comes_back(tmp_path, place):
    served = tmp_path / "scanner"
    press_button(served, "111", 1, 1)
    with FakeScanner(str(served)) as scanner:
        session = place(scanner)
        session.connect()
    assert session.poll() == SAME and session.connected          # once may be bad reception
    assert session.poll() == LOST and not session.connected
    assert titles(session) == ["111 room 1"]                     # still listed
    assert session.poll() == SAME
    with FakeScanner(str(served)) as scanner:
        session.settings.ftp_port = scanner.ftp_port
        assert session.poll() == FOUND and session.connected


def test_looking_for_a_scanner_leaves_an_opened_folder_alone(tmp_path, place):
    press_button(tmp_path / "scanner", "111", 1, 1)
    press_button(tmp_path / "card", "222", 5, 1)
    with FakeScanner(str(tmp_path / "scanner")) as scanner:
        session = place(scanner)
        session.open_folder(tmp_path / "card")
        assert session.poll() == SAME
        assert session.folder and titles(session) == ["222 room 5"]


# ---------------------------------------------------------------------------- tasks
def test_tasks_go_on_after_a_restart(tmp_path, place):
    served = tmp_path / "scanner"
    for sequence, first in ((1, 1), (2, 3), (3, 5)):
        press_button(served, "111", sequence, first)
    with FakeScanner(str(served)) as scanner:
        session = place(scanner)
        session.connect()
        blocker = session.queue.submit(J.Job("busy", lambda job: job.cancel_event.wait(20)))
        wanted = [session.download(s) for s in session.scans()]
        session.queue.cancel(wanted[2])                          # this one is not wanted any more
        session.close()
        assert session.queue._thread.join(5) is None and not blocker.active

        later = place()                                          # no scanner yet
        assert len(later.waiting) == 2
        assert later.resume() == [] and len(later.waiting) == 2
        later.close()

        again = place(scanner)
        again.connect()
        jobs = again.resume()
        finish(again)
        assert [j.state for j in jobs] == [J.DONE, J.DONE] and again.waiting == []
        assert {s.sequence: s.state for s in again.scans()} == {
            3: lib.DOWNLOADED, 2: lib.DOWNLOADED, 1: lib.ON_SCANNER}
        assert not again._tasks_file.exists()


def test_waiting_tasks_can_be_forgotten_and_damaged_ones_are_skipped(tmp_path, place):
    root = tmp_path / "home" / "library"
    press_button(root / "111", "111", 1, 1)
    (root / "111" / "dataentry_1.bin").unlink()
    here = str(root / "111")
    tasks = [{"kind": "download", "scans": [[here, 1]], "photos": True}, {"kind": "download"}, 7,
             {"kind": "fly", "scans": [[here, 1]]}, {"kind": "preview", "scans": [[here, 99]]}]
    (root / "tasks.json").write_text(json.dumps(tasks))
    session = place()
    assert session.resume() == [] and session.waiting == tasks[:1]
    session.forget_waiting()
    assert place().waiting == []
    (root / "tasks.json").write_text("{ not json")
    assert place().waiting == []


# ---------------------------------------------------------------------------- joining, pictures
class FakeProcess:
    """Stands in for a conversion: writes the file it is asked for."""
    made, finished = [], True

    def __init__(self, *args):
        self.args = args
        if len(args) == 5:                                       # ExportProcess
            _, sequence, out_dir, options, scanner = args
            self.file = Path(out_dir) / lib.export_name(sequence, 2 * sequence - 1, False, scanner)
        else:                                                    # JoinProcess, PanoramaProcess
            self.file = Path(args[2])

    def start(self):
        FakeProcess.made.append(self)
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_bytes(b"made")

    def poll(self, timeout):
        return "done", [str(self.file)]


@pytest.fixture
def conversions(monkeypatch):
    monkeypatch.setattr(FakeProcess, "made", [])
    for name in ("ExportProcess", "JoinProcess", "PanoramaProcess"):
        monkeypatch.setattr(S, name, FakeProcess)
    return FakeProcess.made


def test_joining_exports_what_is_missing_first(tmp_path, place, conversions):
    root = tmp_path / "home" / "library" / "111"
    for sequence in (1, 2, 3):
        press_button(root, "111", sequence, 2 * sequence - 1)
    session = place(export=ExportOptions(thermal=True, overwrite=True))
    out = session.settings.export_dir
    out.mkdir()
    (out / lib.export_name(2, 3, scanner="111")).write_bytes(b"there")
    job = session.join(session.scans(), tmp_path / "house.e57")
    finish(session)
    assert job.state == J.DONE, job.error
    assert job.result == [str(tmp_path / "house.e57")]
    *exports, joined = conversions
    assert [p.args[1] for p in exports] == [1, 3]                # not 2, which is exported
    assert not exports[0].args[3].thermal and not exports[0].args[3].overwrite
    files, labels, _, partial = joined.args
    assert [Path(f).name for f in files] == [             # in the order in which they were made
        lib.export_name(k, 2 * k - 1, scanner="111") for k in (1, 2, 3)]
    assert labels[0] == "111 room 1 (#1)" and partial is False
    assert (out / lib.export_name(2, 3, scanner="111")).read_bytes() == b"there"


def test_panorama_fetches_photos_and_scan(tmp_path, place, conversions):
    press_button(tmp_path / "scanner", "111", 1, 1)
    with FakeScanner(str(tmp_path / "scanner")) as scanner:
        session = place(scanner)
        session.connect()
        job = session.save_panorama(session.scans()[0], tmp_path / "p.jpg", 4096)
        finish(session)
    assert job.state == J.DONE, job.error
    assert conversions[0].args[1:] == (1, tmp_path / "p.jpg", 4096)
    assert all(session.library.path(f"dataentry_{n}.bin").exists() for n in (1, 2))


def test_join_messages(tmp_path, monkeypatch):
    from blk360tool import scan_joining
    from lumen360.core.export import ExportError, join_scans

    def joined(paths, out, *, partial, labels, name, log):
        if not partial:
            raise scan_joining.NotJoined({"groups": [[0, 1], [2]], "refused": [
                {"scans": [[0, 1], [2]], "reason": "too far", "agree": 0.5, "seen": 0.1}]}, labels)
        Path(out).write_bytes(b"model")
        return {"warnings": ["check the stairs"], "left_out": [labels[2]]}
    monkeypatch.setattr(scan_joining, "join_e57", joined)
    args = (["a", "b", "c"], ["Hall", "Stairs", "Attic"], tmp_path / "x" / "m.e57")
    with pytest.raises(ExportError, match="Attic: too far"):
        join_scans(*args)
    logs = []
    assert join_scans(*args, partial=True, log=logs.append) == [str(tmp_path / "x" / "m.e57")]
    assert logs == ["warning: check the stairs",
                    "warning: left out because they do not fit: Attic"]
    assert [p.name for p in (tmp_path / "x").iterdir()] == ["m.e57"]


@pytest.mark.parametrize("kind", ["jpg", "png"])
def test_saved_panorama_is_a_sphere_for_other_programs(tmp_path, monkeypatch, kind):
    import numpy as np
    from PIL import Image
    from lumen360.core import preview
    from lumen360.core.export import save_panorama
    press_button(tmp_path, "111", 1, 1)
    monkeypatch.setattr(preview, "render", lambda library, scan, width: np.full(
        (width // 2, width, 3), 90, np.uint8))
    out = tmp_path / "out" / f"p.{kind}"
    assert save_panorama(tmp_path, 1, out, 256, log=lambda t: None) == [str(out)]
    picture = Image.open(out)
    assert picture.size == (256, 128) and picture.format == {"jpg": "JPEG", "png": "PNG"}[kind]
    if kind == "jpg":
        assert b'ProjectionType="equirectangular"' in picture.info["xmp"]
        assert b'FullPanoWidthPixels="256"' in picture.info["xmp"]


# ---------------------------------------------------------------------------- overview
def test_search_filter_and_order(tmp_path):
    for sequence, name in ((1, "Hall 10"), (2, "Hall 9"), (3, "Attic")):
        press_button(tmp_path, "111", sequence, 2 * sequence, name=name,
                     rows=0 if sequence == 3 else 9)
    (tmp_path / "dataentry_2.bin").unlink()
    scans = Library(tmp_path, tmp_path / "out").scans()

    def found(**options):
        return [s.sequence for s in lib.arrange(scans, **options)]
    assert found() == [3, 2, 1] and found(order=lib.OLDEST) == [1, 2, 3]
    assert found(order=lib.BY_NAME) == [3, 2, 1]                 # 9 before 10
    assert found(text="hall") == [2, 1] and found(text="HALL 10") == [1] and found(text="#3") == [3]
    assert found(text=scans[0].when.strftime("%Y-%m")) == [3, 2, 1] and found(text="cellar") == []
    assert found(show="Downloaded") == [2] and found(show="Not downloaded") == [1]
    assert found(show="Without scan data") == [3] and found(show="Exported") == []
    assert found(show="Not exported") == [2, 1]
    assert found(scanner="111") == [3, 2, 1] and found(scanner="222") == []
