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
- One library folder per scanner; the scans of all scanners are listed together.
- Joining scans into one E57 file, panorama pictures, and the panorama inside an E57 file. Joined
  files were read back with `pye57`; they have not been opened in other programs yet.
- Search, filter and sort in the overview; new scans appear by themselves.
- Unfinished tasks go on after a restart.
- Apps for macOS (Apple silicon), Windows and Linux, built and published by GitHub Actions for
  every version tag. They are not signed.

Lumen360 only reads from the scanner (anonymous FTP). It does not control it: no button
settings, rename, delete, remote scan or battery/status display. Those would need a clean-room
description of the scanner's control protocol first.

## Checked on a real BLK360 G1 (firmware v2.1.x)

Auto-detection, FTP listing and metadata sync.

## Not yet verified on the real scanner

- Previews and downloads of full scans over the scanner's own FTP server.
- New scans appearing by themselves: how the scanner's file list behaves during a scan is an
  assumption, tried out with the simulated scanner only.

## Not done

- Signing the macOS and Windows apps.
- A faster "horizon only" preview tier; previews fetch all 28 camera positions (about 45 MB).
- The scanner's button settings (see above).

## Findings worth knowing

- The `size` recorded in a photo's metadata is its unpacked size (about 10 MB), not its file size
  (about 1.5 MB); IMU entries record 0. Download sizes therefore come from the FTP server.
- A preview takes about 7 s to render once the 28 photos are local (about 10 s for the 84 photos
  of an HDR scan), and about 15 s more when the scan is downloaded too, to decode its distances.
- A full colour export of one HDR scan takes about 25 s on an Apple M1 Max, and about 10 s more
  with the panorama in the file; decoding, the smoothing of distances and the photo projection in
  `blk360tool` take most of it.
- The scan index shows what `blk360tool` reads from the metadata files: date, scan lines, size,
  photos (HDR or not), thermal frames, the scanner's setup name and serial number.
