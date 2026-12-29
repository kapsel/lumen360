"""The scan index: what is on the scanner, what has been downloaded and what has been exported.

A library folder is laid out like the scanner's storage: ``dataentry_<n>.proto`` describes one
recorded item (scan, photo, IMU, position), ``dataentry_<n>.bin`` holds its data, and
``datasequence_<s>.proto`` describes one press of the button.  The small ``.proto`` files are
always mirrored; the ``.bin`` files are downloaded on request.  An SD-card copy or any folder with
these files works the same way, without a scanner.
"""
from __future__ import annotations

import datetime as dt
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from blk360tool import colour as _parse
from blk360tool.metadata import _is_imu_item

_ENTRY = re.compile(r"dataentry_(\d+)\.proto$")
_SEQUENCE = re.compile(r"datasequence_(\d+)\.proto$")

# Entry kinds, as blk360tool classifies the metadata files.
SCAN, PHOTO, THERMAL, IMU, OTHER = "scan", "photo", "thermal", "imu", "other"

ON_SCANNER, PARTIAL, DOWNLOADED, EXPORTED, LOCAL_ONLY = (
    "on scanner", "partly downloaded", "downloaded", "exported", "not on scanner")


def entry_bin(number: int) -> str:
    return f"dataentry_{number}.bin"


def entry_proto(number: int) -> str:
    return f"dataentry_{number}.proto"


def sequence_proto(sequence: int) -> str:
    return f"datasequence_{sequence}.proto"


def export_name(sequence: int, scan_entry: int, thermal: bool = False) -> str:
    return f"blk360_seq{sequence:03d}_scan{scan_entry}{'_thermal' if thermal else ''}.e57"


@dataclass
class Entry:
    number: int
    type: str                    # SCAN, PHOTO, THERMAL, IMU or OTHER
    sequence: int
    timestamp: int
    size: int
    camera: int = 0              # photos: 1-3 = colour cameras, 4 = thermal
    azimuth: float = 0.0
    exposure: int = 0
    scanlines: int = 0           # scans: 0 = empty or aborted

    @property
    def bin(self) -> str:
        return entry_bin(self.number)


@dataclass
class Scan:
    """One sequence: everything recorded by one press of the button."""
    sequence: int
    entries: list[Entry] = field(default_factory=list)
    name: str = ""
    serial: str = ""
    state: str = ON_SCANNER
    on_scanner: bool | None = None       # None: no scanner listing (folder source)
    exports: list[Path] = field(default_factory=list)

    def of_type(self, kind: str) -> list[Entry]:
        return [e for e in self.entries if e.type == kind]

    @property
    def scans(self) -> list[Entry]:
        return self.of_type(SCAN)

    @property
    def photos(self) -> list[Entry]:
        return self.of_type(PHOTO)

    @property
    def thermal_frames(self) -> list[Entry]:
        return self.of_type(THERMAL)

    @property
    def when(self) -> dt.datetime | None:
        stamps = [e.timestamp for e in self.scans or self.entries if e.timestamp]
        return dt.datetime.fromtimestamp(min(stamps)) if stamps else None

    @property
    def scanlines(self) -> int:
        return max((e.scanlines for e in self.scans), default=0)

    @property
    def hdr(self) -> bool:
        return len({e.exposure for e in self.photos}) > 1

    @property
    def size(self) -> int:
        """Size of the point data.  (The size recorded for a photo is its unpacked size, not
        its file size, so photos are left out instead of overstating the download.)"""
        return sum(e.size for e in self.scans)

    @property
    def usable(self) -> bool:
        """Holds a scan with points in it; anything else can only be looked at."""
        return any(e.scanlines for e in self.scans)

    @property
    def title(self) -> str:
        return self.name or f"Scan {self.sequence}"

    def files(self, photos: bool = True) -> list[str]:
        """Names of the data files to download."""
        wanted = {SCAN, IMU}
        if photos:
            wanted |= {PHOTO, THERMAL}
        return [e.bin for e in self.entries if e.type in wanted]


def _entry(number: int, info: dict) -> Entry:
    kind = info.get("kind")
    photo = info.get("photo") or {}
    if _is_imu_item(info):
        kind = IMU
    elif kind == "photo" and photo.get("cam_id") not in (1, 2, 3):
        kind = OTHER                    # no camera: not a photo blk360tool can use
    elif kind not in (SCAN, PHOTO, THERMAL):
        kind = OTHER
    return Entry(
        number=number, type=kind, sequence=int(info["sequence"]),
        timestamp=info.get("timestamp") or 0, size=info.get("size") or 0,
        camera=photo.get("cam_id") or 0, azimuth=float(photo.get("azimuth") or 0.0),
        exposure=photo.get("exposure") or 0,
        scanlines=(info.get("scan") or {}).get("rows") or 0)


class Library:
    def __init__(self, root: str | Path, export_dir: str | Path | None = None):
        self.root = Path(root)
        self.export_dir = Path(export_dir) if export_dir else None
        self._cache: dict[str, tuple[float, int, object]] = {}
        self._lock = threading.Lock()

    def path(self, name: str) -> Path:
        return self.root / name

    def _read(self, path: Path, parse):
        """Parse a metadata file, re-reading it only when it has changed on disk."""
        try:
            stat = path.stat()
        except OSError:
            return None
        key = (stat.st_mtime, stat.st_size)
        with self._lock:
            hit = self._cache.get(path.name)
            if hit and hit[:2] == key:
                return hit[2]
        try:
            value = parse(str(path))
        except Exception:                    # truncated or damaged metadata is simply not an entry
            value = None
        with self._lock:
            self._cache[path.name] = (*key, value)
        return value

    # -- index ---------------------------------------------------------------------------
    def scans(self, remote: set[str] | None = None) -> list[Scan]:
        """All sequences, newest first.  ``remote`` is the scanner's file listing, or None when
        working from a folder alone."""
        found: dict[int, Scan] = {}
        names = sorted(p.name for p in self.root.iterdir()) if self.root.is_dir() else []
        local = set(names)
        for name in names:
            hit = _ENTRY.match(name)
            if not hit:
                continue
            info = self._read(self.root / name, _parse.parse_dataentry_proto)
            if not info or info.get("sequence") is None:
                continue
            entry = _entry(int(hit.group(1)), info)
            found.setdefault(entry.sequence, Scan(entry.sequence)).entries.append(entry)

        for scan in found.values():
            scan.entries.sort(key=lambda e: e.number)
            info = self._read(self.root / sequence_proto(scan.sequence),
                              _parse.parse_datasequence_proto)
            if info:
                scan.name = info.get("setup") or ""
                scan.serial = (info.get("device") or {}).get("serial", "")
            scan.state, scan.exports = self._state(scan, local, remote)
            if remote is not None:
                scan.on_scanner = any(e.bin in remote or entry_proto(e.number) in remote
                                      for e in scan.entries)
        return sorted(found.values(), key=lambda s: s.sequence, reverse=True)

    def _state(self, scan: Scan, local: set[str], remote: set[str] | None):
        exports = []
        if self.export_dir:
            for entry in scan.scans:
                for thermal in (False, True):
                    path = self.export_dir / export_name(scan.sequence, entry.number, thermal)
                    if path.exists():
                        exports.append(path)
        needed = set(scan.files(photos=False))
        if remote is not None:                 # only what exists somewhere counts as needed
            needed &= remote | local
        have = needed & local
        if exports:
            return EXPORTED, exports
        if needed and have == needed:
            return DOWNLOADED, exports
        if remote is not None and not any(e.bin in remote or entry_proto(e.number) in remote
                                          for e in scan.entries):
            return LOCAL_ONLY, exports
        return (PARTIAL if have else ON_SCANNER), exports

    def scan(self, sequence: int, remote: set[str] | None = None) -> Scan | None:
        return next((s for s in self.scans(remote) if s.sequence == sequence), None)

    def missing(self, scan: Scan, photos: bool = True, remote: set[str] | None = None) -> list[str]:
        """Data files of ``scan`` not yet in the library.  With the scanner's listing, files
        the scanner does not have (some entry types carry no data file) are left out."""
        return [n for n in scan.files(photos)
                if not self.path(n).exists() and (remote is None or n in remote)]

    # -- scanner mirror ------------------------------------------------------------------
    def sync_metadata(self, files, progress=None, cancel=None) -> set[str]:
        """Mirror the scanner's metadata files.  Returns the scanner's file listing."""
        remote = set(files.listdir())
        wanted = sorted(n for n in remote if _ENTRY.match(n) or _SEQUENCE.match(n))
        files.download(wanted, self.root, progress, cancel)
        return remote
