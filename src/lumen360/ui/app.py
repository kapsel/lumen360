from PySide6.QtWidgets import QApplication

from .. import __version__
from ..core.config import APP, Settings
from .main_window import MainWindow


def run(argv) -> int:
    app = QApplication(argv)
    app.setApplicationName(APP)
    app.setApplicationVersion(__version__)
    window = MainWindow(Settings.load())
    window.show()
    return app.exec()
