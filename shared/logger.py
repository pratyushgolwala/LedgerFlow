"""Structured stdlib logging for LedgerFlow ingestion and FastAPI services."""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

DEFAULT_LOG_FILE = Path(__file__).resolve().parent.parent / "logs" / "ledgerflow.log"
LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_FILE_HANDLERS: dict[Path, RotatingFileHandler] = {}


def _resolve_level(level: str | None = None) -> int:
    raw = (level or os.environ.get("LOG_LEVEL", "INFO")).strip().upper()
    return getattr(logging, raw, logging.INFO)


def _get_file_handler(path: Path, formatter: logging.Formatter) -> RotatingFileHandler:
    resolved = path.resolve()
    handler = _FILE_HANDLERS.get(resolved)
    if handler is None:
        resolved.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            resolved,
            maxBytes=2_000_000,
            backupCount=3,
            encoding="utf-8",
        )
        handler.setFormatter(formatter)
        _FILE_HANDLERS[resolved] = handler
    return handler


def get_logger(name: str, log_file: Path | None = None) -> logging.Logger:
    """Return a configured console + rotating-file logger respecting LOG_LEVEL."""
    logger = logging.getLogger(name)
    level = _resolve_level()
    logger.setLevel(level)
    logger.propagate = False

    target_path = Path(log_file) if log_file else Path(os.environ.get("LOG_FILE", str(DEFAULT_LOG_FILE)))
    formatter = logging.Formatter(LOG_FORMAT, datefmt=DATE_FORMAT)

    if not logger.handlers:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)
        logger.addHandler(_get_file_handler(target_path, formatter))
    elif log_file is not None:
        # Allow tests/callers passing an explicit log_file to rebind cleanly
        for existing in list(logger.handlers):
            if isinstance(existing, RotatingFileHandler):
                logger.removeHandler(existing)
        logger.addHandler(_get_file_handler(target_path, formatter))

    for handler in logger.handlers:
        handler.setLevel(level)

    return logger
