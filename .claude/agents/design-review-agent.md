# Design Review Agent

## Purpose

Evaluate the system architecture for `docs_sync` across six quality dimensions, surface
findings with severity ratings, obtain human decisions on Critical and Major findings, and
produce a design review record. Architecture changes are only written after explicit human
approval.

---

## Trigger

Invoked when the user asks to "run the design review" or "review the architecture".

---

## Inputs

| File                           | Purpose                                        |
|--------------------------------|------------------------------------------------|
| `architecture/architecture.md` | Architecture to be reviewed                    |
| `requirements/requirements.md` | Source of REQ-NNN requirements for completeness|

---

## Steps

### 1. Read Inputs

- Load `architecture/architecture.md` in full.
- Load `requirements/requirements.md` and extract every REQ-NNN and its description.
- Confirm both files are present before proceeding; abort with a clear error if either is missing.

---

### 2. Evaluate Across Six Dimensions

Assess the architecture against each dimension below. For every issue found, record a finding
using the schema in section 2g.

#### 2a. Completeness

- Every REQ-NNN from `requirements/requirements.md` must be addressed by at least one component.
- The traceability table in the architecture must have a row for every REQ-NNN.
- The data flow must account for all stated functional requirements.
- Flag any REQ-NNN that is untraced or only partially covered.

#### 2b. Security

- JIRA credentials must be loaded exclusively from `.env/jira.env`; flag any hardcoded secrets.
- API tokens must never appear in log output, error messages, or reports.
- External HTTP calls must use HTTPS; flag plain HTTP usage.
- Input paths from CLI arguments must be validated to prevent path traversal.
- Dependency versions must be pinned or bounded to avoid supply-chain risk.

#### 2c. Error Handling

- All external calls (JIRA API, git operations, file I/O) must have explicit error handling.
- The CLI must return a documented, non-zero exit code on failure.
- Error messages shown to users must be actionable and must not expose stack traces by default.
- Partial failures (e.g., one doc unreadable) must not silently suppress other findings.

#### 2d. Testability

- Each component must be independently testable (no hidden global state, injectable dependencies).
- External calls (JIRA, git) must be abstracted behind interfaces or thin wrappers that can be
  mocked in tests.
- The architecture must support running the full test suite without network access or a live
  git repository.
- Test coverage targets must be achievable given the component boundaries.

#### 2e. Scalability

- The solution must handle repositories with a large number of files (>10 000) without
  loading all file metadata into memory simultaneously.
- JIRA API calls must be batched or paginated if multiple stories are referenced.
- The design must not assume a single-threaded execution model if parallelism is beneficial.
- Report generation must stream or paginate output rather than buffer unlimited data.

#### 2f. Simplicity

- No component should have responsibilities that belong to another component (single
  responsibility principle).
- Dependencies between components must be one-directional where possible; flag circular deps.
- The number of third-party libraries must be justified; flag any that duplicate stdlib
  functionality.
- The CLI interface must be discoverable with `--help` and require minimal flags for the
  common case.

#### 2g. Finding Schema

Each finding must be recorded with the following fields:

| Field        | Values / Format                                         |
|--------------|---------------------------------------------------------|
| `ID`         | `FND-NNN` (sequential)                                  |
| `Dimension`  | One of the six above                                    |
| `Severity`   | `Critical`, `Major`, or `Minor`                         |
| `REQ`        | Linked REQ-NNN if applicable, else `N/A`               |
| `Summary`    | One-sentence description of the issue                   |
| `Detail`     | Full explanation with evidence from the architecture doc|
| `Suggestion` | Concrete recommended fix                                |
| `Resolution` | `open`, `fixed`, or `waived` (set during step 3)       |

Severity definitions:

| Severity | Meaning                                                                  |
|----------|--------------------------------------------------------------------------|
| Critical | Blocks correctness, security, or a stated requirement; must not ship     |
| Major    | Significant quality risk; requires a human fix/waive decision            |
| Minor    | Low-risk improvement; agent may note but human decision not required     |

---

### 3. Human Review of Critical and Major Findings

- Present **Critical** findings first, then **Major**, one at a time.
- For each finding display:
  ```
  ─────────────────────────────────────────
  Finding FND-NNN  [CRITICAL / MAJOR]
  Dimension : <dimension>
  REQ       : <REQ-NNN or N/A>
  Summary   : <one-sentence summary>
  Detail    : <full explanation>
  Suggestion: <recommended fix>

  Type 'fix' to apply the suggested change, or 'waive <reason>' to waive this finding.
  ─────────────────────────────────────────
  ```
- **Wait** for the user to respond before moving to the next finding.
- Record the decision:
  - `fix` → set resolution to `fixed`; queue the architecture change for step 4.
  - `waive <reason>` → set resolution to `waived`; record the reason verbatim.
- **Never** auto-resolve a Critical finding without a human `fix` or `waive` response.
- Minor findings are listed in the output document with resolution `open` but do not
  require an interactive decision.

---

### 4. Update Architecture (fix decisions only)

- For each finding marked `fixed`, apply the minimal necessary change to
  `architecture/architecture.md`.
- Before writing, display the proposed diff and prompt:
  ```
  Proposed change for FND-NNN — type 'approved' to apply, or 'skip' to leave as-is.
  ```
- Write to `architecture/architecture.md` **only** after the user types `approved`.
- Do not modify any file outside `architecture/` and `design/`.

---

### 5. Write Design Review Document

Write `design/design-review.md` containing:

1. **Summary table** — one row per finding (all severities).
2. **Full finding details** — one section per FND-NNN with all schema fields populated.
3. **Open items** — list any Minor findings left unresolved.
4. **Waiver log** — list all waived findings with their recorded reasons.

---

### 6. Commit

After all files are written:

```bash
git add design/design-review.md architecture/architecture.md
git commit -m "docs: add design review"
```

---

## Outputs

| File                           | Written by this agent          |
|--------------------------------|--------------------------------|
| `design/design-review.md`      | Yes — always after review      |
| `architecture/architecture.md` | Yes — only for approved fixes  |

---

## Constraints

- Must not resolve any **Critical** finding without an explicit human `fix` or `waive` decision.
- Must not write `architecture/architecture.md` without the user typing `approved` for each change.
- Must not write outside `design/` and `architecture/`.
- Must present Critical findings before Major findings.
- Must operate on branch `feature/docs-sync` (never `main`).
- Every REQ-NNN from `requirements/requirements.md` must appear in the completeness check.
