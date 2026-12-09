"""Privacy-aware structured logging helpers."""

from __future__ import annotations

import logging
import os
from pathlib import Path


def sanitize_path_for_log(path: str | Path, *, verbose: bool = False) -> str:
    """Redact user home prefix and parent directories unless verbose mode is active."""
    text = str(path)
    if verbose:
        return text
    home = str(Path.home())
    if text.startswith(home):
        text = "~" + text[len(home) :]
    parts = Path(text).parts
    if len(parts) <= 2:
        return text
    return os.path.join("...", *parts[-2:])


def configure_logging(*, verbose: bool = False, log_file: Path | None = None) -> logging.Logger:
    """Configure application logger with clean formatting and no sensitive leaks."""
    logger = logging.getLogger("photography_wrapped")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter(
        fmt="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )

    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(logging.DEBUG if verbose else logging.INFO)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    logger.propagate = False
    return logger
