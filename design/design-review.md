# Design Review — Automated Documentation Sync (EPIC: HMS-1)

**Project:** Automated Documentation Sync
**Epic:** HMS-1
**Version:** 1.0.0
**Date:** 2026-08-18
**Reviewer:** design-review-agent
**Status:** Complete

---

## Summary

| Severity | Total | Fixed | Waived | Open (Minor) |
|---|---|---|---|---|
| Critical | 2 | 2 | 0 | 0 |
| Major | 5 | 3 | 2 | 0 |
| Minor | 5 | 0 | 0 | 5 |
| **Total** | **12** | **5** | **2** | **5** |

All Critical and Major findings have been resolved (5 fixed, 2 waived). Minor findings are recorded for post-v1 consideration.

---

## Findings

### FND-001 | Severity: CRITICAL | Dimension: Error Handling | Status: FIXED

**Description:**
The original architecture specified per-document state file writes with no atomic-write guarantee. A crash mid-run would leave the state file in a partially updated state — some documents showing new checksums, others old ones. REQ-008 AC4 handles a fully corrupted state file (treats all docs as new), but a silently half-updated valid-JSON state file would cause incorrect change-detection on the next run without triggering any warning.

**Recommended Fix Applied:**
The Checksum/State Manager section was updated to define an atomic state-file write strategy: all state updates are accumulated in memory throughout the run and written in a single atomic operation at the end (write to temp file, then rename). An `.state.lock` marker file is created at run start and removed after the rename. On startup, detection of a stale `.state.lock` causes the manager to treat all documents as new and log a WARNING. Data flow step 8 was updated to reflect the in-memory accumulation and end-of-run atomic flush.

**Files Modified:** `architecture/architecture.md` — Checksum/State Manager section, Data Flow step 8e, new step 8a-post.

---

### FND-002 | Severity: CRITICAL | Dimension: Security | Status: FIXED

**Description:**
The `--skip-secret-scan` CLI flag had no access-control mechanism. Any user who could invoke the CLI could bypass the secret scanner entirely. In CI, a developer could add `--skip-secret-scan` to a workflow file and silently publish secrets or PII to Confluence without an approval gate. Logging a WARNING is not a security control.

**Recommended Fix Applied:**
The Secret Scanner section was updated to require the independent environment variable `ALLOW_SKIP_SECRET_SCAN=true` to be set before `--skip-secret-scan` takes effect. Passing `--skip-secret-scan` without this env var causes an immediate exit with code `1`. The Security Considerations section was updated to document this two-factor activation requirement. This prevents a workflow YAML modification alone from disabling the scanner.

**Files Modified:** `architecture/architecture.md` — Secret Scanner section, Security Considerations section.

---

### FND-003 | Severity: MAJOR | Dimension: Completeness | Status: FIXED

**Description:**
REQ-003 AC3 requires that files deleted from the repository cause the engine to flag the corresponding Confluence page for review rather than auto-deleting it. The original architecture had no mechanism to detect that a previously-synced document was absent from the current collection. Neither the Document Collector nor the Checksum/State Manager section described this deletion-detection flow.

**Recommended Fix Applied:**
A deletion-detection step (4a) was added to the data flow between steps 4 and 8: after the Document Collector completes, the Sync Orchestrator cross-references collected paths against state-file paths. Absent paths are queued as `pending-deletion-review` and surfaced in the report with their last-known Confluence page URL. No automatic deletion is performed. The Sync Orchestrator component description was updated to document this responsibility explicitly.

**Files Modified:** `architecture/architecture.md` — Data Flow (new step 4a), Sync Orchestrator section.

---

### FND-004 | Severity: MAJOR | Dimension: Scalability | Status: WAIVED

**Description:**
The architecture specifies synchronous serial document processing while REQ-023 requires support for thousands of documents via async API calls. With 1,000 documents at 1 second average API latency, serial processing produces a 16+ minute run — exceeding the 10-minute SLA in REQ-023 AC1. The technology stack selects `httpx` for async support but the Sync Orchestrator makes no use of concurrency primitives.

**Waiver Rationale:**
Accepted for v1. Serial processing is deemed sufficient for the initial capstone scope targeting hundreds of documents. Async concurrency with `asyncio.Semaphore`-bounded task pools is deferred to post-v1 as a planned enhancement. The architecture notes `httpx.AsyncClient` as the HTTP client specifically to preserve this upgrade path without redesign.

**Waived by:** Human (2026-08-18)

---

### FND-005 | Severity: MAJOR | Dimension: Testability | Status: WAIVED

**Description:**
The architecture provides no formal `Protocol` classes or ABCs for component interfaces. Without a defined `ConfluenceClientProtocol`, `JiraClientProtocol`, etc., tests must either instantiate real HTTP clients or build mocks against undocumented duck-typed APIs, making isolated unit tests for the Sync Orchestrator fragile and coupling them to implementation details.

**Waiver Rationale:**
Accepted for v1. Duck-typed dependency injection via constructor arguments is deemed sufficient for capstone scope. Formal `Protocol` classes (or ABCs) in an `interfaces.py` module are deferred to post-v1. The component description sections document constructor signatures clearly enough for test-double authors to work with.

**Waived by:** Human (2026-08-18)

---

### FND-006 | Severity: MAJOR | Dimension: Completeness | Status: FIXED

**Description:**
REQ-006 AC2 requires the PR workflow to post the dry-run report as a PR comment. The original architecture specified only an artifact upload, which requires navigating to the Actions tab to view — a fundamentally different outcome from an inline PR comment.

**Recommended Fix Applied:**
The `sync-on-pr.yml` workflow description was updated to include a `actions/github-script@v7` step that reads the JSON report and posts a formatted summary table as an inline PR comment. The `GITHUB_TOKEN` (automatically available in all Actions workflows) is documented as sufficient — no additional secret is required. The artifact upload is retained alongside the comment.

**Files Modified:** `architecture/architecture.md` — GitHub Actions workflow table and YAML skeleton.

---

### FND-007 | Severity: MAJOR | Dimension: Error Handling | Status: FIXED

**Description:**
No component was explicitly assigned responsibility for the top-level exception boundary. If `SyncOrchestrator.run()` raised an unhandled exception, Python's default handler would write an unformatted traceback to stderr and exit with code `1` — violating both the structured-logging requirement (REQ-018) and the exit-code contract (REQ-019 AC4 requires code `2` for engine-level exceptions).

**Recommended Fix Applied:**
The CLI Entry Point component description was updated to document an explicit `try/except Exception` wrapper around `SyncOrchestrator.run()`. On an unhandled exception the handler logs the full stack trace via the structured Logger at ERROR level and calls `sys.exit(2)`. This is documented as a distinct named responsibility of the CLI Entry Point, separate from the normal `RunResult`-based exit-code logic.

**Files Modified:** `architecture/architecture.md` — CLI Entry Point section.

---

### FND-008 | Severity: MINOR | Dimension: Simplicity | Status: OPEN

**Description:**
The Sync Orchestrator emits events to both the Logger (streaming, per-event) and the Report Generator (batch, end-of-run) as two separate channels. This dual-channel design adds coordination complexity. A simpler model would have the Sync Orchestrator accumulate a `List[DocumentEvent]` internally and pass it to the Report Generator at run end, making the two channels non-overlapping and easier to reason about.

**Recommendation for post-v1:**
Document the event model clearly in the Sync Orchestrator section: internal `List[DocumentEvent]` accumulation for the Report Generator; direct Logger method calls for streaming output. This makes the two channels explicit and non-overlapping without requiring a redesign.

---

### FND-009 | Severity: MINOR | Dimension: Security | Status: OPEN

**Description:**
The `Config` dataclass contains credential fields. If any component logs the Config object (e.g., in an exception traceback), Python's default `__repr__` would expose credential values in the structured log, violating REQ-015 AC3. No `SecretStr` wrapper or `__repr__` override is specified.

**Recommendation for post-v1:**
Specify that credential fields in the `Config` dataclass use a `SecretStr` wrapper (from `pydantic` or a custom class) that masks the value in `__repr__` and `__str__`. This prevents accidental credential leakage via logging or exception output.

---

### FND-010 | Severity: MINOR | Dimension: Completeness | Status: OPEN

**Description:**
REQ-018 AC5 requires configurable log rotation by maximum file size. The Logger section mentions log rotation but does not specify the configuration keys, default values, or which Python handler class (`RotatingFileHandler`) to use.

**Recommendation for post-v1:**
Add `log_max_bytes` (default: 10 MB) and `log_backup_count` (default: 5) to the Config Loader section. Document that `logging.handlers.RotatingFileHandler` is used and that rotated files use the standard `.1`, `.2` suffix convention.

---

### FND-011 | Severity: MINOR | Dimension: Testability | Status: OPEN

**Description:**
REQ-025 AC3 requires a CI traceability check that fails if any REQ-NNN referenced in a test file does not exist in `requirements/requirements.md`. The architecture mentions this check in the traceability table but no component, script, or workflow step is described for implementing it.

**Recommendation for post-v1:**
Add a `validate-traceability` step to the GitHub Actions workflow structure. Define a lightweight Python script that parses test files for `REQ-NNN` references and cross-checks them against the requirements document. Document the script location and expected exit behaviour.

---

### FND-012 | Severity: MINOR | Dimension: Simplicity | Status: OPEN

**Description:**
The optional Docker deployment section adds surface area (Dockerfile, `.dockerignore`, volume-mount instructions) for a deployment target that satisfies no v1 requirement. This increases maintenance burden without delivering value within the capstone scope.

**Recommendation for post-v1:**
Move the Docker section to `docs/deployment-options.md` or an appendix. Add a note that Docker support is a post-v1 enhancement not required by any REQ-001 through REQ-025 acceptance criterion.

---

## Waiver Log

| Finding | Severity | Dimension | Waived By | Date | Reason |
|---|---|---|---|---|---|
| FND-004 | Major | Scalability | Human | 2026-08-18 | Serial processing sufficient for v1 capstone scope; async deferred to post-v1 |
| FND-005 | Major | Testability | Human | 2026-08-18 | Duck-typed injection sufficient for v1; formal Protocol/ABC interfaces deferred to post-v1 |

---

## Architecture Changes Applied

| Finding | Section(s) Modified |
|---|---|
| FND-001 | Data Flow step 8e + new step 8a-post; Checksum/State Manager component description |
| FND-002 | Secret Scanner component description; Security Considerations bullet |
| FND-003 | Data Flow new step 4a; Sync Orchestrator component description |
| FND-006 | GitHub Actions workflow table; shared workflow YAML skeleton (PR comment step added) |
| FND-007 | CLI Entry Point component description (top-level exception boundary) |

---

*End of Design Review — Automated Documentation Sync v1.0.0*
