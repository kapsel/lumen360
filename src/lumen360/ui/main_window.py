from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (QDockWidget, QFileDialog, QFormLayout, QHBoxLayout, QLabel,
                               QMainWindow, QMessageBox, QPushButton, QSplitter, QToolBar,
                               QVBoxLayout, QWidget)

from ..core import jobs as J
from ..core.config import APP, Settings
from ..core.library import Scan
from ..core.session import CHANGED, FOUND, LOST, Session
from . import viewer
from .bridge import Background, JobSignals
from .dialogs import ExportDialog, SettingsDialog
from .jobs_panel import JobsPanel
from .panorama_view import PanoramaView
from .scan_grid import ScanBrowser
from .dialogs import JoinDialog, PanoramaDialog

JOB_LABEL = {"download": "downloading", "preview": "preview…", "export": "exporting",
             "panorama": "panorama…"}
LOOK_EVERY = 15_000                  # ms between looks at the scanner for new scans


def human_size(count: int | None) -> str:
    if count is None:
        return "?"
    value = float(count)
    for unit in ("B", "kB", "MB", "GB"):
        if value < 1000 or unit == "GB":
            return f"{value:.0f} {unit}" if unit in ("B", "kB") else f"{value:.1f} {unit}"
        value /= 1000
    return ""


class DetailPane(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.panorama = PanoramaView()
        self.title = QLabel()
        self.title.setStyleSheet("font-size: 16pt; font-weight: 600;")
        self.title.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.fields = {key: QLabel() for key in ("When", "Scan", "Photos", "Scanner", "State",
                                                     "Files")}
        form = QFormLayout()
        for key, label in self.fields.items():
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(key, label)
        self.buttons = QHBoxLayout()
        layout = QVBoxLayout(self)
        layout.addWidget(self.panorama, 1)
        layout.addWidget(self.title)
        layout.addLayout(form)
        layout.addLayout(self.buttons)

    def add_button(self, action: QAction) -> None:
        button = QPushButton(action.text())
        button.clicked.connect(action.trigger)
        button.setEnabled(action.isEnabled())
        action.enabledChanged.connect(button.setEnabled)
        self.buttons.addWidget(button)

    def show_scans(self, scans: list[Scan], session: Session) -> None:
        if len(scans) != 1:
            self.panorama.show_picture(None, "Select a scan" if not scans
                                       else f"{len(scans)} scans selected")
            self.title.setText("" if not scans else f"{len(scans)} scans")
            for label in self.fields.values():
                label.setText("")
            return
        scan = scans[0]
        paths = session.preview_paths(scan)
        note = ("This scan has no photos." if not scan.photos else
                "No preview yet. Press Preview to fetch the photos and build one.")
        self.panorama.show_picture(str(paths.panorama) if paths.ready else None, note)
        self.title.setText(f"{scan.title}  <span style='color: gray'>#{scan.sequence}</span>")
        self.fields["Scanner"].setText(scan.scanner or "–")
        self.fields["When"].setText(scan.when.strftime("%A %d %B %Y, %H:%M") if scan.when else "–")
        points = ", ".join(f"entry {e.number}" for e in scan.scans) or "none"
        self.fields["Scan"].setText(
            f"{scan.scanlines} lines, {human_size(scan.size)} ({points})"
            if scan.usable else "no usable scan data (empty or aborted)")
        self.fields["Photos"].setText(
            f"{len(scan.photos)} photos{' (HDR)' if scan.hdr else ''}, "
            f"{len(scan.thermal_frames)} thermal frames")
        state = scan.state + ("" if scan.on_scanner is not False else ", no longer on the scanner")
        self.fields["State"].setText(state)
        self.fields["Files"].setText("<br>".join(str(p) for p in scan.exports) or "not exported")


class MainWindow(QMainWindow):
    def __init__(self, settings: Settings, session: Session | None = None,
                 auto_connect: bool = True):
        super().__init__()
        self.settings = settings
        self.session = session or Session(settings)
        self.background = Background(self)
        self.job_signals = JobSignals(self.session.queue, self)
        self.viewers: list = []          # viewer processes; they outlive this window
        self.connecting = False
        self.setWindowTitle(APP)
        self.resize(1360, 860)

        self.browser = ScanBrowser(self.session, settings.order)
        self.browser.order_changed.connect(self._order_changed)
        self.grid = self.browser.grid
        self.detail = DetailPane()
        splitter = QSplitter()
        splitter.addWidget(self.browser)
        splitter.addWidget(self.detail)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([850, 510])
        self.setCentralWidget(splitter)

        self.jobs = JobsPanel(self.session.queue)
        self.jobs.open_requested.connect(self._open_file)
        self.jobs_dock = QDockWidget("Tasks", self)
        self.jobs_dock.setWidget(self.jobs)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.jobs_dock)
        self.jobs_dock.hide()

        self.source_label = QLabel("Not connected")
        self.statusBar().addWidget(self.source_label)
        self.waiting_label = QLabel()
        self.waiting_label.linkActivated.connect(lambda _: self._forget_waiting())
        self.statusBar().addPermanentWidget(self.waiting_label)

        self._build_actions()
        self.grid.selection_changed.connect(self._selection_changed)
        self.grid.doubleClicked.connect(lambda _: self.act_preview.trigger())
        self.job_signals.changed.connect(self._job_changed)
        self._selection_changed([])
        self.looking = False
        self.timer = QTimer(self)
        self.timer.setInterval(LOOK_EVERY)
        self.timer.timeout.connect(self.look_for_changes)
        if auto_connect:
            QTimer.singleShot(0, self.connect_scanner)
            self.timer.start()

    # -- actions -------------------------------------------------------------------------
    def _action(self, text: str, slot, shortcut=None, tip: str = "") -> QAction:
        action = QAction(text, self)
        action.triggered.connect(lambda _=False: slot())
        if shortcut:
            action.setShortcut(shortcut)
        if tip:
            action.setToolTip(tip)
            action.setStatusTip(tip)
        return action

    def _build_actions(self):
        self.act_connect = self._action("Connect", self.connect_scanner, None,
                                        "Find the scanner on Wi-Fi or Ethernet and list its scans")
        self.act_folder = self._action("Open Folder…", self.open_folder, QKeySequence.StandardKey.Open,
                                       "Browse an SD-card copy or a folder of scanner files")
        self.act_refresh = self._action("Refresh", self.refresh, QKeySequence.StandardKey.Refresh)
        self.act_preview = self._action("Preview", self.do_preview, None,
                                        "Fetch the photos and build a panorama")
        self.act_download = self._action("Download", self.do_download, None,
                                         "Copy the scan and its photos to this computer")
        self.act_export = self._action("Export E57…", self.do_export, "Ctrl+E")
        self.act_join = self._action("Join Scans…", self.do_join, "Ctrl+J",
                                     "Find out how the selected scans fit together and write "
                                     "them to one E57 file")
        self.act_panorama = self._action("Save Panorama…", self.do_panorama, None,
                                         "Save the panorama as a large picture")
        self.act_view = self._action("View 3D", self.do_view, None,
                                     "Open the exported point cloud in the viewer")
        self.act_reveal = self._action("Show Files", self.do_reveal)
        self.act_open_e57 = self._action("Open E57 File…", self.do_open_e57, "Ctrl+Shift+O",
                                         "View any E57 point cloud, also from other software")
        self.act_new_viewer = self._action("New Viewer Window", self._launch_viewer)
        self.act_settings = self._action("Settings…", self.do_settings, QKeySequence.StandardKey.Preferences)
        self.act_tasks = self.jobs_dock.toggleViewAction()
        self.act_tasks.setText("Tasks")

        bar = QToolBar("Main")
        bar.setMovable(False)
        bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.addToolBar(bar)
        for action in (self.act_connect, self.act_folder, self.act_refresh, None,
                       self.act_preview, self.act_download, self.act_export, self.act_join,
                       self.act_panorama, None, self.act_tasks, self.act_settings):
            bar.addSeparator() if action is None else bar.addAction(action)
        for action in (self.act_preview, self.act_download, self.act_export, self.act_view,
                       self.act_reveal):
            self.detail.add_button(action)

        menu = self.menuBar()
        scanner = menu.addMenu("Scanner")
        scanner.addActions([self.act_connect, self.act_folder, self.act_refresh])
        scanner.addSeparator()
        scanner.addAction(self.act_settings)
        scan = menu.addMenu("Scan")
        scan.addActions([self.act_preview, self.act_download, self.act_export, self.act_view,
                         self.act_reveal])
        scan.addSeparator()
        scan.addActions([self.act_join, self.act_panorama])
        view = menu.addMenu("Viewer")
        view.addActions([self.act_open_e57, self.act_new_viewer])
        view.addSeparator()
        view.addAction(self.act_view)
        self.grid.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        self.grid.addActions(scan.actions())

    def _selection_changed(self, scans: list[Scan]):
        online = self.session.connected
        usable = [s for s in scans if s.usable]
        one = scans[0] if len(scans) == 1 else None
        self.act_preview.setEnabled(any(s.photos for s in scans))
        self.act_download.setEnabled(online and bool(usable))
        self.act_export.setEnabled(bool(usable))
        self.act_join.setEnabled(len(usable) > 1)
        self.act_panorama.setEnabled(any(s.photos for s in scans))
        self.act_view.setEnabled(bool(one and one.exports) and viewer.available())
        self.act_reveal.setEnabled(bool(one))
        self.act_refresh.setEnabled(self.session.connected or self.session.folder is not None)
        self.detail.show_scans(scans, self.session)

    # -- source --------------------------------------------------------------------------
    def connect_scanner(self):
        if self.connecting:
            return
        self.connecting = True
        self.act_connect.setEnabled(False)
        self.source_label.setText("Looking for the scanner…")
        self.background.run(self.session.connect, self._connected, self._connect_failed)

    def _connected(self, found):
        self.connecting = False
        self.act_connect.setEnabled(True)
        self._scanner_found()

    def _connect_failed(self, error: Exception):
        self.connecting = False
        self.act_connect.setEnabled(True)
        self.source_label.setText(f"Not connected: {error}")
        self.show_scans()               # what was downloaded earlier is still browsable
        self._resume()

    def _scanner_found(self):
        name = f"Scanner {self.session.library.scanner}" if self.session.library.scanner else "Scanner"
        self.source_label.setText(f"{name} at {self.session.source}")
        self.show_scans()
        self._resume()

    def look_for_changes(self):
        """New scans and a scanner that comes or goes show up by themselves."""
        if (self.connecting or self.looking or self.session.folder is not None
                or any(j.active for j in self.session.queue.jobs)):      # the link is in use
            return
        self.looking = True
        self.background.run(self.session.poll, self._looked, lambda err: self._looked(None))

    def _looked(self, found):
        self.looking = False
        if self.connecting or self.session.folder is not None:
            return
        if found == FOUND:
            self._scanner_found()
        elif found == CHANGED:
            self.show_scans()
        elif found == LOST:
            self.source_label.setText("The scanner does not answer any more. "
                                      "Lumen360 connects again when it is back.")
            self.show_scans()

    def _resume(self):
        """Go on with the tasks of the last run."""
        self.session.resume()
        count = len(self.session.waiting)
        self.waiting_label.setText("" if not count else (
            f"{count} unfinished task{'s' if count > 1 else ''} will go on when their scanner is "
            "connected  (<a href='forget'>forget</a>)"))

    def _forget_waiting(self):
        self.session.forget_waiting()
        self.waiting_label.clear()

    def _order_changed(self, order: str):
        self.settings.order = order
        self.settings.save()

    def open_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Folder with scanner files")
        if not folder:
            return
        self.session.open_folder(folder)
        self.source_label.setText(f"Folder {folder}")
        self.show_scans()

    def show_scans(self):
        self.browser.set_scans(self.session.scans())

    def refresh(self):
        self.background.run(self.session.refresh, lambda scans: self.browser.set_scans(scans),
                            lambda err: self.source_label.setText(f"Refresh failed: {err}"))

    # -- jobs ----------------------------------------------------------------------------
    def _job_changed(self, job: J.Job):
        self.jobs.on_job(job)
        if job.state in (J.QUEUED, J.RUNNING):
            self.jobs_dock.show()
        model = self.grid.scan_model
        if job.scan is not None:
            if job.active:
                model.busy[job.scan] = JOB_LABEL.get(job.kind, job.kind)
                model.touch(job.scan)
            else:
                model.busy.pop(job.scan, None)
        if not job.active:
            self.show_scans()

    def do_preview(self):
        for scan in self.grid.selected():
            if scan.photos:
                self.session.make_preview(scan)

    def do_download(self):
        for scan in self.grid.selected():
            if scan.usable:
                self.session.download(scan)

    def do_export(self):
        scans = [s for s in self.grid.selected() if s.usable]
        if not scans:
            return
        dialog = ExportDialog(scans, self.settings.export, self.settings.export_dir, self)
        if dialog.exec():
            self.settings.export = dialog.options()
            self.settings.save()
            for scan in scans:
                self.session.export(scan, dialog.options(), dialog.out_dir())

    def do_join(self):
        scans = [s for s in self.grid.selected() if s.usable]
        if len(scans) < 2:
            return
        dialog = JoinDialog(scans, self.settings.export_dir, self)
        if dialog.exec():
            self.session.join(scans, dialog.out_path(), dialog.partial.isChecked())

    def do_panorama(self):
        scans = [s for s in self.grid.selected() if s.photos]
        if not scans:
            return
        dialog = PanoramaDialog(scans, self.settings.panorama_width, self.settings.export_dir, self)
        if dialog.exec():
            self.settings.panorama_width = dialog.picture_width()
            self.settings.save()
            for scan in scans:
                self.session.save_panorama(scan, dialog.out_path(scan), dialog.picture_width())

    def _open_file(self, path: str):
        if path.lower().endswith(".e57"):
            self._launch_viewer(path)
        else:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _launch_viewer(self, path=None):
        if not viewer.available():
            QMessageBox.warning(self, "E57 Viewer", "The 3D viewer needs pyqtgraph and PyOpenGL "
                                                    "(install the 'viewer' extra).")
            return
        try:
            self.viewers.append(viewer.launch(path))
        except OSError as err:
            QMessageBox.warning(self, "E57 Viewer", f"The viewer could not be started:\n{err}")
        self.viewers = [p for p in self.viewers if p.poll() is None]

    def do_view(self):
        scans = self.grid.selected()
        if len(scans) == 1 and scans[0].exports:
            self._launch_viewer(scans[0].exports[0])

    def do_open_e57(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open an E57 file", str(self.settings.export_dir),
                                              "E57 point clouds (*.e57);;All files (*)")
        if path:
            self._launch_viewer(path)

    def do_reveal(self):
        scans = self.grid.selected()
        if len(scans) == 1:
            target = scans[0].exports[0].parent if scans[0].exports else scans[0].library.root
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def do_settings(self):
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            before = (self.settings.host, self.settings.home)
            dialog.apply()
            self.settings.save()
            if (self.settings.host, self.settings.home) != before:
                self.session.disconnect()
                self.connect_scanner()

    def closeEvent(self, event):
        active = [j for j in self.session.queue.jobs if j.active]
        if active and QMessageBox.question(
                self, APP, f"{len(active)} task(s) are not finished. Quit now? They go on the "
                           "next time Lumen360 is started."
        ) != QMessageBox.StandardButton.Yes:
            event.ignore()
            return
        self.timer.stop()
        self.session.close()
        self.background.pool.waitForDone(3000)
        super().closeEvent(event)
