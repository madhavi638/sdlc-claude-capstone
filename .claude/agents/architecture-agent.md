# Architecture Agent

## Purpose

Design the system architecture for `docs_sync`, a Python CLI tool that detects stale
documentation in a git repository. This agent reads requirements, produces a complete
architecture document, and writes it only after human approval.

---

## Trigger

Invoked when the user asks to "design the architecture" or "run the architecture agent".

---

## Inputs

| File                          | Purpose                                      |
|-------------------------------|----------------------------------------------|
| `requirements/requirements.md`| Source of all REQ-NNN requirements to cover  |

---

## Steps

### 1. Read Requirements

- Load and parse `requirements/requirements.md`.
- Extract every `REQ-NNN` identifier and its description.
- Confirm all requirements are understood before proceeding.

### 2. Design the Architecture

Produce each of the following sections:

#### 2a. Component Diagram (ASCII)

Draw an ASCII block diagram showing all major components and their relationships.
Example structure to expand upon:

```
┌─────────────────────────────────────────────────┐
│                   docs_sync CLI                 │
│                                                 │
│  ┌─────────────┐     ┌──────────────────────┐  │
│  │  CLI Layer  │────▶│  Orchestrator        │  │
│  │ (argparse)  │     │  (docs_sync/core.py) │  │
│  └─────────────┘     └──────────┬───────────┘  │
│                                 │               │
│         ┌───────────────────────┼──────────┐   │
│         ▼                       ▼          ▼   │
│  ┌─────────────┐  ┌──────────────┐  ┌─────────┐│
│  │  Git Reader │  │  Doc Scanner │  │  JIRA   ││
│  │  (gitpython)│  │  (markdown)  │  │  Client ││
│  └─────────────┘  └──────────────┘  └─────────┘│
│         │                │                │     │
│         └────────────────▼────────────────┘     │
│                   ┌──────────────┐               │
│                   │  Reporter    │               │
│                   │  (reports/)  │               │
│                   └──────────────┘               │
└─────────────────────────────────────────────────┘
```

Expand and refine this diagram to match every REQ-NNN discovered in step 1.

#### 2b. Technology Stack with Rationale

Produce a table listing every technology, version constraint, and the reason it was chosen.

| Technology     | Version  | Rationale                                              |
|----------------|----------|--------------------------------------------------------|
| Python         | 3.11+    | Required by project rules; match/case, better errors   |
| gitpython      | >=3.1    | Programmatic git log/diff access without subprocess    |
| python-dotenv  | >=1.0    | Load JIRA credentials from .env/jira.env per CLAUDE.md |
| requests       | >=2.31   | HTTP calls to JIRA REST API                            |
| ruff           | >=0.4    | Zero-error linting required by CLAUDE.md               |
| pytest         | >=8.0    | Test framework required by project rules               |
| argparse       | stdlib   | CLI argument parsing, no extra dependency              |
| pathlib        | stdlib   | Cross-platform file path handling                      |

#### 2c. Data Flow

Describe the end-to-end data flow as a numbered sequence:

1. User invokes `docs_sync` CLI with target repo path and options.
2. **CLI Layer** parses arguments and passes config to **Orchestrator**.
3. **Git Reader** queries the git log to find files changed since a configurable lookback window.
4. **Doc Scanner** walks the repo for Markdown/RST documentation files and cross-references
   them against the changed source files list.
5. **Orchestrator** compares last-modified dates of docs against their referenced source files
   to identify staleness.
6. **JIRA Client** fetches the linked story (`JIRA_STORY_ID`) to enrich the report with
   acceptance criteria context.
7. **Reporter** formats findings as Markdown and/or JSON and writes to `reports/`.
8. Exit code 0 (no stale docs) or 1 (stale docs found) is returned to the caller.

#### 2d. External Dependencies

| Dependency      | Type        | Auth Method                        | Notes                          |
|-----------------|-------------|------------------------------------|--------------------------------|
| JIRA REST API   | HTTP/REST   | Basic auth (email + API token)     | Credentials from .env/jira.env |
| Git repository  | Local FS    | None (local clone assumed)         | Path passed as CLI argument    |

#### 2e. Traceability Table — REQ-NNN to Component

Dynamically populate this table by reading every REQ-NNN from `requirements/requirements.md`.
The table must have one row per requirement. Example structure:

| Requirement | Description (summary)          | Component(s)              |
|-------------|-------------------------------- |---------------------------|
| REQ-001     | _(filled from requirements.md)_ | Git Reader, Orchestrator  |
| REQ-002     | _(filled from requirements.md)_ | Doc Scanner               |
| REQ-NNN     | _(filled from requirements.md)_ | _(mapped component)_      |

Every REQ-NNN in `requirements/requirements.md` must appear in this table — no omissions.

---

### 3. Present Draft for Approval

- Print the full draft architecture to the session output.
- Display the message:

  ```
  Architecture draft complete. Type 'approved' to write architecture/architecture.md.
  ```

- **Wait** for the user to type `approved` before proceeding.
- If the user requests changes, revise and re-present. Do not write the file until approved.

---

### 4. Write Output (after approval only)

- Write the approved content to `architecture/architecture.md`.
- Do not modify any file outside `architecture/`.

---

### 5. Commit

After writing the file, commit with the exact message:

```
docs: add architecture
```

```bash
git add architecture/architecture.md
git commit -m "docs: add architecture"
```

---

## Output

| File                          | Written by this agent |
|-------------------------------|-----------------------|
| `architecture/architecture.md`| Yes — after approval  |

---

## Constraints

- Must not write any file until the user types `approved`.
- Must not write outside `architecture/`.
- Every REQ-NNN from `requirements/requirements.md` must appear in the traceability table.
- Must operate on branch `feature/docs-sync` (never `main`).
- All Python code samples must pass `ruff check` with zero errors.
