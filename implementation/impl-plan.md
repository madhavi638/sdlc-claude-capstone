# Implementation Plan — Automated Documentation Sync (EPIC: HMS-1)

**Project:** Automated Documentation Sync
**Epic:** HMS-1
**Version:** 1.0.0
**Date:** 2026-08-18
**Status:** Draft
**Prepared by:** impl-plan-agent

---

## Table of Contents

1. [Task List](#task-list)
2. [Dependency Graph](#dependency-graph)
3. [REQ Coverage Matrix](#req-coverage-matrix)

---

## Task List

---

### TASK-001 — Scaffold Project Structure and Tooling

**Component:** Project scaffolding / CI skeleton

**REQ Traceability:** REQ-024, REQ-025

**Depends On:** None

**Effort:** M

**Acceptance Criteria:**
1. `pyproject.toml` exists at the repository root, declares `[project]` metadata (name `docs-sync`, version `1.0.0`, `requires-python = ">=3.11"`), a `[project.scripts]` entry pointing to the CLI entry point, and a `[tool.ruff]` section with `line-length = 100` and `target-version = "py311"`.
2. The package directory `src/docs_sync/__init__.py` exists and is importable; the directories `requirements/`, `architecture/`, `design/`, `implementation/`, `tests/`, `reports/`, `docs/`, `config/`, and `.github/workflows/` exist in the repository.
3. Running `pip install -e .` from the repository root completes without error and produces a `docs-sync` command on the `PATH`.
4. Running `ruff check .` on the freshly scaffolded codebase (containing only `__init__.py` stubs) exits with code `0` and zero errors.

---

### TASK-002 — Implement Logger Component

**Component:** Logger

**REQ Traceability:** REQ-018

**Depends On:** TASK-001

**Effort:** M

**Acceptance Criteria:**
1. `src/docs_sync/logger.py` exports a `get_logger(component: str) -> logging.Logger` factory that returns a logger emitting JSON-lines entries (via `python-json-logger`) to both stdout and a rotating file handler; each entry contains `timestamp`, `level`, `component`, and `message` fields.
2. The file handler uses `logging.handlers.RotatingFileHandler` with configurable `max_bytes` (default 10 MB) and `backup_count` (default 5) parameters.
3. Calling `get_logger` at `DEBUG` level causes all DEBUG-and-above entries to appear; calling it at `INFO` level suppresses DEBUG entries.
4. No log entry produced by the Logger (at any level) contains a credential value, API token, or secret string; this is verified by asserting that any `SecretStr`-typed value passed to a log message renders as `***` rather than its plaintext value.

---

### TASK-003 — Implement Config Loader

**Component:** Config Loader

**REQ Traceability:** REQ-002, REQ-014, REQ-015, REQ-022

**Depends On:** TASK-001, TASK-002

**Effort:** M

**Acceptance Criteria:**
1. `src/docs_sync/config.py` exports a `Config` dataclass whose credential fields (`jira_api_token`, `confluence_api_token`) are typed as `SecretStr` (a custom wrapper that returns `***` from `__repr__` and `__str__`), preventing accidental leakage in exception tracebacks or log output.
2. `ConfigLoader.resolve(args) -> Config` reads a YAML configuration file (path from `args.config` or default `config/sync.yaml`), applies environment-variable overrides loaded from `.env/jira.env` via `python-dotenv`, and then applies CLI flag overrides with highest precedence; the returned `Config` is immutable.
3. If any required credential variable (`JIRA_API_TOKEN`, `CONFLUENCE_API_TOKEN`, `JIRA_BASE_URL`, `CONFLUENCE_BASE_URL`) is absent, `resolve()` raises `ConfigError` naming the missing variable, and the process exits with code `1` before any I/O.
4. If `--config <path>` points to a nonexistent file, `resolve()` raises `ConfigError` with a descriptive message and exits with code `1`; if an invalid Confluence space key is present, `resolve()` similarly fails fast.

---

### TASK-004 — Implement Retry Manager

**Component:** Retry Manager

**REQ Traceability:** REQ-020

**Depends On:** TASK-001, TASK-002

**Effort:** M

**Acceptance Criteria:**
1. `src/docs_sync/retry.py` exports `RetryManager` with a `call(fn, *args, **kwargs) -> Any` method that wraps any callable and retries on HTTP 429 and 5xx responses using exponential back-off with jitter; the maximum number of attempts and maximum wait interval are read from `Config`.
2. On HTTP 429, if the response contains a `Retry-After` header, the manager sleeps for that exact interval before the next attempt; if the header is absent, the exponential back-off formula is used.
3. On HTTP 4xx responses other than 429, the manager raises `PermanentAPIError` immediately without retrying; on exhausting all retry attempts for a transient error, it raises `RetryExhaustedError`.
4. Each successful retry (attempt N > 1) emits a DEBUG-level log entry recording the attempt number and the callable name.

---

### TASK-005 — Implement Document Collector

**Component:** Document Collector

**REQ Traceability:** REQ-001, REQ-002, REQ-003

**Depends On:** TASK-003

**Effort:** L

**Acceptance Criteria:**
1. `src/docs_sync/collector.py` exports `DocumentCollector.collect(config: Config) -> list[Document]`; it recursively traverses the repository root from `config.repo_root`, honoring exclusion glob patterns from `config.exclude_patterns` (which always include `.env/`, `node_modules/`, virtual-environment directories, and build artifacts), and returns a list of `Document` objects for supported types only.
2. Markdown files (`.md`) are read verbatim; Python source files (`.py`) have module-, class-, and function-level docstrings extracted; OpenAPI files (`openapi.yaml`, `openapi.json`) are parsed and normalized — each producing at least one `Document` per file.
3. Files of unsupported types are silently skipped and emitted as `skipped` events to the Logger; no exception is raised for unsupported types.
4. The list of discovered document paths returned by `collect()` is the complete authoritative set used by the Sync Orchestrator for deletion detection (TASK-013); the collector does not filter out previously-synced paths.

---

### TASK-006 — Implement JIRA Client

**Component:** JIRA Client

**REQ Traceability:** REQ-011, REQ-020, REQ-023

**Depends On:** TASK-003, TASK-004

**Effort:** L

**Acceptance Criteria:**
1. `src/docs_sync/jira_client.py` exports `JiraClient` with a `fetch_issues(config: Config) -> list[JiraIssue]` method that authenticates via Basic auth (email + API token from `Config`), issues JQL queries (or fetches explicit issue keys) against the JIRA REST API v3, and handles pagination transparently so that all matching issues are returned regardless of result-set size.
2. For each issue, the client maps `summary`, `description`, `acceptance_criteria`, `status`, `priority`, `assignee`, and any configured custom fields into a `JiraIssue` dataclass; absent optional fields are set to `None` and handled gracefully without raising.
3. Issue types not listed in the configuration (e.g., Sub-task) are skipped and logged at INFO level with the issue key.
4. All HTTP calls are delegated to `RetryManager.call()` so that transient API errors (429, 5xx) are retried according to the configured policy.

---

### TASK-007 — Implement Template Renderer

**Component:** Template Renderer

**REQ Traceability:** REQ-012

**Depends On:** TASK-003

**Effort:** M

**Acceptance Criteria:**
1. `src/docs_sync/renderer.py` exports `TemplateRenderer.render(issue: JiraIssue, config: Config) -> Document`; it uses Jinja2 with `SandboxedEnvironment` to render `JiraIssue` objects into Markdown `Document` objects using the appropriate template for each issue type (Epic, Story, Task).
2. Default templates for all three issue types are bundled under `src/docs_sync/templates/` in the installed package; an Epic template renders a heading, description, and linked Stories table; a Story template renders description, acceptance criteria, status, priority, and assignee.
3. If a custom template file for an issue type exists in the directory specified by `config.templates_dir`, the renderer loads that file in preference to the bundled default.
4. If a template references a field absent from a specific `JiraIssue`, rendering succeeds with the field replaced by a configurable placeholder string and a DEBUG-level log entry is recorded.

---

### TASK-008 — Implement Secret Scanner

**Component:** Secret Scanner

**REQ Traceability:** REQ-016

**Depends On:** TASK-002, TASK-003

**Effort:** M

**Acceptance Criteria:**
1. `src/docs_sync/scanner.py` exports `SecretScanner.scan(doc: Document, config: Config) -> ScanResult`; the scanner applies at minimum regex patterns for: 40-hex-char API keys, bearer-token patterns, `BEGIN PRIVATE KEY` / `BEGIN RSA PRIVATE KEY` headers, AWS access key IDs (`AKIA[0-9A-Z]{16}`), and email-address patterns; `ScanResult.allowed` is `False` and `ScanResult.matches` lists the matched patterns when any pattern fires.
2. When `--skip-secret-scan` is passed by the CLI, the scanner checks for the environment variable `ALLOW_SKIP_SECRET_SCAN=true`; if the variable is absent or not exactly `"true"`, the scanner logs an ERROR and the process exits with code `1` — the scan is NOT bypassed.
3. When both `--skip-secret-scan` is passed and `ALLOW_SKIP_SECRET_SCAN=true` is set, the scanner emits a CRITICAL-level log entry, records the bypass prominently in `ScanResult`, and returns `ScanResult(allowed=True, bypass_active=True)`.
4. A document cleared by the scanner (no matches, no bypass) is returned with `ScanResult(allowed=True, bypass_active=False)` and incurs no additional processing delay.

---

### TASK-009 — Implement Checksum / State Manager

**Component:** Checksum / State Manager

**REQ Traceability:** REQ-003, REQ-008, REQ-021

**Depends On:** TASK-002, TASK-003

**Effort:** M

**Acceptance Criteria:**
1. `src/docs_sync/state.py` exports `StateManager` with `compute_hash(content: str) -> str` (returns lowercase hex SHA-256 digest), `get_stored(path: str) -> StateEntry | None`, and `stage_update(path, source_hash, confluence_hash, page_id)` (in-memory only); the JSON state file is never modified per-document during a run.
2. `StateManager.flush()` writes all staged updates atomically: it serialises the complete updated state to a temporary file in the same directory as the state file, then calls `os.replace()` to rename it over the existing file; a `.state.lock` marker file is created at `StateManager.__init__()` and removed after the successful rename.
3. On `StateManager.__init__()`, if a `.state.lock` file is detected, the manager logs a WARNING, treats all documents as new for this run (returns `None` for every `get_stored()` call), and proceeds without error.
4. In dry-run mode (`config.dry_run is True`), `flush()` is a no-op and no `.state.lock` file is created; `get_stored()` still returns stored data from the previous run.

---

### TASK-010 — Implement Confluence Client

**Component:** Confluence Client

**REQ Traceability:** REQ-013, REQ-014, REQ-020, REQ-021, REQ-023

**Depends On:** TASK-003, TASK-004

**Effort:** L

**Acceptance Criteria:**
1. `src/docs_sync/confluence_client.py` exports `ConfluenceClient` with `get_page(page_id: str) -> ConfluencePage`, `create_page(space_key, parent_id, title, body) -> ConfluencePage`, and `update_page(page_id, version, title, body) -> ConfluencePage`; all calls authenticate via Basic auth using credentials from `Config` and are wrapped by `RetryManager.call()`.
2. In dry-run mode (`config.dry_run is True`), `create_page()` and `update_page()` log the intended operation at INFO level and return a synthetic `ConfluencePage` with `dry_run=True` without making any HTTP request.
3. A permanent API error (HTTP 4xx excluding 429) from any method raises `PermanentAPIError` with the HTTP status code and response body; the caller (Sync Orchestrator) catches this and marks the document as `failed`.
4. `get_page()` supports transparent handling of large payload responses via streaming chunks to avoid excessive memory usage; pagination is handled for any list-based Confluence API calls.

---

### TASK-011 — Implement Conflict Detector

**Component:** Conflict Detector

**REQ Traceability:** REQ-009, REQ-010

**Depends On:** TASK-009, TASK-010

**Effort:** M

**Acceptance Criteria:**
1. `src/docs_sync/conflict.py` exports `ConflictDetector.detect(current_page: ConfluencePage, stored: StateEntry, force: bool) -> ConflictResult`; it computes the SHA-256 hash of `current_page.body` and compares it to `stored.confluence_hash`; if they match, `ConflictResult.status` is `"no_conflict"`; if they differ, `status` is `"conflict"`.
2. When a conflict is detected and `force=False`, `ConflictResult.diff` contains a unified-diff string (generated via `difflib.unified_diff`) between the stored post-sync content and the current Confluence content; the document must not be written.
3. When a conflict is detected and `force=True`, `ConflictResult.status` is `"forced"` and `ConflictResult.diff` still contains the diff; the forced resolution is recorded in `ConflictResult.forced=True` so the Sync Orchestrator can log and report it.
4. When the stored `StateEntry` is `None` (new document, no prior sync), `detect()` returns `ConflictResult(status="new_document")` regardless of the `force` flag.

---

### TASK-012 — Implement Report Generator

**Component:** Report Generator

**REQ Traceability:** REQ-010, REQ-017

**Depends On:** TASK-002

**Effort:** M

**Acceptance Criteria:**
1. `src/docs_sync/reporter.py` exports `ReportGenerator.write(result: RunResult, config: Config) -> tuple[Path, Path]`; it writes a timestamped Markdown report (`report_<ISO-timestamp>.md`) and a JSON report (`report_<ISO-timestamp>.json`) to `config.reports_dir`; the tuple returns `(markdown_path, json_path)`.
2. The JSON report contains a top-level `summary` dict with integer counts for `created`, `updated`, `unchanged`, `skipped`, `failed`, `conflicting`, and `security_violation`; a `documents` array with per-document dicts containing `path`, `status`, `confluence_url` (when known), and `diff_excerpt` (for conflicting documents, up to 500 characters).
3. The Markdown report presents the same data in human-readable form with a summary table at the top; dry-run reports are prefixed with a prominent `[DRY RUN — no writes performed]` banner.
4. If a report file already exists at the computed path (timestamp collision), the generator appends a monotonically increasing suffix (`_1`, `_2`, …) rather than overwriting.

---

### TASK-013 — Implement Sync Orchestrator

**Component:** Sync Orchestrator

**REQ Traceability:** REQ-003, REQ-004, REQ-019, REQ-021, REQ-023

**Depends On:** TASK-005, TASK-006, TASK-007, TASK-008, TASK-009, TASK-010, TASK-011, TASK-012

**Effort:** L

**Acceptance Criteria:**
1. `src/docs_sync/orchestrator.py` exports `SyncOrchestrator.run(config: Config) -> RunResult`; it builds the document queue from `DocumentCollector.collect()` and `JiraClient.fetch_issues()` (rendered via `TemplateRenderer`), performs deletion detection by cross-referencing collected paths against `StateManager` entries, enqueues absent paths as `pending-deletion-review`, and processes all documents sequentially.
2. For each document: (a) passes it through `SecretScanner`; (b) computes its hash and calls `StateManager.get_stored()`; (c) if unchanged, marks it `unchanged` and continues; (d) otherwise fetches the Confluence page, calls `ConflictDetector.detect()`, and routes to create/update or conflict depending on the result; (e) on success calls `StateManager.stage_update()`; per-document exceptions are caught, the document is marked `failed`, and processing continues to the next document.
3. After the document queue is exhausted, the orchestrator calls `StateManager.flush()` (skipped in dry-run mode) before invoking `ReportGenerator.write()`; the returned `RunResult` contains the complete event log and summary counts.
4. The dry-run guard disables all Confluence write paths at the interface level: `ConfluenceClient.create_page()` and `update_page()` are called but return synthetic responses (as per TASK-010 dry-run behaviour) so that no HTTP write request is issued even if calling code reaches those methods.

---

### TASK-014 — Implement CLI Entry Point

**Component:** CLI Entry Point

**REQ Traceability:** REQ-005, REQ-019, REQ-021, REQ-022

**Depends On:** TASK-003, TASK-013

**Effort:** M

**Acceptance Criteria:**
1. `src/docs_sync/cli.py` implements the `docs-sync run` command (using `argparse` or `click`) accepting `--config`, `--dry-run`, `--force`, `--log-level`, `--space`, and `--skip-secret-scan` flags; `--help` prints all flags with their types, defaults, and one-line descriptions then exits with code `0`.
2. The CLI wraps the entire `SyncOrchestrator.run()` call in a `try/except Exception` block (the top-level exception boundary per FND-007); on an unhandled exception the handler logs the full stack trace at ERROR level via the structured Logger and calls `sys.exit(2)`.
3. On a `RunResult` with all documents successful and no conflicts, the CLI exits with code `0`; on any failed documents or unresolved conflicts, it exits with code `1`; on the top-level exception boundary firing, it exits with code `2`.
4. Given `--config <nonexistent-path>`, the CLI exits with code `1` and a descriptive error message before any I/O is attempted; given missing required credentials, it similarly exits with code `1` naming the missing variable.

---

### TASK-015 — Implement GitHub Actions Workflows

**Component:** GitHub Actions CI / CD

**REQ Traceability:** REQ-006, REQ-007, REQ-024

**Depends On:** TASK-014

**Effort:** M

**Acceptance Criteria:**
1. `.github/workflows/sync-on-push.yml` triggers on `push` to `main`, runs `ruff check .` and `pytest tests/` as mandatory gates, then executes `docs-sync run` with secrets injected via `env:` using `${{ secrets.* }}`; the sync report is uploaded as a workflow artifact via `actions/upload-artifact@v4`.
2. `.github/workflows/sync-on-pr.yml` triggers on `pull_request` targeting `main`, runs the same lint and test gates, then executes `docs-sync run --dry-run`; an `actions/github-script@v7` step reads `reports/report_latest.json` and posts a formatted summary table as an inline PR comment using `GITHUB_TOKEN` (no additional secret required).
3. `.github/workflows/sync-scheduled.yml` triggers on `schedule: cron('0 2 * * *')` (configurable via workflow input), runs the full sync, and captures failures in the workflow log so that a non-zero exit code fails the workflow step.
4. No workflow YAML file contains literal credential values; all secrets are referenced exclusively as `${{ secrets.* }}`; the `ruff check .` step exits non-zero on any linting error, blocking the pipeline.

---

### TASK-016 — Unit Tests: Logger

**Component:** Logger (tests)

**REQ Traceability:** REQ-018, REQ-025

**Depends On:** TASK-002

**Effort:** S

**Acceptance Criteria:**
1. `tests/test_logger.py` contains tests verifying that every log entry emitted is valid JSON with `timestamp`, `level`, `component`, and `message` fields.
2. Tests verify that `DEBUG` entries are suppressed when the logger is configured at `INFO` level and emitted at `DEBUG` level.
3. A test confirms that a `SecretStr` value passed as part of a log message renders as `***` in the JSON output.
4. Each test in the file includes a `# REQ-018` or `# REQ-025` comment identifying the traced requirement.

---

### TASK-017 — Unit Tests: Config Loader

**Component:** Config Loader (tests)

**REQ Traceability:** REQ-002, REQ-015, REQ-022, REQ-025

**Depends On:** TASK-003

**Effort:** S

**Acceptance Criteria:**
1. `tests/test_config.py` tests that `ConfigLoader.resolve()` raises `ConfigError` when any required credential variable is missing, and that the error message names the specific missing variable.
2. Tests verify the three-tier precedence: environment variable < YAML file < CLI flag; a test sets the same key at all three levels and asserts the CLI flag value wins.
3. Tests verify that credential fields in the returned `Config` are `SecretStr` instances and that their `repr()` outputs `***`.
4. Each test references at least one of `# REQ-002`, `# REQ-015`, or `# REQ-022` in a comment.

---

### TASK-018 — Unit Tests: Retry Manager

**Component:** Retry Manager (tests)

**REQ Traceability:** REQ-020, REQ-025

**Depends On:** TASK-004

**Effort:** S

**Acceptance Criteria:**
1. `tests/test_retry.py` uses `unittest.mock` or `pytest-mock` to simulate HTTP 429, 503, and 404 responses; tests assert that 429 and 503 trigger retries and 404 raises `PermanentAPIError` immediately.
2. A test confirms that when a 429 response includes a `Retry-After: 2` header, the manager sleeps for at least 2 seconds (mocked) before retrying.
3. A test confirms that when all retry attempts are exhausted, `RetryExhaustedError` is raised and the callable was invoked exactly `max_attempts` times.
4. Each test references `# REQ-020` in a comment.

---

### TASK-019 — Unit Tests: Document Collector

**Component:** Document Collector (tests)

**REQ Traceability:** REQ-001, REQ-002, REQ-003, REQ-025

**Depends On:** TASK-005

**Effort:** S

**Acceptance Criteria:**
1. `tests/test_collector.py` uses a `tmp_path` pytest fixture to create a synthetic repository containing `.md`, `.py`, `openapi.yaml`, and unsupported file types; asserts that only supported types appear in `collect()` output.
2. A test creates a `.env/` directory with a credential file and asserts that no file from `.env/` appears in the collection result.
3. A test adds a custom exclusion glob to `Config.exclude_patterns` (e.g., `"docs/generated/**"`) and asserts that matching files are excluded.
4. Each test references at least one of `# REQ-001`, `# REQ-002`, or `# REQ-003` in a comment.

---

### TASK-020 — Unit Tests: JIRA Client and Template Renderer

**Component:** JIRA Client, Template Renderer (tests)

**REQ Traceability:** REQ-011, REQ-012, REQ-025

**Depends On:** TASK-006, TASK-007

**Effort:** S

**Acceptance Criteria:**
1. `tests/test_jira_client.py` mocks `httpx.Client` to return paginated JQL responses and asserts that all pages are fetched and combined into a single `list[JiraIssue]`.
2. A test provides a JIRA issue missing the `assignee` field and asserts that the `JiraIssue.assignee` is `None` and no exception is raised.
3. `tests/test_renderer.py` renders a `JiraIssue` of type `Epic` with the default template and asserts the output Markdown contains the issue summary as a heading and a linked Stories section.
4. A test in `tests/test_renderer.py` provides a custom template file via a `tmp_path` fixture and asserts it is used in preference to the bundled default.

---

### TASK-021 — Unit Tests: Secret Scanner

**Component:** Secret Scanner (tests)

**REQ Traceability:** REQ-016, REQ-025

**Depends On:** TASK-008

**Effort:** S

**Acceptance Criteria:**
1. `tests/test_scanner.py` feeds a document containing a 40-character hex string preceded by `api_key:` to `SecretScanner.scan()` and asserts `ScanResult.allowed` is `False` and the matched pattern is listed.
2. A test feeds a document with no sensitive content and asserts `ScanResult.allowed` is `True` and `ScanResult.matches` is empty.
3. A test passes `--skip-secret-scan` without `ALLOW_SKIP_SECRET_SCAN=true` in the environment and asserts that a `SystemExit` with code `1` is raised.
4. A test sets both the flag and `ALLOW_SKIP_SECRET_SCAN=true` and asserts `ScanResult.bypass_active` is `True` and `ScanResult.allowed` is `True`.

---

### TASK-022 — Unit Tests: Checksum / State Manager and Conflict Detector

**Component:** Checksum / State Manager, Conflict Detector (tests)

**REQ Traceability:** REQ-008, REQ-009, REQ-010, REQ-025

**Depends On:** TASK-009, TASK-011

**Effort:** S

**Acceptance Criteria:**
1. `tests/test_state.py` verifies that `compute_hash()` returns a 64-character lowercase hex string and that a single-character change to the input produces a different hash.
2. A test writes state via `stage_update()` and `flush()` to a `tmp_path`, then re-opens the file and verifies the stored entry matches; a second test simulates a stale `.state.lock` and asserts `get_stored()` returns `None` for all paths.
3. `tests/test_conflict.py` supplies matching hashes and asserts `ConflictResult.status == "no_conflict"`; supplies differing hashes with `force=False` and asserts `status == "conflict"` and `diff` is non-empty; supplies differing hashes with `force=True` and asserts `status == "forced"`.
4. Each test references the appropriate `# REQ-008`, `# REQ-009`, or `# REQ-010` comment.

---

### TASK-023 — Unit Tests: Confluence Client

**Component:** Confluence Client (tests)

**REQ Traceability:** REQ-013, REQ-014, REQ-025

**Depends On:** TASK-010

**Effort:** S

**Acceptance Criteria:**
1. `tests/test_confluence_client.py` mocks `httpx` to return a synthetic page response and asserts `get_page()` returns a `ConfluencePage` with the correct `page_id`, `version`, and `body`.
2. A test invokes `create_page()` in dry-run mode and asserts no HTTP request is made and the returned `ConfluencePage.dry_run` is `True`.
3. A test mocks a 403 response and asserts `PermanentAPIError` is raised with the HTTP status code in the exception message.
4. Each test references at least one of `# REQ-013` or `# REQ-014` in a comment.

---

### TASK-024 — Unit Tests: Sync Orchestrator and Report Generator

**Component:** Sync Orchestrator, Report Generator (tests)

**REQ Traceability:** REQ-004, REQ-017, REQ-019, REQ-023, REQ-025

**Depends On:** TASK-012, TASK-013

**Effort:** M

**Acceptance Criteria:**
1. `tests/test_orchestrator.py` builds a `SyncOrchestrator` with all component dependencies replaced by mocks; a test simulates document A failing (mock Confluence raises `PermanentAPIError`) and document B succeeding, then asserts `RunResult.failed == ["A"]` and `RunResult.created == ["B"]` — verifying per-document isolation.
2. A test simulates a document present in the state file but absent from the current collection and asserts it appears in `RunResult.pending_deletion_review`.
3. `tests/test_reporter.py` calls `ReportGenerator.write()` with a synthetic `RunResult` and asserts that both `report_*.md` and `report_*.json` files are written to `tmp_path`, the JSON file is valid JSON, and the `summary` keys match the expected document state categories.
4. A test verifies that two consecutive calls to `ReportGenerator.write()` within the same second produce files with distinct names (timestamp suffix or monotonic suffix).

---

### TASK-025 — Unit Tests: CLI Entry Point

**Component:** CLI Entry Point (tests)

**REQ Traceability:** REQ-005, REQ-021, REQ-022, REQ-025

**Depends On:** TASK-014

**Effort:** S

**Acceptance Criteria:**
1. `tests/test_cli.py` uses `subprocess.run` or `click.testing.CliRunner` to invoke `docs-sync --help` and asserts exit code `0` and that all documented flags (`--dry-run`, `--force`, `--log-level`, `--space`, `--skip-secret-scan`) appear in the output.
2. A test mocks `SyncOrchestrator.run()` to raise an unhandled `RuntimeError` and asserts the CLI exits with code `2` and that a structured log entry at ERROR level was emitted.
3. A test passes `--config /nonexistent/path` and asserts exit code `1` and a descriptive error message.
4. A test mocks a successful `RunResult` (zero failures, zero conflicts) and asserts exit code `0`; a second test mocks a `RunResult` with one failure and asserts exit code `1`.

---

### TASK-026 — Integration Tests (End-to-End with Mocked External APIs)

**Component:** All components (integration)

**REQ Traceability:** REQ-001, REQ-003, REQ-004, REQ-005, REQ-006, REQ-008, REQ-009, REQ-010, REQ-011, REQ-012, REQ-013, REQ-015, REQ-016, REQ-017, REQ-018, REQ-019, REQ-020, REQ-021, REQ-025

**Depends On:** TASK-016, TASK-017, TASK-018, TASK-019, TASK-020, TASK-021, TASK-022, TASK-023, TASK-024, TASK-025

**Effort:** L

**Acceptance Criteria:**
1. `tests/test_integration.py` sets up a `tmp_path` synthetic repository with a mix of Markdown, Python, OpenAPI, and unsupported files, mocks all JIRA and Confluence HTTP endpoints with `pytest-httpx` or `responses`, and executes a complete `SyncOrchestrator.run()` cycle from collector through state flush and report generation; asserts that the JSON report `summary` counts match the expected values.
2. A scenario test introduces a Confluence page whose hash has diverged from the stored state (simulating a manual Confluence edit) and asserts the document appears in `RunResult.conflicting` and the report's `conflicting` section contains a non-empty `diff_excerpt`.
3. A dry-run integration test asserts that after the run the state file is unchanged (byte-for-byte identical to the pre-run copy) and no mocked HTTP write endpoint was called.
4. A secret-violation integration test introduces a document containing a synthetic API key pattern, runs the full pipeline, and asserts the document appears as `security_violation` in the report and the corresponding Confluence mock endpoint was never called.

---

### TASK-027 — Write Requirements Traceability File

**Component:** Traceability documentation

**REQ Traceability:** REQ-025

**Depends On:** TASK-001

**Effort:** S

**Acceptance Criteria:**
1. `requirements/traceability.md` is created and contains a table with one row per requirement REQ-001 through REQ-025; each row lists the REQ ID, short title, at least one TASK-NNN, and at least one `tests/test_*.py` file reference.
2. Every REQ-001 through REQ-025 appears in the matrix with a non-empty TASK-NNN entry and a non-empty test file entry.
3. A note at the top of the file documents the deprecation recording convention: deprecated requirements must record the deprecation reason and date in a `Deprecated` column rather than being removed from the matrix.
4. The file is kept in sync with this implementation plan; the TASK-NNN entries in the matrix match the task IDs defined in `implementation/impl-plan.md`.

---

### TASK-028 — Final CI Integration and Lint Gate Validation

**Component:** CI / packaging (final integration)

**REQ Traceability:** REQ-024, REQ-025

**Depends On:** TASK-015, TASK-026, TASK-027

**Effort:** S

**Acceptance Criteria:**
1. Running `ruff check .` on the complete implemented codebase (all `src/docs_sync/*.py` and `tests/*.py` files) exits with code `0` and zero errors or warnings.
2. Running `pytest tests/ -v` on the complete test suite exits with code `0`; all unit and integration tests pass with no skips attributed to missing implementations.
3. The `sync-on-push.yml` workflow completes successfully in a dry-run CI simulation (using act or equivalent) with all three gates — lint, test, and `docs-sync run` — passing.
4. The `requirements/traceability.md` matrix is confirmed complete: a script or manual check verifies that every REQ-001 through REQ-025 entry has at least one TASK-NNN and one test file reference, and that no test file references a REQ-NNN absent from `requirements/requirements.md`.

---

## Dependency Graph

The tasks form a directed acyclic graph. The levels below show which tasks can be parallelised within each level (all dependencies from previous levels must be satisfied before a level begins).

```
Level 0 — No dependencies
  TASK-001  Project scaffolding

Level 1 — Depends only on TASK-001
  TASK-002  Logger
  TASK-027  Requirements Traceability

Level 2 — Depends on TASK-001 + TASK-002
  TASK-003  Config Loader
  TASK-004  Retry Manager

Level 3 — Depends on TASK-003 (and/or TASK-004)
  TASK-005  Document Collector         (← TASK-003)
  TASK-006  JIRA Client                (← TASK-003, TASK-004)
  TASK-007  Template Renderer          (← TASK-003)
  TASK-008  Secret Scanner             (← TASK-002, TASK-003)
  TASK-009  Checksum/State Manager     (← TASK-002, TASK-003)
  TASK-010  Confluence Client          (← TASK-003, TASK-004)

Level 4 — Depends on Level 3 outputs
  TASK-011  Conflict Detector          (← TASK-009, TASK-010)
  TASK-012  Report Generator           (← TASK-002)

Level 5 — Depends on all Level 3 + Level 4 outputs
  TASK-013  Sync Orchestrator          (← TASK-005..TASK-012)

Level 6 — Depends on TASK-013
  TASK-014  CLI Entry Point            (← TASK-003, TASK-013)

Level 7 — Depends on TASK-014
  TASK-015  GitHub Actions Workflows   (← TASK-014)

Level 8 — Unit tests (each depends on its corresponding implementation)
  TASK-016  Tests: Logger              (← TASK-002)
  TASK-017  Tests: Config Loader       (← TASK-003)
  TASK-018  Tests: Retry Manager       (← TASK-004)
  TASK-019  Tests: Document Collector  (← TASK-005)
  TASK-020  Tests: JIRA + Renderer     (← TASK-006, TASK-007)
  TASK-021  Tests: Secret Scanner      (← TASK-008)
  TASK-022  Tests: State + Conflict    (← TASK-009, TASK-011)
  TASK-023  Tests: Confluence Client   (← TASK-010)
  TASK-024  Tests: Orchestrator+Report (← TASK-012, TASK-013)
  TASK-025  Tests: CLI                 (← TASK-014)

  (TASK-016 through TASK-025 are independent of each other and can run in parallel)

Level 9 — Integration tests (all unit test tasks must pass first)
  TASK-026  Integration Tests          (← TASK-016..TASK-025)

Level 10 — Final validation
  TASK-028  Final CI Gate Validation   (← TASK-015, TASK-026, TASK-027)
```

**Topological order for serial execution:**

```
TASK-001 → TASK-002 → TASK-027 → TASK-003 → TASK-004
         → TASK-005 → TASK-006 → TASK-007 → TASK-008
         → TASK-009 → TASK-010 → TASK-011 → TASK-012
         → TASK-013 → TASK-014 → TASK-015
         → TASK-016 → TASK-017 → TASK-018 → TASK-019
         → TASK-020 → TASK-021 → TASK-022 → TASK-023
         → TASK-024 → TASK-025 → TASK-026 → TASK-028
```

---

## REQ Coverage Matrix

Every requirement REQ-001 through REQ-025 is satisfied by at least one task listed below. Multiple tasks listed for a requirement indicate that the requirement spans more than one component.

| REQ ID  | Short Title                                 | Primary Task(s)                 | Unit Test Task(s)        |
|---------|---------------------------------------------|---------------------------------|--------------------------|
| REQ-001 | Supported document types                    | TASK-005, TASK-007              | TASK-019, TASK-020       |
| REQ-002 | Configurable exclusion paths                | TASK-003, TASK-005              | TASK-017, TASK-019       |
| REQ-003 | Git repository as source of truth           | TASK-005, TASK-009, TASK-013    | TASK-019, TASK-022       |
| REQ-004 | Unidirectional sync (Git/JIRA → Confluence) | TASK-013                        | TASK-024                 |
| REQ-005 | CLI-triggered sync                          | TASK-014                        | TASK-025                 |
| REQ-006 | Git event-triggered sync                    | TASK-015                        | TASK-015 (workflow lint) |
| REQ-007 | Scheduled sync                              | TASK-015                        | TASK-015 (workflow lint) |
| REQ-008 | Checksum-based change detection             | TASK-009                        | TASK-022                 |
| REQ-009 | Confluence divergence detection             | TASK-011                        | TASK-022                 |
| REQ-010 | Human review gate for conflicts             | TASK-011, TASK-012              | TASK-022, TASK-024       |
| REQ-011 | JIRA field extraction                       | TASK-006                        | TASK-020                 |
| REQ-012 | JIRA-to-documentation rendering             | TASK-007                        | TASK-020                 |
| REQ-013 | Confluence page creation and update         | TASK-010                        | TASK-023                 |
| REQ-014 | Confluence space and page configuration     | TASK-003, TASK-010              | TASK-017, TASK-023       |
| REQ-015 | Credential management via env vars          | TASK-003                        | TASK-017                 |
| REQ-016 | No PII or secrets in synced content         | TASK-008                        | TASK-021                 |
| REQ-017 | Dual-format sync report                     | TASK-012                        | TASK-024                 |
| REQ-018 | Structured logging                          | TASK-002                        | TASK-016                 |
| REQ-019 | Partial failure isolation                   | TASK-013, TASK-014              | TASK-024, TASK-025       |
| REQ-020 | Transient failure retry                     | TASK-004, TASK-006, TASK-010    | TASK-018                 |
| REQ-021 | Dry-run mode                                | TASK-009, TASK-010, TASK-013, TASK-014 | TASK-025, TASK-026 |
| REQ-022 | CLI configuration override                  | TASK-003, TASK-014              | TASK-017, TASK-025       |
| REQ-023 | Performance and scalability                 | TASK-006, TASK-010, TASK-013    | TASK-024, TASK-026       |
| REQ-024 | Code quality and linting                    | TASK-001, TASK-015              | TASK-028                 |
| REQ-025 | Requirements traceability                   | TASK-027                        | TASK-028                 |

**Coverage summary:** All 25 requirements (REQ-001 through REQ-025) appear in at least one task's REQ Traceability field and at least one test task. No requirement is uncovered.

---

## Validation Checklist

The following rules were verified before this document was written:

- [x] **No circular dependencies** — the dependency graph above is a DAG; no task directly or transitively depends on itself.
- [x] **No forward references** — every "Depends On" entry references a lower-numbered TASK-NNN only.
- [x] **All REQ-001 through REQ-025 covered** — see REQ Coverage Matrix; each requirement appears in at least one task.
- [x] **All "Depends On" references exist** — every TASK-NNN cited in a "Depends On" field is defined in this plan.
- [x] **Task count within range** — this plan defines exactly 28 tasks (TASK-001 through TASK-028), within the 20–28 bound.

---

*End of Implementation Plan — Automated Documentation Sync v1.0.0*
