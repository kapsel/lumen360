import subprocess
import sys

from lumen360.core.config import ExportOptions, Settings


def test_settings_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("LUMEN360_CONFIG", str(tmp_path))
    s = Settings(host="192.168.20.90", export=ExportOptions(thermal=True, range_max=30.0))
    s.save()
    back = Settings.load()
    assert back == s
    assert back.library_dir.name == "library"


def test_settings_ignore_unknown_and_broken(tmp_path, monkeypatch):
    monkeypatch.setenv("LUMEN360_CONFIG", str(tmp_path))
    Settings.path().write_text('{"host": "10.0.0.1", "gone": 1, "export": {"old": 2}}')
    assert Settings.load().host == "10.0.0.1"
    Settings.path().write_text("{not json")
    assert Settings.load() == Settings()


def test_core_does_not_import_qt():
    code = ("import sys, pkgutil, importlib, lumen360.core as c\n"
            "[importlib.import_module(m.name) for m in pkgutil.walk_packages(c.__path__, 'lumen360.core.')]\n"
            "bad = [m for m in sys.modules if m.startswith('PySide6')]\n"
            "sys.exit(1 if bad else 0)")
    assert subprocess.run([sys.executable, "-c", code]).returncode == 0
