"""Tests for the Logger component.

REQ-018: Structured logging — JSON-lines format, configurable verbosity,
         stdout + file output, log rotation, no credential leakage.
REQ-025: Requirements traceability — every test references its REQ.
"""

from __future__ import annotations

import json
import logging
import os
from io import StringIO
from pathlib import Path

import pytest

from docs_sync.logger import SecretStr, get_logger

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _capture_logger(
    component: str, level: str = "DEBUG", tmp_path: Path | None = None
) -> tuple[logging.Logger, StringIO]:
    """Create a fresh logger that writes to an in-memory StringIO buffer."""
    # Ensure no cached handlers from previous test runs
    log = logging.getLogger(f"docs_sync.{component}")
    log.handlers.clear()

    buf = StringIO()

    import logging.handlers as _lh  # noqa: F401  (used below)

    from docs_sync.logger import _JsonFormatter

    handler = logging.StreamHandler(buf)
    handler.setFormatter(_JsonFormatter())
    numeric = getattr(logging, level.upper())
    handler.setLevel(numeric)
    log.setLevel(numeric)
    log.addHandler(handler)
    log.propagate = False
    return log, buf


def _parse_last_line(buf: StringIO) -> dict:
    buf.seek(0)
    lines = [ln for ln in buf.read().splitlines() if ln.strip()]
    assert lines, "No log output captured"
    return json.loads(lines[-1])


# ---------------------------------------------------------------------------
# Happy-path tests
# ---------------------------------------------------------------------------


class TestLoggerFields:
    """REQ-018: Every JSON log entry must contain required fields."""

    def test_entry_contains_required_fields(self) -> None:
        """REQ-018 — log entry has timestamp, level, component, message."""
        log, buf = _capture_logger("test_fields")
        log.info("hello world")
        entry = _parse_last_line(buf)
        assert "timestamp" in entry, "Missing 'timestamp' field"
        assert "level" in entry, "Missing 'level' field"
        assert "component" in entry or "name" in entry, "Missing component/name field"
        assert "message" in entry, "Missing 'message' field"

    def test_level_field_reflects_actual_level(self) -> None:
        """REQ-018 — level field matches the method called."""
        log, buf = _capture_logger("test_level")
        log.warning("watch out")
        entry = _parse_last_line(buf)
        assert entry["level"] == "WARNING"

    def test_message_field_correct(self) -> None:
        """REQ-018 — message field contains the logged string."""
        log, buf = _capture_logger("test_msg")
        log.info("specific test message")
        entry = _parse_last_line(buf)
        assert "specific test message" in entry.get("message", "")

    def test_output_is_valid_json(self) -> None:
        """REQ-018 — every line of output is parseable JSON."""
        log, buf = _capture_logger("test_json")
        for msg in ("first", "second", "third"):
            log.debug(msg)
        buf.seek(0)
        for line in buf.read().splitlines():
            if line.strip():
                parsed = json.loads(line)  # raises if not valid JSON
                assert isinstance(parsed, dict)


class TestLogLevelFiltering:
    """REQ-018 AC2 — DEBUG entries suppressed at INFO level."""

    def test_debug_suppressed_at_info_level(self) -> None:
        """REQ-018 — DEBUG messages not emitted when logger is at INFO."""
        log, buf = _capture_logger("test_filter", level="INFO")
        log.debug("this should not appear")
        log.info("this should appear")
        buf.seek(0)
        lines = [ln for ln in buf.read().splitlines() if ln.strip()]
        # Only the INFO line should be present
        assert len(lines) == 1
        entry = json.loads(lines[0])
        assert "should not appear" not in entry.get("message", "")
        assert "should appear" in entry.get("message", "")

    def test_debug_visible_at_debug_level(self) -> None:
        """REQ-018 — DEBUG messages emitted when logger is at DEBUG."""
        log, buf = _capture_logger("test_debug_visible", level="DEBUG")
        log.debug("debug visible")
        entry = _parse_last_line(buf)
        assert "debug visible" in entry.get("message", "")


class TestSecretStr:
    """REQ-015, REQ-018 AC4 — SecretStr masks credentials in repr/str."""

    def test_secret_str_repr_masked(self) -> None:
        """REQ-015 — SecretStr.__repr__ returns '***'."""
        s = SecretStr("super-secret-token-abc123")
        assert repr(s) == "***"

    def test_secret_str_str_masked(self) -> None:
        """REQ-015 — SecretStr.__str__ returns '***'."""
        s = SecretStr("another-secret")
        assert str(s) == "***"

    def test_secret_str_get_secret_value(self) -> None:
        """REQ-015 — get_secret_value() returns the actual value."""
        s = SecretStr("plaintext-value")
        assert s.get_secret_value() == "plaintext-value"

    def test_secret_not_leaked_in_log(self) -> None:
        """REQ-018 AC4 — SecretStr value does not appear in log output."""
        log, buf = _capture_logger("test_secret_leak")
        secret = SecretStr("DO_NOT_LOG_THIS_VALUE")
        # Log the string representation — should show *** not the real value
        log.info("credential value: %s", secret)
        buf.seek(0)
        raw_output = buf.read()
        assert "DO_NOT_LOG_THIS_VALUE" not in raw_output
        assert "***" in raw_output

    def test_secret_str_equality(self) -> None:
        """SecretStr equality compares underlying values."""
        assert SecretStr("abc") == SecretStr("abc")
        assert SecretStr("abc") != SecretStr("xyz")


# ---------------------------------------------------------------------------
# Error-path tests
# ---------------------------------------------------------------------------


class TestGetLoggerErrors:
    """Error paths for get_logger factory."""

    def test_invalid_level_raises_value_error(self) -> None:
        """REQ-018 — invalid log level string raises ValueError."""
        with pytest.raises(ValueError, match="Invalid log level"):
            get_logger("test_invalid", level="NONSENSE")

    def test_empty_level_raises_value_error(self) -> None:
        """REQ-018 — empty log level string raises ValueError."""
        with pytest.raises(ValueError, match="Invalid log level"):
            get_logger("test_empty_level", level="")

    def test_lowercase_level_accepted(self) -> None:
        """REQ-018 — lowercase level names are normalised and accepted."""
        logger_name = "docs_sync.test_lowercase_lvl"
        logging.getLogger(logger_name).handlers.clear()
        log = get_logger("test_lowercase_lvl", level="debug")
        assert log.level == logging.DEBUG

    def test_file_handler_created(self, tmp_path: Path) -> None:
        """REQ-018 AC3 — file handler is created when log_file is specified."""
        log_path = str(tmp_path / "test.log")
        logger_name = "docs_sync.test_file_handler"
        logging.getLogger(logger_name).handlers.clear()
        log = get_logger("test_file_handler", log_file=log_path)
        log.info("written to file")
        assert os.path.exists(log_path)
        with open(log_path) as f:
            content = f.read()
        assert "written to file" in content
