# Requirements — Automated Documentation Sync (EPIC: HMS-1)

**Project:** Automated Documentation Sync
**Epic:** HMS-1
**Version:** 1.0.0
**Date:** 2026-08-18
**Status:** Draft

---

## Table of Contents

1. [Document Sourcing](#1-document-sourcing)
2. [Sync Direction and Triggering](#2-sync-direction-and-triggering)
3. [Conflict Detection and Resolution](#3-conflict-detection-and-resolution)
4. [JIRA Integration](#4-jira-integration)
5. [Confluence Integration](#5-confluence-integration)
6. [Authentication and Security](#6-authentication-and-security)
7. [Sync Reporting and Logging](#7-sync-reporting-and-logging)
8. [Error Handling and Resilience](#8-error-handling-and-resilience)
9. [CLI Interface](#9-cli-interface)
10. [Non-Functional Requirements](#10-non-functional-requirements)

---

## 1. Document Sourcing

### REQ-001 — Supported Document Types

**Description:**
The system must support ingestion of Markdown files (`.md`), JIRA-derived documentation (fields such as descriptions and acceptance criteria exported as structured text), Python docstrings extracted from source files, and OpenAPI/Swagger specifications where present in the repository. Each document type must be parsed and normalized into a common internal representation before further processing. Unsupported file types must be silently skipped and recorded in the sync report.

**Acceptance Criteria:**
1. Given a repository containing `.md` files, the sync engine ingests all discovered Markdown files and normalises their content.
2. Given Python source files, the engine extracts module-, class-, and function-level docstrings and produces at least one documentation page per module.
3. Given an OpenAPI specification file (`openapi.yaml` / `openapi.json`), the engine parses it and stages it for Confluence upload.
4. Given a file of an unsupported type, the engine skips it without error and records its path under the `skipped` category in the sync report.
5. Given a mix of supported and unsupported files, processing completes in its entirety and only supported document types appear as Confluence pages.

---

### REQ-002 — Configurable Exclusion Paths

**Description:**
The system must allow operators to define a list of path patterns that are unconditionally excluded from the document collection phase. By default, the system must exclude secrets, credentials, `.env` files, build artifacts, dependency directories (e.g., `node_modules`, virtual-environment directories), and generated files. The exclusion list must be overridable through the project configuration file without modifying source code.

**Acceptance Criteria:**
1. Given a repository containing a `.env/` directory, no file within that directory is staged for sync under any circumstance.
2. Given a `node_modules/` or virtual-environment directory, no file within those paths appears in the document collection output.
3. Given a configuration file specifying additional exclusion glob patterns, those patterns are honoured during document discovery.
4. Given a `--dry-run` execution, excluded paths are listed in the dry-run output so operators can verify the exclusion rules are correct.

---

### REQ-003 — Git Repository as Source of Truth

**Description:**
The Git repository is the primary authoritative source for documentation content. The sync engine must resolve the working state of documents from the repository file system at the time of execution. The engine must not infer document state from external caches alone; it must always re-read source files to detect changes. JIRA provides supplementary metadata rather than primary document content.

**Acceptance Criteria:**
1. Given a file that has been modified in the repository since the last sync, the engine detects the change and marks the document for update.
2. Given a file that has not changed since the last sync (verified by checksum), the engine marks it as `unchanged` and skips the Confluence write step.
3. Given a file deleted from the repository, the engine flags its corresponding Confluence page for review rather than auto-deleting it.
4. Given concurrent external modifications to Confluence content, the engine detects the divergence as a conflict and does not overwrite silently.

---

## 2. Sync Direction and Triggering

### REQ-004 — Unidirectional Sync (Git/JIRA → Confluence)

**Description:**
Version 1 of the system implements one-directional synchronisation from Git and JIRA into Confluence only. No content originating in Confluence must be written back to Git or JIRA. This constraint simplifies the conflict model and reduces the risk of data loss from bidirectional feedback loops.

**Acceptance Criteria:**
1. Given a Confluence page that has been manually edited after the last sync, the system detects a conflict and does not overwrite the Confluence page automatically.
2. Given a full sync run, no Git commits, branch changes, or JIRA field updates are made by the engine.
3. The design documentation explicitly marks bidirectional sync as out of scope for v1, preventing accidental implementation.

---

### REQ-005 — CLI-Triggered Sync

**Description:**
The system must provide a CLI entry point that allows users to initiate a sync run manually. The CLI must accept configuration via arguments and environment variables. Running the CLI without required configuration must produce a clear usage message and exit with a non-zero code.

**Acceptance Criteria:**
1. Given a correctly configured environment, running `docs-sync run` initiates a full sync cycle and exits with code `0` on success.
2. Given missing required credentials, the CLI exits with code `1` and prints a specific error identifying the missing value.
3. Given `--help`, the CLI displays all supported flags, their default values, and exits with code `0`.
4. Given `--config <path>`, the CLI loads the specified configuration file instead of the default location.

---

### REQ-006 — Git Event-Triggered Sync

**Description:**
The system must be executable as part of a GitHub Actions workflow triggered by `push` and `pull_request` events targeting the primary branch. The workflow definition must live in the repository and reference the CLI entry point. Secrets required for API authentication must be injected via GitHub Actions secrets, never hardcoded in workflow files.

**Acceptance Criteria:**
1. Given a push to the `main` branch, the GitHub Actions workflow triggers a sync run without manual intervention.
2. Given a pull request to `main`, the workflow executes a `--dry-run` and posts the dry-run report as a PR comment or workflow artifact.
3. Given that a required secret is absent from the repository settings, the workflow step fails with an explicit error message and does not proceed to Confluence writes.
4. Given a successful workflow run, the sync report is uploaded as a workflow artifact.

---

### REQ-007 — Scheduled Sync

**Description:**
The system must support scheduled execution with a default cadence of once per day. The schedule must be configurable without source code changes, allowing operators to set hourly, daily, weekly, or custom cron-expression cadences. The scheduled run must behave identically to a manual CLI run except that human confirmation is not required.

**Acceptance Criteria:**
1. Given the default configuration, the GitHub Actions workflow schedule triggers a sync run once every 24 hours.
2. Given a custom cron expression in the configuration, the workflow respects the custom schedule.
3. Given a scheduled run that fails, the run exits with a non-zero code and the failure is captured in the workflow log and sync report.
4. Given a scheduled run producing conflicts, those conflicts are recorded in the report without blocking subsequent scheduled runs on other documents.

---

## 3. Conflict Detection and Resolution

### REQ-008 — Checksum-Based Change Detection

**Description:**
The system must compute a cryptographic checksum (SHA-256) of each source document and compare it against a stored checksum from the previous sync to determine whether the document has changed. Checksums must be stored persistently between runs in a local state file or equivalent artefact. Semantic comparison may supplement checksum comparison for certain document types but must not replace it as the primary mechanism.

**Acceptance Criteria:**
1. Given a document whose content is identical to the previous sync, the stored and recomputed checksums match and the document is marked `unchanged`.
2. Given a document whose content has changed by even a single character, the checksums differ and the document is marked `pending-update`.
3. Given a first-ever sync (no stored checksums), all discovered documents are treated as new and staged for upload.
4. Given a corrupted or missing state file, the engine treats all documents as new, logs a warning, and proceeds without error.

---

### REQ-009 — Confluence Divergence Detection

**Description:**
Before writing to a Confluence page, the system must retrieve the current Confluence page content and compare it against the last-synced state recorded locally. If the Confluence content differs from the locally recorded post-sync state, a conflict is declared. This protects against overwriting manual edits made directly in Confluence since the last sync.

**Acceptance Criteria:**
1. Given a Confluence page that matches the locally stored post-sync hash, the engine proceeds with the update.
2. Given a Confluence page whose content has diverged from the post-sync hash, the engine marks the document as `conflicting` and does not overwrite it.
3. Given a conflict, a diff between the current Confluence content and the proposed source content is included in the sync report.
4. Given a `--force` flag (explicitly documented as an override), the engine overwrites the conflicting page and notes the forced resolution in the report.

---

### REQ-010 — Human Review Gate for Conflicts

**Description:**
Conflicting documents must never be auto-overwritten in normal operation. The system must surface each conflict in the sync report with sufficient detail for a human reviewer to make an informed decision. A resolution workflow — such as running with `--force` or manually editing Confluence — must be documented and accessible via the CLI help text.

**Acceptance Criteria:**
1. Given one or more conflicts detected during a sync run, the sync exits with a non-zero exit code indicating partial completion.
2. Given a conflict, the sync report lists the document path, the Confluence page URL, a short diff, and the recommended resolution steps.
3. Given a subsequent run after a human has resolved the conflict manually in Confluence, the engine re-evaluates the checksum and proceeds without conflict if the content now matches the source.
4. Given `--force`, the engine documents each forced overwrite in both the log and the sync report.

---

## 4. JIRA Integration

### REQ-011 — JIRA Field Extraction

**Description:**
The system must connect to JIRA via its REST API and extract structured metadata from Epics, Stories, and Tasks. The following fields must be extracted where available: Summary, Description, Acceptance Criteria, Status, Priority, Assignee, and any custom fields designated in the configuration. Extracted fields must be mapped to a normalised intermediate schema before rendering into documentation.

**Acceptance Criteria:**
1. Given a JIRA Epic with a populated description and linked Stories, the engine retrieves all fields listed above for each issue.
2. Given a JIRA issue missing an optional field (e.g., Assignee is unset), the engine handles the absent field gracefully and uses a configurable placeholder.
3. Given a JIRA issue type not listed in the configuration (e.g., Sub-task), the engine skips it and logs the skipped issue key.
4. Given JIRA API rate limiting, the engine backs off and retries according to the retry policy defined in REQ-016.

---

### REQ-012 — JIRA-to-Documentation Rendering

**Description:**
Extracted JIRA fields must be rendered into human-readable documentation sections using configurable Jinja2 (or equivalent) templates. Each issue type (Epic, Story, Task) must have a default template producing a Markdown page. Operators must be able to override default templates by placing custom templates in a designated directory.

**Acceptance Criteria:**
1. Given a JIRA Epic, the rendered output includes a heading with the issue summary, a description section, and a table of linked Stories.
2. Given a Story, the rendered output includes description, acceptance criteria, status, priority, and assignee in a consistent structure.
3. Given a custom template file for the `Epic` type in the configured templates directory, the engine uses the custom template instead of the default.
4. Given a template referencing a field not present on a specific issue, rendering succeeds with the field omitted and a debug-level log entry recorded.

---

## 5. Confluence Integration

### REQ-013 — Confluence Page Creation and Update

**Description:**
The system must create new Confluence pages for documents that do not yet exist in the target space and update existing pages whose source content has changed. Page titles must be derived deterministically from the source document name or JIRA issue summary. The engine must preserve the Confluence page hierarchy (parent-child relationships) as defined in the configuration.

**Acceptance Criteria:**
1. Given a new source document with no corresponding Confluence page, the engine creates the page under the configured parent page and records the new page ID in the state file.
2. Given an existing Confluence page whose source has changed, the engine updates the page content and increments the version via the Confluence API.
3. Given a configured page hierarchy, child pages are created under their designated parent pages, not at the space root.
4. Given a Confluence API error during page creation, the engine records the failure and continues processing remaining documents.

---

### REQ-014 — Confluence Space and Page Configuration

**Description:**
The target Confluence space key, root parent page ID, and page naming conventions must all be configurable without code changes. The configuration must support multiple spaces to allow routing different document categories to different Confluence spaces. A default space and parent must always be defined to handle uncategorised documents.

**Acceptance Criteria:**
1. Given a configuration mapping `architecture/` documents to Space A and `design/` documents to Space B, the engine routes pages accordingly.
2. Given a document not matching any configured routing rule, the engine uses the default space and parent page.
3. Given an invalid space key in the configuration, the engine fails fast at startup with a descriptive error before attempting any Confluence API calls.
4. Given `--dry-run`, the engine prints the resolved target space and parent page for each document without making API calls.

---

## 6. Authentication and Security

### REQ-015 — Credential Management via Environment Variables

**Description:**
All API credentials — including JIRA API tokens, Confluence API tokens, OAuth secrets, and any webhook secrets — must be loaded exclusively from environment variables or secret management systems (e.g., GitHub Actions secrets). Credentials must never appear in source files, configuration files committed to the repository, log output, or sync reports. The system must fail fast with a clear error if required credentials are absent.

**Acceptance Criteria:**
1. Given all required environment variables set, the engine authenticates to JIRA and Confluence without prompting for credentials interactively.
2. Given a missing credential environment variable, the engine exits at startup with exit code `1` and names the missing variable in the error message.
3. Given log output at any level, no credential value, API token, or secret appears in plain text.
4. Given a sync report (Markdown or JSON), no credential, token, or PII appears in any field.
5. A static scan of the committed codebase finds zero hardcoded credential strings.

---

### REQ-016 — No PII or Secrets in Synced Content

**Description:**
The system must scan staged document content for patterns matching common secret formats (API keys, tokens, passwords) and PII indicators (email addresses, names from JIRA assignee fields used in body content) before writing to Confluence. Documents containing detected secrets or PII must be blocked from sync and flagged in the report. PII may appear in structured metadata fields (e.g., Assignee) only as configured and only when the operator explicitly enables it.

**Acceptance Criteria:**
1. Given a source document containing a string matching a known secret pattern (e.g., a 40-character hex token preceded by an API key label), the engine blocks the sync of that document and records a `security-violation` entry in the report.
2. Given a JIRA Story where the Assignee field is configured for inclusion, the assignee name appears in the rendered Confluence page only in the designated metadata table, not embedded in free-text content.
3. Given a document cleared by the secret scanner, the engine proceeds with the sync without additional delay.
4. Given a `--skip-secret-scan` flag (for authorised overrides only), the engine logs a prominent warning and records the override in the sync report.

---

## 7. Sync Reporting and Logging

### REQ-017 — Dual-Format Sync Report

**Description:**
After every sync run (including dry runs), the system must generate a report in both Markdown and JSON formats. The report must enumerate every document processed and classify it as one of: `created`, `updated`, `unchanged`, `skipped`, `failed`, or `conflicting`. Summary counts for each category must appear at the top of the report. The report must be written to a configurable output directory and must not be committed to the repository automatically.

**Acceptance Criteria:**
1. Given a completed sync run, a `.md` report file and a `.json` report file are written to the configured output directory.
2. Given the JSON report, it contains a top-level `summary` object with integer counts for each document state category and a `documents` array with per-document details.
3. Given one or more conflicts, the report's `conflicting` section includes the document path, the Confluence page URL, and a diff excerpt for each conflict.
4. Given a dry run, the report clearly indicates it is a simulation and lists proposed actions without recording actual outcomes.
5. Given a report file already present from a previous run, the engine appends a timestamp-based suffix to the new report file name rather than overwriting the previous one.

---

### REQ-018 — Structured Logging

**Description:**
The system must emit structured logs (JSON lines format) at configurable verbosity levels (DEBUG, INFO, WARNING, ERROR). Log entries must include a timestamp, log level, component name, and message. Logs must be written to a local file and to stdout simultaneously so they can be captured by CI systems and forwarded to centralised log aggregators without additional configuration.

**Acceptance Criteria:**
1. Given `--log-level DEBUG`, all log entries including API request details (but not credential values) are emitted.
2. Given `--log-level INFO` (default), only INFO-level and above entries appear; DEBUG entries are suppressed.
3. Given a log file path configured, a JSON-lines log file is created at that path at the start of each run.
4. Given stdout log output, each line is valid JSON parseable by standard log aggregators (e.g., Fluentd, CloudWatch).
5. Given a log rotation trigger (configurable maximum file size), the engine rotates logs without losing entries.

---

## 8. Error Handling and Resilience

### REQ-019 — Partial Failure Isolation

**Description:**
A failure processing one document must not abort processing of unrelated documents. The engine must catch per-document exceptions, record the failure, and continue to the next document. At the end of the run, the engine must return a non-zero exit code if any document failed, even if other documents succeeded. The sync report must clearly distinguish between documents that failed and those that succeeded.

**Acceptance Criteria:**
1. Given a Confluence API error for document A and a clean source for document B, the engine processes document B successfully and records document A as `failed`.
2. Given a run where all documents fail, the engine exits with code `1` and the report shows zero `created`/`updated` entries.
3. Given a run with mixed success and failure, the engine exits with a non-zero code and the report lists both successful and failed documents.
4. Given an unhandled exception at the engine level (not per-document), the engine logs a full stack trace at ERROR level and exits with code `2`.

---

### REQ-020 — Transient Failure Retry

**Description:**
The system must automatically retry API calls that fail due to transient errors (HTTP 429 Too Many Requests, HTTP 5xx, network timeouts). The retry policy must use exponential back-off with jitter, a configurable maximum number of attempts, and a configurable maximum wait interval. Permanent errors (HTTP 4xx excluding 429) must not be retried and must be recorded as permanent failures immediately.

**Acceptance Criteria:**
1. Given an HTTP 429 response from the JIRA API, the engine waits for the interval indicated in the `Retry-After` header (if present) or applies the configured back-off before retrying.
2. Given three consecutive HTTP 503 responses from Confluence, the engine retries up to the configured maximum and then records the document as `failed`.
3. Given an HTTP 404 response, the engine does not retry and records the failure as permanent.
4. Given a successful retry on attempt N (N > 1), the engine logs the retry count at DEBUG level and proceeds normally.

---

## 9. CLI Interface

### REQ-021 — Dry Run Mode

**Description:**
The CLI must provide a `--dry-run` flag that executes all discovery, comparison, and planning logic but makes no writes to Confluence, no JIRA updates, and no state file mutations. The dry-run output must display the full list of actions that would be taken (create, update, skip, conflict) so operators can validate the sync plan before committing it. Dry-run mode must be safe to execute in any environment.

**Acceptance Criteria:**
1. Given `--dry-run`, no Confluence pages are created, updated, or deleted.
2. Given `--dry-run`, the engine outputs a structured plan listing each document with its proposed action and the reason for that action.
3. Given `--dry-run`, the state file is not modified and checksums from the previous run are preserved.
4. Given `--dry-run` followed by a normal run with no intervening source changes, the normal run produces exactly the actions listed by the dry run.

---

### REQ-022 — CLI Configuration Override

**Description:**
All configuration values that affect sync behaviour must be overridable at runtime via CLI flags, which take precedence over the configuration file, which takes precedence over environment-variable defaults. The CLI must clearly document all available flags with their types, defaults, and descriptions in the `--help` output.

**Acceptance Criteria:**
1. Given `--space <KEY>` on the CLI, the engine routes all documents to the specified space regardless of the configuration file routing rules.
2. Given a configuration file setting `log_level: WARNING` and `--log-level DEBUG` on the CLI, DEBUG-level logging is active.
3. Given `--config <path>` pointing to a nonexistent file, the engine exits with exit code `1` and a descriptive error before any processing begins.
4. Given `--help`, all flags, their types, default values, and one-line descriptions are printed and the process exits with code `0`.

---

## 10. Non-Functional Requirements

### REQ-023 — Performance and Scalability

**Description:**
The system must complete a full sync cycle for a typical project (up to a few hundred documents) within 5 to 10 minutes, measured from CLI invocation to final report generation. The architecture must support horizontal extension to thousands of documents without redesign, through batching, pagination, and asynchronous API calls where the Confluence and JIRA APIs permit. Performance is primarily constrained by external API response times and must be measured accordingly.

**Acceptance Criteria:**
1. Given a repository of 200 Markdown and JIRA-derived documents, the full sync cycle completes within 10 minutes in a standard CI environment.
2. Given pagination in the JIRA or Confluence API response, the engine fetches all pages automatically without missing documents.
3. Given a large payload response from the Confluence API, the engine streams or chunks the response to avoid excessive memory usage.
4. Given a benchmark run, per-document processing time (excluding API wait time) does not exceed 500 ms on average.

---

### REQ-024 — Code Quality and Linting

**Description:**
All Python source code must pass `ruff check` with zero errors prior to being considered complete. Line length is set to 100 characters and the target Python version is 3.11. Linting configuration must live in `pyproject.toml`. The CI pipeline must run `ruff check` as a mandatory gate; any linting error must fail the pipeline.

**Acceptance Criteria:**
1. Given a clean checkout of the repository, running `ruff check .` produces zero errors and zero warnings.
2. Given a PR containing a linting error, the GitHub Actions lint step fails with a non-zero exit code and the PR cannot be merged until the error is resolved.
3. Given `pyproject.toml`, it contains a `[tool.ruff]` section specifying `line-length = 100` and `target-version = "py311"`.
4. Given new code added by any agent, that code adheres to the line-length and style rules without requiring a post-commit fixup.

---

### REQ-025 — Requirements Traceability

**Description:**
Every requirement in this document must be traceable to at least one task in the JIRA task tracker (TASK-NNN) and at least one automated test in the `tests/` directory. The traceability matrix must be maintained in `requirements/traceability.md` and updated whenever requirements or tests change. CI must validate that no test references a non-existent requirement ID and that no requirement is left without a corresponding test file entry.

**Acceptance Criteria:**
1. Given `requirements/traceability.md`, every REQ-NNN listed in this document appears in the matrix with at least one TASK-NNN and one test file reference.
2. Given a new requirement added to this document, a corresponding entry in `requirements/traceability.md` must be added in the same branch before the PR can be merged.
3. Given a CI traceability check, the check fails if any REQ-NNN referenced in a test file does not exist in `requirements/requirements.md`.
4. Given a requirement marked as deprecated, the traceability matrix records its deprecation reason and date, and its test coverage is retained until the requirement is formally removed.

---

*End of Requirements — Automated Documentation Sync v1.0.0*
