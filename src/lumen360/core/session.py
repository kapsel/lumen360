"""Everything the user interface does, in one headless object.

A session works either against a scanner (its files over FTP, with a local library folder as
the mirror) or against a plain folder such as an SD-card copy.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from . import discovery, preview
from .config import ExportOptions, Settings
from .export import ExportProcess
from .jobs import Job, JobCancelled, JobQueue
from .library import Library, Scan
from .transfer import Cancelled, ScannerFiles

WARNING = "warning: "       # how blk360tool starts the messages that should not be missed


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
        self.library = Library(settings.library_dir, settings.export_dir)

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
        s = self.settings
        found = discovery.resolve(s.host, s.candidates, s.ftp_port)
        if found is None:
            tried = ", ".join(f"{host} ({link})" for host, link in s.candidates.items())
            raise NotConnected(f"no scanner found; tried {tried}")
        files = ScannerFiles(found.host, s.ftp_port)
        library = Library(s.library_dir, s.export_dir)
        remote = library.sync_metadata(files)
        self.folder, self.found, self.files, self.library, self.remote = (
            None, found, files, library, remote)
        return found

    def open_folder(self, folder: str | Path) -> None:
        self.disconnect()
        self.folder = Path(folder)
        self.library = Library(self.folder, self.settings.export_dir)

    def disconnect(self) -> None:
        self.folder = self.found = self.files = self.remote = None
        self.library = Library(self.settings.library_dir, self.settings.export_dir)

    # -- reading -------------------------------------------------------------------------
    def scans(self) -> list[Scan]:
        return self.library.scans(self.remote)

    def refresh(self) -> list[Scan]:
        if self.files is not None:
            self.remote = self.library.sync_metadata(self.files)
        return self.scans()

    def preview_paths(self, scan: Scan) -> preview.PreviewPaths:
        return preview.paths(self.settings.preview_dir, scan)

    # -- jobs ----------------------------------------------------------------------------
    def _fetch(self, job: Job, names: list[str], share: float = 1.0, base: float = 0.0) -> None:
        """Download names into the library, reporting progress on the job."""
        if not names:
            return
        if self.files is None:
            raise NotConnected("the scanner is not connected, and these files are not downloaded")
        total = len(names)
        index = {name: i for i, name in enumerate(names)}

        def progress(name: str, done: int, size: int | None):
            part = done / size if size else 0.0
            job.update(base + share * (index[name] + part) / total,
                       f"{index[name] + 1} of {total} files")

        self.files.download(names, self.library.root, progress, job.cancel_event)

    def download(self, scan: Scan, photos: bool = True) -> Job:
        library = self.library

        def run(job: Job):
            self._fetch(job, library.missing(scan, photos, self.remote))

        return self.queue.submit(Job(f"Download {scan.title}", run, "download", scan.sequence))

    def make_preview(self, scan: Scan) -> Job:
        library = self.library

        def run(job: Job):
            wanted = [n for n in preview.needed_files(scan) if not library.path(n).exists()]
            self._fetch(job, wanted, share=0.9)
            job.check_cancelled()
            job.update(0.9, "rendering")
            return preview.build(library, scan, self.settings.preview_dir)

        return self.queue.submit(Job(f"Preview {scan.title}", run, "preview", scan.sequence))

    def export(self, scan: Scan, options: ExportOptions | None = None,
               out_dir: str | Path | None = None) -> Job:
        """Download whatever the export needs, then convert."""
        library = self.library
        options = replace(options or self.settings.export)
        out_dir = Path(out_dir or self.settings.export_dir)

        def run(job: Job):
            # the photos also show whether an alignment correction is right
            needs_photos = options.colour or options.thermal or options.fix_alignment
            self._fetch(job, library.missing(scan, needs_photos, self.remote), share=0.5)
            job.check_cancelled()
            job.update(0.5, "converting")
            process = ExportProcess(library.root, scan.sequence, out_dir, options).start()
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

        return self.queue.submit(Job(f"Export {scan.title}", run, "export", scan.sequence))

    def close(self) -> None:
        self.queue.stop()
