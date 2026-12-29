import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(__file__))

# Real scanner files (dataentry_*.proto/.bin, datasequence_*.proto) for the tests that need them;
# a sibling "target" folder holds reference E57 files.  Not part of the repository.
RAW = Path(os.environ.get("LUMEN360_TEST_DATA")
           or Path(__file__).resolve().parents[2] / "blk360tool" / "raw")


@pytest.fixture
def raw_dir():
    """The folder of real scanner files; tests needing it skip without it."""
    if not RAW.is_dir():
        pytest.skip(f"no scan data at {RAW} (set LUMEN360_TEST_DATA)")
    return RAW
