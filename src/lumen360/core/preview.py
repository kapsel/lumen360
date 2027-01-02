"""Panorama previews from a sequence's photos, also before the scan is downloaded.

blk360tool makes the picture (``sequence.panorama``): it merges the exposures, finishes the colours
as in an export and levels the result.  Once the scan is in the library too, the photos are joined
at the distances it measured; before that, near objects can look doubled.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .library import IMU, SCAN, Entry, Library, Scan, entry_proto, sequence_proto

WIDTH = 2048
THUMB_WIDTH = 512
RENDER_VERSION = 4          # bump when previews should be rendered again (part of the file name)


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
    stem = f"{scan.scanner or 'scanner'}_seq{scan.sequence:04d}_v{RENDER_VERSION}"
    cache = Path(cache)
    return PreviewPaths(cache / f"{stem}.jpg", cache / f"{stem}_thumb.jpg")


def choose_photos(scan: Scan) -> list[Entry]:
    """The photos a preview uses: all of them, every exposure of each bracket."""
    return sorted(scan.photos, key=lambda e: e.number)


def needed_files(scan: Scan) -> list[str]:
    """Data files a preview needs."""
    return [e.bin for e in choose_photos(scan)]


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
        # A folder holding only the chosen photos, the IMU entry (for levelling) and the scan, if
        # it is there, looks like a complete, smaller sequence.
        names = [calibration.name]
        for photo in photos:
            names += [photo.bin, entry_proto(photo.number)]
        names += [entry_proto(e.number) for e in scan.of_type(IMU)
                  if library.path(entry_proto(e.number)).exists()]
        for entry in scan.of_type(SCAN):
            if library.path(entry.bin).exists():
                names += [entry_proto(entry.number), entry.bin]
        for name in names:
            source = library.path(name).resolve()
            try:
                os.symlink(source, staging / name)
            except OSError:                              # Windows without symlink rights
                shutil.copyfile(source, staging / name)
        try:
            image, covered = seq.panorama(str(staging), scan.sequence, width=width, level=level,
                                          cache_dir=str(staging))
        except seq.SequenceError as err:
            raise NoPreview(str(err)) from err
        except Exception as err:                         # a damaged photo or calibration
            raise NoPreview(f"scan {scan.sequence}: {err}") from err
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    image[~covered] = 0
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
