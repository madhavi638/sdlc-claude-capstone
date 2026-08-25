"""Tests for docs_sync.secret_scanner.

Covers:
- Clean content returns empty violations list
- Each built-in pattern fires on matching content
- Multiple violations returned for multi-pattern content
- Empty content is clean
- ALLOW_SKIP_SECRET_SCAN=true bypasses scan and logs WARNING
- ScanViolation fields are populated correctly
"""

from __future__ import annotations

import pytest

from docs_sync.secret_scanner import ScanViolation, SecretScanner

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def scanner() -> SecretScanner:
    return SecretScanner()


# ---------------------------------------------------------------------------
# Clean content
# ---------------------------------------------------------------------------


def test_clean_content_returns_empty(scanner: SecretScanner) -> None:
    violations = scanner.scan("This is a normal README with no secrets.")
    assert violations == []


def test_empty_content_returns_empty(scanner: SecretScanner) -> None:
    violations = scanner.scan("")
    assert violations == []


def test_whitespace_only_content_returns_empty(scanner: SecretScanner) -> None:
    violations = scanner.scan("   \n\n\t  ")
    assert violations == []


# ---------------------------------------------------------------------------
# Pattern detection — each pattern fires
# ---------------------------------------------------------------------------


def test_detects_api_token(scanner: SecretScanner) -> None:
    content = "api_token = abcdefghijklmnopqrstuvwxyz123456"
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert any("api_token" in n or "secret" in n for n in names)


def test_detects_password_assignment(scanner: SecretScanner) -> None:
    content = 'password = "SuperSecret123!"'
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert "password_assignment" in names


def test_detects_password_colon_syntax(scanner: SecretScanner) -> None:
    content = "PASSWORD: mysecretpassword"
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert "password_assignment" in names


def test_detects_aws_access_key_id(scanner: SecretScanner) -> None:
    content = "AWS Key: AKIAIOSFODNN7EXAMPLE"
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert "aws_access_key_id" in names


def test_detects_aws_secret_access_key(scanner: SecretScanner) -> None:
    content = "aws_secret_access_key = wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert "aws_secret_access_key" in names


def test_detects_private_key_header(scanner: SecretScanner) -> None:
    content = "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA..."
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert "private_key" in names


def test_detects_openssh_private_key(scanner: SecretScanner) -> None:
    content = "-----BEGIN OPENSSH PRIVATE KEY-----"
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert "private_key" in names


def test_detects_jwt_token(scanner: SecretScanner) -> None:
    # A realistic JWT (header.payload.signature all base64url encoded)
    jwt = (
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIn0"
        ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    )
    violations = scanner.scan(f"Authorization: Bearer {jwt}")
    names = [v.pattern_name for v in violations]
    assert "jwt_token" in names


def test_detects_email_address(scanner: SecretScanner) -> None:
    content = "Contact: user@example.com for support."
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert "email_address" in names


def test_detects_ipv4_address(scanner: SecretScanner) -> None:
    content = "Server IP: 192.168.1.100"
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert "ipv4_address" in names


def test_detects_secret_assignment(scanner: SecretScanner) -> None:
    content = "secret = my_very_secret_value_here"
    violations = scanner.scan(content)
    names = [v.pattern_name for v in violations]
    assert "secret_assignment" in names


def test_detects_auth_token_assignment(scanner: SecretScanner) -> None:
    content = "auth_token: ghp_16C7e42F292c6912E7710c838347Ae178B4a"
    violations = scanner.scan(content)
    assert len(violations) > 0


# ---------------------------------------------------------------------------
# Multiple violations
# ---------------------------------------------------------------------------


def test_multiple_violations_returned(scanner: SecretScanner) -> None:
    content = (
        "password = secret123\n"
        "email: admin@corp.example.com\n"
        "AWS Key: AKIAIOSFODNN7EXAMPLE\n"
    )
    violations = scanner.scan(content)
    assert len(violations) >= 3


def test_violation_line_numbers_are_correct(scanner: SecretScanner) -> None:
    content = "line one\npassword = abc123\nline three"
    violations = scanner.scan(content)
    pw_violations = [v for v in violations if v.pattern_name == "password_assignment"]
    assert pw_violations
    assert pw_violations[0].line_number == 2


def test_violation_matched_value_populated(scanner: SecretScanner) -> None:
    content = "password = hunter2"
    violations = scanner.scan(content)
    pw = next((v for v in violations if v.pattern_name == "password_assignment"), None)
    assert pw is not None
    assert "hunter2" in pw.matched_value or "password" in pw.matched_value.lower()


def test_violation_line_content_populated(scanner: SecretScanner) -> None:
    content = "  password = topsecret  "
    violations = scanner.scan(content)
    pw = next((v for v in violations if v.pattern_name == "password_assignment"), None)
    assert pw is not None
    assert "password" in pw.line_content.lower()


def test_scan_many_returns_only_dirty_paths(scanner: SecretScanner) -> None:
    items = [
        ("clean.md", "No secrets here."),
        ("dirty.md", "password = badvalue"),
    ]
    results = scanner.scan_many(items)
    assert "clean.md" not in results
    assert "dirty.md" in results


# ---------------------------------------------------------------------------
# ALLOW_SKIP_SECRET_SCAN
# ---------------------------------------------------------------------------


def test_skip_env_var_bypasses_scan(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOW_SKIP_SECRET_SCAN", "true")
    scanner = SecretScanner()
    violations = scanner.scan("password = supersecret")
    assert violations == []


def test_skip_env_var_case_insensitive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOW_SKIP_SECRET_SCAN", "TRUE")
    scanner = SecretScanner()
    violations = scanner.scan("AKIAIOSFODNN7EXAMPLE")
    assert violations == []


def test_skip_env_var_false_does_not_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ALLOW_SKIP_SECRET_SCAN", "false")
    scanner = SecretScanner()
    violations = scanner.scan("password = supersecret")
    assert len(violations) > 0


def test_skip_env_var_absent_does_not_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ALLOW_SKIP_SECRET_SCAN", raising=False)
    scanner = SecretScanner()
    violations = scanner.scan("password = supersecret")
    assert len(violations) > 0


# ---------------------------------------------------------------------------
# Extra patterns
# ---------------------------------------------------------------------------


def test_extra_pattern_fires(scanner: SecretScanner) -> None:
    import re

    custom = SecretScanner(
        extra_patterns=[("custom_token", re.compile(r"CUSTOM_SECRET_\w+"))]
    )
    violations = custom.scan("key: CUSTOM_SECRET_abc123")
    names = [v.pattern_name for v in violations]
    assert "custom_token" in names


# ---------------------------------------------------------------------------
# ScanViolation dataclass
# ---------------------------------------------------------------------------


def test_scan_violation_is_dataclass() -> None:
    v = ScanViolation(
        pattern_name="test",
        matched_value="val",
        line_number=1,
        line_content="test val",
    )
    assert v.pattern_name == "test"
    assert v.matched_value == "val"
    assert v.line_number == 1
    assert v.line_content == "test val"
