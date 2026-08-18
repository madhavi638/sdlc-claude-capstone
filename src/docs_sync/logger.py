"""Logger component — structured JSON-lines logging to stdout and rotating file.

REQ-018: Structured logging with configurable verbosity, JSON-lines format,
         stdout + file output, log rotation by size.
"""

from __future__ import annotations

import logging
import logging.handlers
import sys
from typing import Any

# ---------------------------------------------------------------------------
# SecretStr — lightweight wrapper that masks values in repr/str (REQ-015)
# ---------------------------------------------------------------------------

class SecretStr:
    """A string wrapper whose repr and str always render as '***'.

    Use this for any credential or token field stored on a dataclass so that
    accidental logging of the object never exposes the secret value.
    """

    def __init__(self, value: str) -> None:
        self._value = value

    def get_secret_value(self) -> str:
        """Return the plaintext value (call only when actually needed)."""
        return self._value

    def __repr__(self) -> str:
        return "***"

    def __str__(self) -> str:
        return "***"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, SecretStr):
            return self._value == other._value
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._value)


# ---------------------------------------------------------------------------
# JSON-lines formatter
# ---------------------------------------------------------------------------

try:
    from pythonjsonlogger import jsonlogger  # type: ignore[import-untyped]

    class _JsonFormatter(jsonlogger.JsonFormatter):  # type: ignore[misc]
        """Emit one JSON object per line with timestamp, level, component, message."""

        def add_fields(
            self,
            log_record: dict[str, Any],
            record: logging.LogRecord,
            message_dict: dict[str, Any],
        ) -> None:
            super().add_fields(log_record, record, message_dict)
            log_record["timestamp"] = self.formatTime(record, self.datefmt)
            log_record["level"] = record.levelname
            log_record["component"] = getattr(record, "component", record.name)

except ImportError:  # pragma: no cover — fallback for environments without the lib
    import json as _json

    class _JsonFormatter(logging.Formatter):  # type: ignore[no-redef]
        def format(self, record: logging.LogRecord) -> str:
            entry = {
                "timestamp": self.formatTime(record),
                "level": record.levelname,
                "component": getattr(record, "component", record.name),
                "message": record.getMessage(),
            }
            return _json.dumps(entry)


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

_VALID_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


def get_logger(
    component: str,
    *,
    level: str = "INFO",
    log_file: str | None = None,
    max_bytes: int = 10 * 1024 * 1024,  # 10 MB
    backup_count: int = 5,
) -> logging.Logger:
    """Return a logger that emits JSON-lines to stdout and optionally a file.

    Args:
        component: Name embedded in every log entry as the ``component`` field.
        level: Log level string — one of DEBUG / INFO / WARNING / ERROR / CRITICAL.
        log_file: Optional path to a rotating log file.  When ``None`` only
            stdout is used.
        max_bytes: Rotation threshold in bytes (default 10 MB).
        backup_count: Number of rotated backup files to retain (default 5).

    Returns:
        A :class:`logging.Logger` configured with JSON-lines output.

    Raises:
        ValueError: If *level* is not a recognised log-level string.
    """
    upper = level.upper()
    if upper not in _VALID_LEVELS:
        raise ValueError(
            f"Invalid log level {level!r}. Must be one of: {', '.join(sorted(_VALID_LEVELS))}"
        )

    numeric_level = getattr(logging, upper)
    logger = logging.getLogger(f"docs_sync.{component}")
    logger.setLevel(numeric_level)

    # Prevent duplicate handlers when get_logger is called multiple times
    # for the same component (e.g. in tests).
    if logger.handlers:
        return logger

    formatter = _JsonFormatter()

    # Stdout handler
    stdout_handler = logging.StreamHandler(sys.stdout)
    stdout_handler.setLevel(numeric_level)
    stdout_handler.setFormatter(formatter)
    logger.addHandler(stdout_handler)

    # Rotating file handler (optional)
    if log_file:
        file_handler = logging.handlers.RotatingFileHandler(
            log_file,
            maxBytes=max_bytes,
            backupCount=backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(numeric_level)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    # Prevent propagation to root logger to avoid duplicate output
    logger.propagate = False

    return logger
