"""The scan index: what is on the scanner, what has been downloaded and what has been exported.

A library folder is laid out like the scanner's storage: ``dataentry_<n>.proto`` describes one
recorded item (scan, photo, IMU, position), ``dataentry_<n>.bin`` holds its data, and
``datasequence_<s>.proto`` describes one press of the button.  The small ``.proto`` files are
always mirrored; the ``.bin`` files are downloaded on request.  An SD-card copy or any folder with
these files works the same way, without a scanner.

Scanners count their files from 1, so the same name means something else on another scanner.  Every
scanner therefore has a folder of its own in the library, named after its serial number.
"""
from __future__ import annotations

import datetime as dt
import filecmp
import os
import re
import statistics
import threading
from dataclasses import dataclass, field
from pathlib import Path

from blk360tool import colour as _parse
from blk360tool.metadata import _is_imu_item

_ENTRY = re.compile(r"dataentry_(\d+)\.proto$")
_SEQUENCE = re.compile(r"datasequence_(\d+)\.proto$")
_ENTRY_FILE = re.compile(r"dataentry_(\d+)\.(?:proto|bin|bin\.part)$")
_E57_SERIAL = re.compile(rb"<sensorSerialNumber[^>]*>(?:<!\[CDATA\[)?([^<\]]*)")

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


def export_name(sequence: int, scan_entry: int, thermal: bool = False, scanner: str = "") -> str:
    """File name of an export.  ``scanner`` tells scans of different scanners apart."""
    return (f"blk360_{scanner + '_' if scanner else ''}seq{sequence:03d}_scan{scan_entry}"
            f"{'_thermal' if thermal else ''}.e57")


def panorama_name(sequence: int, scanner: str = "", kind: str = "jpg") -> str:
    return f"blk360_{scanner + '_' if scanner else ''}seq{sequence:03d}_panorama.{kind}"


def scanner_label(serial: str) -> str:
    """A serial number as part of a file name."""
    return re.sub(r"[^A-Za-z0-9-]+", "-", serial or "").strip("-")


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
    scanner: str = ""                    # short name of the scanner, part of file names
    library: "Library | None" = field(default=None, repr=False, compare=False)
    state: str = ON_SCANNER
    on_scanner: bool | None = None       # None: no scanner listing (folder source)
    exports: list[Path] = field(default_factory=list)
    missing_data: bool = True            # some of the point data is not here

    @property
    def key(self) -> tuple[str, int]:
        """Identifies the scan; the sequence number alone does not, see above."""
        return self.scanner, self.sequence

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
    """The files of one scanner in one folder.  ``scanner`` is the scanner's short name; without
    it (an SD-card copy, say) the serial number in the files is used."""

    def __init__(self, root: str | Path, export_dir: str | Path | None = None, scanner: str = ""):
        self.root = Path(root)
        self.export_dir = Path(export_dir) if export_dir else None
        self.scanner = scanner
        self._serials: dict[str, tuple[float, int, str]] = {}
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
        names = sorted(os.listdir(self.root)) if self.root.is_dir() else []
        local = set(names)
        for name in names:
            hit = _ENTRY.match(name)
            if not hit:
                continue
            info = self._read(self.root / name, _parse.parse_dataentry_proto)
            if not info or info.get("sequence") is None:
                continue
            entry = _entry(int(hit.group(1)), info)
            found.setdefault(entry.sequence, Scan(entry.sequence, library=self)
                             ).entries.append(entry)

        for scan in found.values():
            scan.entries.sort(key=lambda e: e.number)
            info = self._read(self.root / sequence_proto(scan.sequence),
                              _parse.parse_datasequence_proto)
            if info:
                scan.name = info.get("setup") or ""
                scan.serial = (info.get("device") or {}).get("serial", "")
            scan.scanner = self.scanner or scanner_label(scan.serial)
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
                    path = self.export_dir / export_name(scan.sequence, entry.number, thermal,
                                                         scan.scanner)
                    # exports of Lumen360 before 0.4 do not have the scanner in their name
                    old = self.export_dir / export_name(scan.sequence, entry.number, thermal)
                    if path.exists():
                        exports.append(path)
                    elif (scan.scanner == scanner_label(scan.serial)
                          and self._export_serial(old) in ("", scan.serial)):
                        exports.append(old)
        needed = set(scan.files(photos=False))
        if remote is not None:                 # only what exists somewhere counts as needed
            needed &= remote | local
        have = {n for n in needed & local if self._whole(scan, n)}
        scan.missing_data = not needed or have != needed
        if exports:
            return EXPORTED, exports
        if needed and have == needed:
            return DOWNLOADED, exports
        if remote is not None and not any(e.bin in remote or entry_proto(e.number) in remote
                                          for e in scan.entries):
            return LOCAL_ONLY, exports
        return (PARTIAL if needed & local else ON_SCANNER), exports

    def _export_serial(self, path: Path) -> str | None:
        """Serial number in an E57 file: "" when it has none, None when there is no file."""
        from blk360tool import clean_xml
        try:
            stat = path.stat()
        except OSError:
            return None
        hit = self._serials.get(path.name)
        if not hit or hit[:2] != (stat.st_mtime, stat.st_size):
            try:
                found = _E57_SERIAL.search(clean_xml(str(path)))
            except Exception:                # not a readable E57 file
                found = None
            hit = (stat.st_mtime, stat.st_size,
                   found.group(1).decode("utf-8", "replace").strip() if found else "")
            self._serials[path.name] = hit
        return hit[2]

    def _whole(self, scan: Scan, name: str) -> bool:
        """Is a downloaded file complete?  The size of point data is known from the metadata; a
        file fetched while the scanner was still writing it is shorter."""
        size = next((e.size for e in scan.scans if e.bin == name), 0)
        try:
            return self.path(name).stat().st_size >= size
        except OSError:
            return False

    def scan(self, sequence: int, remote: set[str] | None = None) -> Scan | None:
        return next((s for s in self.scans(remote) if s.sequence == sequence), None)

    def missing(self, scan: Scan, photos: bool = True, remote: set[str] | None = None) -> list[str]:
        """Data files of ``scan`` not yet in the library.  With the scanner's listing, files
        the scanner does not have (some entry types carry no data file) are left out, and files
        that are not complete are missing too."""
        return [n for n in scan.files(photos)
                if (not self.path(n).exists() if remote is None else
                    n in remote and not self._whole(scan, n))]

    # -- scanner mirror ------------------------------------------------------------------
    def sync_metadata(self, files, progress=None, cancel=None,
                      remote: set[str] | None = None) -> set[str]:
        """Mirror the scanner's metadata files.  Returns the scanner's file listing."""
        remote = set(files.listdir()) if remote is None else remote
        wanted = sorted(n for n in remote if is_metadata(n))
        files.download(wanted, self.root, progress, cancel)
        return remote

    def metadata_of(self, sequence: int, kinds=None) -> list[str]:
        """Names of the metadata files of a sequence that are here."""
        scan = self.scan(sequence)
        entries = [e for e in scan.entries if kinds is None or e.type in kinds] if scan else []
        return [n for n in [sequence_proto(sequence), *(entry_proto(e.number) for e in entries)]
                if self.path(n).exists()]


def is_metadata(name: str) -> bool:
    return bool(_ENTRY.match(name) or _SEQUENCE.match(name))


def newest_sequence(names) -> int | None:
    return max((int(m.group(1)) for m in map(_SEQUENCE.match, names) if m), default=None)


# -- one folder per scanner ------------------------------------------------------------------
def _parse_entry(path: Path) -> dict:
    try:
        return _parse.parse_dataentry_proto(str(path)) or {}
    except Exception:
        return {}


def _serial(path: Path) -> str:
    try:
        return (_parse.parse_datasequence_proto(str(path)).get("device") or {}).get("serial", "")
    except Exception:
        return ""


def stored(root: str | Path) -> list[tuple[Path, str]]:
    """Folder and short name of all scanners in a library; also ``root`` itself, without a name, if
    there are files left in it."""
    root = Path(root)
    if not root.is_dir():
        return []
    found = [(p, p.name) for p in sorted(root.iterdir())
             if p.is_dir() and not p.name.startswith(".")]
    if any(is_metadata(n) for n in os.listdir(root)):
        found.append((root, ""))
    return found


def folder_for(files, root: str | Path, remote: set[str], scratch: str | Path) -> Path:
    """The library folder of the scanner behind ``files``, whose listing is ``remote``.

    A scanner that was reset counts from 1 again.  Its numbers then mean other scans than those in
    its folder, which a comparison of one file shows; it gets another folder (``-2``, ``-3``, …).
    """
    root, scratch = Path(root), Path(scratch)
    sequences = sorted((n for n in remote if _SEQUENCE.match(n)), reverse=True,
                       key=lambda n: int(_SEQUENCE.match(n).group(1)))
    serial = ""
    for name in sequences[:3]:
        files.download([name], scratch)
        serial = scanner_label(_serial(scratch / name))
        if serial:
            break
    if not serial:
        return root / "unknown-scanner"
    entries = sorted((int(_ENTRY.match(n).group(1)) for n in remote if _ENTRY.match(n)),
                     reverse=True)
    for count in range(1, 1000):
        folder = root / (serial if count == 1 else f"{serial}-{count}")
        known = next((n for n in entries if (folder / entry_proto(n)).exists()), None)
        if known is None:
            break
        name = entry_proto(known)
        files.download([name], scratch)
        here, there = (_parse_entry(f / name) for f in (folder, scratch))
        if all(here.get(k) == there.get(k) for k in ("sequence", "timestamp")):
            break
    return folder


def sort_into_folders(root: str | Path) -> int:
    """Move the files of a library from before 0.4, which had all scanners in one folder, into a
    folder per scanner.  Returns how many were moved.

    Only files that clearly belong together are moved: an entry recorded at another time than the
    rest of its sequence comes from another scanner whose number was the same.
    """
    root = Path(root)
    if not root.is_dir():
        return 0
    names = [n for n in os.listdir(root) if _ENTRY_FILE.match(n) or _SEQUENCE.match(n)]
    if not names:
        return 0
    serials = {int(_SEQUENCE.match(n).group(1)): scanner_label(_serial(root / n))
               for n in names if _SEQUENCE.match(n)}
    groups: dict[int, dict[int, int]] = {}
    for name in names:
        hit = _ENTRY.match(name)
        info = _parse_entry(root / name) if hit else {}
        if serials.get(info.get("sequence")):
            groups.setdefault(info["sequence"], {})[int(hit.group(1))] = info.get("timestamp") or 0
    home = {}
    for sequence, entries in groups.items():
        middle = statistics.median_low(entries.values())
        home.update({number: serials[sequence] for number, when in entries.items()
                     if abs(when - middle) < 3 * 3600})
    moved = 0
    for name in names:
        hit = _ENTRY_FILE.match(name)
        label = (home.get(int(hit.group(1))) if hit
                 else serials[int(_SEQUENCE.match(name).group(1))])
        if not label:
            continue
        source, target = root / name, root / label / name
        target.parent.mkdir(exist_ok=True)
        if not target.exists():
            os.rename(source, target)
            moved += 1
        elif filecmp.cmp(source, target, shallow=False):
            source.unlink()
    return moved


# -- finding scans in the overview -------------------------------------------------------------
NEWEST, OLDEST, BY_NAME, LARGEST = "Newest first", "Oldest first", "Name", "Largest first"
ORDERS = (NEWEST, OLDEST, BY_NAME, LARGEST)
SHOW = {
    "All scans": lambda s: True,
    "Not downloaded": lambda s: s.usable and s.state in (ON_SCANNER, PARTIAL),
    "Downloaded": lambda s: s.usable and not s.missing_data,
    "Not exported": lambda s: s.usable and not s.exports,
    "Exported": lambda s: bool(s.exports),
    "Without scan data": lambda s: not s.usable,
}


def arrange(scans: list[Scan], text: str = "", show: str = "All scans", scanner: str = "",
            order: str = NEWEST) -> list[Scan]:
    """The scans that match, in order.  Every word of ``text`` must occur in the name, the number
    (``#12``) or the date (``2026-11-04``) of a scan."""
    def matches(scan: Scan) -> bool:
        when = scan.when.strftime("%Y-%m-%d %H:%M %A %B") if scan.when else ""
        about = f"{scan.title} #{scan.sequence} {when}".casefold()
        return all(word in about for word in text.casefold().split())

    def time(scan: Scan):
        return scan.when or dt.datetime.min, scan.sequence

    def natural(scan: Scan):
        return [(0, int(p), "") if p.isdigit() else (1, 0, p)
                for p in re.split(r"(\d+)", scan.title.casefold()) if p]

    chosen = [s for s in scans if SHOW[show](s) and scanner in ("", s.scanner) and matches(s)]
    chosen.sort(key=time, reverse=order != OLDEST)
    if order == BY_NAME:
        chosen.sort(key=natural)
    elif order == LARGEST:
        chosen.sort(key=lambda s: s.size, reverse=True)
    return chosen
