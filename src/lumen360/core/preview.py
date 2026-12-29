"""Panorama previews from a sequence's photos, without downloading or decoding the scan.

One photo per camera position is enough (the middle exposure of an HDR bracket).  The photos are
projected with the scanner's own camera calibration onto a sphere around the scanner, using
blk360tool's photo projection with the sphere standing in for the scan.  Nearby objects show
parallax seams, because their real distance is not known here.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .library import IMU, Entry, Library, Scan, entry_proto, sequence_proto

SPHERE_RADIUS = 10.0        # metres; far enough that the cameras' offsets hardly matter
WIDTH = 2048
THUMB_WIDTH = 512


class NoPreview(RuntimeError):
    pass


@dataclass(frozen=True)
class PreviewPaths:
    panorama: Path
    thumbnail: Path

    @property
    def ready(self) -> bool:
        return self.panorama.exists() and self.thumbnail.exists()


def paths(cache: str | Path, scan: Scan) -> PreviewPaths:
    stem = f"{scan.serial or 'scanner'}_seq{scan.sequence:04d}"
    cache = Path(cache)
    return PreviewPaths(cache / f"{stem}.jpg", cache / f"{stem}_thumb.jpg")


def choose_photos(scan: Scan) -> list[Entry]:
    """One photo per camera position: the middle exposure of each bracket."""
    groups: dict[tuple[int, float], list[Entry]] = {}
    for photo in scan.photos:
        groups.setdefault((photo.camera, round(photo.azimuth, 4)), []).append(photo)
    return sorted((sorted(g, key=lambda e: e.exposure)[len(g) // 2] for g in groups.values()),
                  key=lambda e: e.number)


def needed_files(scan: Scan) -> list[str]:
    """Data files a preview needs."""
    return [e.bin for e in choose_photos(scan)]


def sphere(width: int, rotation: np.ndarray | None = None) -> np.ndarray:
    """Points of an equirectangular grid (height = width / 2) in the scanner's frame.  Columns
    run clockwise seen from above, so the picture is not mirrored when viewed from inside."""
    height = width // 2
    azimuth = -2 * np.pi * (np.arange(width) + 0.5) / width
    elevation = np.pi / 2 - np.pi * (np.arange(height) + 0.5) / height
    ce = np.cos(elevation)[:, None]
    xyz = np.stack([ce * np.cos(azimuth)[None, :], ce * np.sin(azimuth)[None, :],
                    np.repeat(np.sin(elevation)[:, None], width, 1)], -1).reshape(-1, 3)
    if rotation is not None:
        xyz = xyz @ rotation               # rows are level-frame directions: R^T applied
    return xyz * SPHERE_RADIUS


def _level_matrix(folder: Path, sequence: int) -> np.ndarray | None:
    """Rotation scanner frame -> gravity-levelled frame, from the IMU entry's reported tilt."""
    from blk360tool import sequence as seq
    try:
        return seq.level_rotation(str(folder), sequence)
    except (OSError, ValueError, IndexError):
        return None


def render(library: Library, scan: Scan, width: int = WIDTH, level: bool = True,
           log=None) -> np.ndarray:
    """The panorama as an (H, W, 3) uint8 array.  Uncovered directions are black."""
    from blk360tool import sequence as seq
    photos = [e for e in choose_photos(scan) if library.path(e.bin).exists()]
    if not photos:
        raise NoPreview(f"scan {scan.sequence}: no photos available")
    calibration = library.path(sequence_proto(scan.sequence))
    if not calibration.exists():
        raise NoPreview(f"scan {scan.sequence}: no camera calibration")
    staging = Path(tempfile.mkdtemp(prefix="lumen360-preview."))
    try:
        # A folder holding only the chosen photos (and the IMU entry, for levelling) looks
        # like a complete, smaller sequence.
        names = [calibration.name]
        for photo in photos:
            names += [photo.bin, entry_proto(photo.number)]
        names += [entry_proto(e.number) for e in scan.of_type(IMU)
                  if library.path(entry_proto(e.number)).exists()]
        for name in names:
            source = library.path(name).resolve()
            try:
                os.symlink(source, staging / name)
            except OSError:                              # Windows without symlink rights
                shutil.copyfile(source, staging / name)
        points = sphere(width, _level_matrix(staging, scan.sequence) if level else None)
        try:
            rgb, covered = seq.paint_points(str(staging), scan.sequence, points,
                                            blend=True, auto_neutral=True)
        except seq.SequenceError as err:
            raise NoPreview(str(err)) from err
        except Exception as err:                         # a damaged photo or calibration
            raise NoPreview(f"scan {scan.sequence}: {err}") from err
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    image = rgb.reshape(width // 2, width, 3).copy()
    image[~covered.reshape(width // 2, width)] = 0
    return image


def build(library: Library, scan: Scan, cache: str | Path, width: int = WIDTH,
          log=None) -> PreviewPaths:
    """Render and store the panorama and its thumbnail; returns where they are."""
    from PIL import Image
    target = paths(cache, scan)
    target.panorama.parent.mkdir(parents=True, exist_ok=True)
    image = Image.fromarray(render(library, scan, width, log=log))
    for path, picture in ((target.panorama, image),
                          (target.thumbnail, image.resize((THUMB_WIDTH, THUMB_WIDTH // 2),
                                                          Image.LANCZOS))):
        tmp = path.with_suffix(".tmp")
        picture.save(tmp, "JPEG", quality=88)
        os.replace(tmp, path)
    return target
