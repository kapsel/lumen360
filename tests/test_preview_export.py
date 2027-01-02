import os
import shutil
import time

import numpy as np
import pytest

from lumen360.core import library as lib
from lumen360.core import preview
from lumen360.core.config import ExportOptions
from lumen360.core.export import ExportError, ExportProcess, export_scan
from lumen360.core.library import Library

slow = pytest.mark.skipif(not os.environ.get("LUMEN360_SLOW"),
                          reason="set LUMEN360_SLOW=1 to run full conversions")


def test_preview_uses_every_exposure(raw_dir):
    library = Library(raw_dir)
    hdr, single = library.scan(1), library.scan(14)
    assert len(preview.choose_photos(hdr)) == 84               # 28 positions x 3 exposures
    assert len(preview.choose_photos(single)) == 28


def test_preview_from_only_the_needed_files(raw_dir, tmp_path):
    full = Library(raw_dir)
    scan = full.scan(14)
    root = tmp_path / "lib"
    root.mkdir()
    names = [lib.sequence_proto(14)] + [lib.entry_proto(e.number) for e in scan.entries]
    for name in names + preview.needed_files(scan):
        os.symlink(raw_dir / name, root / name)
    library = Library(root)
    scan = library.scan(14)
    assert scan.state == lib.ON_SCANNER                        # no scan data needed
    out = preview.build(library, scan, tmp_path / "cache", width=512)
    assert out.ready and out == preview.paths(tmp_path / "cache", scan)
    from PIL import Image
    image = np.asarray(Image.open(out.panorama))
    assert image.shape == (256, 512, 3)
    covered = image.max(2) > 2           # uncovered is black; dark objects still have some light
    assert 0.7 < covered.mean() < 0.95                         # all but the floor under the scanner
    assert covered[:200].mean() > 0.97 and covered[-20:].mean() < 0.1
    assert Image.open(out.thumbnail).size == (preview.THUMB_WIDTH, preview.THUMB_WIDTH // 2)


def test_preview_uses_the_scan_once_it_is_downloaded(raw_dir, tmp_path, monkeypatch):
    from blk360tool import sequence
    scan = Library(raw_dir).scan(14)
    root = tmp_path / "lib"
    root.mkdir()
    for name in ([lib.sequence_proto(14)] + [lib.entry_proto(e.number) for e in scan.entries]
                 + preview.needed_files(scan)):
        os.symlink(raw_dir / name, root / name)
    reports, render = [], sequence.panorama

    def spy(*args, **kwargs):
        reports.append({})
        return render(*args, info=reports[-1], **kwargs)
    monkeypatch.setattr(sequence, "panorama", spy)
    library = Library(root)
    before = preview.render(library, library.scan(14), width=256)
    for entry in scan.scans:
        os.symlink(raw_dir / entry.bin, root / entry.bin)
    after = preview.render(library, library.scan(14), width=256)
    assert [r["scan_distances"] for r in reports] == [False, True]
    assert all(r["hdr"] and r["rotated"] for r in reports)
    assert before.shape == after.shape and not np.array_equal(before, after)


def test_preview_without_photos(raw_dir, tmp_path):
    scan = Library(raw_dir).scan(14)
    root = tmp_path / "lib"
    root.mkdir()
    for name in [lib.sequence_proto(14)] + [lib.entry_proto(e.number) for e in scan.entries]:
        shutil.copy(raw_dir / name, root)
    library = Library(root)
    with pytest.raises(preview.NoPreview):
        preview.render(library, library.scan(14))


def test_export_needs_the_scan_data(raw_dir, tmp_path):
    scan = Library(raw_dir).scan(14)
    root = tmp_path / "lib"
    root.mkdir()
    for name in [lib.sequence_proto(14)] + [lib.entry_proto(e.number) for e in scan.entries]:
        shutil.copy(raw_dir / name, root)
    with pytest.raises(ExportError, match="not been downloaded"):
        export_scan(root, 14, tmp_path / "out", ExportOptions(), log=lambda t: None)
    with pytest.raises(ExportError):
        export_scan(root, 12345, tmp_path / "out", ExportOptions(), log=lambda t: None)
    # the same through the worker process
    with pytest.raises(ExportError, match="not been downloaded"):
        ExportProcess(root, 14, tmp_path / "out", ExportOptions()).start().wait()


def test_existing_export_is_kept(raw_dir, tmp_path):
    (tmp_path / lib.export_name(14, 964)).write_bytes(b"mine")
    assert export_scan(raw_dir, 14, tmp_path, ExportOptions(), log=lambda t: None) == []
    assert (tmp_path / lib.export_name(14, 964)).read_bytes() == b"mine"


@slow
def test_cancel_removes_partial_output(raw_dir, tmp_path):
    job = ExportProcess(raw_dir, 14, tmp_path, ExportOptions(colour=False)).start()
    time.sleep(3)
    job.cancel()
    assert not job.process.is_alive() and list(tmp_path.iterdir()) == []


@slow
def test_full_export_matches_the_reference(raw_dir, tmp_path):
    import pye57
    logs = []
    files = ExportProcess(raw_dir, 14, tmp_path, ExportOptions(thermal=True)).start().wait(logs.append)
    assert [os.path.basename(f) for f in files] == [
        "blk360_seq014_scan964.e57", "blk360_seq014_scan964_thermal.e57"]
    assert logs and not list(tmp_path.glob("*.part"))
    target = raw_dir.parent / "target" / "blk360_seq014_scan964.e57"
    ours, theirs = pye57.E57(files[0]), pye57.E57(str(target))
    count, wanted = ours.get_header(0).point_count, theirs.get_header(0).point_count
    assert abs(count - wanted) / wanted < 0.03
    assert Library(raw_dir, tmp_path).scan(14).state == lib.EXPORTED


# -- scanner misalignment; the converter is replaced, so no scan data is needed
@pytest.fixture
def converter(monkeypatch, tmp_path):
    """Stands in for blk360tool: remembers the options and reports a correction when asked."""
    from types import SimpleNamespace
    from blk360tool import sequence as seq
    from lumen360.core import export
    calls = SimpleNamespace(options=None, names=[], pictures=[])
    scan = tmp_path / "dataentry_7.bin"
    scan.write_bytes(b"")

    def convert(root, sequence, *, log, correct_alignment, **options):
        calls.options = {**options, "correct_alignment": correct_alignment}
        log("warning: the two halves differ. " + export.CONVERTER_HINT)
        found = {"correction": {"applied": True}} if correct_alignment else {"status": "mismatch"}
        return SimpleNamespace(report={"alignment": found}, thermal_rgb=None)

    def write(capture, path, *, thermal, name, panorama=None):
        calls.names.append(name)
        calls.pictures.append(panorama)
        path.write_bytes(b"e57")

    monkeypatch.setattr(seq, "scan_entry", lambda root, sequence: (7, str(scan)))
    monkeypatch.setattr(seq, "convert_sequence", convert)
    monkeypatch.setattr(seq, "write_e57", write)
    return calls


def test_alignment_is_corrected_only_on_request(converter, tmp_path):
    from lumen360.core.export import ALIGNMENT_HINT
    logs = []
    export_scan(tmp_path, 3, tmp_path / "a", ExportOptions(), log=logs.append)
    assert converter.options["correct_alignment"] is False
    assert converter.names == ["BLK360 seq 3 scan 7"]
    assert f"warning: the two halves differ. {ALIGNMENT_HINT}" in logs      # the app's own words

    export_scan(tmp_path, 3, tmp_path / "b", ExportOptions(fix_alignment=True), log=logs.append)
    assert converter.options["correct_alignment"] is True
    assert converter.names[-1] == "BLK360 seq 3 scan 7 (alignment corrected)"


def test_correction_says_so_when_an_export_exists(converter, tmp_path):
    (tmp_path / lib.export_name(3, 7)).write_bytes(b"mine")
    logs = []
    assert export_scan(tmp_path, 3, tmp_path, ExportOptions(fix_alignment=True),
                       log=logs.append) == []
    assert converter.options is None
    assert len(logs) == 1 and logs[0].startswith("warning: already exported")


def test_hint_is_still_what_the_converter_says():
    import inspect
    from blk360tool import scan_alignment
    from lumen360.core.export import CONVERTER_HINT
    assert CONVERTER_HINT in inspect.getsource(scan_alignment)


def test_panorama_goes_into_the_file_on_request(converter, tmp_path, monkeypatch):
    from blk360tool import sequence as seq
    asked = []
    monkeypatch.setattr(seq, "e57_panorama", lambda capture, *, auto_neutral: asked.append(
        auto_neutral) or "picture")
    files = export_scan(tmp_path, 3, tmp_path / "a", ExportOptions(), log=lambda t: None,
                        scanner="111")
    assert [os.path.basename(f) for f in files] == ["blk360_111_seq003_scan7.e57"]
    assert converter.pictures == [None] and asked == []
    export_scan(tmp_path, 3, tmp_path / "b", ExportOptions(panorama=True), log=lambda t: None)
    assert converter.pictures[-1] == "picture" and asked == [True]

    def without_photos(capture, **options):
        raise seq.SequenceError("no photos available")
    monkeypatch.setattr(seq, "e57_panorama", without_photos)
    logs = []
    assert export_scan(tmp_path, 3, tmp_path / "c", ExportOptions(panorama=True), log=logs.append)
    assert converter.pictures[-1] is None and any("no photos" in text for text in logs)
