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


def test_sphere_directions():
    points = preview.sphere(8)
    assert points.shape == (32, 3)
    assert np.allclose(np.linalg.norm(points, axis=1), preview.SPHERE_RADIUS)
    assert points[0, 2] > 0 > points[-1, 2]                    # top row looks up
    # columns run clockwise seen from above: y decreases first
    assert points[2 * 8, 1] < 0 < points[2 * 8, 0]


def test_one_photo_per_position(raw_dir):
    library = Library(raw_dir)
    hdr, single = library.scan(1), library.scan(14)
    chosen = preview.choose_photos(hdr)
    assert len(chosen) == 28 and len(preview.choose_photos(single)) == 28
    exposures = sorted({e.exposure for e in hdr.photos})
    assert {e.exposure for e in chosen} == {exposures[1]}      # the middle bracket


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
