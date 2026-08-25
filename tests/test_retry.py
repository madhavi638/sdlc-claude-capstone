"""Tests for the Retry Manager component.

REQ-020: Transient failure retry — exponential back-off, Retry-After header,
         permanent errors not retried, retry exhaustion raises.
REQ-025: Traceability — every test references its REQ.
"""

from __future__ import annotations

import httpx
import pytest

from docs_sync.config import RetryConfig
from docs_sync.retry import PermanentAPIError, RetryExhaustedError, RetryManager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_http_error(status_code: int, retry_after: str | None = None) -> httpx.HTTPStatusError:
    """Build a synthetic httpx.HTTPStatusError with the given status code."""
    headers = {}
    if retry_after is not None:
        headers["retry-after"] = retry_after
    response = httpx.Response(status_code, headers=headers, text="error body")
    request = httpx.Request("GET", "https://example.com/api")
    return httpx.HTTPStatusError(
        f"HTTP {status_code}",
        request=request,
        response=response,
    )


def _no_sleep(seconds: float) -> None:  # noqa: ARG001
    """Drop-in replacement for time.sleep that does nothing."""


def _make_manager(max_attempts: int = 3, max_wait: int = 60) -> RetryManager:
    return RetryManager(
        RetryConfig(max_attempts=max_attempts, max_wait_seconds=max_wait),
        sleep_fn=_no_sleep,
    )


# ---------------------------------------------------------------------------
# Happy-path tests
# ---------------------------------------------------------------------------


class TestSuccessfulCall:
    """REQ-020 — successful calls return normally."""

    def test_success_on_first_attempt(self) -> None:
        """REQ-020 — callable succeeds immediately; result returned."""
        manager = _make_manager()
        result = manager.call(lambda: 42)
        assert result == 42

    def test_success_after_two_transient_failures(self) -> None:
        """REQ-020 — succeeds on 3rd attempt after two 503 errors."""
        call_count = 0

        def flaky() -> str:
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise _make_http_error(503)
            return "ok"

        manager = _make_manager(max_attempts=5)
        result = manager.call(flaky)
        assert result == "ok"
        assert call_count == 3

    def test_success_after_429(self) -> None:
        """REQ-020 — succeeds after a 429 rate-limit response."""
        call_count = 0

        def rate_limited() -> str:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise _make_http_error(429)
            return "success"

        manager = _make_manager(max_attempts=3)
        result = manager.call(rate_limited)
        assert result == "success"
        assert call_count == 2

    def test_callable_with_args_and_kwargs(self) -> None:
        """REQ-020 — args and kwargs are forwarded to the callable."""

        def add(a: int, b: int = 0) -> int:
            return a + b

        manager = _make_manager()
        assert manager.call(add, 3, b=4) == 7


# ---------------------------------------------------------------------------
# Retry-After header tests
# ---------------------------------------------------------------------------


class TestRetryAfterHeader:
    """REQ-020 AC2 — Retry-After header value governs sleep duration."""

    def test_retry_after_header_respected(self) -> None:
        """REQ-020 — sleep is called with the Retry-After value."""
        sleep_calls: list[float] = []

        def recording_sleep(seconds: float) -> None:
            sleep_calls.append(seconds)

        call_count = 0

        def flaky() -> str:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise _make_http_error(429, retry_after="2")
            return "done"

        manager = RetryManager(
            RetryConfig(max_attempts=3, max_wait_seconds=60),
            sleep_fn=recording_sleep,
        )
        manager.call(flaky)
        assert len(sleep_calls) == 1
        assert sleep_calls[0] == pytest.approx(2.0)

    def test_missing_retry_after_falls_back_to_backoff(self) -> None:
        """REQ-020 — absence of Retry-After falls back to back-off formula."""
        sleep_calls: list[float] = []

        def recording_sleep(seconds: float) -> None:
            sleep_calls.append(seconds)

        call_count = 0

        def flaky() -> str:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise _make_http_error(429)  # no Retry-After header
            return "done"

        manager = RetryManager(
            RetryConfig(max_attempts=3, max_wait_seconds=60),
            sleep_fn=recording_sleep,
        )
        manager.call(flaky)
        # Back-off value for attempt 1 is random in [0, 1); must be non-negative
        assert len(sleep_calls) == 1
        assert sleep_calls[0] >= 0.0


# ---------------------------------------------------------------------------
# Permanent error tests
# ---------------------------------------------------------------------------


class TestPermanentErrors:
    """REQ-020 AC3 — Non-retryable 4xx errors raised immediately."""

    @pytest.mark.parametrize("status_code", [400, 401, 403, 404, 422])
    def test_4xx_raises_permanent_error_immediately(self, status_code: int) -> None:
        """REQ-020 — HTTP 4xx (not 429) raises PermanentAPIError without retry."""
        call_count = 0

        def always_4xx() -> None:
            nonlocal call_count
            call_count += 1
            raise _make_http_error(status_code)

        manager = _make_manager(max_attempts=3)
        with pytest.raises(PermanentAPIError) as exc_info:
            manager.call(always_4xx)

        # Called exactly once — no retries
        assert call_count == 1
        assert exc_info.value.status_code == status_code

    def test_permanent_error_carries_status_code(self) -> None:
        """REQ-020 — PermanentAPIError.status_code is the HTTP status."""
        manager = _make_manager()
        with pytest.raises(PermanentAPIError) as exc_info:
            manager.call(lambda: (_ for _ in ()).throw(_make_http_error(404)))
        assert exc_info.value.status_code == 404


# ---------------------------------------------------------------------------
# Retry exhaustion tests
# ---------------------------------------------------------------------------


class TestRetryExhaustion:
    """REQ-020 AC3 — RetryExhaustedError raised after max attempts."""

    def test_exhausted_after_max_503_attempts(self) -> None:
        """REQ-020 — RetryExhaustedError raised after max_attempts 503s."""
        call_count = 0

        def always_503() -> None:
            nonlocal call_count
            call_count += 1
            raise _make_http_error(503)

        manager = _make_manager(max_attempts=3)
        with pytest.raises(RetryExhaustedError) as exc_info:
            manager.call(always_503)

        assert call_count == 3
        assert exc_info.value.attempts == 3

    def test_exhausted_after_transport_errors(self) -> None:
        """REQ-020 — Transport errors (timeouts) are also retried until exhausted."""
        call_count = 0

        def always_timeout() -> None:
            nonlocal call_count
            call_count += 1
            raise httpx.ConnectTimeout("timeout", request=httpx.Request("GET", "https://x.com"))

        manager = _make_manager(max_attempts=2)
        with pytest.raises(RetryExhaustedError) as exc_info:
            manager.call(always_timeout)

        assert call_count == 2
        assert exc_info.value.attempts == 2

    def test_exhausted_error_carries_last_exception(self) -> None:
        """REQ-020 — RetryExhaustedError.last_exception is the final error."""
        original_exc = _make_http_error(502)

        def always_502() -> None:
            raise original_exc

        manager = _make_manager(max_attempts=1)
        with pytest.raises(RetryExhaustedError) as exc_info:
            manager.call(always_502)

        assert isinstance(exc_info.value.last_exception, httpx.HTTPStatusError)

    def test_max_attempts_one_means_no_retry(self) -> None:
        """REQ-020 — max_attempts=1 means a single attempt, no retry loop."""
        call_count = 0

        def always_fail() -> None:
            nonlocal call_count
            call_count += 1
            raise _make_http_error(500)

        manager = _make_manager(max_attempts=1)
        with pytest.raises(RetryExhaustedError):
            manager.call(always_fail)
        assert call_count == 1


# ---------------------------------------------------------------------------
# Back-off behaviour tests
# ---------------------------------------------------------------------------


class TestBackoff:
    """Verify back-off values stay within configured bounds."""

    def test_backoff_capped_at_max_wait(self) -> None:
        """REQ-020 — Back-off never exceeds max_wait_seconds."""
        manager = _make_manager(max_attempts=1, max_wait=5)
        # For large attempt numbers the jitter should still be <= max_wait
        for attempt in range(1, 20):
            value = manager._backoff(attempt)
            assert value <= 5.0

    def test_backoff_non_negative(self) -> None:
        """REQ-020 — Back-off is always >= 0."""
        manager = _make_manager()
        for attempt in range(1, 10):
            assert manager._backoff(attempt) >= 0.0
