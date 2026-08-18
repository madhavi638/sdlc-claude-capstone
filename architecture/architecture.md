# Architecture — Automated Documentation Sync (EPIC: HMS-1)

**Project:** Automated Documentation Sync
**Epic:** HMS-1
**Version:** 1.0.0
**Date:** 2026-08-18
**Status:** Draft

---

## 1. Overview

The Automated Documentation Sync system is a Python-based pipeline that harvests documentation artefacts from a Git repository and JIRA and publishes them as structured pages in Confluence, keeping the two surfaces in perpetual alignment. It operates unidirectionally — Git and JIRA are the authoritative sources of truth; Confluence is the publish target — and guards against data loss by detecting content divergence before overwriting any existing page. Every sync run is fully auditable: the engine produces dual-format reports (Markdown and JSON), emits structured logs, and exits with a non-zero code whenever any document fails or conflicts remain unresolved.

---

## 2. ASCII Component Diagram

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                          docs-sync CLI Entry Point                          │
│              (argument parsing · config resolution · exit codes)            │
└───────────────────────────────────┬─────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│                              Config Loader                                  │
│         (YAML/TOML · env-var overlay · CLI flag override · validation)      │
└──────┬─────────────────────────┬──────────────────────────┬─────────────────┘
       │                         │                          │
       ▼                         ▼                          ▼
┌──────────────┐     ┌───────────────────┐      ┌───────────────────────────┐
│   Document   │     │   JIRA Client     │      │    Confluence Client      │
│  Collector   │     │  (REST API v3)    │      │    (REST API v2)          │
│(Git/filesys.)│     │  field extract    │      │  create/update/read pages │
└──────┬───────┘     └────────┬──────────┘      └─────────────┬─────────────┘
       │                      │                               │
       │                      ▼                               │
       │             ┌────────────────┐                       │
       │             │    Template    │                       │
       │             │   Renderer     │                       │
       │             │   (Jinja2)     │                       │
       │             └────────┬───────┘                       │
       │                      │                               │
       ▼                      ▼                               │
┌──────────────────────────────────────┐                      │
│           Secret Scanner             │                      │
│  (regex patterns · PII detection ·   │                      │
│   block or allow-with-warning)       │                      │
└──────────────────────┬───────────────┘                      │
                       │                                       │
                       ▼                                       ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                         Sync Orchestrator (core engine)                      │
│   document queue · per-document isolation · dry-run guard · force flag       │
└────┬──────────────────────┬───────────────────────────┬──────────────────────┘
     │                      │                           │
     ▼                      ▼                           ▼
┌──────────────┐  ┌─────────────────────┐  ┌───────────────────────┐
│  Checksum /  │  │  Conflict Detector  │  │    Retry Manager      │
│State Manager │  │  (divergence check  │  │  (exp. back-off +     │
│  (SHA-256 ·  │  │   diff generation · │  │   jitter · 429/5xx ·  │
│  state file) │  │   --force override) │  │   permanent-err gate) │
└──────────────┘  └─────────────────────┘  └───────────────────────┘
     │                      │                           │
     └──────────────────────┴───────────────────────────┘
                            │
                            ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                          Report Generator                                    │
│              (Markdown + JSON · per-document status · summary counts)        │
└──────────────────────────────────┬───────────────────────────────────────────┘
                                   │
                                   ▼
                         ┌──────────────────┐
                         │      Logger      │
                         │  (JSON-lines ·   │
                         │  stdout + file · │
                         │  log rotation)   │
                         └──────────────────┘
```

**Component interaction summary:**

- The CLI Entry Point bootstraps the run; the Config Loader resolves all settings.
- The Document Collector and JIRA Client produce raw content independently; the Template Renderer converts JIRA data to Markdown.
- The Secret Scanner gates all staged content before it reaches the Sync Orchestrator.
- The Sync Orchestrator coordinates the Checksum/State Manager, Conflict Detector, Confluence Client, and Retry Manager for every document in the queue.
- The Report Generator and Logger receive events from the Sync Orchestrator throughout the run and emit outputs at the end.

---

## 3. Technology Stack

| Concern | Technology | Version / Notes | Rationale |
|---|---|---|---|
| Language | Python | 3.11+ | Mature ecosystem, strong async support, required by project rules |
| Test framework | pytest | ≥ 8.x | De-facto standard; fixture model suits integration-level testing |
| Linter | ruff | Latest stable | Single-tool replacement for flake8/isort/pyupgrade; fast, zero-config |
| HTTP client | httpx | ≥ 0.27 | Native async, retry-friendly, httpx.AsyncClient supports connection pooling |
| Template engine | Jinja2 | ≥ 3.x | Battle-tested, operator-overridable templates, safe rendering sandbox |
| Hashing / checksums | hashlib (stdlib) | SHA-256 | No external dependency; deterministic, collision-resistant |
| Config format | YAML (PyYAML) + TOML (tomllib stdlib) | PyYAML ≥ 6.x | YAML for operator-facing config; TOML via stdlib for pyproject.toml integration |
| Env / secrets | python-dotenv | ≥ 1.x | Loads `.env/jira.env` without shell export; project-mandated |
| Logging | Python stdlib `logging` + `python-json-logger` | Latest stable | JSON-lines output; compatible with Fluentd/CloudWatch without extra tooling |
| State persistence | JSON file (stdlib `json`) | — | Human-readable; no database dependency; checksum store survives container restarts when volume-mounted |
| CI/CD | GitHub Actions | — | Native to GitHub; supports secrets injection and workflow artefact upload |
| Packaging | pip + `pyproject.toml` | PEP 621 | Standard packaging; installs CLI entry point via `[project.scripts]` |
| Containerisation (optional) | Docker | 24.x+ | Optional; Dockerfile ships with the repo for reproducible CI environments |

---

## 4. Data Flow

The following numbered steps trace a complete sync cycle from CLI invocation to final report generation. Component names match those used in the ASCII diagram.

1. **CLI Entry Point invoked** — The user or CI runner executes `docs-sync run [flags]`. The CLI Entry Point parses arguments (including `--config`, `--dry-run`, `--force`, `--log-level`, `--space`) and initialises the Logger with the requested verbosity level and output path.

2. **Config Loader resolves settings** — The Config Loader reads the YAML configuration file (default or `--config`-specified), applies environment-variable overrides, then applies CLI-flag overrides (highest precedence). It validates required fields (space keys, parent page IDs) and fails fast with exit code `1` if required credentials or config values are absent.

3. **Credential validation** — The Config Loader reads `JIRA_API_TOKEN`, `CONFLUENCE_API_TOKEN`, and related secrets exclusively from environment variables (populated from `.env/jira.env` or GitHub Actions secrets). Missing credentials cause an immediate exit before any I/O.

4. **Document Collector scans the repository** — The Document Collector traverses the file system from the configured repository root, applying exclusion glob patterns from the Config Loader. It collects Markdown files, Python source files (for docstring extraction), and OpenAPI specification files. Unsupported types are recorded as `skipped`. Each collected document is normalised into a common intermediate representation.

5. **JIRA Client fetches issue metadata** — Concurrently with step 4, the JIRA Client connects to the JIRA REST API and retrieves Epics, Stories, and Tasks specified in the configuration (or discovered via JQL). The Retry Manager wraps every API call, handling HTTP 429 and 5xx responses with exponential back-off and jitter. Extracted fields are mapped to the normalised intermediate schema.

6. **Template Renderer produces Markdown** — The JIRA Client hands normalised issue data to the Template Renderer. Jinja2 templates (default or operator-supplied) render each issue type into a Markdown document that joins the Document Collector's output queue.

4a. **Deletion detection** — After the Document Collector yields its complete set of discovered document paths, the Sync Orchestrator cross-references those paths against all document paths recorded in the state file from the previous run. Any path present in the state file but absent from the current collection is classified as `pending-deletion-review`. These entries are added to the processing queue; they are surfaced in the sync report with their last-known Confluence page URL and a note that manual review is required before deletion. The engine never auto-deletes a Confluence page — deletion must be performed manually by an operator after reviewing the report.

7. **Secret Scanner gates all staged content** — Every document in the queue passes through the Secret Scanner before the Sync Orchestrator processes it. The scanner applies regex patterns for common secret formats and PII indicators. Documents triggering a match are removed from the queue, logged as `security-violation`, and added to the report; the run continues for remaining documents.

8. **Sync Orchestrator opens per-document processing** — The Sync Orchestrator dequeues documents one at a time (in-order for determinism). For each document:

   a. The **Checksum/State Manager** computes the SHA-256 hash of the staged content and compares it against the stored checksum from the last sync. If the hashes match the document is marked `unchanged` and skipped; processing ends for that document.

   b. For documents marked `pending-update` or `new`, the **Confluence Client** (wrapped by the **Retry Manager**) retrieves the current Confluence page content (if it exists).

   c. The **Conflict Detector** compares the fetched Confluence content against the post-sync hash stored by the Checksum/State Manager. If the Confluence content has diverged from the last-synced state, the document is marked `conflicting` and a diff is generated. Without `--force`, the document is removed from the write queue and recorded in the report.

   d. With `--dry-run` active, no writes are performed; the proposed action is logged and added to the plan output.

   e. In normal mode, the **Confluence Client** (via the **Retry Manager**) creates or updates the Confluence page. On success, the **Checksum/State Manager** records the new checksum and Confluence page ID **in memory** — it does not write to the state file per document.

8a-post. **Atomic state-file flush** — After the document queue is exhausted (and before the Report Generator runs), the Checksum/State Manager writes all accumulated state updates to the state file in a single atomic operation: it serialises the full state to a temporary file in the same directory, then renames the temporary file over the existing state file. An in-progress marker file (`.state.lock`) is created at the start of the run and removed after the atomic rename. If the system detects a `.state.lock` file on startup it assumes the previous run crashed mid-write and falls back to treating all documents as new, logging a WARNING to alert the operator.

   f. Per-document exceptions are caught, the document is marked `failed`, and processing continues to the next document.

9. **Report Generator compiles the run summary** — After the document queue is exhausted, the Report Generator receives the full event log from the Sync Orchestrator. It writes a timestamped Markdown report and a corresponding JSON report to the configured output directory. Summary counts (created, updated, unchanged, skipped, failed, conflicting, security-violation) appear at the top of each report.

10. **Logger flushes and CLI exits** — The Logger flushes all buffered JSON-lines entries to the log file. The CLI Entry Point evaluates the run outcome: exit code `0` if all processed documents succeeded with no conflicts; exit code `1` if any documents failed or conflicts remain; exit code `2` for unexpected engine-level exceptions.

---

## 5. External Dependencies

| System | Protocol | Auth Method | Rate Limits | Failure Mode |
|---|---|---|---|---|
| JIRA REST API (Cloud) | HTTPS REST (v3) | Basic auth — email + API token via `Authorization: Basic base64(email:token)` header | Per-user rate limit; HTTP 429 returned with `Retry-After` header | Retry Manager applies exponential back-off on 429/5xx; permanent 4xx (except 429) recorded as immediate failure; overall sync continues |
| Confluence REST API (Cloud) | HTTPS REST (v2) | Basic auth — email + API token (same mechanism as JIRA, separate token) | Per-user and per-space rate limits; HTTP 429 with `Retry-After` | Same retry policy as JIRA; page-level failures are isolated; engine continues processing other pages |
| Git / local filesystem | POSIX file I/O (no network) | OS-level file permissions; read-only access; no credentials required | Not applicable | File read errors (permissions, encoding) caught per-document; document marked `failed`; processing continues |
| GitHub Actions (CI) | GitHub-managed runner | Secrets injected as environment variables via `${{ secrets.* }}`; runner identity via OIDC (optional) | GitHub Actions usage limits (2,000 free minutes/month on public repos) | Missing secret causes workflow step to fail with descriptive error before any Confluence writes; run aborts at Config Loader validation |

---

## 6. Component Responsibilities

### CLI Entry Point (docs-sync CLI)

The CLI Entry Point is the single user-facing surface of the system. Its responsibilities are: parse command-line arguments (using Python's `argparse` or `click`), resolve the final configuration by delegating to the Config Loader, initialise the Logger, invoke the Sync Orchestrator, and translate the run outcome into an appropriate POSIX exit code. It accepts flags including `--config`, `--dry-run`, `--force`, `--log-level`, `--space`, and `--skip-secret-scan`. The CLI must never contain business logic; it is a thin dispatcher.

**Top-level exception boundary:** The CLI Entry Point wraps the entire `SyncOrchestrator.run()` call in an explicit `try/except Exception` block. If `SyncOrchestrator.run()` raises an unhandled exception (i.e., returns no `RunResult`), the handler logs the full stack trace via the structured Logger at ERROR level, then calls `sys.exit(2)`. This ensures that engine-level failures produce structured log output (not unformatted Python tracebacks to stderr) and the correct exit code `2` as required by REQ-019 AC4. The `try/except` block is documented as a named responsibility of the CLI Entry Point separate from the normal `RunResult`-based exit-code logic.

Key interfaces: receives `sys.argv`; calls `ConfigLoader.resolve()`; wraps `SyncOrchestrator.run()` in top-level exception handler; reads the returned `RunResult` to set exit code `0` (full success) or `1` (partial failure / conflicts); calls `sys.exit(2)` on unhandled exceptions.

### Config Loader

The Config Loader is responsible for producing a single, fully-resolved configuration object that the rest of the system consumes. It reads a YAML configuration file, merges in environment-variable overrides (loaded via `python-dotenv` from `.env/jira.env`), and finally applies CLI flag overrides with the highest precedence. It validates that all required fields are present and that referenced Confluence space keys and parent page IDs are syntactically valid. It fails fast at startup with a descriptive error before any I/O is attempted elsewhere. Key interfaces: exposes `ConfigLoader.resolve(args) -> Config`; reads `.env/jira.env`; reads the YAML config file; returns an immutable `Config` dataclass.

### Document Collector (Git/filesystem)

The Document Collector is responsible for discovering all documentation artefacts present in the repository file system at the time of the sync run. It applies exclusion glob patterns (from the Config Loader) to skip secrets, build artefacts, dependency directories, and any operator-specified paths. For each supported file type — Markdown (`.md`), Python source (`.py`, for docstring extraction), and OpenAPI specifications (`openapi.yaml`/`openapi.json`) — it reads the file content and normalises it into a common `Document` intermediate object. Unsupported file types are silently skipped and recorded in the run event log. Key interfaces: accepts `Config`; yields `Document` objects; records `skipped` events to the Logger.

### JIRA Client

The JIRA Client is responsible for all communication with the JIRA REST API. It authenticates using credentials from the Config Loader, fetches Epics, Stories, and Tasks via JQL or explicit issue keys, and maps the raw API response to the normalised `JiraIssue` schema. It handles pagination transparently (fetching all pages of results) and delegates transient-error handling to the Retry Manager. It does not render content; it only fetches and normalises. Key interfaces: accepts `Config`; calls `RetryManager.call()`; yields `JiraIssue` objects to the Template Renderer.

### Confluence Client

The Confluence Client is responsible for all read and write operations against the Confluence REST API. Its operations include reading a page's current content and version number (for conflict detection), creating a new page under a specified parent, and updating an existing page's content and version. All network calls are wrapped by the Retry Manager. In dry-run mode the client's write methods are disabled — they log the intended operation but make no HTTP requests. Key interfaces: accepts `Config` and `RetryManager`; exposes `get_page()`, `create_page()`, `update_page()`; returns `ConfluencePage` objects; raises typed exceptions for permanent API errors.

### Checksum / State Manager

The Checksum/State Manager is responsible for persisting and querying the sync state between runs. For each document it computes a SHA-256 hash of the staged content and a separate SHA-256 hash of the post-sync Confluence content. These hashes are accumulated in memory during the run and written to the JSON state file in a single atomic operation at the end — the manager serialises the complete state to a temporary file, then performs an atomic rename over the existing state file. An `.state.lock` marker file is created at run start and removed after the successful rename. On startup, if a `.state.lock` file is detected, the manager assumes the previous run crashed mid-write, logs a WARNING, and treats all documents as new for the current run. In dry-run mode the state file is read but never written and no lock file is created. Key interfaces: exposes `compute_hash(content) -> str`; `get_stored(path) -> StateEntry | None`; `stage_update(path, source_hash, confluence_hash, page_id)` (in-memory only); `flush()` (atomic file write at run end); reads and writes a local JSON file.

### Conflict Detector

The Conflict Detector is responsible for determining whether a Confluence page has been independently modified since the last sync, which would create a risk of overwriting human edits. It compares the SHA-256 hash of the current Confluence page content (fetched by the Confluence Client) against the post-sync hash stored by the Checksum/State Manager. When the hashes differ, it generates a unified diff between the stored post-sync content and the current Confluence content and records this in the conflict report. With `--force`, it permits the overwrite but ensures the forced resolution is recorded. Key interfaces: accepts `ConfluencePage` current content, stored `StateEntry`, and `force: bool`; returns `ConflictResult` containing status and optional diff string.

### Template Renderer (Jinja2)

The Template Renderer is responsible for converting normalised `JiraIssue` objects into Markdown documents suitable for Confluence upload. It uses Jinja2 to render templates; each JIRA issue type (Epic, Story, Task) has a default template bundled with the package. Operators may override any default template by placing a custom template file in the directory specified in the configuration. Template rendering is sandboxed to prevent arbitrary code execution. Fields absent from a specific issue are rendered as empty or with a configurable placeholder, and a debug-level log entry is recorded. Key interfaces: accepts `JiraIssue` and `Config`; returns a rendered `Document`; loads templates from the configured directory or the package default.

### Secret Scanner

The Secret Scanner is responsible for preventing secrets and PII from being published to Confluence. Before any document enters the Sync Orchestrator's write queue, the scanner applies a library of regex patterns covering common secret formats (API keys, tokens, private keys, AWS credentials) and PII indicators (email addresses, bearer-token patterns). Documents matching any pattern are blocked from the queue, logged at WARNING level, and recorded as `security-violation` in the run report.

The `--skip-secret-scan` CLI flag is available for authorised emergency overrides but requires an independent environment variable confirmation to activate: the environment variable `ALLOW_SKIP_SECRET_SCAN` must be set to the exact value `true` at the time of invocation. If `--skip-secret-scan` is passed without this environment variable, the engine logs an ERROR and exits with code `1` rather than silently proceeding. This two-factor activation prevents a workflow file modification alone from disabling the scanner. When both conditions are met, a CRITICAL-level WARNING is logged and the override is recorded prominently in the sync report. Key interfaces: accepts a `Document` and `Config`; checks `ALLOW_SKIP_SECRET_SCAN` env var; returns `ScanResult` with `allowed: bool` and a list of matched pattern descriptions.

### Sync Orchestrator (core engine)

The Sync Orchestrator is the central coordinator of the sync pipeline. It maintains the document processing queue, enforces the dry-run guard (preventing all writes when `--dry-run` is active), and iterates over each document in isolation so that a single document's failure cannot abort the run. After the Document Collector completes, the Sync Orchestrator performs deletion detection: it cross-references collected document paths against all paths in the state file and adds any path present in state but absent from the collection to the queue with status `pending-deletion-review`. These documents are reported with their last-known Confluence page URL; no automatic deletion is performed. For each document the Sync Orchestrator calls the Checksum/State Manager, Conflict Detector, Confluence Client, and Retry Manager in the correct sequence. It emits structured events (document status, errors, conflicts) to the Logger and Report Generator throughout the run. At run completion it triggers the Checksum/State Manager's atomic `flush()` and assembles a `RunResult` summarising all outcomes. Key interfaces: accepts `Config`, `DocumentQueue`, and all component instances; returns `RunResult`; emits events to `Logger` and `ReportGenerator`.

### Report Generator (Markdown + JSON)

The Report Generator is responsible for producing the dual-format sync report at the end of every run. It receives the complete `RunResult` from the Sync Orchestrator and renders a Markdown report and a JSON report to the configured output directory. The JSON report contains a top-level `summary` object with integer counts per document state and a `documents` array with per-document details. The Markdown report presents the same data in human-readable form. Timestamp-based suffixes prevent overwriting previous reports. Dry-run reports are clearly labelled as simulations. Key interfaces: accepts `RunResult` and `Config`; writes `report_<timestamp>.md` and `report_<timestamp>.json`; returns output file paths.

### Logger

The Logger is responsible for emitting all runtime log entries in JSON-lines format simultaneously to stdout and a local log file. Each entry contains a timestamp, log level, component name, and message. The Logger wraps Python's standard `logging` module with `python-json-logger` to produce structured output compatible with common log aggregators (Fluentd, CloudWatch). It supports log rotation by maximum file size. It is initialised at startup by the CLI Entry Point and injected into all components. Credential values must never appear in any log entry regardless of log level. Key interfaces: exposes standard `debug()`, `info()`, `warning()`, `error()` methods; accepts a component name per instantiation; writes to a configurable file path.

### Retry Manager

The Retry Manager is responsible for wrapping all external API calls (JIRA and Confluence) with a configurable retry policy. It distinguishes between transient errors (HTTP 429, HTTP 5xx, network timeouts) and permanent errors (HTTP 4xx excluding 429). Transient errors trigger exponential back-off with jitter up to a configurable maximum wait interval and a configurable maximum number of attempts. For HTTP 429 responses, the `Retry-After` header value is honoured when present. Permanent errors are surfaced immediately as typed exceptions without retry. Successful retries are logged at DEBUG level with the attempt count. Key interfaces: exposes `call(fn, *args, **kwargs) -> Any`; accepts retry configuration from `Config`; raises `PermanentAPIError` or `RetryExhaustedError` on failure.

---

## 7. REQ-NNN Traceability Table

| Requirement ID | Title (short) | Primary Component(s) |
|---|---|---|
| REQ-001 | Supported document types | Document Collector, Template Renderer |
| REQ-002 | Configurable exclusion paths | Config Loader, Document Collector |
| REQ-003 | Git repository as source of truth | Document Collector, Checksum / State Manager |
| REQ-004 | Unidirectional sync (Git/JIRA → Confluence) | Sync Orchestrator, Confluence Client |
| REQ-005 | CLI-triggered sync | CLI Entry Point, Config Loader |
| REQ-006 | Git event-triggered sync | CLI Entry Point, Config Loader (GitHub Actions workflow) |
| REQ-007 | Scheduled sync | CLI Entry Point (cron-triggered via GitHub Actions) |
| REQ-008 | Checksum-based change detection | Checksum / State Manager |
| REQ-009 | Confluence divergence detection | Conflict Detector, Checksum / State Manager, Confluence Client |
| REQ-010 | Human review gate for conflicts | Conflict Detector, Sync Orchestrator, Report Generator |
| REQ-011 | JIRA field extraction | JIRA Client, Retry Manager |
| REQ-012 | JIRA-to-documentation rendering | Template Renderer, JIRA Client |
| REQ-013 | Confluence page creation and update | Confluence Client, Sync Orchestrator, Checksum / State Manager |
| REQ-014 | Confluence space and page configuration | Config Loader, Confluence Client, Sync Orchestrator |
| REQ-015 | Credential management via environment variables | Config Loader, Logger |
| REQ-016 | No PII or secrets in synced content | Secret Scanner, Report Generator |
| REQ-017 | Dual-format sync report | Report Generator |
| REQ-018 | Structured logging | Logger |
| REQ-019 | Partial failure isolation | Sync Orchestrator, Report Generator |
| REQ-020 | Transient failure retry | Retry Manager, JIRA Client, Confluence Client |
| REQ-021 | Dry-run mode | CLI Entry Point, Sync Orchestrator, Checksum / State Manager, Confluence Client |
| REQ-022 | CLI configuration override | CLI Entry Point, Config Loader |
| REQ-023 | Performance and scalability | Sync Orchestrator, JIRA Client, Confluence Client, Retry Manager |
| REQ-024 | Code quality and linting | All components (ruff gate in CI; `pyproject.toml`) |
| REQ-025 | Requirements traceability | All components (`requirements/traceability.md`; CI traceability check) |

---

## 8. Security Considerations

- **Credential handling:** All API tokens and secrets are loaded exclusively from environment variables or from `.env/jira.env` via `python-dotenv`. They are stored in memory only for the duration of the run and are never written to disk, log files, or sync reports. The Config Loader performs an explicit check at startup and exits with code `1` naming any missing variable before any I/O begins.

- **Secret scanning:** Every document staged for Confluence upload passes through the Secret Scanner before any write is attempted. The scanner applies regex patterns for API keys, bearer tokens, private key headers, AWS access key IDs, and other common secret formats. Matching documents are blocked unconditionally and recorded as `security-violation` in the sync report. The `--skip-secret-scan` flag requires independent confirmation via the `ALLOW_SKIP_SECRET_SCAN=true` environment variable; passing the flag alone without the env var causes an immediate exit with code `1`. This two-factor gate prevents a workflow YAML change alone from disabling the scanner.

- **PII in reports:** Sync reports (Markdown and JSON) must not contain credential values, API tokens, or raw PII. JIRA Assignee names may appear in rendered Confluence pages only in designated metadata table cells when the operator has explicitly configured that field for inclusion. The Secret Scanner also checks rendered output for PII patterns before Confluence upload.

- **No-write dry-run guarantee:** When `--dry-run` is active, the Sync Orchestrator disables all write paths in the Confluence Client at the interface level, not just conditionally in calling code. The Checksum/State Manager's write methods are also gated. This ensures that no environmental misconfiguration or code path can trigger an accidental write during a dry run.

- **CI secrets injection:** GitHub Actions workflows receive all credentials via `${{ secrets.* }}` environment variable injection. Secret values are masked in workflow logs by GitHub Actions automatically. Workflow YAML files committed to the repository must contain only secret references, never literal values. The Config Loader validates the presence of expected environment variables at startup, causing the workflow step to fail with an explicit error before any Confluence API call is made.

- **No committed credentials:** The `.env/` directory is listed in `.gitignore` and must never be staged or committed. A static scan of the committed codebase (automated in CI) must find zero hardcoded credential strings.

- **Audit trail:** Every forced overwrite (`--force`), security scanner bypass (`--skip-secret-scan`), and conflict resolution is recorded in both the structured log and the sync report, providing a complete audit trail for compliance review.

---

## 9. Deployment Architecture

### Local CLI Usage

Developers and operators run the sync engine locally by installing the package from the repository root:

```bash
pip install -e .
cp .env/jira.env.example .env/jira.env   # populate with real credentials
docs-sync run --config config/sync.yaml --dry-run
```

The `docs-sync` command is registered as a console script entry point in `pyproject.toml` under `[project.scripts]`. All configuration is resolved from the YAML file and environment variables; no interactive prompts are issued. Dry-run mode is recommended before the first live run in any new environment.

### GitHub Actions Workflow Structure

Three workflow files reside in `.github/workflows/`:

| Workflow file | Trigger | Purpose |
|---|---|---|
| `sync-on-push.yml` | `push` to `main` | Full sync run; uploads sync report as artefact |
| `sync-on-pr.yml` | `pull_request` targeting `main` | Dry-run only; posts report summary as inline PR comment via `actions/github-script`; also uploads full report as artefact |
| `sync-scheduled.yml` | `schedule: cron('0 2 * * *')` (configurable) | Daily scheduled sync; captures failures in workflow log |

All workflows share the same job structure:

```yaml
steps:
  - uses: actions/checkout@v4
  - uses: actions/setup-python@v5
    with:
      python-version: "3.11"
  - run: pip install -e .
  - run: ruff check .          # mandatory lint gate
  - run: pytest tests/         # mandatory test gate
  - run: docs-sync run [flags]
    env:
      JIRA_API_TOKEN: ${{ secrets.JIRA_API_TOKEN }}
      CONFLUENCE_API_TOKEN: ${{ secrets.CONFLUENCE_API_TOKEN }}
      JIRA_BASE_URL: ${{ secrets.JIRA_BASE_URL }}
      CONFLUENCE_BASE_URL: ${{ secrets.CONFLUENCE_BASE_URL }}
  - uses: actions/upload-artifact@v4
    with:
      name: sync-report
      path: reports/
  # sync-on-pr.yml only: post dry-run summary as a PR comment
  - uses: actions/github-script@v7
    if: github.event_name == 'pull_request'
    with:
      script: |
        const fs = require('fs');
        const report = JSON.parse(fs.readFileSync('reports/report_latest.json', 'utf8'));
        const summary = report.summary;
        const body = `## docs-sync dry-run report\n\n` +
          `| Status | Count |\n|---|---|\n` +
          Object.entries(summary).map(([k,v]) => `| ${k} | ${v} |`).join('\n');
        github.rest.issues.createComment({
          issue_number: context.issue.number,
          owner: context.repo.owner,
          repo: context.repo.repo,
          body
        });
```

The PR comment step uses `GITHUB_TOKEN` (automatically available in all Actions workflows via `github.token`) — no additional secret is required. Secrets are injected only into the `env:` block of the `docs-sync run` step; they are not exported globally to prevent accidental leakage.

### Optional Container Support

A `Dockerfile` is provided in the repository root for reproducible execution in containerised environments (local Docker, Kubernetes jobs, AWS ECS scheduled tasks):

```dockerfile
FROM python:3.11-slim
WORKDIR /app
COPY . .
RUN pip install -e .
ENTRYPOINT ["docs-sync"]
CMD ["run", "--config", "config/sync.yaml"]
```

Credentials are injected at runtime via `docker run -e JIRA_API_TOKEN=... -e CONFLUENCE_API_TOKEN=...` or via an orchestration platform's secret management (Kubernetes Secrets, AWS Secrets Manager). The state file and report output directory should be mounted as volumes to persist state across container invocations:

```bash
docker run --rm \
  -e JIRA_API_TOKEN="$JIRA_API_TOKEN" \
  -e CONFLUENCE_API_TOKEN="$CONFLUENCE_API_TOKEN" \
  -v "$(pwd)/state:/app/state" \
  -v "$(pwd)/reports:/app/reports" \
  docs-sync:latest run --config config/sync.yaml
```

Container images must never have credentials baked in at build time. The `.env/` directory is excluded from the Docker build context via `.dockerignore`.

---

*End of Architecture Document — Automated Documentation Sync v1.0.0*
