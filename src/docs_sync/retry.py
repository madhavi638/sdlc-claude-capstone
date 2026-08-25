"""Retry Manager — exponential back-off with jitter for transient API errors.

REQ-020: Retry on HTTP 429 / 5xx with exponential back-off + jitter.
         Honour Retry-After header on 429.  Raise PermanentAPIError on 4xx
         (except 429).  Raise RetryExhaustedError when attempts exhausted.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable
from typing import Any, TypeVar

import httpx

from docs_sync.config import RetryConfig

logger = logging.getLogger("docs_sync.retry")

# ---------------------------------------------------------------------------
# Custom exceptions
# ---------------------------------------------------------------------------


class PermanentAPIError(Exception):
    """Raised for non-retryable HTTP 4xx errors (excluding 429).

    Attributes:
        status_code: The HTTP status code returned by the API.
        response_body: The raw response body text (may be empty).
    """

    def __init__(self, status_code: int, response_body: str = "") -> None:
        self.status_code = status_code
        self.response_body = response_body
        super().__init__(f"Permanent API error: HTTP {status_code}. Body: {response_body[:200]}")


class RetryExhaustedError(Exception):
    """Raised when all retry attempts for a transient error are exhausted.

    Attributes:
        attempts: Total number of attempts made.
        last_exception: The exception from the final attempt.
    """

    def __init__(self, attempts: int, last_exception: Exception) -> None:
        self.attempts = attempts
        self.last_exception = last_exception
        super().__init__(
            f"Retry exhausted after {attempts} attempt(s). "
            f"Last error: {last_exception}"
        )


# ---------------------------------------------------------------------------
# Type variable for the callable return type
# ---------------------------------------------------------------------------

_T = TypeVar("_T")

# ---------------------------------------------------------------------------
# Retry Manager
# ---------------------------------------------------------------------------

# HTTP status codes that trigger a retry
_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset(
    {429, 500, 502, 503, 504, 507, 599}
)


class RetryManager:
    """Wraps callable API functions with a configurable retry policy.

    Transient errors (HTTP 429, 5xx, network timeouts) are retried using
    exponential back-off with jitter.  Permanent errors (HTTP 4xx except 429)
    raise :class:`PermanentAPIError` immediately.

    Args:
        config: A :class:`~docs_sync.config.RetryConfig` with ``max_attempts``
            and ``max_wait_seconds`` settings.
        sleep_fn: Injected sleep function — override in tests to avoid real
            delays (default: :func:`time.sleep`).
    """

    def __init__(
        self,
        config: RetryConfig,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._max_attempts = config.max_attempts
        self._max_wait = float(config.max_wait_seconds)
        self._sleep = sleep_fn

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def call(self, fn: Callable[..., _T], *args: Any, **kwargs: Any) -> _T:
        """Invoke *fn* with retry logic applied.

        Args:
            fn: Any callable that may raise :class:`httpx.HTTPStatusError`
                or :class:`httpx.TransportError` on failure.
            *args: Positional arguments forwarded to *fn*.
            **kwargs: Keyword arguments forwarded to *fn*.

        Returns:
            The return value of *fn* on success.

        Raises:
            PermanentAPIError: For non-retryable HTTP 4xx errors.
            RetryExhaustedError: When all retry attempts are consumed by
                transient errors.
        """
        last_exc: Exception | None = None

        for attempt in range(1, self._max_attempts + 1):
            try:
                result = fn(*args, **kwargs)
                if attempt > 1:
                    logger.debug(
                        "Retry succeeded",
                        extra={
                            "component": "retry",
                            "attempt": attempt,
                            "callable": getattr(fn, "__name__", repr(fn)),
                        },
                    )
                return result  # type: ignore[return-value]

            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                body = exc.response.text[:500] if exc.response else ""

                if status == 429:
                    wait = self._retry_after(exc) or self._backoff(attempt)
                    logger.debug(
                        "HTTP 429 — rate limited; waiting %.1fs before retry %d/%d",
                        wait,
                        attempt,
                        self._max_attempts,
                        extra={"component": "retry"},
                    )
                    self._sleep(wait)
                    last_exc = exc
                    continue

                if status in _RETRYABLE_STATUS_CODES:
                    wait = self._backoff(attempt)
                    logger.debug(
                        "HTTP %d — transient error; waiting %.1fs before retry %d/%d",
                        status,
                        wait,
                        attempt,
                        self._max_attempts,
                        extra={"component": "retry"},
                    )
                    self._sleep(wait)
                    last_exc = exc
                    continue

                # 4xx (not 429) — permanent failure, no retry
                raise PermanentAPIError(status, body) from exc

            except httpx.TransportError as exc:
                # Network-level transient error (timeout, connection reset, …)
                wait = self._backoff(attempt)
                logger.debug(
                    "Transport error — waiting %.1fs before retry %d/%d: %s",
                    wait,
                    attempt,
                    self._max_attempts,
                    exc,
                    extra={"component": "retry"},
                )
                self._sleep(wait)
                last_exc = exc
                continue

        # All attempts exhausted
        raise RetryExhaustedError(self._max_attempts, last_exc or Exception("unknown"))

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _backoff(self, attempt: int) -> float:
        """Compute capped exponential back-off with full jitter.

        Formula: min(max_wait, 2^(attempt-1)) * random(0, 1)
        """
        base = min(self._max_wait, 2 ** (attempt - 1))
        return base * random.random()

    @staticmethod
    def _retry_after(exc: httpx.HTTPStatusError) -> float | None:
        """Parse the Retry-After header; return seconds or None."""
        header = exc.response.headers.get("retry-after", "")
        if header:
            try:
                return float(header)
            except ValueError:
                pass
        return None
