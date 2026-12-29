"""Shows a panorama picture: drag to pan (wrapping around), wheel to zoom."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPixmap
from PySide6.QtWidgets import QWidget


class PanoramaView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.pixmap: QPixmap | None = None
        self.note = "Select a scan"
        self.zoom = 1.0             # 1 = the whole width fits
        self.centre = QPointF(0.5, 0.5)     # as fractions of the picture
        self._drag: QPointF | None = None
        self.setMinimumHeight(200)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def show_picture(self, path: str | None, note: str = "") -> None:
        pixmap = QPixmap(path) if path else QPixmap()
        self.pixmap = None if pixmap.isNull() else pixmap
        self.note = note
        self.zoom, self.centre = 1.0, QPointF(0.5, 0.5)
        self.update()

    def _scale(self) -> float:
        return self.width() / self.pixmap.width() * self.zoom

    def _clamp(self) -> None:
        self.centre.setX(self.centre.x() % 1.0)
        shown = self.height() / (self.pixmap.height() * self._scale())
        if shown >= 1:
            self.centre.setY(0.5)
        else:
            self.centre.setY(min(max(self.centre.y(), shown / 2), 1 - shown / 2))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self.palette().dark() if self.pixmap else self.palette().alternateBase())
        if not self.pixmap:
            painter.setPen(self.palette().placeholderText().color())
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                             self.note)
            return
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._clamp()
        scale = self._scale()
        width, height = self.pixmap.width() * scale, self.pixmap.height() * scale
        left = self.width() / 2 - self.centre.x() * width
        top = self.height() / 2 - self.centre.y() * height
        start = left - width * (int(left // width) + 1)      # tile sideways: 360 degrees wrap
        x = start
        while x < self.width():
            painter.drawPixmap(QRectF(x, top, width, height), self.pixmap,
                               QRectF(self.pixmap.rect()))
            x += width

    def wheelEvent(self, event):
        if self.pixmap:
            self.zoom = min(max(self.zoom * (1.0015 ** event.angleDelta().y()), 1.0), 8.0)
            self.update()

    def mousePressEvent(self, event):
        self._drag = event.position()
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._drag is not None and self.pixmap:
            delta = event.position() - self._drag
            self._drag = event.position()
            scale = self._scale()
            self.centre -= QPointF(delta.x() / (self.pixmap.width() * scale),
                                   delta.y() / (self.pixmap.height() * scale))
            self.update()

    def mouseReleaseEvent(self, event):
        self._drag = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
