"""v0.3.5: borrowed-stream flush, local timezone, JSON timestamp_ms."""

from __future__ import annotations

import io
import json
import logging
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from cells.log.config import LogConfig, config_from_env
from cells.log.formatters import ConsoleTextFormatter, JsonLineFormatter
from cells.log.handlers import create_rotating_file_handler
from cells.log.manager import LogManager


EPOCH = 1_765_766_400.123  # fixed instant; expectations derive from it directly


def _record() -> logging.LogRecord:
    record = logging.LogRecord(
        name="demo.worker",
        level=logging.INFO,
        pathname="/app/worker.py",
        lineno=7,
        msg="tick",
        args=(),
        exc_info=None,
    )
    record.created = EPOCH
    record.trace_id = "trace"
    record._context_fields = {}
    record._fields = {}
    return record


def test_json_record_carries_epoch_milliseconds_only() -> None:
    """JSON is machine output: integer timestamp_ms, no ISO timestamp key."""
    payload = json.loads(JsonLineFormatter(LogConfig()).format(_record()))

    assert payload["timestamp_ms"] == int(EPOCH * 1000)
    assert "timestamp" not in payload


def test_text_timestamp_is_offset_aware_local_by_default() -> None:
    """Text is human output: local ISO time that always carries its offset."""
    line = ConsoleTextFormatter(LogConfig()).format(_record())
    stamp = line.split("[")[2].rstrip("] ")
    moment = datetime.fromisoformat(stamp)

    assert moment.utcoffset() is not None
    assert moment.timestamp() == pytest.approx(EPOCH, abs=0.001)
    assert moment.utcoffset() == datetime.fromtimestamp(EPOCH).astimezone().utcoffset()


def test_text_timestamp_forced_utc() -> None:
    """timezone='utc' pins text timestamps to UTC regardless of host zone."""
    line = ConsoleTextFormatter(LogConfig(timezone="utc")).format(_record())
    stamp = line.split("[")[2].rstrip("] ")
    moment = datetime.fromisoformat(stamp)

    assert stamp.endswith("+00:00")
    assert moment == datetime.fromtimestamp(EPOCH, timezone.utc)  # noqa: UP017 - 3.10 floor.replace(microsecond=123000)


def test_timezone_config_fallback_strict_and_env(monkeypatch, capsys) -> None:
    """Unknown timezone warns and falls back to local; strict and env work."""
    assert LogConfig(timezone="mars").normalized().timezone == "local"  # type: ignore[arg-type]
    assert "timezone" in capsys.readouterr().err
    with pytest.raises(ValueError, match="timezone"):
        LogConfig(timezone="mars").validate()  # type: ignore[arg-type]
    monkeypatch.setenv("CELLS_LOG_TIMEZONE", "UTC")
    assert config_from_env().timezone == "utc"
    monkeypatch.setenv("CELLS_LOG_TIMEZONE", "mars")
    assert config_from_env().timezone == "local"
    assert "timezone" in capsys.readouterr().err


def test_daily_rotation_follows_configured_timezone(tmp_path: Path) -> None:
    """Daily rollover midnight is in the same zone as text timestamps."""
    for mode, expected_utc in (("local", False), ("utc", True)):
        config = LogConfig(log_dir=tmp_path, timezone=mode).normalized()  # type: ignore[arg-type]
        handler = create_rotating_file_handler(
            tmp_path / f"{mode}.log", config, JsonLineFormatter(config), logging.INFO
        )
        try:
            assert handler.utc is expected_utc
        finally:
            handler.close()


def test_console_follows_replaced_stderr_and_shutdown_is_quiet(monkeypatch) -> None:
    """Capture replacement after configure must not lose records or noise exit.

    Regression: the console handler captured sys.stderr at configure time;
    pytest capture closing that stream made atexit shutdown report
    'handler flush failed: ValueError: I/O operation on closed file'.
    """
    first, second, third = io.StringIO(), io.StringIO(), io.StringIO()
    monkeypatch.setattr(sys, "stderr", first)
    manager = LogManager()
    manager.configure(LogConfig(enable_console=True, format_for_console="text"))
    monkeypatch.setattr(sys, "stderr", second)
    manager.get_logger("v035.console").info("after capture swap")
    assert "after capture swap" in second.getvalue()
    assert first.getvalue() == ""

    second.close()
    monkeypatch.setattr(sys, "stderr", third)
    manager.shutdown()
    assert "handler flush failed" not in third.getvalue()
    assert not third.closed  # borrowed std stream is never closed by cells-log


def test_closed_current_stderr_flush_is_silent(monkeypatch) -> None:
    """Flushing when the current borrowed stream is already closed is a no-op."""
    closed = io.StringIO()
    closed.close()
    monkeypatch.setattr(sys, "stderr", closed)
    manager = LogManager()
    try:
        manager.configure(LogConfig(enable_console=True))
        manager.flush()  # must not raise ValueError on the closed stream
    finally:
        manager.shutdown()


def test_file_sink_flush_failure_still_reports(tmp_path: Path, capsys) -> None:
    """Owned file sinks keep strict cleanup reporting; only stdio is lenient."""
    manager = LogManager()
    manager.configure(LogConfig(log_dir=tmp_path, enable_console=False, enable_total_file=True))
    file_handler = manager._handlers[0]

    def fail_flush() -> None:
        raise OSError("disk gone")

    original_flush = file_handler.flush
    file_handler.flush = fail_flush  # type: ignore[method-assign]
    manager.shutdown()
    assert "handler flush failed: OSError: disk gone" in capsys.readouterr().err
    # Clear the retained graph so atexit shutdown retry stays quiet.
    file_handler.flush = original_flush  # type: ignore[method-assign]
    manager.shutdown()
