"""E57 export, joining scans and large panoramas through blk360tool, in a process of its own.

A scan is some ten million points; converting in a separate process keeps the caller
responsive, gives the memory back when it ends, and makes cancelling a matter of stopping it.
"""
from __future__ import annotations

import glob
import multiprocessing
import os
import queue
import traceback
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from .config import ExportOptions
from .library import Library, export_name


# What blk360tool says about a misaligned scanner, in the words of the export window.
CONVERTER_HINT = "The option correct_alignment estimates and removes this"
ALIGNMENT_HINT = ('To fix it, export again with "Correct scanner misalignment" and '
                  '"Overwrite existing files" switched on')
ALREADY_EXPORTED = ('already exported, so nothing was corrected. Switch on "Overwrite existing '
                    'files" to replace the earlier export')


class ExportError(RuntimeError):
    pass


def export_scan(root: str | Path, sequence: int, out_dir: str | Path, options: ExportOptions,
                log: Callable[[str], None] = print, scanner: str = "") -> list[str]:
    """Convert one sequence in this process.  Returns the files written (none when they exist
    already and ``options.overwrite`` is off).  ``scanner`` becomes part of the file names."""
    from blk360tool import sequence as seq

    root, out_dir = str(root), Path(out_dir)
    try:
        scan_entry, scan_file = seq.scan_entry(root, sequence)
    except seq.SequenceError as err:
        raise ExportError(str(err)) from None
    if not os.path.exists(scan_file):
        raise ExportError(f"scan {sequence}: the scan data has not been downloaded")
    targets = {False: out_dir / export_name(sequence, scan_entry, False, scanner)}
    if options.thermal:
        targets[True] = out_dir / export_name(sequence, scan_entry, True, scanner)
    if not options.overwrite:
        targets = {k: p for k, p in targets.items() if not p.exists()}
        if not targets:
            log(f"warning: {ALREADY_EXPORTED}" if options.fix_alignment
                else f"scan {sequence}: already exported")
            return []
    try:
        capture = seq.convert_sequence(
            root, sequence, colour=options.colour, thermal=True in targets,
            blend=options.blend, auto_neutral=options.colour_correct, hdr=True,
            range_min=options.range_min, range_max=options.range_max,
            correct_alignment=options.fix_alignment,
            log=lambda text: log(str(text).replace(CONVERTER_HINT, ALIGNMENT_HINT)))
    except seq.SequenceError as err:
        raise ExportError(str(err)) from None
    if True in targets and capture.thermal_rgb is None:
        del targets[True]                        # no thermal frames in this sequence
    extra = {}
    if options.panorama:
        log("making the panorama")
        try:
            extra["panorama"] = seq.e57_panorama(capture, auto_neutral=options.colour_correct)
        except seq.SequenceError as err:
            log(f"warning: the file has no panorama: {err}")
    out_dir.mkdir(parents=True, exist_ok=True)
    correction = (capture.report.get("alignment") or {}).get("correction") or {}
    corrected = " (alignment corrected)" if correction.get("applied") else ""
    written = []
    for thermal, path in sorted(targets.items()):
        name = (f"BLK360 seq {sequence} scan {scan_entry}{corrected}"
                + (" (thermal)" if thermal else ""))
        partial = path.with_name(path.name + ".part")
        partial.unlink(missing_ok=True)
        log(f"writing {path.name}")
        seq.write_e57(capture, partial, thermal=thermal, name=name, **extra)
        os.replace(partial, path)
        written.append(str(path))
    return written


def join_scans(paths: list[str], labels: list[str], out_path: str | Path, partial: bool = False,
               log: Callable[[str], None] = print) -> list[str]:
    """Join exported scans into one E57 file in this process.  Returns the file written.  Unless
    ``partial``, nothing is written when one of them does not fit."""
    from blk360tool.scan_joining import NotJoined, join_e57
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    unfinished = out_path.with_name(out_path.name + ".part")
    try:
        report = join_e57(paths, unfinished, partial=partial, labels=labels, name=out_path.stem,
                          log=log)
    except NotJoined as err:
        raise ExportError(f"Nothing was written: {err}") from None
    for text in report["warnings"]:
        log(f"warning: {text}")
    if report["left_out"]:
        log("warning: left out because they do not fit: " + ", ".join(report["left_out"]))
    os.replace(unfinished, out_path)
    return [str(out_path)]


def save_panorama(root: str | Path, sequence: int, out_path: str | Path, width: int,
                  log: Callable[[str], None] = print) -> list[str]:
    """Write the panorama of one sequence as a JPEG or PNG file in this process."""
    from PIL import Image
    from .preview import NoPreview, render
    library, out_path = Library(root), Path(out_path)
    scan = library.scan(sequence)
    if scan is None:
        raise ExportError(f"scan {sequence}: not found")
    log("joining the photos")
    try:
        picture = render(library, scan, width)
    except NoPreview as err:
        raise ExportError(str(err)) from None
    log(f"writing {out_path.name}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    unfinished = out_path.with_name(out_path.name + ".part")
    if out_path.suffix.lower() == ".png":
        Image.fromarray(picture).save(unfinished, "PNG")
    else:
        Image.fromarray(picture).save(unfinished, "JPEG", quality=93, subsampling=0,
                                      xmp=_sphere(picture.shape[1], picture.shape[0]))
    os.replace(unfinished, out_path)
    return [str(out_path)]


def _sphere(width: int, height: int) -> bytes:
    """Tells photo programs that a picture is a full sphere, so they show it to look around in."""
    return (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" '
        'xmlns:GPano="http://ns.google.com/photos/1.0/panorama/" '
        'GPano:ProjectionType="equirectangular" GPano:UsePanoramaViewer="True" '
        f'GPano:FullPanoWidthPixels="{width}" GPano:FullPanoHeightPixels="{height}" '
        f'GPano:CroppedAreaImageWidthPixels="{width}" '
        f'GPano:CroppedAreaImageHeightPixels="{height}" '
        'GPano:CroppedAreaLeftPixels="0" GPano:CroppedAreaTopPixels="0"/></rdf:RDF></x:xmpmeta>'
    ).encode()


def _export(root, sequence, out_dir, options: dict, scanner, log):
    return export_scan(root, sequence, out_dir, ExportOptions(**options), log, scanner)


def _worker(task, args, messages):
    try:
        files = task(*args, log=lambda text: messages.put(("log", text)))
        messages.put(("done", files))
    except ExportError as err:
        messages.put(("error", str(err)))
    except BaseException as err:                 # anything unexpected from the converter
        messages.put(("error", f"{type(err).__name__}: {err}\n{traceback.format_exc(limit=3)}"))


class ConverterProcess:
    """One of the functions above running in a child process.  ``leftovers`` are the patterns of
    the unfinished files that it leaves in ``out_dir`` when it is stopped."""

    def __init__(self, task: Callable, args: tuple, out_dir: str | Path, leftovers: list[str]):
        context = multiprocessing.get_context("spawn")
        self.out_dir, self.leftovers = Path(out_dir), leftovers
        self.messages = context.Queue()
        self.process = context.Process(target=_worker, daemon=True,
                                       args=(task, args, self.messages))
        self.finished = False

    def start(self) -> "ConverterProcess":
        self.process.start()
        return self

    def poll(self, timeout: float = 0.2) -> tuple[str, object] | None:
        """Next ``("log", text)``, ``("done", files)`` or ``("error", text)``; None if nothing
        arrived in time.  After "done" or "error" the export is over."""
        if self.finished:
            return None
        try:
            message = self.messages.get(timeout=timeout)
        except queue.Empty:
            if self.process.is_alive() or not self.messages.empty():
                return None
            self.finished = True
            return "error", f"the conversion stopped unexpectedly (exit code {self.process.exitcode})"
        if message[0] in ("done", "error"):
            self.finished = True
            self.process.join(5)
        return message

    def cancel(self) -> None:
        self.finished = True
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(5)
        for pattern in self.leftovers:
            for leftover in self.out_dir.glob(pattern):
                leftover.unlink(missing_ok=True)

    def wait(self, on_log: Callable[[str], None] | None = None) -> list[str]:
        while True:
            message = self.poll(0.5)
            if message is None:
                continue
            kind, value = message
            if kind == "log":
                if on_log:
                    on_log(value)
            elif kind == "done":
                return value
            else:
                raise ExportError(value)


def _unfinished(name: str) -> list[str]:
    """Patterns for the file ``name`` while it is written, here and by blk360tool."""
    return [f"{name}.part", f".{name}.part.*.part"]


class ExportProcess(ConverterProcess):
    def __init__(self, root: str | Path, sequence: int, out_dir: str | Path,
                 options: ExportOptions, scanner: str = ""):
        stem = f"blk360_{glob.escape(scanner) + '_' if scanner else ''}seq{sequence:03d}_scan*"
        super().__init__(_export, (str(root), sequence, str(out_dir), asdict(options), scanner),
                         out_dir, _unfinished(f"{stem}.e57"))


class JoinProcess(ConverterProcess):
    def __init__(self, paths: list[str], labels: list[str], out_path: str | Path, partial: bool):
        out_path = Path(out_path)
        super().__init__(join_scans, (paths, labels, str(out_path), partial), out_path.parent,
                         _unfinished(glob.escape(out_path.name)))


class PanoramaProcess(ConverterProcess):
    def __init__(self, root: str | Path, sequence: int, out_path: str | Path, width: int):
        out_path = Path(out_path)
        super().__init__(save_panorama, (str(root), sequence, str(out_path), width),
                         out_path.parent, _unfinished(glob.escape(out_path.name)))
