# Lumen360

Desktop application for the **BLK360 G1** laser scanner: browse the scans on the scanner (or on an
SD-card copy) with panorama previews, download them, export them as E57 point clouds and look at
them in 3D.

Lumen360 only reads from the scanner. It does not change the scanner's settings or delete scans.

> Not affiliated with or endorsed by Leica Geosystems. Leica and BLK360 are trademarks of their
> respective owners.

**Status: alpha.** Tested against real scan files and a simulated scanner; listing and metadata
sync have been checked against a real BLK360 G1. Reports from other scanners and firmware versions
are very welcome. See [docs/STATUS.md](docs/STATUS.md).

## Features

- **Finds the scanner** on its Ethernet (`192.168.20.90`) or Wi-Fi (`192.168.10.90`) address, or a
  fixed address set in Settings.
- **Scan overview** with panorama thumbnails, date, size, photos (HDR or not) and thermal frames;
  search, filter and sort. New scans show up by themselves while the scanner is connected.
- **Several scanners**: every scanner has its own folder in the library, and the scans of all of
  them stay listed when no scanner is connected.
- **Panorama previews** rendered from all photos of a scan and levelled with the scanner's tilt
  sensor, without downloading the point data. Once that is downloaded, a new preview also places
  the photos at the measured distances, so near objects are not doubled.
- **Downloads** that resume after interruptions, with progress and cancel. Unfinished tasks go on
  the next time the app is started.
- **E57 export** coloured from the photos (blended across photos or best photo, optional
  colour-cast correction), plus an optional thermal-coloured copy and a maximum range. Warns when
  a scanner no longer matches its calibration, and can correct a tilted mirror. The panorama can
  be stored in the file too.
- **Joining scans**: finds out how scans from different places fit together and writes them to one
  E57 file. A scan that does not fit, or could fit in more than one place, is refused and named.
- **Panorama pictures** up to 12288 × 6144 as JPEG or PNG; JPEGs carry the marks by which photo
  programs show them as a sphere.
- **3D viewer** for any E57 file, including files from other software: several scans with their
  poses, colour / intensity / height colouring, and a walk mode from the scanner's position.
- **Folders and SD cards**: everything except downloading also works on a copy of the scanner's
  files, without a scanner.

## Download

Ready-to-run builds for macOS (Apple silicon), Windows and Linux are on the
[releases page](https://github.com/kapsel/lumen360/releases); no Python needed. They are not
signed by Apple or Microsoft yet, so the first start shows a warning; the release notes say how
to get past it.

## Run from source

Lumen360 runs on macOS, Windows and Linux with Python 3.12 (newer versions are untested). With
[uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/kapsel/lumen360
cd lumen360
uv sync --all-extras        # "viewer" extra: the 3D viewer
uv run lumen360
```

Or with pip into a virtual environment:

```sh
pip install "lumen360[viewer] @ git+https://github.com/kapsel/lumen360"
lumen360
```

Connect the computer to the scanner's Wi-Fi network, or plug it in by Ethernet, and press
**Connect**. Downloaded scans and exports are kept under `~/Lumen360` (changeable in Settings),
scans in one folder per scanner.
The viewer can also be started alone: `python -m lumen360.ui.viewer [file.e57]`.
`lumen360 --self-test` checks that an installation has everything it needs.

On macOS, a Python started from a terminal can be refused access to the local network; Lumen360
then falls back to `curl` for the file transfers.

## How it works

The scanner serves its storage over anonymous FTP: per recorded item a small `dataentry_N.proto`
metadata file and a `dataentry_N.bin` data file, plus a `datasequence_N.proto` per press of the
button. Lumen360 mirrors the metadata files, downloads data files on request, and hands them to
[**blk360tool**](https://github.com/kapsel/blk360tool), which parses the metadata, decodes the
scan, colours it from the photos and thermal frames, and writes E57 files.

| path | contents |
|---|---|
| `src/lumen360/core/` | headless logic: discovery, FTP transfers, scan index, previews, export, jobs. Never imports Qt. |
| `src/lumen360/ui/` | PySide6 user interface and the 3D viewer |
| `tests/` | tests, with a simulated scanner (an FTP server) |
| `packaging/` | PyInstaller spec and release notes for the desktop builds |
| `docs/` | [design](docs/DESIGN.md) and [status](docs/STATUS.md) |

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: `uv sync --all-extras && uv run pytest`. Tests
that need real scanner files run when `LUMEN360_TEST_DATA` points at a folder of them.

## Provenance

Lumen360 and blk360tool are clean-room work: file formats were worked out from the scanner's own
output files and public standards (protobuf wire format, ASTM E57, JPEG), without any Leica SDK,
firmware or vendor source code. Contributions must keep it that way.

## License

[MIT](LICENSE) © Kasper Bræmer-Jensen. Dependencies keep their own licences, notably PySide6
(LGPL-3.0) and imagecodecs (BSD-3-Clause, bundling libjpeg-turbo).
