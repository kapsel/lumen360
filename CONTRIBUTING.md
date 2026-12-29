# Contributing

Thanks for helping with Lumen360! Bug reports, test results on real scanners and pull requests
are all welcome.

## Development setup

Needs [uv](https://docs.astral.sh/uv/) and Python 3.12.

```sh
git clone https://github.com/kapsel/lumen360
cd lumen360
uv sync --all-extras
uv run lumen360          # start the app
uv run pytest            # tests; no scanner needed
```

Tests that need real scanner files are skipped unless `LUMEN360_TEST_DATA` points at a folder of
them (`dataentry_*.proto/.bin`, `datasequence_*.proto`, as on the scanner or its SD card), with
reference E57 exports in a sibling `target/` folder. `LUMEN360_SLOW=1` also runs full
conversions. Never commit scan data or exported point clouds.

To work on the converter at the same time, install a local checkout of
[blk360tool](https://github.com/kapsel/blk360tool) over the pinned one:
`uv pip install -e ../blk360tool`.

## Desktop builds and releases

`uv run --all-extras --group build pyinstaller --noconfirm packaging/lumen360.spec` builds the
app into `dist/` for the system you are on; `dist/…/Lumen360 --self-test` checks it. The
`Release` workflow does this on macOS, Windows and Linux. Running it by hand keeps the builds as
workflow artifacts; to publish a release, set the version in `pyproject.toml` and
`src/lumen360/__init__.py`, move the changelog entries under it, commit, and push a tag
`vX.Y.Z` matching it.

## Ground rules

- **Clean room.** Lumen360 and blk360tool are written without any Leica SDK, firmware or vendor
  source code, and without code or data derived from them. Do not contribute anything that is,
  and say where format or protocol knowledge comes from (observed files or traffic, public
  standards). Converter and file-format changes belong in blk360tool.
- **Read-only towards the scanner.** Lumen360 only reads the scanner's files. Features that change
  the scanner need a clean-room protocol description first; open an issue before starting one.
- `src/lumen360/core/` must not import Qt, so it stays usable without the desktop UI.
- Add or update tests with each change, keep `uv run pytest` green, and note user-visible changes
  in `CHANGELOG.md`.
