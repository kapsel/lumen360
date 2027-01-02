"""E57 export through blk360tool, in a process of its own.

A scan is some ten million points; converting in a separate process keeps the caller
responsive, gives the memory back when it ends, and makes cancelling a matter of stopping it.
"""
from __future__ import annotations

import multiprocessing
import os
import queue
import traceback
from dataclasses import asdict
from pathlib import Path
from typing import Callable

from .config import ExportOptions
from .library import export_name


# What blk360tool says about a misaligned scanner, in the words of the export window.
CONVERTER_HINT = "The option correct_alignment estimates and removes this"
ALIGNMENT_HINT = ('To fix it, export again with "Correct scanner misalignment" and '
                  '"Overwrite existing files" switched on')
ALREADY_EXPORTED = ('already exported, so nothing was corrected. Switch on "Overwrite existing '
                    'files" to replace the earlier export')


class ExportError(RuntimeError):
    pass


def export_scan(root: str | Path, sequence: int, out_dir: str | Path, options: ExportOptions,
                log: Callable[[str], None] = print) -> list[str]:
    """Convert one sequence in this process.  Returns the files written (none when they exist
    already and ``options.overwrite`` is off)."""
    from blk360tool import sequence as seq

    root, out_dir = str(root), Path(out_dir)
    try:
        scan_entry, scan_file = seq.scan_entry(root, sequence)
    except seq.SequenceError as err:
        raise ExportError(str(err)) from None
    if not os.path.exists(scan_file):
        raise ExportError(f"scan {sequence}: the scan data has not been downloaded")
    targets = {False: out_dir / export_name(sequence, scan_entry)}
    if options.thermal:
        targets[True] = out_dir / export_name(sequence, scan_entry, thermal=True)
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
        seq.write_e57(capture, partial, thermal=thermal, name=name)
        os.replace(partial, path)
        written.append(str(path))
    return written


def _worker(root, sequence, out_dir, options: dict, messages):
    try:
        files = export_scan(root, sequence, out_dir, ExportOptions(**options),
                            log=lambda text: messages.put(("log", text)))
        messages.put(("done", files))
    except ExportError as err:
        messages.put(("error", str(err)))
    except BaseException as err:                 # anything unexpected from the converter
        messages.put(("error", f"{type(err).__name__}: {err}\n{traceback.format_exc(limit=3)}"))


class ExportProcess:
    """One export running in a child process."""

    def __init__(self, root: str | Path, sequence: int, out_dir: str | Path,
                 options: ExportOptions):
        context = multiprocessing.get_context("spawn")
        self.sequence = sequence
        self.out_dir = Path(out_dir)
        self.messages = context.Queue()
        self.process = context.Process(
            target=_worker, daemon=True,
            args=(str(root), sequence, str(out_dir), asdict(options), self.messages))
        self.finished = False

    def start(self) -> "ExportProcess":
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
            return "error", f"the export stopped unexpectedly (exit code {self.process.exitcode})"
        if message[0] in ("done", "error"):
            self.finished = True
            self.process.join(5)
        return message

    def cancel(self) -> None:
        self.finished = True
        if self.process.is_alive():
            self.process.terminate()
            self.process.join(5)
        for leftover in self.out_dir.glob(f"blk360_seq{self.sequence:03d}_*.e57.part"):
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
