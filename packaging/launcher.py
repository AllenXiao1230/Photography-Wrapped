"""PyInstaller macOS .app entrypoint for Photography Wrapped 2026."""

from __future__ import annotations

import multiprocessing
import sys

from photography_wrapped.gui.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main(sys.argv[1:]))
