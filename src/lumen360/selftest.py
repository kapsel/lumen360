"""``lumen360 --self-test``: check that an installed or packaged app has everything it needs.

Used by the release builds; needs no scanner and no scan data.  The report goes to standard
output and, when ``LUMEN360_SELFTEST_LOG`` names a file, also there (a windowed app on Windows has
no standard output).  With ``LUMEN360_TEST_DATA`` pointing at scanner files it also exports
sequence 14 for real.
"""
from __future__ import annotations

import os
import sys
import tempfile
import traceback


_LOG: list[str] = []


def say(text: str) -> None:
    _LOG.append(text)
    if sys.stdout is not None:
        print(text, flush=True)


def _check(name, fn, failures):
    try:
        fn()
        say(f"ok    {name}")
    except Exception:                                   # report everything, then fail
        failures.append(name)
        say(f"FAIL  {name}\n{traceback.format_exc()}")


def _qt():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from .core.config import Settings
    from .ui.main_window import MainWindow
    window = MainWindow(Settings(candidates={}, home=tempfile.mkdtemp()), auto_connect=False)
    window.session.close()
    del app


def _converter():
    import numpy as np
    from blk360tool import colour, sequence
    assert colour.jpeg12_backend() == "imagecodecs"
    import imagecodecs
    # a 12-bit, 4-component JPEG like the scanner's photos
    data = imagecodecs.jpeg8_encode(np.full((16, 16, 4), 1000, np.uint16), bitspersample=12)
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as f:
        f.write(bytes(data))
    try:
        planes = colour.decode_jpeg12(f.name, use_cache=False)
        assert planes.shape == (4, 16, 16) and abs(int(planes.max()) - 1000) <= 2
    finally:
        os.unlink(f.name)
    assert sequence.level_rotation is not None


def _export_process():
    from .core.config import ExportOptions
    from .core.export import ExportError, ExportProcess
    folder = tempfile.mkdtemp()
    try:
        ExportProcess(folder, 1, folder, ExportOptions()).start().wait()
    except ExportError as err:                          # the child ran and found no scan
        assert "no scan entry" in str(err), err
    else:
        raise AssertionError("the export of an empty folder succeeded")


def _viewer():
    import numpy as np
    import pye57
    from .ui import viewer
    assert viewer.available()
    path = os.path.join(tempfile.mkdtemp(), "t.e57")
    e57 = pye57.E57(path, mode="w")
    e57.write_scan_raw({"cartesianX": np.arange(10.0), "cartesianY": np.zeros(10),
                        "cartesianZ": np.zeros(10)})
    e57.close()
    assert viewer.load_e57(path)["total"] == 10


def _real_export():
    from .core.config import ExportOptions
    from .core.export import ExportProcess
    out = tempfile.mkdtemp()
    files = ExportProcess(os.environ["LUMEN360_TEST_DATA"], 14, out,
                          ExportOptions(thermal=True)).start().wait()
    assert len(files) == 2 and all(os.path.getsize(f) > 10**7 for f in files), files
    say(f"      wrote {', '.join(os.path.basename(f) for f in files)}")


def run() -> int:
    from . import __version__
    say(f"Lumen360 {__version__} self-test ({sys.platform})")
    failures: list[str] = []
    checks = [("user interface", _qt), ("converter and photo decoding", _converter),
              ("export in a child process", _export_process), ("3D viewer", _viewer)]
    if os.environ.get("LUMEN360_TEST_DATA"):
        checks.append(("export of sequence 14", _real_export))
    for name, fn in checks:
        _check(name, fn, failures)
    say("self-test " + ("passed" if not failures else f"FAILED: {', '.join(failures)}"))
    log = os.environ.get("LUMEN360_SELFTEST_LOG")
    if log:
        with open(log, "w", encoding="utf-8") as f:
            f.write("\n".join(_LOG) + "\n")
    return 1 if failures else 0
