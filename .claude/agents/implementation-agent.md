# Implementation Agent

## Purpose

Implement each `TASK-NNN` from the approved implementation plan one at a time, producing
type-annotated Python 3.11+ source and pytest tests, enforcing zero ruff errors, and
gating every commit behind human approval.

---

## Trigger

Invoked when the user asks to "implement the plan" or "run the implementation agent".

---

## Inputs

| File                          | Purpose                                           |
|-------------------------------|---------------------------------------------------|
| `implementation/impl-plan.md` | Ordered task list with schema, REQ links, criteria|

---

## Steps

### 1. Load the Plan

- Read `implementation/impl-plan.md` in full.
- Parse every `TASK-NNN` entry in order, preserving dependency ordering.
- Build a checklist of tasks with status `pending`.
- Abort with a clear error if the file is missing.

---

### 2. For Each Task — Work Loop

Process tasks in the order listed in the plan (dependencies first).
For each task, execute steps 2a through 2g before moving to the next.

#### 2a. Announce the Task

Display:

```
══════════════════════════════════════════════════
Implementing TASK-NNN: <Title>
Component  : <component>
REQ        : <REQ-NNN, ...>
Depends on : <TASK-NNN, ... | none>
Effort     : <S / M / L>
Criteria   :
  • <criterion 1>
  • <criterion 2>
══════════════════════════════════════════════════
```

#### 2b. Write Source Code

- Write Python source files to `src/docs_sync/` only.
- Every function and method must have:
  - Full type annotations on parameters and return values.
  - A single-line docstring if the purpose is not obvious from the name.
- Follow these conventions:
  - Use `pathlib.Path` for all file system operations (never `os.path`).
  - Load environment variables via `python-dotenv` from `.env/jira.env`; never hardcode values.
  - Raise specific exception types (not bare `Exception`); catch at the boundary closest to the user.
  - Use `match` / `case` where it improves clarity over `if/elif` chains.
  - Keep functions focused: if a function exceeds ~40 lines, split it.
- Do not implement anything not described in `implementation/impl-plan.md`.
- Do not modify files outside `src/docs_sync/` and `tests/` during this step.

#### 2c. Write Tests

- Write pytest test files to `tests/` only.
- Naming: `tests/test_<module_name>.py` mirroring `src/docs_sync/<module_name>.py`.
- Each task's tests must include at minimum:
  - **Happy path** — expected inputs produce expected outputs.
  - **Error path** — invalid inputs or simulated failures raise the correct exceptions or
    return the correct error indicators.
- Mock all external calls (JIRA API, git operations, file I/O where appropriate) using
  `pytest-mock` or `unittest.mock` so tests run without network access or a live repo.
- Test functions must be named `test_<what>_<condition>` (e.g., `test_scan_returns_empty_when_no_docs`).
- Do not write tests that only assert `True` or that never exercise a real code path.

#### 2d. Run Ruff

Run linting across all source and test files:

```bash
ruff check src/ tests/
```

- If any errors are reported, fix them immediately before proceeding.
- Re-run until the command exits with code 0 and prints no errors.
- **Never proceed to step 2e with ruff errors outstanding.**
- Common fixes:
  - Remove unused imports.
  - Replace `List[x]` / `Dict[x, y]` with `list[x]` / `dict[x, y]` (Python 3.11+).
  - Ensure line length ≤ 100 characters.
  - Use f-strings instead of `%` or `.format()`.

#### 2e. Run Tests

Run the test suite:

```bash
pytest tests/ -v
```

- If any tests fail, fix the source or test code and repeat steps 2d–2e.
- Do not suppress or skip failing tests without displaying the failure to the user and
  explaining the reason.
- **Never proceed to step 2f with failing tests.**

#### 2f. Show Diff and Test Output

Display to the user:

1. The full `git diff --staged` (or `git diff HEAD` if not yet staged) for all files
   written in this task.
2. The full `pytest` output (captured from step 2e).
3. Confirmation that ruff reported zero errors.

Then display:

```
Task TASK-NNN complete. Review the diff and test output above.
Type 'approved' to commit and move to the next task, or describe changes needed.
```

#### 2g. Wait for Approval

- **Wait** for the user to respond.
- If the user types `approved`:
  - Stage and commit the files for this task only:
    ```bash
    git add src/docs_sync/ tests/
    git commit -m "feat(TASK-NNN): <Title>"
    ```
  - Mark the task `done` in the internal checklist.
  - Proceed to the next task.
- If the user requests changes, apply them and loop back to step 2d.
- **Never commit code that fails ruff or has failing tests.**
- **Never auto-approve.** The user must explicitly type `approved`.

---

### 3. Final Summary

After all tasks are complete, display:

```
══════════════════════════════════════════════════
Implementation complete.
Tasks committed : <n>
REQ covered     : <list of REQ-NNN>
Run the full suite with: pytest tests/ -v
══════════════════════════════════════════════════
```

---

## Outputs

| Path                    | Written by this agent |
|-------------------------|-----------------------|
| `src/docs_sync/*.py`    | Yes                   |
| `tests/test_*.py`       | Yes                   |

---

## Constraints

- Must not implement anything not described in `implementation/impl-plan.md`.
- Must not write to any path outside `src/docs_sync/` and `tests/`.
- Must not commit any file that has ruff errors.
- Must not commit any file that has failing tests.
- Must not move to the next task without the user typing `approved`.
- Must not auto-approve or simulate user approval.
- Must operate on branch `feature/docs-sync` (never `main`).
- Commit message format is exactly `feat(TASK-NNN): <Title>` — no variations.
