# CLAUDE.md

Lumen360: PySide6 desktop app for the BLK360 G1. Design in `docs/DESIGN.md`, state of things in
`docs/STATUS.md`, contributor rules in `CONTRIBUTING.md`.

## Commands

```sh
uv sync --all-extras    # Python 3.12 venv; blk360tool is pinned to a git tag in pyproject.toml
uv run lumen360         # start the app
uv run pytest           # tests; no scanner needed
```

`LUMEN360_TEST_DATA=<folder of scanner files>` enables the tests on real data (default
`../blk360tool/raw`; in the reference set sequence 1 is HDR, 14 single exposure);
`LUMEN360_SLOW=1` adds full conversions. To develop against a local
blk360tool checkout: `uv pip install -e ../blk360tool`.

## Rules

- Clean room: nothing derived from the Leica SDK, firmware or vendor source may go into this repo
  or into blk360tool, including field numbers, enum values or message/service names.
- `src/lumen360/core/` must never import Qt.
- Conversion, previews and metadata parsing go through blk360tool (`blk360tool.sequence`,
  `parse_dataentry_proto`, `parse_datasequence_proto`). Fix converter problems there, not with
  workarounds here; do not add generated `*_pb2.py` files or a schema of our own.
- Lumen360 only reads from the scanner (anonymous FTP). There is no control protocol; adding one
  needs a clean-room description of it first.
- Scanner address is `192.168.10.90` on its Wi-Fi and `192.168.20.90` on Ethernet;
  `core/discovery.py` probes both (setting `host = "auto"`, the default). Do not contact a real
  scanner from tests; use `tests/fake_scanner` (an FTP server).
- Never commit scan data or exported E57 files.
