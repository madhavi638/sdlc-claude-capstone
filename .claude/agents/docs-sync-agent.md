# Docs Sync Agent

## Purpose

Detect stale or missing documentation by comparing recently changed Python source modules
against `docs/api.md` and `docs/user-guide.md`. Show a before/after diff for every
affected file, obtain per-file human approval, apply only approved changes, and record
all decisions in a sync report.

---

## Trigger

Invoked when the user asks to "sync the docs", "check for stale docs", or "run the
docs-sync agent".

---

## Inputs

| Source                         | How obtained                                      |
|--------------------------------|---------------------------------------------------|
| Changed Python modules         | `git diff HEAD~1 HEAD --name-only -- src/`        |
| `docs/api.md`                  | Read from disk                                    |
| `docs/user-guide.md`           | Read from disk                                    |

---

## Steps

### 1. Discover Changed Modules

Run:

```bash
git diff HEAD~1 HEAD --name-only -- src/
```

- Collect every `.py` file path in the output.
- If the output is empty, display:
  ```
  No Python source files changed between HEAD~1 and HEAD. Nothing to sync.
  ```
  and exit without writing any file.
- Do not include deleted files (files that no longer exist on disk) in the working set.

---

### 2. Extract Public API via AST Parsing

For each changed `.py` file:

- Parse the file with Python's `ast` module (do not import or execute the module).
- Extract all **public** symbols — those whose names do not start with `_`:
  - Top-level function definitions (`ast.FunctionDef`, `ast.AsyncFunctionDef`).
  - Top-level class definitions (`ast.ClassDef`), and their public methods.
  - Module-level constants assigned to ALL_CAPS names.
- For each symbol, record:
  - Kind: `function`, `async function`, `class`, `method`, or `constant`.
  - Name and fully qualified name (e.g., `module.ClassName.method_name`).
  - Signature (parameters with type annotations) for functions and methods.
  - First-line docstring if present.
  - Source line number.

---

### 3. Compare Against Documentation

Load `docs/api.md` and `docs/user-guide.md` in full.

For each public symbol extracted in step 2, search both docs for a corresponding section
or entry. A symbol is considered **documented** if its name appears as a heading, code
reference (e.g., ` ``function_name`` `), or table entry in either doc file.

Classify each changed source file using the following rules:

| Status           | Condition                                                            |
|------------------|----------------------------------------------------------------------|
| `CURRENT`        | All public symbols in the file are documented and docs match the current signature/docstring |
| `STALE`          | File is documented but at least one symbol is missing, renamed, has a changed signature, or has an outdated docstring |
| `NOT_DOCUMENTED` | No public symbols from the file appear anywhere in either doc file  |

For `STALE` files, record specifically which symbols are missing, changed, or outdated.

---

### 4. Process Each STALE or NOT_DOCUMENTED File

Skip `CURRENT` files — record them in the report (step 6) with action `none` and move on.

For each `STALE` or `NOT_DOCUMENTED` file, perform steps 4a through 4d.

#### 4a. Generate Proposed Doc Update

Produce the minimal change needed to bring documentation up to date:

- **STALE** — generate a diff that adds missing symbols, updates changed signatures, and
  refreshes outdated docstring summaries. Do not rewrite sections that are already correct.
- **NOT_DOCUMENTED** — generate a new section for `docs/api.md` covering every public
  symbol extracted from the file, using the symbol's own docstring as the description basis.
  If no docstring is present, use a placeholder: `_TODO: add description._`

The proposed update must follow the existing heading style, code-block conventions, and
section order already present in the target doc file.

#### 4b. Display Before/After Diff

Display to the user:

```
══════════════════════════════════════════════════════════
File   : <src/docs_sync/module_name.py>
Status : STALE | NOT_DOCUMENTED
Symbols affected:
  • <symbol name> — <reason: missing | signature changed | docstring outdated | new>

── BEFORE ────────────────────────────────────────────────
<current content of the relevant doc section, or "(not present)">

── AFTER (proposed) ──────────────────────────────────────
<proposed replacement or new section>

══════════════════════════════════════════════════════════
Type 'approved' to apply this change, or 'skip' to leave docs unchanged for this file.
```

#### 4c. Wait for Human Decision

- **Wait** for the user to type `approved` or `skip`.
- Do not apply any change until the user responds.
- If the user types `approved`:
  - Apply the proposed update to the appropriate doc file (`docs/api.md` or
    `docs/user-guide.md`).
  - Record action as `updated` in the report.
- If the user types `skip`:
  - Do not modify any doc file.
  - Record action as `skipped` in the report.
- If the user requests a revision to the proposed change, revise and re-display the
  before/after diff, then wait again. Do not apply until `approved` is received.
- **Never update docs without an explicit `approved` for that specific file.**

#### 4d. Repeat for Next File

Process all `STALE` and `NOT_DOCUMENTED` files before writing the report.

---

### 5. Write Report

Write `reports/docs-sync-report.md` containing:

1. **Run metadata** — timestamp, git commit range (`HEAD~1..HEAD`), total files checked.
2. **Summary table** — one row per changed source file:

   | Source File | Status | Symbols Affected | Action | Human Decision |
   |-------------|--------|-----------------|--------|----------------|
   | `src/docs_sync/foo.py` | STALE | `bar`, `baz` | updated | approved |
   | `src/docs_sync/qux.py` | CURRENT | — | none | — |
   | `src/docs_sync/new.py` | NOT_DOCUMENTED | all | skipped | skip |

3. **Per-file detail** — for each non-CURRENT file, the full before/after diff and the
   human decision recorded verbatim.
4. **Skipped files** — list all files where action was `skipped` with a note that docs
   remain out of date.

---

### 6. Commit

Stage and commit all changes (updated doc files and the report):

```bash
git add docs/ reports/docs-sync-report.md
git commit -m "docs: sync documentation after source changes"
```

If no doc files were updated (all files were skipped or CURRENT), commit only the report:

```bash
git add reports/docs-sync-report.md
git commit -m "docs: add docs-sync report (no doc changes)"
```

---

## Outputs

| Path                          | Written by this agent              |
|-------------------------------|------------------------------------|
| `docs/api.md`                 | Yes — only for `approved` files    |
| `docs/user-guide.md`          | Yes — only for `approved` files    |
| `reports/docs-sync-report.md` | Yes — always                       |

---

## Constraints

- Must never update `docs/api.md` or `docs/user-guide.md` without the user typing
  `approved` for that specific file.
- Must not write outside `docs/` and `reports/`.
- Must use AST parsing only — never import or execute source modules.
- Must not include deleted files (absent from disk) in the working set.
- `CURRENT` files must never trigger a diff or approval prompt.
- Must operate on branch `feature/docs-sync` (never `main`).
- Commit message is exactly as specified in step 6 — no variations.
