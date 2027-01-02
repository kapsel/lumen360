"""Everything the user interface does, in one headless object.

A session works either against a scanner (its files over FTP, with a folder in the local library as
the mirror) or against a plain folder such as an SD-card copy.  Scans of other scanners that are in
the library are listed too; what has been downloaded of them can be used.
"""
from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import asdict, replace
from pathlib import Path

from . import discovery, preview
from .config import ExportOptions, Settings
from .export import ConverterProcess, ExportProcess, JoinProcess, PanoramaProcess
from .jobs import Job, JobCancelled, JobQueue
from .library import Library, Scan
from .transfer import Cancelled, ScannerFiles
from . import library as lib

WARNING = "warning: "       # how blk360tool starts the messages that should not be missed


# what Session.poll found out
SAME, CHANGED, FOUND, LOST = "same", "changed", "found", "lost"


class NotConnected(RuntimeError):
    pass


class Session:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.queue = JobQueue(cancelled_errors=(Cancelled,))
        self.folder: Path | None = None          # set when browsing a folder, not a scanner
        self.found: discovery.Found | None = None
        self.files: ScannerFiles | None = None
        self.remote: set[str] | None = None
        self._fresh: set[str] = set()            # metadata that may still change, see poll()
        self._failures = 0
        self._closing = False
        self._lock = threading.Lock()
        self._libraries: dict[tuple, Library] = {}         # kept: they remember what they read
        self._tidy()
        self.library = self._no_scanner()
        self.waiting: list[dict] = self._load_tasks()      # tasks of the last run, see resume()
        self.queue.listeners.append(lambda job: self._save_tasks())

    def _tidy(self) -> None:
        try:
            lib.sort_into_folders(self.settings.library_dir)
        except OSError:
            pass                                 # still usable as it is

    def _library(self, root: Path, scanner: str = "") -> Library:
        key = (root, self.settings.export_dir, scanner)
        if key not in self._libraries:
            self._libraries[key] = Library(*key)
        return self._libraries[key]

    def _no_scanner(self) -> Library:
        return self._library(self.settings.library_dir)

    # -- source --------------------------------------------------------------------------
    @property
    def connected(self) -> bool:
        return self.files is not None

    @property
    def source(self) -> str:
        if self.folder:
            return str(self.folder)
        if self.found:
            return f"{self.found.host} ({self.found.link})" if self.found.link else self.found.host
        return ""

    def connect(self) -> discovery.Found:
        """Find the scanner (Wi-Fi or Ethernet address, or the configured one) and mirror its
        metadata.  Blocking; run it off the user-interface thread."""
        return self._use(*self._reach())

    def _reach(self):
        s = self.settings
        found = discovery.resolve(s.host, s.candidates, s.ftp_port)
        if found is None:
            tried = ", ".join(f"{host} ({link})" for host, link in s.candidates.items())
            raise NotConnected(f"no scanner found; tried {tried}")
        files = ScannerFiles(found.host, s.ftp_port)
        self._tidy()
        remote = set(files.listdir())
        with tempfile.TemporaryDirectory(prefix="lumen360-") as scratch:
            folder = lib.folder_for(files, s.library_dir, remote, scratch)
        library = self._library(folder, folder.name)
        library.sync_metadata(files, remote=remote)
        newest = lib.newest_sequence(remote)     # may have been fetched while it was recorded
        if self._update(files, library, self._tell_tale(library, newest) & remote):
            self._update(files, library, set(library.metadata_of(newest)) & remote)
        return found, files, library, remote

    def _use(self, found, files, library, remote):
        self.folder, self.found, self.files, self.library, self.remote = (
            None, found, files, library, remote)
        self._fresh, self._failures = set(), 0
        return found

    @staticmethod
    def _tell_tale(library: Library, sequence: int | None) -> set[str]:
        """The metadata files that change while a scan is recorded."""
        return set(library.metadata_of(sequence, (lib.SCAN,))) if sequence is not None else set()

    @staticmethod
    def _update(files: ScannerFiles, library: Library, names: set[str]) -> bool:
        """Fetch metadata again.  Returns whether any of it is new or different."""
        if not names:
            return False
        changed = False
        library.root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="lumen360-") as scratch:
            files.download(sorted(names), scratch)
            for name in sorted(names):
                here, content = library.path(name), (Path(scratch) / name).read_bytes()
                if here.exists() and here.read_bytes() == content:
                    continue
                changed = True
                part = here.with_name(name + ".part")
                part.write_bytes(content)
                os.replace(part, here)
        return changed

    def open_folder(self, folder: str | Path) -> None:
        self.disconnect()
        self.folder = Path(folder)
        self.library = self._library(self.folder)

    def disconnect(self) -> None:
        self.folder = self.found = self.files = self.remote = None
        self._fresh, self._failures = set(), 0
        self.library = self._no_scanner()

    def poll(self) -> str:
        """Look whether the scanner has new scans, or whether a scanner can be reached when none is
        connected.  Blocking; to be called every now and then, off the user-interface thread.

        Metadata is fetched again until it stops changing: during a scan the scanner lists files
        that it has not finished.
        """
        if self.folder is not None or self._closing:
            return SAME
        if self.files is None:
            try:
                found = self._reach()
            except (NotConnected, OSError):
                return SAME
            if self.folder is not None or self.files is not None or self._closing:
                return SAME                      # another source was chosen meanwhile
            self._use(*found)
            return FOUND
        files, library, before = self.files, self.library, self.remote or set()
        try:
            remote = set(files.listdir())
            new = {n for n in remote - before if lib.is_metadata(n)}
            # a long scan changes only the files of the scan itself
            last = self._tell_tale(library, lib.newest_sequence(remote))
            changed = self._update(files, library, (self._fresh | new | last) & remote)
        except OSError:
            self._failures += 1
            if self._failures < 2 or self.files is not files:
                return SAME                      # may be a moment of bad reception
            self.disconnect()
            return LOST
        if self.files is not files:              # the source was changed meanwhile
            return SAME
        self._failures = 0
        self._fresh = new
        self.remote = remote
        return CHANGED if changed or remote != before else SAME

    # -- reading -------------------------------------------------------------------------
    def scans(self) -> list[Scan]:
        """The scans of the source, and without a folder opened also those of other scanners."""
        scans = self.library.scans(self.remote) if self.folder or self.connected else []
        if self.folder is None:
            for root, scanner in lib.stored(self.settings.library_dir):
                if not (self.connected and root == self.library.root):
                    scans += self._library(root, scanner).scans()
        return lib.arrange(scans)

    def _source(self, library: Library) -> set[str] | None:
        """The scanner's listing, if ``library`` belongs to the connected scanner."""
        return self.remote if self.connected and library.root == self.library.root else None

    def refresh(self) -> list[Scan]:
        if self.files is not None:
            self.remote = self.library.sync_metadata(self.files)
        return self.scans()

    def preview_paths(self, scan: Scan) -> preview.PreviewPaths:
        return preview.paths(self.settings.preview_dir, scan)

    # -- jobs ----------------------------------------------------------------------------
    def _fetch(self, job: Job, library: Library, names: list[str], share: float = 1.0,
               base: float = 0.0) -> None:
        """Download names into the library, reporting progress on the job."""
        if not names:
            return
        if self.files is None or library.root != self.library.root:
            raise NotConnected("the scanner is not connected, and these files are not downloaded")
        for name in names:                       # there, but not all of it
            library.path(name).unlink(missing_ok=True)
        total = len(names)
        index = {name: i for i, name in enumerate(names)}

        def progress(name: str, done: int, size: int | None):
            part = done / size if size else 0.0
            job.update(base + share * (index[name] + part) / total,
                       f"{index[name] + 1} of {total} files")

        self.files.download(names, library.root, progress, job.cancel_event)

    def _convert(self, job: Job, process: ConverterProcess, base: float):
        """Run a conversion to its end, with its messages on the job.  Returns its files."""
        job.update(base, "converting")
        process.start()
        try:
            while True:
                if job.cancel_event.is_set():
                    raise JobCancelled()
                message = process.poll(0.2)
                if message is None:
                    continue
                kind, value = message
                if kind == "log":
                    text = str(value).strip()
                    if text.startswith(WARNING):
                        job.warnings.append(text[len(WARNING):])
                    job.update(message=text)
                elif kind == "done":
                    return value
                else:
                    raise RuntimeError(value)
        finally:
            if not process.finished:
                process.cancel()

    def _spec(self, kind: str, scans: list[Scan], **details) -> dict:
        """What is needed to start a task again, see tasks of the last run."""
        return {"kind": kind, "scans": [[str(s.library.root), s.sequence] for s in scans
                                        if s.library], **details}

    def download(self, scan: Scan, photos: bool = True) -> Job:
        library = scan.library or self.library

        def run(job: Job):
            self._fetch(job, library, library.missing(scan, photos, self._source(library)))

        return self.queue.submit(Job(f"Download {scan.title}", run, "download", scan.key,
                                     self._spec("download", [scan], photos=photos)))

    def make_preview(self, scan: Scan) -> Job:
        library = scan.library or self.library

        def run(job: Job):
            wanted = [n for n in preview.needed_files(scan) if not library.path(n).exists()]
            self._fetch(job, library, wanted, share=0.9)
            job.check_cancelled()
            job.update(0.9, "rendering")
            return preview.build(library, scan, self.settings.preview_dir)

        return self.queue.submit(Job(f"Preview {scan.title}", run, "preview", scan.key,
                                     self._spec("preview", [scan])))

    def join(self, scans: list[Scan], out_path: str | Path, partial: bool = False) -> Job:
        """Join scans into one E57 file.  Those not exported yet are exported first, with the
        options of the last export.  Unless ``partial``, a scan that does not fit stops it."""
        scans = sorted(scans, key=lambda s: (s.when is not None and s.when.timestamp(), s.sequence))
        out_path = Path(out_path)
        options = replace(self.settings.export, thermal=False, overwrite=False)
        out_dir = self.settings.export_dir

        def run(job: Job):
            files = []
            for count, scan in enumerate(scans):
                done = [p for p in scan.exports if not p.stem.endswith("_thermal") and p.exists()]
                if not done:
                    at = 0.7 * count / len(scans)
                    made = self._export(job, scan, options, out_dir, at, 0.7 / len(scans))
                    done = made or [p for p in self._exports(scan)
                                    if not p.stem.endswith("_thermal")]
                files.append(str(done[0]))
                job.check_cancelled()
            labels = [f"{s.title} (#{s.sequence})" for s in scans]
            return self._convert(job, JoinProcess(files, labels, out_path, partial), 0.7)

        return self.queue.submit(Job(f"Join {len(scans)} scans: {out_path.stem}", run, "join",
                                     spec=self._spec("join", scans, out_path=str(out_path),
                                                     partial=partial)))

    def _exports(self, scan: Scan) -> list[Path]:
        again = scan.library.scan(scan.sequence) if scan.library else None
        return again.exports if again else []

    def save_panorama(self, scan: Scan, out_path: str | Path, width: int = 8192) -> Job:
        """Save the panorama as a picture.  The scan is downloaded too: its distances keep near
        objects from looking doubled."""
        library, out_path = scan.library or self.library, Path(out_path)

        def run(job: Job):
            names = {e.bin for e in scan.photos + scan.scans}
            missing = [n for n in library.missing(scan, True, self._source(library)) if n in names]
            self._fetch(job, library, missing, share=0.7)
            job.check_cancelled()
            return self._convert(job, PanoramaProcess(library.root, scan.sequence, out_path, width),
                                 0.7)

        return self.queue.submit(Job(
            f"Panorama {scan.title}", run, "panorama", scan.key,
            self._spec("panorama", [scan], out_path=str(out_path), width=width)))

    # -- tasks of the last run -----------------------------------------------------------
    @property
    def _tasks_file(self) -> Path:
        return self.settings.library_dir / "tasks.json"

    def _load_tasks(self) -> list[dict]:
        try:
            tasks = json.loads(self._tasks_file.read_text())
        except (OSError, ValueError):
            return []
        return [t for t in tasks if isinstance(t, dict)] if isinstance(tasks, list) else []

    def _save_tasks(self) -> None:
        """Keep the unfinished tasks on disk, for when the program is closed or stopped."""
        if self._closing:
            return
        with self._lock:
            tasks = self.waiting + [j.spec for j in list(self.queue.jobs) if j.active and j.spec]
            text = json.dumps(tasks, indent=1)
            if text == getattr(self, "_saved", None):
                return
            self._saved = text
            try:
                if not tasks:
                    self._tasks_file.unlink(missing_ok=True)
                    return
                self._tasks_file.parent.mkdir(parents=True, exist_ok=True)
                part = self._tasks_file.with_suffix(".tmp")
                part.write_text(text)
                os.replace(part, self._tasks_file)
            except OSError:
                pass

    def resume(self) -> list[Job]:
        """Start the tasks that were not finished the last time.  Those that need a scanner that is
        not connected stay in ``waiting``."""
        jobs, tasks, self.waiting = [], self.waiting, []
        for task in tasks:
            try:
                job = self._start_again(task)
            except (KeyError, TypeError, ValueError):
                continue                         # of another version, or its scans are gone
            if job is None:
                self.waiting.append(task)
            else:
                jobs.append(job)
        self._save_tasks()
        return jobs

    def _start_again(self, task: dict) -> Job | None:
        kind, scans = task["kind"], []
        if kind not in ("download", "preview", "export", "join", "panorama") or not task["scans"]:
            raise ValueError(kind)
        for root, sequence in task["scans"]:
            root = Path(root)
            here = self.connected and root == self.library.root
            inside = root.parent == self.settings.library_dir
            library = self.library if here else self._library(root, root.name if inside else "")
            scan = library.scan(sequence, self._source(library))
            if scan is None:
                raise ValueError("no such scan")
            if inside and not here and library.missing(scan):
                return None
            scans.append(scan)
        if kind == "download":
            return self.download(scans[0], bool(task["photos"]))
        if kind == "preview":
            return self.make_preview(scans[0])
        if kind == "export":
            return self.export(scans[0], ExportOptions(**task["options"]), task["out_dir"])
        if kind == "join":
            return self.join(scans, task["out_path"], bool(task["partial"]))
        return self.save_panorama(scans[0], task["out_path"], int(task["width"]))

    def forget_waiting(self) -> None:
        self.waiting = []
        self._save_tasks()

    def _export(self, job: Job, scan: Scan, options: ExportOptions, out_dir: Path,
                base: float = 0.0, share: float = 1.0) -> list[str]:
        """Download whatever the export needs, then convert."""
        library = scan.library or self.library
        # the photos also show whether an alignment correction is right
        needs_photos = (options.colour or options.thermal or options.fix_alignment
                        or options.panorama)
        self._fetch(job, library, library.missing(scan, needs_photos, self._source(library)),
                    share=0.5 * share, base=base)
        job.check_cancelled()
        return self._convert(job, ExportProcess(library.root, scan.sequence, out_dir, options,
                                                scan.scanner), base + 0.5 * share)

    def export(self, scan: Scan, options: ExportOptions | None = None,
               out_dir: str | Path | None = None) -> Job:
        options = replace(options or self.settings.export)
        out_dir = Path(out_dir or self.settings.export_dir)
        return self.queue.submit(Job(
            f"Export {scan.title}", lambda job: self._export(job, scan, options, out_dir), "export",
            scan.key, self._spec("export", [scan], options=asdict(options), out_dir=str(out_dir))))

    def close(self) -> None:
        """Stop.  Unfinished tasks stay on disk for :meth:`resume`."""
        self._save_tasks()
        self._closing = True
        self.queue.stop()
