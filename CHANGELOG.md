# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [0.4.0] - 2027-01-02

### Added
- "Join Scans" finds out how scans from different places fit together and writes them to one E57
  file, each in its place. Scans that are not exported yet are exported first. If a scan does not
  fit, nothing is written and the task says which one; an option leaves such scans out instead.
- "Save Panorama" saves the panorama as a JPEG or PNG picture, up to 12288 × 6144. Photo programs
  that support it show the JPEG as a sphere to look around in.
- The export window can store the panorama in the E57 file, for programs that show it with the
  points.
- The overview can be searched, filtered and sorted.
- New scans appear by themselves while the scanner is connected, and the app connects again when a
  scanner comes back.
- Tasks that were not finished when the app was closed go on the next time it is started.
- Finished tasks have a button to open the file they made.

### Changed
- Exports take about half the time.
- The names of exports contain the scanner's serial number, for example
  `blk360_1234567_seq014_scan964.e57`. Exports with the old names still count as exported.

### Fixed
- Scans of a second scanner were mixed up with those of the first when their numbers were the same:
  the app kept the files of the first scanner and showed and exported those. Every scanner now has a
  folder of its own in the library. Existing libraries are sorted into these folders at the first
  start, and keep what was downloaded; earlier versions of the app do not find the moved files. The
  same happened after resetting a scanner, which starts counting from 1 again; its new scans now
  get another folder.
- A scan that was downloaded while the scanner was still writing it stayed incomplete.

## [0.3.2] - 2027-01-02

### Changed
- Previews of downloaded scans place the photos at the distances the scanner measured, so near
  objects are no longer doubled. They take about 15 seconds longer to make.
  Press Preview again after downloading a scan to get this picture.
- blk360tool now makes the whole preview picture (0.4.0). Previews made by earlier versions are
  not shown any more; press Preview to make them again.

## [0.3.1] - 2027-01-02

### Added
- The export window has the option "Correct scanner misalignment". It measures a tilted scanner
  mirror from the scan, checks the result against the photos and corrects the points. Scans that
  do not show the error stay as they are.

### Fixed
- Warnings stay visible in the task list when an export is done. Before, the warning about a
  misaligned scanner disappeared after a moment.

## [0.3.0] - 2027-01-02

### Fixed
- Scans of some scanners were exported cone-shaped, with distances several centimetres wrong.
  Every scan is now converted with the calibration stored in its own files (blk360tool 0.3.0).
- Photo and thermal colours land where they belong; they were about 4 cm off at 2 m.
- Scan names show the real date of the scan; it was ten years early.
- Interrupted scans can be exported, and a damaged photo no longer stops the colouring.

### Changed
- Exports have less noise on surfaces: each distance is averaged with similar neighbours, keeping
  edges.  An export takes 15 to 20 seconds longer.
- Colours are closer to the reference exports: brightness is set per scan, shadows are no longer
  too dark, and scenes without white or grey surfaces, such as gardens, no longer turn pink.
- Thermal colours use the temperature range of each scan.
- Previews made by earlier versions are rendered again.

### Added
- The export log warns when a scanner no longer matches its own calibration.

### Known issues
- When that warning appears, points can be several centimetres off. Lumen360 does not correct this
  yet; blk360tool can, with `convert --correct-alignment`.

## [0.2.3] - 2026-12-30

### Fixed
- Lamps and windows no longer come out magenta, green or cyan in previews and colour-corrected
  E57 exports; they keep their colour or turn clean white, and very bright areas fade smoothly
  instead of being cut off (blk360tool 0.2.3).
- Colour seams between neighbouring photos are much less visible: the cameras' colour shading
  towards the photo edges is now corrected.
- The automatic colour-cast correction balances the scene's white surfaces instead of the
  average colour, so rooms no longer turn green, pink or cyan from one dominant colour.

### Changed
- Previews and exports use every exposure the scanner took (HDR) instead of only the middle
  one, so detail in bright areas is kept.  A preview now downloads all photos of a scan
  (three times as many for HDR scans); scans with a single exposure work as before.
  Previews made by earlier versions are rendered again.

### Known issues
- Scenes whose brightest surfaces are strongly coloured (cream or pink tiles) can still get a
  slight colour cast.

## [0.2.2] - 2026-12-30

### Fixed
- Photos stitched into panorama previews and colour-corrected E57 exports line up with each
  other: the photo cameras' stored field of view was about 5% too wide, which placed
  neighbouring photos 1-2.5 degrees apart and doubled edges and people (blk360tool 0.2.2).

### Known issues
- Blown-out highlights such as lamps and windows can still come out magenta or green.

## [0.2.1] - 2026-12-30

### Fixed
- Panorama previews and colour-corrected E57 exports no longer show hard horizontal colour
  bands. The converter worked out the automatic colour correction separately for each block
  of points, so every block got its own colour cast; it is now worked out once per scan
  (blk360tool 0.2.1).
- Colour and brightness match better where the top, middle and bottom cameras' photos
  overlap.

### Known issues
- Blown-out highlights such as lamps and windows can still come out magenta or green.

## [0.2.0] - 2026-12-29

### Added
- Downloadable desktop builds for macOS (Apple silicon), Windows and Linux, built with
  PyInstaller by the `Release` workflow and published on GitHub releases.
- `lumen360 --self-test` (checks UI, converter, export process and viewer) and `--version`.

## [0.1.0] - 2026-12-29

First public release.

### Added
- Finds the BLK360 G1 on its Ethernet (`192.168.20.90`) or Wi-Fi (`192.168.10.90`) address, or a
  fixed one, and lists its scans over anonymous FTP. SD-card copies and folders work without a
  scanner.
- Scan overview with panorama thumbnails; detail pane with a pannable, levelled panorama rendered
  from one photo per camera position, without downloading the point data.
- Resumable downloads with progress and cancel, in a task queue.
- E57 export in a separate process: photo colours (blended or best photo, optional colour-cast
  correction), an optional thermal-coloured copy, maximum range.
- 3D viewer for any E57 file (multiple scans with poses, colour / intensity / height, walk mode),
  each window in its own process.

[0.3.1]: https://github.com/kapsel/lumen360/releases/tag/v0.3.1
[0.3.0]: https://github.com/kapsel/lumen360/releases/tag/v0.3.0
[0.2.3]: https://github.com/kapsel/lumen360/releases/tag/v0.2.3
[0.2.2]: https://github.com/kapsel/lumen360/releases/tag/v0.2.2
[0.2.1]: https://github.com/kapsel/lumen360/releases/tag/v0.2.1
[0.2.0]: https://github.com/kapsel/lumen360/releases/tag/v0.2.0
[0.1.0]: https://github.com/kapsel/lumen360/releases/tag/v0.1.0
