"""The scan overview: one card per sequence with its panorama thumbnail."""
from __future__ import annotations

from PySide6.QtCore import (QAbstractListModel, QModelIndex, QRect, QSize, Qt, Signal)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPalette, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate

from ..core import library as lib
from ..core.library import Scan

SCAN_ROLE = Qt.ItemDataRole.UserRole
CARD = QSize(276, 214)
THUMB = QSize(256, 128)
STATE_COLOURS = {lib.ON_SCANNER: "#6b7280", lib.PARTIAL: "#b45309", lib.DOWNLOADED: "#1d4ed8",
                 lib.EXPORTED: "#15803d", lib.LOCAL_ONLY: "#6b7280"}


def describe(scan: Scan) -> str:
    parts = [scan.when.strftime("%Y-%m-%d %H:%M") if scan.when else "no date"]
    if scan.photos:
        parts.append("HDR" if scan.hdr else "photos")
    if scan.thermal_frames:
        parts.append("thermal")
    return "  ·  ".join(parts)


class ScanModel(QAbstractListModel):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.scans: list[Scan] = []
        self._thumbs: dict[int, tuple[float, QPixmap]] = {}
        self.busy: dict[int, str] = {}          # sequence -> what is running for it

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.scans)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        scan = self.scans[index.row()]
        if role == SCAN_ROLE:
            return scan
        if role == Qt.ItemDataRole.DisplayRole:
            return scan.title
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{scan.title}\n{describe(scan)}\n{scan.state}"
        return None

    def set_scans(self, scans: list[Scan]) -> None:
        self.beginResetModel()
        self.scans = scans
        self.endResetModel()

    def thumbnail(self, scan: Scan) -> QPixmap | None:
        path = self.session.preview_paths(scan).thumbnail
        try:
            stamp = path.stat().st_mtime
        except OSError:
            return None
        hit = self._thumbs.get(scan.sequence)
        if hit and hit[0] == stamp:
            return hit[1]
        pixmap = QPixmap(str(path))
        if pixmap.isNull():
            return None
        self._thumbs[scan.sequence] = (stamp, pixmap)
        return pixmap

    def touch(self, sequence: int | None) -> None:
        """Repaint the card of one sequence (its job or preview changed)."""
        for row, scan in enumerate(self.scans):
            if sequence is None or scan.sequence == sequence:
                index = self.index(row)
                self.dataChanged.emit(index, index)


class CardDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        return CARD

    def paint(self, painter: QPainter, option, index):
        scan: Scan = index.data(SCAN_ROLE)
        model: ScanModel = index.model()
        palette: QPalette = option.palette
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = option.rect.adjusted(5, 5, -5, -5)
        painter.setPen(QPen(palette.highlight().color() if selected else palette.mid().color(),
                            2 if selected else 1))
        painter.setBrush(palette.base())
        painter.drawRoundedRect(card, 8, 8)

        picture = QRect(card.left() + 5, card.top() + 5, THUMB.width(), THUMB.height())
        clip = QPainterPath()
        clip.addRoundedRect(picture, 5, 5)
        painter.setClipPath(clip)
        thumb = model.thumbnail(scan)
        if thumb is not None:
            painter.drawPixmap(picture, thumb)
        else:
            painter.fillRect(picture, palette.alternateBase())
            painter.setPen(palette.placeholderText().color())
            note = ("No photos" if not scan.photos else "No preview yet")
            painter.drawText(picture, Qt.AlignmentFlag.AlignCenter, note)
        painter.setClipping(False)

        busy = model.busy.get(scan.sequence)
        label = busy or (scan.state if scan.usable else "no scan data")
        colour = QColor("#7c3aed") if busy else QColor(
            STATE_COLOURS.get(scan.state, "#6b7280") if scan.usable else "#b91c1c")
        small = QFont(option.font)
        small.setPointSizeF(option.font.pointSizeF() * 0.85)
        painter.setFont(small)
        width = painter.fontMetrics().horizontalAdvance(label) + 14
        badge = QRect(picture.right() - width - 5, picture.top() + 6, width, 20)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(colour)
        painter.drawRoundedRect(badge, 10, 10)
        painter.setPen(QColor("white"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)

        text = QRect(card.left() + 9, picture.bottom() + 8, card.width() - 18, 22)
        bold = QFont(option.font)
        bold.setBold(True)
        painter.setFont(bold)
        painter.setPen(palette.text().color())
        title = painter.fontMetrics().elidedText(scan.title, Qt.TextElideMode.ElideRight,
                                                 text.width() - 46)
        painter.drawText(text, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, title)
        painter.setFont(small)
        painter.setPen(palette.placeholderText().color())
        painter.drawText(text, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                         f"#{scan.sequence}")
        painter.drawText(text.translated(0, 22),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         painter.fontMetrics().elidedText(describe(scan),
                                                          Qt.TextElideMode.ElideRight, text.width()))
        if scan.on_scanner is False:
            painter.drawText(text.translated(0, 22),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             "not on scanner")
        painter.restore()


class ScanGrid(QListView):
    selection_changed = Signal(list)       # list[Scan]

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.scan_model = ScanModel(session, self)
        self.setModel(self.scan_model)
        self.setItemDelegate(CardDelegate(self))
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setUniformItemSizes(True)
        self.setSpacing(2)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setMouseTracking(True)
        self.selectionModel().selectionChanged.connect(
            lambda *_: self.selection_changed.emit(self.selected()))

    def selected(self) -> list[Scan]:
        rows = sorted(index.row() for index in self.selectionModel().selectedIndexes())
        return [self.scan_model.scans[row] for row in rows]

    def set_scans(self, scans: list[Scan]) -> None:
        keep = {scan.sequence for scan in self.selected()}
        self.scan_model.set_scans(scans)
        selection = self.selectionModel()
        for row, scan in enumerate(scans):
            if scan.sequence in keep:
                selection.select(self.scan_model.index(row),
                                 selection.SelectionFlag.Select)
        self.selection_changed.emit(self.selected())
