import numpy as np
import pytest

from lumen360.ui import viewer


def write(path, scans):
    import pye57
    e57 = pye57.E57(str(path), mode="w")
    for data, translation in scans:
        e57.write_scan_raw(data, translation=translation)
    e57.close()


def test_third_party_style_file(tmp_path):
    """Two scans with poses, no colour, intensity on a 0..2000 scale, georeferenced."""
    rng = np.random.default_rng(1)
    def scan(n):
        return {"cartesianX": rng.uniform(-5, 5, n), "cartesianY": rng.uniform(-5, 5, n),
                "cartesianZ": rng.uniform(0, 3, n), "intensity": rng.uniform(0, 2000, n)}
    path = tmp_path / "other.e57"
    write(path, [(scan(1000), np.array([500000.0, 6200000.0, 10.0])),
                 (scan(500), np.array([500020.0, 6200000.0, 10.0]))])
    cloud = viewer.load_e57(path)
    assert (cloud["scans"], cloud["total"], len(cloud["xyz"])) == (2, 1500, 1500)
    assert cloud["rgb"] is None and viewer.modes(cloud) == ["Intensity", "Height"]
    assert 0 <= cloud["intensity"].min() and cloud["intensity"].max() <= 1
    assert cloud["origin"][1] > 6e6 and np.abs(cloud["xyz"]).max() < 40      # centred
    assert np.ptp(cloud["xyz"][:, 0]) > 20                                   # poses applied
    assert viewer.colours(cloud, "Colour").shape == (1500, 4)                # falls back
    thinned = viewer.load_e57(path, limit=300)
    assert len(thinned["xyz"]) == 300 and thinned["total"] == 1500
    assert np.ptp(thinned["xyz"][:, 0]) > 20                                 # both scans kept
    assert len(viewer.load_e57(path, limit=None)["xyz"]) == 1500
    assert len(viewer.load_e57(path, limit=10**9)["xyz"]) == 1500


def test_stations_are_the_scanner_positions(tmp_path):
    n = 50
    data = {"cartesianX": np.linspace(-1, 1, n), "cartesianY": np.zeros(n), "cartesianZ": np.zeros(n)}
    path = tmp_path / "two.e57"
    write(path, [(data, np.array([100.0, 0.0, 1.5])), (data, np.array([110.0, 0.0, 1.5]))])
    cloud = viewer.load_e57(path)
    a, b = cloud["stations"]
    assert np.allclose(b - a, [10, 0, 0]) and np.allclose(a + cloud["origin"], [100, 0, 1.5])


def test_walk_steps():
    start = np.array([1.0, 2.0, 1.5])
    step = lambda keys, yaw=0.0, **kw: viewer.walk_step(start, yaw, set(keys), 1.0, **kw) - start
    assert np.allclose(step("W"), [1.4, 0, 0]) and np.allclose(step("S"), [-1.4, 0, 0])
    assert np.allclose(step("D"), [0, -1.4, 0]) and np.allclose(step("A"), [0, 1.4, 0])
    assert np.allclose(step("W", 90), [0, 1.4, 0], atol=1e-9)        # heading turns the walk
    assert np.allclose(step("E"), [0, 0, 1.4]) and np.allclose(step("Q"), [0, 0, -1.4])
    assert np.isclose(np.linalg.norm(step("WD")), 1.4)               # diagonal is not faster
    assert np.allclose(step("WS"), 0) and np.allclose(step(""), 0) and np.allclose(step("X"), 0)
    assert np.allclose(step("W", speed=5.0), [5, 0, 0])
    assert np.allclose(viewer.look_direction(0, 0), [1, 0, 0])
    assert np.allclose(viewer.look_direction(90, 0), [0, 1, 0], atol=1e-9)
    assert viewer.look_direction(0, 45)[2] > 0.7


def test_colour_scans_mixed_with_plain_ones(tmp_path):
    n = 100
    base = {"cartesianX": np.arange(n, dtype=float), "cartesianY": np.zeros(n), "cartesianZ": np.zeros(n)}
    coloured = dict(base, colorRed=np.full(n, 255, np.uint8), colorGreen=np.zeros(n, np.uint8),
                    colorBlue=np.zeros(n, np.uint8))
    path = tmp_path / "mixed.e57"
    write(path, [(coloured, np.zeros(3)), (base, np.zeros(3))])
    cloud = viewer.load_e57(path)
    assert cloud["intensity"] is None and viewer.modes(cloud) == ["Colour", "Height"]
    assert cloud["rgb"].shape == (200, 3) and cloud["rgb"][:100, 0].min() == 1.0
    assert cloud["rgb"][100:].max() == 0.0


def test_own_export(raw_dir):
    target = raw_dir.parent / "target" / "blk360_seq014_scan964.e57"
    if not target.exists():
        pytest.skip("no target file")
    cloud = viewer.load_e57(target, limit=200_000)
    assert viewer.modes(cloud) == ["Colour", "Intensity", "Height"]
    assert abs(len(cloud["xyz"]) - 200_000) <= 1 and cloud["total"] > 8_000_000


def test_not_an_e57(tmp_path):
    bad = tmp_path / "bad.e57"
    bad.write_bytes(b"not a point cloud")
    with pytest.raises(Exception):
        viewer.load_e57(bad)


def test_chunks_stay_under_the_buffer_limit():
    parts = viewer.chunks(201_314_518)
    assert parts[0].start == 0 and parts[-1].stop == 201_314_518
    assert all(a.stop == b.start for a, b in zip(parts, parts[1:]))
    assert max(p.stop - p.start for p in parts) * 16 < 2**31        # colours are the larger buffer
    assert viewer.chunks(0) == [] and viewer.chunks(5, 2) == [slice(0, 2), slice(2, 4), slice(4, 5)]


def test_colours_by_part_match_the_whole(tmp_path):
    rng = np.random.default_rng(2)
    cloud = {"xyz": rng.normal(size=(1000, 3)).astype(np.float32),
             "rgb": rng.uniform(size=(1000, 3)).astype(np.float32),
             "intensity": rng.uniform(size=1000).astype(np.float32)}
    for mode in ("Colour", "Intensity", "Height"):
        whole = viewer.colours(cloud, mode)
        pieces = np.concatenate([viewer.colours(cloud, mode, p) for p in viewer.chunks(1000, 300)])
        assert np.array_equal(whole, pieces)
