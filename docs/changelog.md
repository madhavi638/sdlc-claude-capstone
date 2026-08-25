# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [1.0.0] — 2026-08-25

### Added

- **Document Collector** (`src/docs_sync/collector.py`) — discovers Markdown (`.md`), Python
  docstrings (`.py` via AST), and OpenAPI specs (`openapi.yaml`/`openapi.json`) under a
  configurable repo root with glob-based exclusion patterns (REQ-001, REQ-002, REQ-003).
- **JIRA Client** (`src/docs_sync/jira_client.py`) — fetches Epic, Story, Task, and Bug issues
  via JIRA REST API v3 with automatic pagination and retry (REQ-011, REQ-020).
- **Template Renderer** (`src/docs_sync/renderer.py`) — renders JIRA issues to Markdown using
  Jinja2 sandboxed templates; operator-overridable per issue type (REQ-012).
- **Secret Scanner** (`src/docs_sync/secret_scanner.py`) — regex-based scanner that blocks
  documents containing API tokens, passwords, AWS keys, JWTs, email addresses, and IPv4
  addresses from being synced (REQ-016).
- **State Manager** (`src/docs_sync/state.py`) — atomic JSON state file tracking per-document
  SHA-256 checksums and Confluence page IDs; crash-recovery via lock file (REQ-008, FND-001).
- **Confluence Client** (`src/docs_sync/confluence_client.py`) — creates and updates Confluence
  pages via REST API v2 with retry, dry-run support, and typed error hierarchy (REQ-013, REQ-014).
- **Conflict Detector** (`src/docs_sync/conflict_detector.py`) — detects Confluence page
  divergence since last sync and flags deleted documents for human review (REQ-009, REQ-010, FND-003).
- **Report Generator** (`src/docs_sync/reporter.py`) — writes timestamped Markdown and JSON
  sync reports with per-document status, conflict diffs, and run metadata (REQ-017).
- **Sync Orchestrator** (`src/docs_sync/orchestrator.py`) — coordinates the full pipeline with
  per-document exception isolation and exit codes 0/1/2 (REQ-019, FND-007).
- **CLI Entry Point** (`src/docs_sync/cli.py`) — `docs-sync` command with `--dry-run`, `--force`,
  `--output-dir`, `--log-level`, and `--version` flags (REQ-005, REQ-021, REQ-022).
- **GitHub Actions CI/CD** (`.github/workflows/`) — push trigger, PR dry-run with comment
  (FND-006), and daily scheduled sync with failure alerting (REQ-006, REQ-007).
- **Configuration** (`config/sync.yaml`) — YAML configuration with three-tier precedence:
  YAML < environment variable < CLI flag (REQ-022).
- **Structured Logging** (`src/docs_sync/logger.py`) — JSON-formatted logs with `SecretStr`
  redaction of credentials (REQ-018, REQ-015).
- **Requirements Traceability Matrix** (`requirements/traceability.md`) — maps all 25 REQ-NNN
  to implementing tasks and test functions (REQ-025).

### Fixed

- CR-002: `ConfluenceClient._translate_error` now typed `NoReturn` and accepts `exc` explicitly,
  eliminating fragile bare `raise` outside except context.
- CR-004: `StateManager.commit_all()` guards raw OS file descriptor against leak on `os.fdopen`
  failure.
- CR-005: `DocumentCollector._is_excluded()` now uses per-component path matching for correct
  `**` glob semantics across deeply nested directories.
- CR-006: `_git_branch()` sanitizes branch name (removes Markdown control characters), adds
  `encoding="utf-8"` to subprocess call, and logs at DEBUG on failure.

### Security

- All credentials stored exclusively as environment variables; `SecretStr` wrapper prevents
  accidental repr/log leakage (REQ-015).
- Secret scanner blocks PII from reaching Confluence (REQ-016).
- Jinja2 sandboxed environment prevents template code injection (REQ-012).
- `.env/` directory excluded from git and from document collection (REQ-002).

### Known Limitations

- CR-001 (Waived): Confluence XHTML body checksum vs raw Markdown input checksum mismatch
  will cause false-positive conflicts on second sync; deferred to v1.1.
- CR-007 (Waived): `email_address` and `ipv4_address` scanner patterns may produce false
  positives on documentation with example addresses; use `ALLOW_SKIP_SECRET_SCAN=true` or
  `extra_patterns` allowlist as workaround.

---

[1.0.0]: https://github.com/example-org/claude_capstone/releases/tag/v1.0.0
