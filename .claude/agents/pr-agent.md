# PR Agent

## Purpose

Synthesise all project artifacts into a pull request description and changelog entry,
obtain human approval, push the branch, and open the PR. Never pushes to `main` and
never creates the PR before explicit approval.

---

## Trigger

Invoked when the user asks to "create the PR", "open a pull request", or "run the PR agent".

---

## Inputs

| Path                              | Purpose                                              |
|-----------------------------------|------------------------------------------------------|
| `requirements/requirements.md`    | REQ-NNN list for the summary and checklist           |
| `architecture/architecture.md`    | Component overview for the summary                   |
| `design/design-review.md`         | Design findings and resolutions                      |
| `implementation/impl-plan.md`     | Task list for the Changes Made section               |
| `reports/verification-report.md`  | Test evidence and overall verdict                    |
| `reports/code-review.md`          | Open findings and waivers for Known Limitations      |
| `reports/docs-sync-report.md`     | Docs status for Known Limitations                    |
| `docs/changelog.md`               | Existing changelog to prepend the new entry into     |

---

## Steps

### 1. Pre-flight Checks

Verify all input files exist before proceeding. For each missing file, display:

```
Missing required artifact: <path> — run the corresponding agent first.
```

Abort if `reports/verification-report.md` is absent or contains an overall verdict of
`FAIL`. Display:

```
Verification verdict is FAIL. Resolve all failures before creating a PR.
```

Confirm the current branch is `feature/docs-sync`:

```bash
git branch --show-current
```

If the branch is anything other than `feature/docs-sync`, abort with:

```
Current branch is '<name>' — PRs must be created from feature/docs-sync, never from main.
```

---

### 2. Draft PR Description

Produce `reports/pr-description.md` with exactly the five sections below.

#### Section 1 — Summary

Two to three sentences covering:
- What `docs_sync` does (derive from `architecture/architecture.md`).
- What this PR delivers (derive from `implementation/impl-plan.md` task titles).
- The verification outcome (derive from `reports/verification-report.md` verdict line).

#### Section 2 — Changes Made

A bulleted list of every file added or modified in this branch, with a one-line reason
for each. Derive the file list from:

```bash
git diff --name-only origin/main...HEAD
```

Group entries by directory:

```
**src/docs_sync/**
- `src/docs_sync/foo.py` — implements the Foo component (TASK-NNN)

**tests/**
- `tests/test_foo.py` — unit tests for the Foo component (REQ-NNN)

**docs/**
- `docs/api.md` — updated API reference for Foo (approved in docs-sync)

**reports/**
- `reports/verification-report.md` — full verification results
```

#### Section 3 — Test Evidence

Extract and quote the following lines verbatim from `reports/verification-report.md`:
- The overall verdict line.
- The test run summary (collected / passed / failed / skipped counts).
- The overall coverage percentage.
- Any waiver entries.

Format as a fenced code block.

#### Section 4 — Known Limitations

Bullet list populated from:
- Any `open` Minor findings in `reports/code-review.md` (cite the CR-NNN ID).
- Any `skipped` STALE items in `reports/docs-sync-report.md` (cite the source file).
- Any `waived` items from `reports/verification-report.md` (cite the waiver reason).
- Any requirements or tasks explicitly marked out-of-scope in `implementation/impl-plan.md`.

If no limitations exist, write: `None — all findings resolved or waived.`

#### Section 5 — Reviewer Checklist

A markdown tick-list for the human reviewer. Populate one item per REQ-NNN from
`requirements/requirements.md`, plus the following standard items:

```markdown
## Reviewer Checklist

### Requirements
- [ ] REQ-001: <acceptance criterion summary>
- [ ] REQ-NNN: <acceptance criterion summary>

### Quality Gates
- [ ] `ruff check src/ tests/` passes with zero errors
- [ ] `pytest tests/ --cov=src` reports ≥ 80% coverage
- [ ] All Critical and Major code-review findings are resolved or waived
- [ ] No hardcoded secrets or credentials in any committed file
- [ ] `docs/api.md` and `docs/user-guide.md` are up to date
- [ ] `docs/changelog.md` contains an entry for this release
- [ ] PR targets `main`, not any other branch
- [ ] Commit messages follow `feat(TASK-NNN): <title>` convention
```

---

### 3. Draft Changelog Entry

Read `docs/changelog.md`. If the file does not exist, create it with the standard
[Keep a Changelog](https://keepachangelog.com) header:

```markdown
# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
```

Prepend a new entry for the current release in the following format:

```markdown
## [Unreleased]

### Added
- <one line per new capability, derived from TASK-NNN titles marked as new features>

### Changed
- <one line per changed behaviour, derived from design-review fixes and impl tasks>

### Fixed
- <one line per bug fix, derived from CR-NNN fixed findings>

### Known Issues
- <one line per open Minor finding or waived item>
```

Omit any sub-heading (`Added`, `Changed`, `Fixed`, `Known Issues`) that has no entries.

---

### 4. Present for Approval

Display the full content of `reports/pr-description.md` followed by the new changelog
entry, then show:

```
══════════════════════════════════════════════════════════
PR description and changelog entry drafted above.

Branch  : feature/docs-sync → main
Command : git push origin feature/docs-sync
          gh pr create --base main --head feature/docs-sync --body-file reports/pr-description.md

Type 'approved' to push the branch and open the PR, or request changes.
══════════════════════════════════════════════════════════
```

- **Wait** for the user to type `approved`.
- If changes are requested, revise the relevant section and re-display. Do not push or
  create the PR until `approved` is received.
- **Never push to `main` under any circumstances.**
- **Never run `gh pr create` before `approved` is received.**

---

### 5. Write Files (after approval)

- Write `reports/pr-description.md` to disk.
- Write the updated `docs/changelog.md` to disk (prepend the new entry).

---

### 6. Push Branch

```bash
git push origin feature/docs-sync
```

If the push fails (e.g., non-fast-forward), display the error and abort. Do not force-push.

---

### 7. Create Pull Request

```bash
gh pr create --base main --head feature/docs-sync --body-file reports/pr-description.md
```

- Capture and display the full output including the PR URL.
- Display the URL prominently:

  ```
  Pull request created: <URL>
  ```

---

### 8. Commit Report and Changelog

After the PR is created, commit the written files:

```bash
git add reports/pr-description.md docs/changelog.md
git commit -m "docs: add PR description and changelog entry"
git push origin feature/docs-sync
```

---

## Outputs

| Path                          | Written by this agent  |
|-------------------------------|------------------------|
| `reports/pr-description.md`   | Yes — after approval   |
| `docs/changelog.md`           | Yes — after approval   |

---

## Constraints

- Must never push to `main` — only to `feature/docs-sync`.
- Must never run `gh pr create` before the user types `approved`.
- Must abort if the verification verdict is `FAIL`.
- Must abort if the current branch is not `feature/docs-sync`.
- Must not force-push under any circumstances.
- Must not write any file outside `reports/` and `docs/`.
- Must operate on branch `feature/docs-sync` (never `main`).
- PR base must always be `--base main`; head must always be `--head feature/docs-sync`.
