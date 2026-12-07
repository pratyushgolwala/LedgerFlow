"""Tests for the shared LedgerFlow structured logger and HTTP logging middleware."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.main import app
from shared.logger import _FILE_HANDLERS, get_logger


def test_get_logger_writes_formatted_rotating_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_path = tmp_path / "nested" / "ledgerflow.log"
    monkeypatch.setenv("LOG_LEVEL", "INFO")

    logger = get_logger("tests.logger_smoke", log_file=log_path)
    logger.info("batch %s loaded (%d rows)", "2026-11-24", 416)
    for handler in logger.handlers:
        handler.flush()

    assert log_path.exists()
    content = log_path.read_text(encoding="utf-8")
    assert "INFO" in content
    assert "tests.logger_smoke" in content
    assert "batch 2026-11-24 loaded (416 rows)" in content

    # Clean up cached test file handler
    _FILE_HANDLERS.pop(log_path.resolve(), None)


def test_get_logger_respects_log_level(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    log_path = tmp_path / "level.log"
    monkeypatch.setenv("LOG_LEVEL", "WARNING")

    logger = get_logger("tests.logger_level", log_file=log_path)
    logger.info("should be filtered out")
    logger.warning("disk threshold warning")
    for handler in logger.handlers:
        handler.flush()

    content = log_path.read_text(encoding="utf-8")
    assert "should be filtered out" not in content
    assert "WARNING" in content
    assert "disk threshold warning" in content

    _FILE_HANDLERS.pop(log_path.resolve(), None)


def test_http_middleware_logs_request_duration(caplog: pytest.LogCaptureFixture) -> None:
    backend_logger = logging.getLogger("backend.main")
    original_propagate = backend_logger.propagate
    backend_logger.propagate = True
    try:
        with caplog.at_level(logging.INFO, logger="backend.main"):
            response = TestClient(app).get("/api/health")
        assert response.status_code == 200
        assert any(
            "GET /api/health -> 200" in rec.message and "ms)" in rec.message
            for rec in caplog.records
        )
    finally:
        backend_logger.propagate = original_propagate
