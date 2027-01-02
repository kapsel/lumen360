"""The scanner's file store: anonymous FTP, with resumable downloads.

Files are written as ``<name>.part`` and renamed when complete, so a file that exists under its
final name is always whole.  An interrupted download continues from the ``.part`` file.

``ftplib`` is used first.  When its socket is refused (macOS can deny a terminal-started Python
the local network) the same operations run through ``curl``.
"""
from __future__ import annotations

import ftplib
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

# progress(file name, bytes of this file so far, size of this file or None)
Progress = Callable[[str, int, int | None], None]


RETRY_WAITS = (0.5, 1, 2, 4, 8)      # seconds between attempts after a temporary refusal


class TransferError(ConnectionError):
    pass


class Cancelled(Exception):
    pass


class ScannerFiles:
    def __init__(self, host: str, port: int = 21, timeout: float = 20, use_curl: bool | None = None):
        self.host, self.port, self.timeout = host, port, timeout
        self.curl = shutil.which("curl")
        self.use_curl = use_curl            # None: decide on the first connection

    # -- connection ----------------------------------------------------------------------
    def _connect(self) -> ftplib.FTP | None:
        """An open FTP connection, or None when curl has to be used."""
        if self.use_curl:
            return None
        ftp = ftplib.FTP()
        try:
            ftp.connect(self.host, self.port, timeout=self.timeout)
            ftp.login()
            ftp.voidcmd("TYPE I")
        except (OSError, EOFError, ftplib.Error) as err:
            ftp.close()
            if self.use_curl is None and self.curl and self._curl_works():
                self.use_curl = True
                return None
            raise TransferError(f"cannot reach the scanner's files at {self.host}: {err}") from err
        self.use_curl = False
        return ftp

    def _url(self, name: str = "") -> str:
        return f"ftp://anonymous:@{self.host}:{self.port}/{name}"

    def _curl_works(self) -> bool:
        done = subprocess.run([self.curl, "-s", "-l", "-o", os.devnull, "--connect-timeout",
                               str(self.timeout), self._url()], capture_output=True)
        return done.returncode == 0

    # -- listing -------------------------------------------------------------------------
    def listdir(self) -> list[str]:
        ftp = self._connect()
        if ftp is None:
            done = subprocess.run([self.curl, "-s", "-l", "--connect-timeout", str(self.timeout),
                                   self._url()], capture_output=True, text=True)
            if done.returncode:
                raise TransferError(f"cannot list the scanner's files (curl exit {done.returncode})")
            return [line.strip() for line in done.stdout.splitlines() if line.strip()]
        try:
            with ftp:
                return [os.path.basename(name) for name in ftp.nlst()]
        except ftplib.error_perm as err:
            if str(err).startswith("550"):         # some servers answer 550 for an empty folder
                return []
            raise TransferError(str(err)) from err
        except (OSError, EOFError, ftplib.Error) as err:
            raise TransferError(str(err)) from err

    # -- download ------------------------------------------------------------------------
    def download(self, names: list[str], dest: str | os.PathLike,
                 progress: Progress | None = None,
                 cancel: threading.Event | None = None,
                 sizes: dict[str, int] | None = None, replace: bool = False) -> list[str]:
        """Fetch ``names`` into ``dest``; files already there are skipped, or fetched again with
        ``replace``.  Returns the names actually downloaded.  Raises :class:`Cancelled` when
        ``cancel`` is set."""
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        todo = [n for n in names if replace or not (dest / n).exists()]
        if not todo:
            return []
        progress = progress or (lambda *a: None)
        cancel = cancel or threading.Event()
        sizes = sizes or {}
        ftp = self._connect()
        try:
            for name in todo:
                if cancel.is_set():
                    raise Cancelled()
                part = dest / (name + ".part")
                if replace:
                    part.unlink(missing_ok=True)     # may be the start of an older version
                if ftp is None:
                    self._curl_fetch(name, part, sizes.get(name), progress, cancel)
                else:
                    self._ftp_fetch_retrying(ftp, name, part, sizes.get(name), progress, cancel)
                os.replace(part, dest / name)
        finally:
            if ftp is not None:
                ftp.close()
        return todo

    def _ftp_fetch_retrying(self, ftp, name, part: Path, size, progress, cancel):
        """The scanner's server briefly runs out of data ports when many small files are
        fetched in a row and answers 425.  That passes by itself: wait and ask again."""
        for wait in (*RETRY_WAITS, None):
            try:
                return self._ftp_fetch(ftp, name, part, size, progress, cancel)
            except TransferError as err:
                if wait is None or not isinstance(err.__cause__, ftplib.error_temp):
                    raise
                if cancel.wait(wait):
                    raise Cancelled() from None

    def _ftp_fetch(self, ftp, name, part: Path, size, progress, cancel):
        try:
            if size is None:
                try:
                    size = ftp.size(name)
                except ftplib.Error:
                    size = None
            offset = part.stat().st_size if part.exists() else 0
            if size is not None and offset > size:
                offset = 0                           # stale leftover: start again
            if size is not None and offset == size and size > 0:
                progress(name, size, size)
                return
            done = offset
            last = 0.0

            with open(part, "r+b" if offset else "wb") as out:
                out.seek(offset)

                def write(block: bytes):
                    nonlocal done, last
                    if cancel.is_set():
                        raise Cancelled()
                    out.write(block)
                    done += len(block)
                    now = time.monotonic()
                    if now - last > 0.1:
                        last = now
                        progress(name, done, size)

                ftp.retrbinary(f"RETR {name}", write, blocksize=65536, rest=offset or None)
            progress(name, done, size)
            if size is not None and done != size:
                raise TransferError(f"{name}: got {done} of {size} bytes")
        except Cancelled:
            ftp.close()                              # the data connection is mid-transfer
            raise
        except (OSError, EOFError, ftplib.Error) as err:
            raise TransferError(f"{name}: {err}") from err

    def _curl_fetch(self, name, part: Path, size, progress, cancel):
        process = subprocess.Popen(
            [self.curl, "-s", "-S", "--fail", "--connect-timeout", str(self.timeout),
             "-C", "-", "-o", str(part), self._url(name)],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            while process.poll() is None:
                if cancel.is_set():
                    process.kill()
                    process.wait()
                    raise Cancelled()
                if part.exists():
                    progress(name, part.stat().st_size, size)
                time.sleep(0.1)
        finally:
            if process.poll() is None:
                process.kill()
        if process.returncode:
            raise TransferError(f"{name}: curl exit {process.returncode} "
                                f"{(process.stderr.read() or '').strip()}")
        got = part.stat().st_size if part.exists() else 0
        progress(name, got, size)
        if size is not None and got != size:
            raise TransferError(f"{name}: got {got} of {size} bytes")
