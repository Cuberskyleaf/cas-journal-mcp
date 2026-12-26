"""Backward-compatible entrypoint for `python server.py`."""

import sys
from pathlib import Path

_SRC = str(Path(__file__).resolve().parent / "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from cas_journal_mcp.server import main, mcp  # noqa: E402, F401

if __name__ == "__main__":
    main()
