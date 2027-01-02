# Status

## Built and tested (simulated scanner + real scan files)

- Address auto-detection (Ethernet `192.168.20.90`, Wi-Fi `192.168.10.90`), or a fixed address.
- Scan overview with panorama thumbnails, detail pane with a pannable panorama, task queue.
- Download with resume and cancel over FTP; E57 export through the clean-room `blk360tool` in a
  child process.
- E57 viewer as a separate process (`python -m lumen360.ui.viewer [file]`, Viewer menu): opens
  any E57, all scans merged with their poses. Second windows used to fail with OpenGL errors
  when they shared the app's process; one process per viewer avoids that.
- Folder / SD-card source without a scanner.

Lumen360 only reads from the scanner (anonymous FTP). It does not control it: no button
settings, rename, delete, remote scan or battery/status display. Those would need a clean-room
description of the scanner's control protocol first.

## Checked on a real BLK360 G1 (firmware v2.1.x)

Auto-detection, FTP listing and metadata sync.

## Not yet verified on the real scanner

Previews and downloads of full scans over the scanner's own FTP server.

## Not done

- Packaging (PyInstaller app for macOS and Windows).
- Persisting the task queue across restarts (downloads do resume when started again).
- A faster "horizon only" preview tier; previews fetch all 28 camera positions (about 45 MB).
- Sorting and filtering in the overview.
- New scans taken with the scanner's button show up after Refresh, not by themselves.

## Findings worth knowing

- The `size` recorded in a photo's metadata is its unpacked size (about 10 MB), not its file size
  (about 1.5 MB); IMU entries record 0. Download sizes therefore come from the FTP server.
- A preview takes about 7 s to render once the 28 photos are local (about 10 s for the 84 photos
  of an HDR scan), and about 15 s more when the scan is downloaded too, to decode its distances.
- A full colour export of one scan takes about 55 s on this machine; most of it is `blk360tool`'s
  pure-Python scan decoder, the smoothing of distances and the photo projection.
- The scan index shows what `blk360tool` reads from the metadata files: date, scan lines, size,
  photos (HDR or not), thermal frames, the scanner's setup name and serial number.
