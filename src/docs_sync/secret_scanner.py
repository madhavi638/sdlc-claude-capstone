"""Secret Scanner — regex-based scanner that detects secrets/PII in document content.

REQ-015: Credentials must never be synced to Confluence; scanner blocks them.
FND-002: ALLOW_SKIP_SECRET_SCAN=true env var permits skipping; always logs WARNING.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

from docs_sync.logger import get_logger

# ---------------------------------------------------------------------------
# Violation dataclass
# ---------------------------------------------------------------------------


@dataclass
class ScanViolation:
    """Describes a single secret/PII detected in document content."""

    pattern_name: str
    matched_value: str
    line_number: int
    line_content: str


# ---------------------------------------------------------------------------
# Built-in patterns
# ---------------------------------------------------------------------------

# Each entry: (pattern_name, compiled_regex)
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # Generic high-entropy API tokens / bearer tokens (min 20 chars of word chars)
    (
        "api_token",
        re.compile(r"(?i)(?:api[_\-]?(?:key|token)|bearer)[^\w][\s]*[\w\-]{20,}", re.IGNORECASE),
    ),
    # Passwords in assignment context  (password = "...", PASSWORD: "...")
    (
        "password_assignment",
        re.compile(
            r'(?i)(?:password|passwd|pwd)\s*[=:]\s*["\']?[^\s"\']{6,}["\']?',
            re.IGNORECASE,
        ),
    ),
    # AWS Access Key ID  (AKIA...)
    (
        "aws_access_key_id",
        re.compile(r"(?<![A-Z0-9])(AKIA[0-9A-Z]{16})(?![A-Z0-9])"),
    ),
    # AWS Secret Access Key (40-char base64-like after common label)
    (
        "aws_secret_access_key",
        re.compile(
            r'(?i)aws[_\-]?secret[_\-]?(?:access[_\-]?)?key\s*[=:]\s*["\']?[A-Za-z0-9/+]{40}["\']?'
        ),
    ),
    # RSA / PEM private key header
    (
        "private_key",
        re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"),
    ),
    # JWT  (three base64url segments separated by dots)
    (
        "jwt_token",
        re.compile(
            r"eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+"
        ),
    ),
    # Email address
    (
        "email_address",
        re.compile(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}"),
    ),
    # IPv4 address (not localhost / RFC 1918 private ranges are still flagged)
    (
        "ipv4_address",
        re.compile(
            r"(?<!\d)(?:(?:25[0-5]|2[0-4]\d|[01]?\d\d?)\.){3}"
            r"(?:25[0-5]|2[0-4]\d|[01]?\d\d?)(?!\d)"
        ),
    ),
    # Generic secret / token assignment
    (
        "secret_assignment",
        re.compile(
            r'(?i)(?:secret|token|auth[_\-]?token)\s*[=:]\s*["\']?[^\s"\']{8,}["\']?',
            re.IGNORECASE,
        ),
    ),
]

# ---------------------------------------------------------------------------
# Scanner
# ---------------------------------------------------------------------------

_LOGGER = get_logger("secret_scanner")


class SecretScanner:
    """Scans text content for secrets and PII patterns.

    Usage
    -----
    scanner = SecretScanner()
    violations = scanner.scan(content, source_path="docs/readme.md")
    if violations:
        raise ...

    Skip behaviour (FND-002)
    ------------------------
    When ``ALLOW_SKIP_SECRET_SCAN=true`` is set in the environment, :meth:`scan`
    returns an empty list immediately after logging a WARNING.  The caller is
    responsible for deciding whether to proceed.
    """

    def __init__(
        self,
        extra_patterns: list[tuple[str, re.Pattern[str]]] | None = None,
    ) -> None:
        self._patterns = list(_PATTERNS)
        if extra_patterns:
            self._patterns.extend(extra_patterns)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def scan(self, content: str, source_path: str = "<unknown>") -> list[ScanViolation]:
        """Scan *content* for secrets and PII.

        Args:
            content: The full text to scan.
            source_path: Identifier used in log messages (e.g. file path).

        Returns:
            List of :class:`ScanViolation` objects.  Empty list means clean.
            When ``ALLOW_SKIP_SECRET_SCAN=true``, always returns empty list
            after logging a WARNING.
        """
        if self._skip_requested():
            _LOGGER.warning(
                "Secret scan skipped — ALLOW_SKIP_SECRET_SCAN=true",
                extra={"source_path": source_path},
            )
            return []

        violations: list[ScanViolation] = []
        lines = content.splitlines()

        for line_number, line in enumerate(lines, start=1):
            for pattern_name, pattern in self._patterns:
                match = pattern.search(line)
                if match:
                    violations.append(
                        ScanViolation(
                            pattern_name=pattern_name,
                            matched_value=match.group(0),
                            line_number=line_number,
                            line_content=line.strip(),
                        )
                    )

        if violations:
            _LOGGER.warning(
                "Secret scan found violations",
                extra={"source_path": source_path, "violation_count": len(violations)},
            )
        else:
            _LOGGER.debug(
                "Secret scan clean",
                extra={"source_path": source_path},
            )

        return violations

    def scan_many(
        self, items: list[tuple[str, str]]
    ) -> dict[str, list[ScanViolation]]:
        """Scan multiple ``(source_path, content)`` pairs.

        Returns:
            Dict mapping source_path to its list of violations (omits clean items).
        """
        results: dict[str, list[ScanViolation]] = {}
        for source_path, content in items:
            found = self.scan(content, source_path)
            if found:
                results[source_path] = found
        return results

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _skip_requested() -> bool:
        return os.environ.get("ALLOW_SKIP_SECRET_SCAN", "").strip().lower() == "true"
