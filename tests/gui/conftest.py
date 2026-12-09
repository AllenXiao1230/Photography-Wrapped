"""Shared PySide6 offscreen QApplication and isolated MainWindow fixtures."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

# Guarantee headless Qt execution before PySide6 loads QtGui/QtWidgets
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from photography_wrapped.gui.context import AppContext, AppPaths
from photography_wrapped.gui.main_window import MainWindow


@pytest.fixture(scope="session")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def make_main_window(
    qapp: QApplication, tmp_path: Path
) -> Callable[..., tuple[MainWindow, AppContext]]:
    created_windows: list[MainWindow] = []

    def _factory(
        *,
        in_process_workers: bool = True,
        home_subdir: str = "app_home",
        theme: str = "dark",
    ) -> tuple[MainWindow, AppContext]:
        home = tmp_path / home_subdir
        paths = AppPaths.from_home(home)
        ctx = AppContext(
            home_dir=home,
            paths=paths,
            in_process_workers=in_process_workers,
            theme=theme,
        )
        win = MainWindow(ctx)
        win.show()
        qapp.processEvents()
        created_windows.append(win)
        return win, ctx

    yield _factory

    for w in created_windows:
        w.ctx.worker.shutdown()
        w.close()
    qapp.processEvents()
