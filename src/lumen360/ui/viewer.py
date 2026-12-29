"""E57 point cloud viewer.  Runs as a program of its own:

    python -m lumen360.ui.viewer [file.e57]

The main window starts it as a separate process, so every viewer has its own OpenGL context and
memory, and a problem in one cannot take the app down.  It opens any E57 file, not only the
app's own exports: all scans in the file are shown together, each placed with its pose.

Needs the optional ``viewer`` extra (pyqtgraph, PyOpenGL).
"""
from __future__ import annotations

import os
import subprocess
import sys

import numpy as np

MAX_POINTS = 3_000_000
# Choices offered in the viewer; None shows every point in the file.
POINT_LIMITS = [("250 thousand", 250_000), ("1 million", 1_000_000), ("3 million", 3_000_000),
                ("5 million", 5_000_000), ("10 million", 10_000_000), ("20 million", 20_000_000),
                ("All points", None)]


def available() -> bool:
    try:
        import pyqtgraph.opengl  # noqa: F401
        return True
    except Exception:
        return False


def launch(path: str | os.PathLike | None = None) -> subprocess.Popen:
    """Start a viewer process, optionally on a file."""
    if getattr(sys, "frozen", False):
        command = [sys.executable, "--viewer"]
    else:
        command = [sys.executable, "-m", "lumen360.ui.viewer"]
    if path:
        command.append(str(path))
    return subprocess.Popen(command)


# ---------------------------------------------------------------------------- loading
def _unit(values: np.ndarray) -> np.ndarray:
    """Scale to 0..1.  Values already in that range are kept; anything else is stretched
    between its 1st and 99th percentile, which copes with the many intensity conventions."""
    values = np.asarray(values, np.float32)
    finite = values[np.isfinite(values)]
    if finite.size == 0:
        return np.zeros(len(values), np.float32)
    if finite.min() >= 0.0 and finite.max() <= 1.0:
        return np.nan_to_num(values)
    low, high = np.percentile(finite, [1, 99])
    return np.clip((np.nan_to_num(values, nan=low) - low) / max(high - low, 1e-9), 0, 1)


def load_e57(path: str, limit: int | None = MAX_POINTS) -> dict:
    """All scans of an E57 file as one cloud, thinned evenly to ``limit`` points (None = all).

    Returns ``xyz`` (float32, centred on ``origin``), ``intensity`` (0..1) or None, ``rgb``
    (0..1) or None, plus ``origin``, ``scans``, ``total`` (points in the file) and ``stations``
    (the scanner position of each scan, in the same centred coordinates).
    """
    import pye57
    e57 = pye57.E57(str(path))
    counts = [e57.get_header(i).point_count for i in range(e57.scan_count)]
    total = sum(counts)
    if total == 0:
        raise ValueError("this file contains no points")
    share = 1.0 if not limit or limit >= total else limit / total
    parts: dict[str, list] = {"xyz": [], "intensity": [], "rgb": []}
    stations = []
    origin = None
    for index, count in enumerate(counts):
        if count == 0:
            continue
        try:                                   # where the scanner stood for this scan
            stations.append(np.asarray(e57.get_header(index).translation, np.float64))
        except Exception:
            stations.append(np.zeros(3))
        try:
            data = e57.read_scan(index, intensity=True, colors=True, ignore_missing_fields=True)
        except Exception:
            # No usable pose, or an unusual layout: take the points as they are stored.
            data = e57.read_scan(index, intensity=True, colors=True, ignore_missing_fields=True,
                                 transform=False)
            stations[-1] = np.zeros(3)
        stored = len(data["cartesianX"])
        # Evenly spaced picks, so every part of every scan keeps its share of the points.
        pick = (slice(None) if share >= 1.0 else
                np.linspace(0, stored - 1, max(1, round(stored * share))).astype(np.int64))
        xyz = np.stack([data["cartesianX"], data["cartesianY"], data["cartesianZ"]], 1)[pick]
        keep = np.isfinite(xyz).all(1)
        xyz = xyz[keep]
        if origin is None and len(xyz):
            origin = np.median(xyz, 0)     # georeferenced files have huge coordinates
        # Centre before going to 32-bit, one scan at a time: a big file never exists in
        # 64-bit form as a whole.
        parts["xyz"].append((xyz - (origin if origin is not None else 0)).astype(np.float32))
        del xyz
        size = int(keep.sum())
        parts["intensity"].append(np.asarray(data["intensity"])[pick][keep]
                                  if "intensity" in data else None)
        if all(k in data for k in ("colorRed", "colorGreen", "colorBlue")):
            rgb = np.stack([data[k] for k in ("colorRed", "colorGreen", "colorBlue")],
                           1)[pick][keep].astype(np.float32)
            top = float(rgb.max()) if rgb.size else 0.0
            rgb /= 1.0 if top <= 1.0 else 255.0 if top <= 255.0 else 65535.0
            parts["rgb"].append(rgb)
        else:
            parts["rgb"].append(None)
        parts.setdefault("sizes", []).append(size)
    sizes = parts["sizes"]
    xyz = np.concatenate(parts["xyz"]) if len(parts["xyz"]) > 1 else parts["xyz"][0]
    parts["xyz"] = None
    if len(xyz) == 0 or origin is None:
        raise ValueError("this file contains no valid points")

    def merged(chunks, width):
        if all(c is None for c in chunks):
            return None
        filled = [c if c is not None else np.zeros((n, width) if width else n, np.float32)
                  for c, n in zip(chunks, sizes)]
        return np.concatenate(filled)

    intensity = merged(parts["intensity"], 0)
    return {"xyz": xyz,
            "intensity": _unit(intensity) if intensity is not None else None,
            "rgb": merged(parts["rgb"], 3),
            "origin": origin, "scans": len(counts), "total": total,
            "stations": [(p - origin).astype(np.float32) for p in stations]}


def modes(cloud: dict) -> list[str]:
    return ((["Colour"] if cloud["rgb"] is not None else [])
            + (["Intensity"] if cloud["intensity"] is not None else []) + ["Height"])


def colours(cloud: dict, mode: str, part: slice = slice(None)) -> np.ndarray:
    """RGBA for the points in ``part``."""
    xyz = cloud["xyz"][part]
    rgba = np.ones((len(xyz), 4), np.float32)
    if mode == "Colour" and cloud["rgb"] is not None:
        rgba[:, :3] = cloud["rgb"][part]
    elif mode == "Intensity" and cloud["intensity"] is not None:
        rgba[:, :3] = (cloud["intensity"][part] ** 0.6)[:, None]
    else:
        if "_height_range" not in cloud:       # one range for the whole cloud, found once
            z = cloud["xyz"][::max(1, len(cloud["xyz"]) // 2_000_000), 2]
            cloud["_height_range"] = tuple(np.percentile(z, [1, 99]))
        low, high = cloud["_height_range"]
        t = np.clip((xyz[:, 2] - low) / max(high - low, 1e-6), 0, 1)
        rgba[:, 0], rgba[:, 1], rgba[:, 2] = t, 1 - np.abs(2 * t - 1), 1 - t
    return rgba


# The graphics buffers hold at most 2 GB each (a 32-bit size), and one point takes 12 bytes of
# position and 16 of colour.  A cloud is therefore drawn as several pieces.
CHUNK_POINTS = 8_000_000
BYTES_PER_POINT = 70            # rough total while shown: arrays in memory plus on the card
ASK_ABOVE_POINTS = 40_000_000


def chunks(count: int, size: int | None = None) -> list[slice]:
    size = size or CHUNK_POINTS
    return [slice(start, min(start + size, count)) for start in range(0, count, size)]


# ---------------------------------------------------------------------------- walking
WALK_SPEED = 1.4            # metres per second, a walking pace
WALK_FOV = 75.0             # degrees, horizontal
# Seen from inside, fixed-size dots leave nearby surfaces see-through.  While walking, points
# have a real-world size instead, so close ones grow and close the gaps.
WALK_POINT_METRES = 0.008   # per unit of the "Point size" setting
WALK_KEYS = {"W": (1, 0, 0), "S": (-1, 0, 0), "D": (0, 1, 0), "A": (0, -1, 0),
             "E": (0, 0, 1), "Q": (0, 0, -1)}        # (forward, right, up)


def look_direction(yaw: float, pitch: float) -> np.ndarray:
    """Unit vector for a heading (degrees, counter-clockwise from +X) and a pitch (up is +)."""
    y, p = np.radians(yaw), np.radians(pitch)
    return np.array([np.cos(p) * np.cos(y), np.cos(p) * np.sin(y), np.sin(p)])


def walk_step(position: np.ndarray, yaw: float, keys: set[str], seconds: float,
              speed: float = WALK_SPEED) -> np.ndarray:
    """New position after holding ``keys`` for ``seconds``.  W/S and A/D move level with the
    floor whatever the pitch, like walking; E/Q go straight up and down."""
    move = np.sum([WALK_KEYS[k] for k in keys if k in WALK_KEYS], axis=0) if keys else np.zeros(3)
    if not np.any(move):
        return position
    y = np.radians(yaw)
    forward, right = np.array([np.cos(y), np.sin(y), 0.0]), np.array([np.sin(y), -np.cos(y), 0.0])
    step = forward * move[0] + right * move[1]
    length = np.linalg.norm(step)
    if length > 0:
        step /= length                     # diagonals are not faster
    step = step + np.array([0.0, 0.0, float(move[2])])
    return position + step * speed * seconds


# ---------------------------------------------------------------------------- window
def _window_class():
    import pyqtgraph.opengl as gl
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtGui import QAction, QKeySequence
    from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QFileDialog, QLabel,
                                   QMainWindow, QMessageBox, QToolBar)

    from math import radians, tan

    from PySide6.QtCore import QElapsedTimer, QTimer, Signal
    from PySide6.QtGui import QMatrix4x4, QVector3D

    class CloudView(gl.GLViewWidget):
        """The orbit view of pyqtgraph, plus a walk mode: the camera stands inside the cloud,
        the mouse looks around and W A S D move."""
        walk_changed = Signal()

        def __init__(self):
            super().__init__()
            self.walking = False
            self.position = np.zeros(3)
            self.yaw, self.pitch = 0.0, 0.0
            self.speed = WALK_SPEED
            self.held: set[str] = set()
            self.fast = False
            self._last_mouse = None
            self._clock = QElapsedTimer()
            self._ticker = QTimer(self)
            self._ticker.setInterval(16)
            self._ticker.timeout.connect(self._tick)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        def start_walk(self, position, yaw: float = 0.0):
            if not self.walking:
                self._orbit_fov = self.opts["fov"]
                self.opts["fov"] = WALK_FOV          # the point-size maths reads this
            self.walking = True
            self.position = np.asarray(position, float).copy()
            self.yaw, self.pitch = yaw, 0.0
            self.held.clear()
            self.setFocus()
            self.update()
            self.walk_changed.emit()

        def stop_walk(self):
            if self.walking:
                self.opts["fov"] = self._orbit_fov
            self.walking = False
            self.held.clear()
            self._ticker.stop()
            self.update()
            self.walk_changed.emit()

        # camera
        def viewMatrix(self):
            if not self.walking:
                return super().viewMatrix()
            eye = QVector3D(*map(float, self.position))
            target = eye + QVector3D(*map(float, look_direction(self.yaw, self.pitch)))
            matrix = QMatrix4x4()
            matrix.lookAt(eye, target, QVector3D(0, 0, 1))
            return matrix

        def projectionMatrix(self, region, viewport):
            if not self.walking:
                return super().projectionMatrix(region, viewport)
            x0, y0, w, h = viewport
            near, far = 0.05, 5000.0
            r = near * tan(0.5 * radians(WALK_FOV))
            t = r * h / w
            matrix = QMatrix4x4()
            matrix.frustum(r * ((region[0] - x0) * (2.0 / w) - 1),
                           r * ((region[0] + region[2] - x0) * (2.0 / w) - 1),
                           t * ((region[1] - y0) * (2.0 / h) - 1),
                           t * ((region[1] + region[3] - y0) * (2.0 / h) - 1), near, far)
            return matrix

        # input
        def _tick(self):
            seconds = min(self._clock.restart() / 1000.0, 0.1)
            self.position = walk_step(self.position, self.yaw, self.held, seconds,
                                      self.speed * (4 if self.fast else 1))
            self.update()
            self.walk_changed.emit()

        def keyPressEvent(self, event):
            if not self.walking:
                return super().keyPressEvent(event)
            key = event.text().upper()
            self.fast = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if key in WALK_KEYS:
                if not event.isAutoRepeat():
                    self.held.add(key)
                    if not self._ticker.isActive():
                        self._clock.start()
                        self._ticker.start()
            else:
                event.ignore()

        def keyReleaseEvent(self, event):
            if not self.walking:
                return super().keyReleaseEvent(event)
            self.fast = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            if not event.isAutoRepeat():
                self.held.discard(event.text().upper())
                if not self.held:
                    self._ticker.stop()

        def focusOutEvent(self, event):
            self.held.clear()
            self._ticker.stop()
            super().focusOutEvent(event)

        def mousePressEvent(self, event):
            self._last_mouse = event.position()
            if not self.walking:
                super().mousePressEvent(event)

        def mouseMoveEvent(self, event):
            if not self.walking:
                return super().mouseMoveEvent(event)
            if self._last_mouse is not None and event.buttons():
                delta = event.position() - self._last_mouse
                # Drag the scene, as in Street View: pulling right turns the view left.
                self.yaw = (self.yaw + delta.x() * 0.15) % 360
                self.pitch = float(np.clip(self.pitch + delta.y() * 0.15, -89, 89))
                self.update()
                self.walk_changed.emit()
            self._last_mouse = event.position()

        def wheelEvent(self, event):
            if not self.walking:
                return super().wheelEvent(event)
            self.speed = float(np.clip(self.speed * (1.001 ** event.angleDelta().y()), 0.1, 50))
            self.walk_changed.emit()

    class ViewerWindow(QMainWindow):
        def __init__(self, path: str | None = None):
            super().__init__()
            self.setWindowTitle("Lumen360 Viewer")
            self.resize(1200, 800)
            self.setAcceptDrops(True)
            self.cloud: dict | None = None
            self.items: list = []            # (scatter item, slice of the cloud)
            self.view = CloudView()
            self.station = 0
            self.setCentralWidget(self.view)
            self.mode = QComboBox()
            self.mode.currentTextChanged.connect(self._recolour)
            self.size = QDoubleSpinBox()
            self.size.setRange(0.5, 10.0)
            self.size.setSingleStep(0.5)
            self.size.setValue(1.5)
            self.size.valueChanged.connect(self._resize_points)
            self.store = QSettings("Lumen360", "Viewer")
            saved = self.store.value("point_limit", MAX_POINTS)
            saved = None if saved in (None, "all") else int(saved)
            self.limit = QComboBox()
            for label, value in POINT_LIMITS:
                self.limit.addItem(label, value)
            known = [value for _, value in POINT_LIMITS]
            self.limit.setCurrentIndex(known.index(saved) if saved in known
                                       else known.index(MAX_POINTS))
            self.limit.setToolTip("How many points to draw. More shows finer detail but needs "
                                  "more memory and a faster graphics card.")
            self.limit.currentIndexChanged.connect(self._limit_changed)
            self.info = QLabel("Open an E57 file, or drop one here")
            open_action = QAction("Open…", self)
            open_action.setShortcut(QKeySequence.StandardKey.Open)
            open_action.triggered.connect(lambda _=False: self.choose())
            reset = QAction("Reset View", self)
            reset.setShortcut("Ctrl+0")
            reset.triggered.connect(lambda _=False: self._frame())
            close = QAction("Close", self)
            close.setShortcut(QKeySequence.StandardKey.Close)
            close.triggered.connect(lambda _=False: self.close())
            self.walk = QAction("Walk", self)
            self.walk.setCheckable(True)
            self.walk.setShortcut("F")
            self.walk.setToolTip("Stand inside the scan where the scanner stood: drag to look "
                                 "around, W A S D to walk, Q / E down and up, Shift to run, "
                                 "wheel for speed (F)")
            self.walk.toggled.connect(self._walk_toggled)
            self.next_station = QAction("Next Scan Position", self)
            self.next_station.setShortcut("N")
            self.next_station.setToolTip("Jump to where the next scan in the file was taken (N)")
            self.next_station.triggered.connect(lambda _=False: self._go_station(self.station + 1))
            self.next_station.setEnabled(False)
            self.view.walk_changed.connect(self._walk_info)
            menu = self.menuBar().addMenu("File")
            menu.addActions([open_action, close])
            view_menu = self.menuBar().addMenu("View")
            view_menu.addActions([self.walk, self.next_station, reset])
            bar = QToolBar("View")
            bar.setMovable(False)
            self.addToolBar(bar)
            bar.addAction(open_action)
            bar.addSeparator()
            bar.addWidget(QLabel(" Show "))
            bar.addWidget(self.mode)
            bar.addWidget(QLabel("  Point size "))
            bar.addWidget(self.size)
            bar.addWidget(QLabel("  Points "))
            bar.addWidget(self.limit)
            bar.addSeparator()
            bar.addAction(self.walk)
            bar.addAction(self.next_station)
            bar.addAction(reset)
            self.walk_label = QLabel("")
            self.statusBar().addPermanentWidget(self.walk_label)
            self.statusBar().addWidget(self.info)
            self._pending = path

        def showEvent(self, event):
            super().showEvent(event)
            if self._pending:
                path, self._pending = self._pending, None
                from PySide6.QtCore import QTimer
                QTimer.singleShot(50, lambda: self.open(path))

        def choose(self):
            start = os.path.dirname(self.windowFilePath()) if self.windowFilePath() else ""
            path, _ = QFileDialog.getOpenFileName(self, "Open an E57 file", start,
                                                  "E57 point clouds (*.e57);;All files (*)")
            if path:
                self.open(path)

        # -- walking
        def _stations(self) -> list:
            return self.cloud["stations"] if self.cloud else []

        def _walk_toggled(self, on: bool):
            if on and self.cloud is None:
                self.walk.setChecked(False)
                return
            self.next_station.setEnabled(on and len(self._stations()) > 1)
            if on:
                self._go_station(self.station)
            else:
                self.view.stop_walk()
                self.walk_label.setText("")
            self._resize_points(self.size.value())

        def _go_station(self, index: int):
            stations = self._stations()
            if not stations:
                return
            self.station = index % len(stations)
            self.view.start_walk(stations[self.station], self.view.yaw)

        def _walk_info(self):
            if not self.view.walking:
                return
            x, y, z = self.view.position
            where = (f"position {self.station + 1} of {len(self._stations())}   ·   "
                     if len(self._stations()) > 1 else "")
            self.walk_label.setText(
                f"Walk: {where}drag to look, W A S D to move, Q/E down/up, Shift to run   ·   "
                f"{self.view.speed:.1f} m/s   ·   x {x:.1f}  y {y:.1f}  z {z:.1f} m")

        def _limit_changed(self, _index: int):
            value = self.limit.currentData()
            self.store.setValue("point_limit", "all" if value is None else value)
            if self.windowFilePath():
                self.open(self.windowFilePath(), keep_view=True)

        def _confirm_size(self, path: str) -> bool:
            """Ask before drawing a very large number of points."""
            try:
                import pye57
                e57 = pye57.E57(str(path))
                total = sum(e57.get_header(i).point_count for i in range(e57.scan_count))
            except Exception:
                return True                      # the loader reports what is wrong
            limit = self.limit.currentData()
            shown = total if limit is None else min(limit, total)
            if shown <= ASK_ABOVE_POINTS:
                return True
            answer = QMessageBox.question(
                self, "Many points",
                f"This will draw {shown / 1e6:.0f} million points, which needs roughly "
                f"{shown * BYTES_PER_POINT / 1e9:.0f} GB of memory and can make the view slow.\n\n"
                "Continue?")
            return answer == QMessageBox.StandardButton.Yes

        def open(self, path: str, keep_view: bool = False):
            if not self._confirm_size(path):
                if keep_view and self.cloud is not None:     # put the choice back
                    shown = len(self.cloud["xyz"])
                    known = [value for _, value in POINT_LIMITS]
                    fits = [i for i, v in enumerate(known) if v is not None and v >= shown]
                    self.limit.blockSignals(True)
                    self.limit.setCurrentIndex(fits[0] if fits else known.index(MAX_POINTS))
                    self.limit.blockSignals(False)
                return
            self.info.setText(f"Loading {os.path.basename(path)}…")
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QApplication.processEvents()
            try:
                cloud = load_e57(path, self.limit.currentData())
            except Exception as err:
                QApplication.restoreOverrideCursor()
                self.info.setText("Could not open the file")
                QMessageBox.warning(self, "Open E57", f"{os.path.basename(path)} could not be "
                                                      f"opened:\n\n{err}")
                return
            QApplication.restoreOverrideCursor()
            self.cloud = cloud
            self.setWindowFilePath(path)
            self.setWindowTitle(f"{os.path.basename(path)} – Lumen360 Viewer")
            wanted = self.mode.currentText()
            self.mode.blockSignals(True)
            self.mode.clear()
            self.mode.addItems(modes(cloud))
            if keep_view and wanted in modes(cloud):
                self.mode.setCurrentText(wanted)
            self.mode.blockSignals(False)
            for item, _ in self.items:
                self.view.removeItem(item)
            self.items = []
            mode = self.mode.currentText()
            for part in chunks(len(cloud["xyz"])):
                item = gl.GLScatterPlotItem(pos=cloud["xyz"][part], color=colours(cloud, mode, part),
                                            size=self.size.value(), pxMode=True)
                item.setGLOptions("opaque")
                self.view.addItem(item)
                self.items.append((item, part))
            self._resize_points(self.size.value())
            if not keep_view:
                self.station = 0
                if self.walk.isChecked():
                    self._go_station(0)
                self._frame()
            self.next_station.setEnabled(self.walk.isChecked() and len(cloud["stations"]) > 1)
            shown, total = len(cloud["xyz"]), cloud["total"]
            scans = f"{cloud['scans']} scan{'s' if cloud['scans'] != 1 else ''}"
            self.info.setText(f"{scans}, {total:,} points"
                              + (f" (showing {shown:,})" if shown < total else ""))

        def _frame(self):
            if self.cloud is None:
                return
            xyz = self.cloud["xyz"]
            sample = xyz[::max(1, len(xyz) // 200_000)]
            low, high = np.percentile(sample, [2, 98], axis=0)
            centre = (low + high) / 2
            from pyqtgraph import Vector
            self.view.setCameraPosition(pos=Vector(*map(float, centre)),
                                        distance=float(max(np.linalg.norm(high - low), 1.0) * 1.2),
                                        elevation=25, azimuth=-60)

        def _recolour(self, mode: str):
            if self.cloud is not None and mode:
                for item, part in self.items:
                    item.setData(color=colours(self.cloud, mode, part))

        def _resize_points(self, value: float):
            for item, _ in self.items:
                if self.view.walking:
                    item.setData(size=value * WALK_POINT_METRES, pxMode=False)
                else:
                    item.setData(size=value, pxMode=True)

        def dragEnterEvent(self, event):
            if any(url.toLocalFile().lower().endswith(".e57") for url in event.mimeData().urls()):
                event.acceptProposedAction()

        def dropEvent(self, event):
            for url in event.mimeData().urls():
                if url.toLocalFile().lower().endswith(".e57"):
                    self.open(url.toLocalFile())
                    break

    return ViewerWindow


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication, QMessageBox
    argv = list(sys.argv if argv is None else argv)
    app = QApplication(argv)
    app.setApplicationName("Lumen360 Viewer")
    if not available():
        QMessageBox.critical(None, "Lumen360 Viewer",
                             "The 3D viewer needs pyqtgraph and PyOpenGL (the 'viewer' extra).")
        return 1
    paths = [a for a in argv[1:] if not a.startswith("-")]
    window = _window_class()(paths[0] if paths else None)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
