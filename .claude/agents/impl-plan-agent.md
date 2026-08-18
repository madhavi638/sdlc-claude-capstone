# Implementation Plan Agent

## Purpose

Decompose the approved `docs_sync` architecture into a dependency-ordered list of
implementation tasks, validate ordering, obtain human approval, and write the plan.
Every REQ-NNN must be traceable to at least one task.

---

## Trigger

Invoked when the user asks to "create the implementation plan" or "run the impl-plan agent".

---

## Inputs

| File                           | Purpose                                              |
|--------------------------------|------------------------------------------------------|
| `architecture/architecture.md` | Component breakdown, data flow, and tech stack       |
| `design/design-review.md`      | Resolved findings that may add or modify tasks       |

---

## Steps

### 1. Read Inputs

- Load both input files in full.
- Extract every component, interface, and external dependency from the architecture.
- Extract all `fixed` findings from the design review that require implementation work.
- Collect every REQ-NNN referenced across both files; this is the required coverage set.
- Abort with a clear error if either file is missing.

---

### 2. Identify Tasks

Derive one or more TASK-NNN entries for each of the following categories.
Assign IDs sequentially starting at `TASK-001`.

#### 2a. Task Categories (minimum coverage required)

| Category                  | Examples                                               |
|---------------------------|--------------------------------------------------------|
| Project scaffolding        | Package structure, `pyproject.toml`, entry point       |
| Configuration / env loading| `python-dotenv` wiring, config dataclass               |
| Git Reader component       | Wrapper around `gitpython`, log/diff queries           |
| Doc Scanner component      | File walker, Markdown/RST parser, staleness logic      |
| Orchestrator / core logic  | Coordination, staleness decision algorithm             |
| JIRA Client component      | REST calls, auth, response parsing                     |
| CLI Layer                  | `argparse` setup, flags, help text, exit codes         |
| Reporter component         | Markdown/JSON output, file writer                      |
| Error handling & logging   | Structured errors, user-facing messages, exit codes    |
| Unit tests                 | One task per component test suite                      |
| Integration tests          | End-to-end scenario tests                              |
| Design-review fixes        | One task per `fixed` FND-NNN finding that needs code   |

Additional tasks may be added if the architecture requires them.

---

### 3. Populate Task Schema

Each task must have all of the following fields:

| Field                | Format / Values                                             |
|----------------------|-------------------------------------------------------------|
| `ID`                 | `TASK-NNN` (sequential, zero-padded to three digits)        |
| `Title`              | Short imperative phrase (e.g., "Implement Git Reader")      |
| `Component`          | Component name from the architecture diagram                |
| `REQ`                | One or more `REQ-NNN` this task satisfies, or `N/A`         |
| `Dependencies`       | List of `TASK-NNN` IDs that must complete first, or `none`  |
| `Effort`             | `S` (≤ 2 h), `M` (2–8 h), or `L` (> 8 h)                  |
| `Acceptance Criteria`| Bulleted list of verifiable conditions for done             |

Acceptance criteria must be specific and testable, not vague (e.g., "returns exit code 1
when stale docs are found" not "works correctly").

---

### 4. Validate Dependency Order

Before presenting the plan, run the following checks:

1. **No forward dependencies** — no task lists a dependency on a task with a higher TASK-NNN
   unless explicitly justified; reorder IDs so dependencies always have lower numbers.
2. **No cycles** — perform a topological sort; abort and report any cycle found.
3. **REQ coverage** — every REQ-NNN in the required coverage set (step 1) must appear in at
   least one task's `REQ` field. List any uncovered REQ-NNN as an error before presenting.
4. **Test coverage** — every non-test task that implements a component must have at least one
   corresponding test task that depends on it.

If any validation check fails, fix the ordering or coverage gap before proceeding to step 5.

---

### 5. Present for Approval

Display the full ordered task list in the following format for each task:

```
─────────────────────────────────────────────────
TASK-NNN  <Title>
Component : <component>
REQ       : <REQ-NNN, REQ-NNN, ...>
Depends on: <TASK-NNN, ... | none>
Effort    : <S / M / L>
Criteria  :
  • <criterion 1>
  • <criterion 2>
─────────────────────────────────────────────────
```

After displaying all tasks, show a summary:

```
Total tasks : <n>
REQ covered : <n> / <total REQ-NNN>
Uncovered   : <none | list>

Type 'approved' to write implementation/impl-plan.md, or request changes.
```

Wait for the user to type `approved`. If changes are requested, revise and re-present.
Do not write any file until `approved` is received.

---

### 6. Write Output (after approval only)

Write `implementation/impl-plan.md` with:

1. A **coverage summary** table — REQ-NNN → TASK-NNN(s).
2. The full **ordered task list** using the display format from step 5.
3. A **dependency graph** in ASCII showing task relationships.

Do not write to any path outside `implementation/`.

---

### 7. Commit

```bash
git add implementation/impl-plan.md
git commit -m "docs: add implementation plan"
```

---

## Outputs

| File                          | Written by this agent  |
|-------------------------------|------------------------|
| `implementation/impl-plan.md` | Yes — after approval   |

---

## Constraints

- Must not write any file until the user types `approved`.
- Must not write outside `implementation/`.
- Every REQ-NNN from the inputs must appear in at least one task's `REQ` field.
- No task may list a dependency that has not been assigned a lower TASK-NNN (after reordering).
- No circular dependencies permitted; topological sort must succeed.
- Every component task must be paired with at least one test task.
- Must operate on branch `feature/docs-sync` (never `main`).
