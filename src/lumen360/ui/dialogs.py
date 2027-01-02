"""The app's dialogs: export options, joining scans, panoramas and preferences."""
from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from ..core.config import ExportOptions, Settings
from ..core.discovery import AUTO
from ..core.library import Scan, panorama_name


def _buttons(dialog: QDialog, ok_text: str) -> QDialogButtonBox:
    box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    box.button(QDialogButtonBox.StandardButton.Ok).setText(ok_text)
    box.accepted.connect(dialog.accept)
    box.rejected.connect(dialog.reject)
    return box


class FolderField(QWidget):
    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.edit = QLineEdit(path)
        browse = QPushButton("Choose…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.edit, 1)
        row.addWidget(browse)

    def _browse(self):
        chosen = QFileDialog.getExistingDirectory(self, "Choose a folder", self.edit.text())
        if chosen:
            self.edit.setText(chosen)

    def path(self) -> str:
        return self.edit.text().strip()


# ---------------------------------------------------------------------------- export
class ExportDialog(QDialog):
    def __init__(self, scans: list[Scan], options: ExportOptions, out_dir: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Export to E57")
        self._base = options
        count = len(scans)
        intro = QLabel(f"Export {scans[0].title if count == 1 else f'{count} scans'} as E57 "
                       "point clouds. Missing data is downloaded first.")
        intro.setWordWrap(True)
        self.colour = QCheckBox("Colour the points from the photos")
        self.colour.setChecked(options.colour)
        self.blend = QCheckBox("Blend overlapping photos (removes seams)")
        self.blend.setChecked(options.blend)
        self.correct = QCheckBox("Correct the colour cast (scene estimate)")
        self.correct.setChecked(options.colour_correct)
        self.thermal = QCheckBox("Also write a thermal-coloured copy")
        self.thermal.setChecked(options.thermal)
        self.alignment = QCheckBox("Correct scanner misalignment (only if the scan shows it)")
        self.alignment.setChecked(options.fix_alignment)
        self.alignment.setToolTip(
            "When a scanner's mirror has shifted since it was calibrated, points end up in\n"
            "slightly wrong directions, often by several centimetres.  This measures the shift\n"
            "from the scan itself, checks it against the photos and removes it.  Scans without\n"
            "the error stay as they are.  A corrected scan no longer lines up with exports from\n"
            "software that leaves the error in.")
        self.panorama = QCheckBox("Store the panorama in the file")
        self.panorama.setChecked(options.panorama)
        self.panorama.setToolTip(
            "Programs that support it show the panorama together with the points.\n"
            "The file gets about 1 MB larger and takes some 15 seconds longer to make.")
        self.overwrite = QCheckBox("Overwrite existing files")
        self.overwrite.setChecked(options.overwrite)
        self.range_max = QDoubleSpinBox()
        self.range_max.setRange(1.0, 60.0)
        self.range_max.setSuffix(" m")
        self.range_max.setValue(options.range_max or 45.0)
        self.folder = FolderField(str(out_dir))
        self.colour.toggled.connect(self.blend.setEnabled)
        self.colour.toggled.connect(self.correct.setEnabled)
        self.blend.setEnabled(options.colour)
        self.correct.setEnabled(options.colour)
        if not any(s.photos for s in scans):
            self.colour.setChecked(False)
            self.colour.setEnabled(False)
            self.colour.setText("Colour the points from the photos (these scans have no photos)")
            self.panorama.setChecked(False)
            self.panorama.setEnabled(False)
        if not any(s.thermal_frames for s in scans):
            self.thermal.setChecked(False)
            self.thermal.setEnabled(False)
        form = QFormLayout()
        form.addRow("Maximum range", self.range_max)
        form.addRow("Save in", self.folder)
        layout = QVBoxLayout(self)
        for widget in (intro, self.colour, self.blend, self.correct, self.thermal,
                       self.panorama, self.alignment):
            layout.addWidget(widget)
        layout.addLayout(form)
        layout.addWidget(self.overwrite)
        layout.addWidget(_buttons(self, "Export"))

    def options(self) -> ExportOptions:
        return replace(self._base, colour=self.colour.isChecked(), blend=self.blend.isChecked(),
                       colour_correct=self.correct.isChecked(), thermal=self.thermal.isChecked(),
                       fix_alignment=self.alignment.isChecked(),
                       panorama=self.panorama.isChecked(),
                       overwrite=self.overwrite.isChecked(),
                       range_max=None if self.range_max.value() == 45.0 else self.range_max.value())

    def out_dir(self) -> Path:
        return Path(self.folder.path())


# ---------------------------------------------------------------------------- joining
def file_name(text: str) -> str:
    """Typed text as a file name without folder or extension."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "-", text.strip()).strip(". ")
    return text[:-4].rstrip(". ") if text.lower().endswith(".e57") else text


class JoinDialog(QDialog):
    def __init__(self, scans: list[Scan], out_dir: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Join Scans")
        waiting = sum(not s.exports for s in scans)
        intro = QLabel(
            f"Find out how these {len(scans)} scans fit together and write them to one E57 file, "
            "each in its place. Scans can only be joined where they see the same walls and "
            "objects." + (f"\n\n{waiting} of them {'is' if waiting == 1 else 'are'} exported first, "
                          "with the settings of the last export." if waiting else ""))
        intro.setWordWrap(True)
        days = sorted(s.when for s in scans if s.when)
        self.name = QLineEdit(f"Model {days[0]:%Y-%m-%d}" if days else "Model")
        self.partial = QCheckBox("Leave out scans that do not fit")
        self.partial.setToolTip(
            "Off: nothing is written when a scan does not fit, and the task says which one.\n"
            "On: the largest group of scans that fit together is written.")
        self.folder = FolderField(str(out_dir))
        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Save in", self.folder)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(self.partial)
        layout.addWidget(_buttons(self, "Join"))
        self.setMinimumWidth(460)

    def out_path(self) -> Path:
        return Path(self.folder.path()) / f"{file_name(self.name.text())}.e57"

    def accept(self):
        if not file_name(self.name.text()):
            QMessageBox.warning(self, "Join Scans", "Enter a name for the file.")
        elif not self.out_path().exists() or QMessageBox.question(
                self, "Join Scans", f"{self.out_path().name} exists already. Replace it?"
        ) == QMessageBox.StandardButton.Yes:
            super().accept()


# ---------------------------------------------------------------------------- panorama
class PanoramaDialog(QDialog):
    WIDTHS = (4096, 8192, 12288)

    def __init__(self, scans: list[Scan], width: int, out_dir: Path, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Save Panorama")
        self.scans = scans
        count = len(scans)
        intro = QLabel(f"Save the panorama of {scans[0].title if count == 1 else f'{count} scans'} "
                       "as a picture of the full sphere. The scan is downloaded too, if it is not "
                       "here yet: its distances keep near objects from looking doubled.")
        intro.setWordWrap(True)
        self.width_ = QComboBox()
        for value in self.WIDTHS:
            self.width_.addItem(f"{value} × {value // 2}", value)
        self.width_.setCurrentIndex(max(0, self.width_.findData(width)))
        self.kind = QComboBox()
        self.kind.addItem("JPEG", "jpg")
        self.kind.addItem("PNG (no loss, large)", "png")
        self.folder = FolderField(str(out_dir))
        form = QFormLayout()
        form.addRow("Size", self.width_)
        form.addRow("Format", self.kind)
        form.addRow("Save in", self.folder)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addLayout(form)
        layout.addWidget(_buttons(self, "Save"))
        self.setMinimumWidth(460)

    def picture_width(self) -> int:
        return self.width_.currentData()

    def out_path(self, scan: Scan) -> Path:
        return Path(self.folder.path()) / panorama_name(scan.sequence, scan.scanner,
                                                        self.kind.currentData())

    def accept(self):
        there = [p for p in map(self.out_path, self.scans) if p.exists()]
        if not there or QMessageBox.question(
                self, "Save Panorama", (f"{there[0].name} exists" if len(there) == 1 else
                                        f"{len(there)} of the pictures exist") +
                " already. Replace?") == QMessageBox.StandardButton.Yes:
            super().accept()


# ---------------------------------------------------------------------------- settings
class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.settings = settings
        self.auto = QCheckBox("Find the scanner automatically ("
                              + ", ".join(f"{link} {host}" for host, link in settings.candidates.items())
                              + ")")
        self.auto.setChecked(settings.host == AUTO)
        self.host = QLineEdit("" if settings.host == AUTO else settings.host)
        self.host.setPlaceholderText("scanner address")
        self.host.setEnabled(settings.host != AUTO)
        self.auto.toggled.connect(lambda on: self.host.setEnabled(not on))
        self.home = FolderField(settings.home)
        form = QFormLayout()
        form.addRow(self.auto)
        form.addRow("Address", self.host)
        form.addRow("Data folder", self.home)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(_buttons(self, "Save"))

    def accept(self):
        if not self.auto.isChecked() and not self.host.text().strip():
            QMessageBox.warning(self, "Settings", "Enter the scanner's address, or let the app "
                                                  "find it automatically.")
            return
        super().accept()

    def apply(self) -> None:
        """Write the choices into the settings object."""
        self.settings.host = AUTO if self.auto.isChecked() else self.host.text().strip()
        self.settings.home = self.home.path() or self.settings.home
