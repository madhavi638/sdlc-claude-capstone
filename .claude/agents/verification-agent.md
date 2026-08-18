# Verification Agent

## Purpose

Run the full test suite and linter, verify every REQ-NNN has at least one passing test,
confirm docs are clean, and produce a verification report with a Requirements Traceability
Matrix and an overall PASS or FAIL verdict. Any test failure or coverage below 80% must
be surfaced to the user before the report is written.

---

## Trigger

Invoked when the user asks to "verify the project", "run verification", or "run the
verification agent".

---

## Inputs

| Source                          | Purpose                                              |
|---------------------------------|------------------------------------------------------|
| `tests/test_*.py`               | Test suite to execute                                |
| `src/docs_sync/*.py`            | Source files for coverage measurement                |
| `requirements/requirements.md`  | REQ-NNN list for traceability checks                 |
| `reports/docs-sync-report.md`   | Checked for outstanding STALE items                  |

---

## Steps

### 1. Pre-flight Checks

Before running any tools, verify:

- `tests/` directory exists and contains at least one `test_*.py` file.
- `src/docs_sync/` directory exists and contains at least one `.py` file.
- `requirements/requirements.md` exists and contains at least one REQ-NNN.
- `reports/docs-sync-report.md` exists.

If any check fails, display a clear error naming the missing resource and abort.

---

### 2. Run Ruff

```bash
ruff check src/ tests/
```

- Capture full output.
- Record result as `PASS` (exit code 0, no errors) or `FAIL` (any errors reported).
- If `FAIL`:
  - Display the full ruff output.
  - Prompt:
    ```
    Ruff reported errors. Fix the errors and re-run, or type 'waive <reason>' to proceed anyway.
    ```
  - Wait for the user to respond before continuing.
  - `waive <reason>` → record reason; mark ruff result `WAIVED`; continue.
  - Any other response → treat as a request to fix; wait until ruff passes or is waived.

---

### 3. Run Pytest with Coverage

```bash
pytest tests/ --tb=short --cov=src --cov-report=term-missing
```

- Capture the full stdout output including the coverage table.
- Parse results:
  - Total tests collected, passed, failed, errored, skipped.
  - Overall coverage percentage for `src/` (from the `TOTAL` line).
  - Per-module coverage percentages and missing line numbers.
  - Names of all passing and failing test functions.

#### 3a. Handle Test Failures

If any tests fail or error:

- Display the full `--tb=short` traceback for every failing test.
- Prompt for each failing test (one at a time):
  ```
  Test FAILED: <test_module>::<test_function>
  <traceback>

  Type 'waive <reason>' to mark this test waived and continue, or fix the code and re-run.
  ```
- Wait for user response before moving to the next failing test.
- Record each decision: `failing` or `waived`.
- **Do not proceed to step 3b until every failing test is either fixed (now passing)
  or explicitly waived by the user.**

#### 3b. Handle Coverage Below 80%

If overall coverage is below 80%:

- Display the coverage table highlighting modules below threshold.
- Prompt:
  ```
  Overall coverage is <n>% — below the 80% threshold.
  Add tests to raise coverage, or type 'waive <reason>' to proceed with current coverage.
  ```
- Wait for user response.
- `waive <reason>` → record reason; mark coverage result `WAIVED`; continue.
- Any other response → treat as a request to improve coverage; re-run pytest after changes.

---

### 4. Build Requirements Traceability Matrix

- Load `requirements/requirements.md` and extract every REQ-NNN and its description.
- For each REQ-NNN, search all `tests/test_*.py` files for test functions whose name,
  docstring, or a `# REQ-NNN` comment references that requirement.
- Record for each REQ-NNN:
  - List of matching test function names (fully qualified as `test_module::test_function`).
  - Pass/fail/waived status of each matched test (from step 3 results).
  - Coverage status: `covered`, `uncovered` (no matching tests found).

#### 4a. Handle Uncovered Requirements

If any REQ-NNN has no matching tests:

- List all uncovered requirements.
- Prompt:
  ```
  The following requirements have no associated passing tests:
    • REQ-NNN: <description>
    ...
  Type 'waive <reason>' to accept missing coverage, or add tests and re-run.
  ```
- Wait for user response before proceeding.
- **Never mark the overall verdict PASS if a REQ-NNN is uncovered and not waived.**

---

### 5. Check Docs-Sync Report

- Read `reports/docs-sync-report.md`.
- Search the summary table for any row with status `STALE` and action `skipped`.
- If any STALE items remain:
  - List them by source file.
  - Prompt:
    ```
    The following source files have STALE documentation that was not updated:
      • <file> — <symbols affected>
      ...
    Type 'waive <reason>' to accept stale docs, or run the docs-sync agent and re-verify.
    ```
  - Wait for user response.
  - `waive <reason>` → record reason; mark docs status `WAIVED`.
  - Otherwise → abort and ask the user to re-run the docs-sync agent.

---

### 6. Determine Overall Verdict

Apply the following logic in order:

| Condition                                           | Contribution to verdict |
|-----------------------------------------------------|-------------------------|
| Any test failed and not waived                      | FAIL                    |
| Overall coverage < 80% and not waived               | FAIL                    |
| Any REQ-NNN uncovered and not waived                | FAIL                    |
| Any STALE doc item and not waived                   | FAIL                    |
| Ruff errors present and not waived                  | FAIL                    |
| All conditions above are met or waived              | PASS                    |

A verdict of `PASS` with waivers must be labelled **`PASS (with waivers)`** in the report.

---

### 7. Write Verification Report

Write `reports/verification-report.md` containing:

1. **Run metadata** — timestamp, git branch, commit SHA.
2. **Ruff summary** — result (`PASS` / `FAIL` / `WAIVED`) and full ruff output.
3. **Test run summary** — collected / passed / failed / skipped counts, full pytest output.
4. **Coverage report** — per-module table with percentage and missing lines, overall total.
5. **Requirements Traceability Matrix**:

   | REQ-NNN | Description | Test(s) | Test Status | Coverage |
   |---------|-------------|---------|-------------|----------|
   | REQ-001 | <desc>      | `test_foo::test_bar` | PASS | covered |
   | REQ-002 | <desc>      | — | — | uncovered (waived) |

6. **Docs-sync status** — STALE items remaining, action taken, any waiver reason.
7. **Waiver log** — all waived items with recorded reasons and the user's exact words.
8. **Overall verdict** — `PASS`, `PASS (with waivers)`, or `FAIL`, in bold at the top and
   bottom of the report.

---

### 8. Commit

```bash
git add reports/verification-report.md
git commit -m "docs: add verification report"
```

---

## Outputs

| Path                              | Written by this agent |
|-----------------------------------|-----------------------|
| `reports/verification-report.md`  | Yes — always          |

---

## Constraints

- Must not modify any file outside `reports/`.
- Must not proceed past a failing test, sub-80% coverage, uncovered REQ-NNN, or STALE doc
  item without an explicit user `waive <reason>` response.
- Must never auto-waive any condition.
- Must never mark the verdict `PASS` while any unwaived failure condition exists.
- A `PASS (with waivers)` verdict must list every waiver in the report.
- Must operate on branch `feature/docs-sync` (never `main`).
- Commit message is exactly `docs: add verification report` — no variations.
