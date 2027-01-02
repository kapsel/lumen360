"""Paths and user settings, stored as JSON in the platform's config folder."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

import platformdirs

from .discovery import AUTO, DEFAULT_CANDIDATES

APP = "Lumen360"
FTP_PORT = 21


def config_dir() -> Path:
    return Path(os.environ.get("LUMEN360_CONFIG") or platformdirs.user_config_dir(APP, False))


def cache_dir() -> Path:
    return Path(os.environ.get("LUMEN360_CACHE") or platformdirs.user_cache_dir(APP, False))


def default_home() -> Path:
    return Path(os.environ.get("LUMEN360_HOME") or Path.home() / "Lumen360")


@dataclass
class ExportOptions:
    colour: bool = True
    thermal: bool = False
    blend: bool = True
    colour_correct: bool = True
    fix_alignment: bool = False          # correct for a tilted scanner mirror, if there is one
    range_min: float | None = None       # None = blk360tool's "clean" filter preset
    range_max: float | None = None
    panorama: bool = False               # store the panorama in the file too
    overwrite: bool = False


@dataclass
class Settings:
    host: str = AUTO                     # "auto" = probe ``candidates``; or a fixed address
    candidates: dict = field(default_factory=lambda: dict(DEFAULT_CANDIDATES))
    ftp_port: int = FTP_PORT
    home: str = ""
    export: ExportOptions = field(default_factory=ExportOptions)
    order: str = ""                      # of the overview, see library.ORDERS
    panorama_width: int = 8192

    def __post_init__(self):
        if not self.home:
            self.home = str(default_home())

    @property
    def library_dir(self) -> Path:
        """Holds a folder per scanner."""
        return Path(self.home) / "library"

    @property
    def export_dir(self) -> Path:
        return Path(self.home) / "e57"

    @property
    def preview_dir(self) -> Path:
        return cache_dir() / "previews"

    # ------------------------------------------------------------------ persistence
    @classmethod
    def path(cls) -> Path:
        return config_dir() / "settings.json"

    @classmethod
    def load(cls) -> "Settings":
        try:
            raw = json.loads(cls.path().read_text())
        except (OSError, ValueError):
            return cls()
        export = raw.pop("export", {}) or {}
        known = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
        opts = {k: v for k, v in export.items() if k in ExportOptions.__dataclass_fields__}
        return cls(**known, export=ExportOptions(**opts))

    def save(self) -> None:
        path = self.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(self), indent=1))
        os.replace(tmp, path)
