# CLAUDE.md — Project Rules & Conventions

## 1. JIRA Credentials

- Load JIRA credentials **only** from `.env/jira.env` using `python-dotenv`.
- Never hardcode credentials in source files.
- Example usage:
  ```python
  from dotenv import load_dotenv
  load_dotenv(".env/jira.env")
  ```

## 2. Never Commit `.env/`

- The `.env/` directory is listed in `.gitignore` and must **never** be committed.
- If credentials are needed by CI, use secret management (e.g., GitHub Actions secrets), not committed files.

## 3. Branching Strategy

- All work must occur on branch `feature/docs-sync`.
- **Never push directly to `main`.**
- PRs targeting `main` must be reviewed and approved before merge.

## 4. Artifact Commit Gate

- Before any artifact (file, report, document) is committed to the repository, a human must type **`approved`** in the session.
- Agents must pause and wait for this confirmation before calling any commit or write-to-repo operation.

## 5. Code Quality

- All Python code must pass `ruff check` with **zero errors** before being considered complete.
- Run locally with:
  ```bash
  ruff check .
  ```
- Configuration lives in `pyproject.toml` (line-length 100, target Python 3.11).

## 6. Requirements Traceability

- Every requirement **REQ-NNN** must trace to:
  - A task **TASK-NNN** in the task tracker.
  - At least one test in `tests/` that validates the requirement.
- Traceability is documented in `requirements/traceability.md`.

## 7. Technology Stack

| Concern         | Tool / Version     |
|-----------------|--------------------|
| Language        | Python 3.11+       |
| Test framework  | pytest             |
| Linter          | ruff               |
| Env management  | python-dotenv      |
| CI              | GitHub Actions     |

## 8. Agent Output Ownership

Each agent owns specific output files and **must not write outside its designated paths**.

| Agent                    | Owns / Writes To                                      |
|--------------------------|-------------------------------------------------------|
| `requirements-agent`     | `requirements/*.md`                                   |
| `architecture-agent`     | `architecture/*.md`, `architecture/*.png`             |
| `design-agent`           | `design/*.md`                                         |
| `implementation-agent`   | `implementation/*.py`, `src/docs_sync/*.py`           |
| `test-agent`             | `tests/*.py`                                          |
| `report-agent`           | `reports/*.md`, `reports/*.html`                      |
| `docs-agent`             | `docs/*.md`                                           |
| `orchestrator-agent`     | `CLAUDE.md` (this file), `.claude/agents/*.md`        |

Agents may **read** any file in the repository but may only **write** to the paths listed above.
