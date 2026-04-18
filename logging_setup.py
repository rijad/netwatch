"""Shared logging configuration (file + optional console, rotation)."""

from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

_CONFIGURED = False

# ~10 MiB per file, keep a handful of rotated logs for long runs.
_LOG_MAX_BYTES = 10 * 1024 * 1024
_LOG_BACKUP_COUNT = 5


def setup_logging(
    *,
    log_path: Path,
    verbose: bool = False,
    console: bool = True,
) -> Path:
    """
    Idempotent: configures the root logger once with a rotating ``netwatch.log``
    style file and optional stderr. Safe to call from ``main`` (and optionally API).
    """
    global _CONFIGURED
    if _CONFIGURED:
        return log_path.expanduser().resolve()

    log_path = log_path.expanduser().resolve()
    log_path.parent.mkdir(parents=True, exist_ok=True)

    level = logging.DEBUG if verbose else logging.INFO
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%dT%H:%M:%S",
    )

    root = logging.getLogger()
    root.setLevel(level)
    for h in list(root.handlers):
        root.removeHandler(h)

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=_LOG_MAX_BYTES,
        backupCount=_LOG_BACKUP_COUNT,
        encoding="utf-8",
        delay=True,
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    if console:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(fmt)
        root.addHandler(stream)

    logging.captureWarnings(True)
    _CONFIGURED = True
    return log_path


def default_log_path(db_path: Path) -> Path:
    """``NETWATCH_LOG`` if set, else ``<db_dir>/netwatch.log``."""
    raw = (os.environ.get("NETWATCH_LOG") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (db_path.expanduser().resolve().parent / "netwatch.log")
