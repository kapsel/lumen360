# Lumen360: design

Desktop application (macOS and Windows first, Linux possible) for the BLK360 G1: browse the scans
on the scanner or in a folder, with panorama previews, download them, export E57 point clouds and
view them in 3D.

| topic | choice |
|---|---|
| UI | PySide6 (Qt 6 Widgets) |
| scanner access | anonymous FTP only (read-only); no control of the scanner |
| conversion, previews, metadata parsing | clean-room [blk360tool](https://github.com/kapsel/blk360tool) |
| E57 reading in the viewer | `pye57` |

## Layout

```
src/lumen360/
  core/            headless; never imports Qt (the part a later iOS client could reuse)
    discovery.py   which address the scanner answers on (Ethernet or Wi-Fi)
    transfer.py    FTP listing and resumable downloads with progress and cancel
    library.py     local mirror and scan index, from blk360tool's metadata parser
    preview.py     panorama preview renderer + cache
    export.py      export, joining and large panoramas through blk360tool in a worker process
    jobs.py        job queue (download / preview / export / join / panorama)
    session.py     everything the UI does, headless
    config.py      paths, host, export defaults (platformdirs + JSON)
  ui/              main window, scan grid, dialogs, jobs panel, panorama view, 3D viewer
tests/
  fake_scanner/    pyftpdlib FTP server standing in for the scanner
```

## Core design

**Transfer** — `ftplib` with `REST` resume into `.part` files, per-file and total progress,
cooperative cancel; a `curl` fallback for a Python that macOS denies the local network. The
small metadata files are mirrored on connect; data files are fetched on request.

**New scans** — while a scanner is connected and no task runs, `Session.poll` compares its listing
every 15 seconds. During a scan the scanner lists files that are not final, so new metadata is
fetched a second time, and that of the newest scan at every look, until it stays the same. The size
of the point data is in the metadata: a shorter file counts as partly downloaded and is fetched
again. After two failed looks the scanner counts as gone; from then on the app looks for one.

**Library** — one row per sequence, built from `blk360tool.colour.parse_dataentry_proto` /
`parse_datasequence_proto`: entries by kind (scan, photo, thermal, IMU), date, scan lines, sizes,
setup name, serial, and a state (`on scanner`, `partly downloaded`, `downloaded`, `exported`,
`not on scanner`). A folder or SD-card copy works the same way without a scanner.

Every scanner counts its files from 1, so a file name only means something together with the
scanner. `library/<serial number>/` holds the files of one scanner, scans are identified by scanner
and sequence (`Scan.key`), and the serial number is part of the names of exports. A scanner that was
reset counts from 1 again; connecting compares one known entry and starts `<serial number>-2` if it
is not the same. A library from before 0.4 had all files in one folder: they are moved once, by the
serial number in their sequence; entries recorded at another time than the rest of their sequence
stay where they are. Exports with the old names still count, if the serial number in them is right.

**Tasks** — each job carries a description (`Job.spec`); those of unfinished jobs are kept in
`library/tasks.json`. `Session.resume` starts them again, or leaves them waiting until their scanner
is connected.

**Preview** — every photo of the sequence (all exposures of an HDR bracket) is staged in a
temporary folder with the calibration, the IMU entry and, if it is downloaded, the scan; then
`blk360tool.sequence.panorama` makes the finished 2048×1024 picture: merged exposures, colours as
in exports, levelled, and joined at the scan's distances (10 m without the scan). JPEG + thumbnail
are cached per scanner + sequence. "Save Panorama" renders the same picture larger.

**Export** — `blk360tool.sequence.convert_sequence` + `write_e57` in a spawned process (UI stays
responsive, memory is freed on exit, cancel = terminate). One decode serves the colour and the
thermal file. Options: colour, blend, colour-cast correction (`auto_neutral`), thermal copy,
alignment correction (`correct_alignment`, off by default), the panorama in the file
(`e57_panorama`, off by default), maximum range, folder, overwrite.
blk360tool's warnings are kept on the job (`Job.warnings`) and shown when it is done.

**Join** — exports what is missing, then `blk360tool.scan_joining.join_e57` finds the places and
writes one E57 with a pose per scan. It refuses what it is not sure of; the message names the scan
and the reason. Joins that hold but are less than certain become warnings on the job.

## Provenance

Nothing in this repository or in blk360tool may be derived from the Leica SDK, firmware or vendor
source code. See the README and CONTRIBUTING.md.
