"""The app's dialogs: export options and preferences."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

from ..core.config import ExportOptions, Settings
from ..core.discovery import AUTO
from ..core.library import Scan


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
        if not any(s.thermal_frames for s in scans):
            self.thermal.setChecked(False)
            self.thermal.setEnabled(False)
        form = QFormLayout()
        form.addRow("Maximum range", self.range_max)
        form.addRow("Save in", self.folder)
        layout = QVBoxLayout(self)
        for widget in (intro, self.colour, self.blend, self.correct, self.thermal,
                       self.alignment):
            layout.addWidget(widget)
        layout.addLayout(form)
        layout.addWidget(self.overwrite)
        layout.addWidget(_buttons(self, "Export"))

    def options(self) -> ExportOptions:
        return replace(self._base, colour=self.colour.isChecked(), blend=self.blend.isChecked(),
                       colour_correct=self.correct.isChecked(), thermal=self.thermal.isChecked(),
                       fix_alignment=self.alignment.isChecked(),
                       overwrite=self.overwrite.isChecked(),
                       range_max=None if self.range_max.value() == 45.0 else self.range_max.value())

    def out_dir(self) -> Path:
        return Path(self.folder.path())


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
