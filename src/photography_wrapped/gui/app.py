"""Desktop GUI entrypoint (`photo-wrapped-gui` and macOS `.app` bundle)."""

from __future__ import annotations

import argparse
import multiprocessing
import sys
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from photography_wrapped.gui import APP_TITLE
from photography_wrapped.gui.context import AppContext, AppPaths
from photography_wrapped.gui.main_window import MainWindow


def main(argv: list[str] | None = None) -> int:
    # Critical for macOS PyInstaller `.app` + multiprocessing spawn workers
    multiprocessing.freeze_support()

    parser = argparse.ArgumentParser(prog="photo-wrapped-gui", description=APP_TITLE)
    parser.add_argument("--home", default=None, help="Override App data home directory")
    parser.add_argument("--db", default=None, help="Override SQLite database file path")
    parser.add_argument(
        "--theme", choices=["dark", "light"], default="dark", help="Initial GUI theme"
    )
    parser.add_argument(
        "--smoke-test",
        action="store_true",
        help="Launch window, render all pages, and exit 0 automatically (for bundle smoke testing)",
    )
    args, qt_args = parser.parse_known_args(argv)

    app = QApplication([sys.argv[0], *qt_args])
    app.setApplicationName(APP_TITLE)
    app.setOrganizationName("PhotographyWrapped")

    home_dir = Path(args.home).expanduser() if args.home else None
    paths = AppPaths.from_home(home_dir)
    if args.db:
        paths.db_path = Path(args.db).expanduser()

    ctx = AppContext(home_dir=home_dir, paths=paths, theme=args.theme)
    win = MainWindow(ctx)
    win.show()

    if args.smoke_test:
        def _finish_smoke() -> None:
            for key in list(win.pages.keys()):
                win.navigate_to(key)
            app.processEvents()
            win.close()
            app.quit()

        QTimer.singleShot(150, _finish_smoke)

    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
