"""Tests for SyncOrchestrator (TASK-013).

Covers:
  - Happy path: full run syncs all docs
  - Dry-run: no writes to Confluence or state
  - Unchanged docs are skipped
  - Secret violation blocks a document (failed, run continues)
  - Conflict surfaces in report without aborting run
  - Per-doc exception isolated (REQ-019)
  - Deleted docs flagged as pending-deletion-review (FND-003)
  - Unhandled exception returns exit_code=2 (FND-007)
"""

from __future__ import annotations

from unittest.mock import MagicMock

from docs_sync.conflict_detector import ConflictResult, ConflictStatus, DeletedDocResult
from docs_sync.confluence_client import ConfluencePage
from docs_sync.models import DocType, Document
from docs_sync.orchestrator import SyncOrchestrator
from docs_sync.reporter import DocStatus
from docs_sync.secret_scanner import ScanViolation

# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


def _make_config(dry_run: bool = False, force: bool = False) -> MagicMock:
    """Return a minimal mock Config."""
    cfg = MagicMock()
    cfg.dry_run = dry_run
    cfg.force = force
    cfg.reports_dir = "reports"
    cfg.confluence_base_url = "https://confluence.example.com"
    cfg.space_override = ""
    cfg.confluence.default_space_key = "DOCS"
    cfg.confluence.default_parent_page_id = ""
    return cfg


def _make_doc(path: str = "docs/readme.md", content: str = "# Hello") -> Document:
    return Document(path=path, content=content, doc_type=DocType.MARKDOWN)


def _make_page(page_id: str = "123", version: int = 1) -> ConfluencePage:
    return ConfluencePage(
        page_id=page_id, title="readme", space_key="DOCS", version=version, body="# Hello"
    )


def _make_orchestrator(
    documents: list[Document] | None = None,
    *,
    secret_violations: list[ScanViolation] | None = None,
    conflict_status: ConflictStatus = ConflictStatus.NEW_PAGE,
    conflict_diff: str = "",
    deleted: list[DeletedDocResult] | None = None,
    confluence_create_raises: Exception | None = None,
) -> SyncOrchestrator:
    documents = documents or [_make_doc()]

    collector = MagicMock()
    collector.collect.return_value = documents

    state_manager = MagicMock()
    state_manager.is_changed.return_value = True  # default: always changed
    state_manager._data = {}

    page_id = "123" if conflict_status != ConflictStatus.NEW_PAGE else ""
    confluence_client = MagicMock()
    created_page = _make_page(page_id="created-123")
    updated_page = _make_page(page_id="123", version=2)
    if confluence_create_raises:
        confluence_client.create_page.side_effect = confluence_create_raises
    else:
        confluence_client.create_page.return_value = created_page
    confluence_client.update_page.return_value = updated_page
    confluence_client.get_page_content.return_value = _make_page()

    conflict_result = ConflictResult(
        doc_path=documents[0].path if documents else "docs/readme.md",
        status=conflict_status,
        page_id=page_id,
        page_url=f"https://confluence.example.com/pages/{page_id}" if page_id else "",
        diff=conflict_diff,
    )
    conflict_detector = MagicMock()
    conflict_detector.check.return_value = conflict_result
    conflict_detector.find_deleted.return_value = deleted or []

    secret_scanner = MagicMock()
    secret_scanner.scan.return_value = secret_violations or []

    report_generator = MagicMock()
    report_generator.write.return_value = MagicMock()

    return SyncOrchestrator(
        collector=collector,
        state_manager=state_manager,
        confluence_client=confluence_client,
        conflict_detector=conflict_detector,
        secret_scanner=secret_scanner,
        report_generator=report_generator,
    )


# ---------------------------------------------------------------------------
# Happy path: full run
# ---------------------------------------------------------------------------


def test_happy_path_syncs_all_docs() -> None:
    docs = [_make_doc("docs/a.md"), _make_doc("docs/b.md")]
    orch = _make_orchestrator(documents=docs)
    cfg = _make_config()

    result = orch.run(cfg)

    assert result.total == 2
    assert result.synced == 2
    assert result.skipped == 0
    assert result.failed == 0
    assert result.conflicts == 0
    assert result.exit_code == 0
    # Confluence create_page called twice (new pages)
    assert orch._confluence.create_page.call_count == 2
    # State recorded twice
    assert orch._state.record.call_count == 2
    # State committed
    orch._state.commit_all.assert_called_once()
    # Report written
    orch._reporter.write.assert_called_once()


# ---------------------------------------------------------------------------
# Dry-run: no writes
# ---------------------------------------------------------------------------


def test_dry_run_skips_all_writes() -> None:
    orch = _make_orchestrator()
    cfg = _make_config(dry_run=True)

    result = orch.run(cfg)

    # Confluence client is still called (it handles dry_run internally by logging)
    # but state.record and state.commit_all must NOT be called
    orch._state.record.assert_not_called()
    orch._state.commit_all.assert_not_called()
    # synced count is still incremented (the orchestrator treats dry_run as synced)
    assert result.synced == 1
    assert result.exit_code == 0


# ---------------------------------------------------------------------------
# Unchanged docs skipped
# ---------------------------------------------------------------------------


def test_unchanged_doc_skipped() -> None:
    orch = _make_orchestrator()
    orch._state.is_changed.return_value = False
    cfg = _make_config()

    result = orch.run(cfg)

    assert result.skipped == 1
    assert result.synced == 0
    orch._confluence.create_page.assert_not_called()
    orch._state.record.assert_not_called()


def test_force_flag_overrides_skip() -> None:
    orch = _make_orchestrator()
    orch._state.is_changed.return_value = False  # would normally skip
    cfg = _make_config(force=True)

    result = orch.run(cfg)

    assert result.synced == 1
    assert result.skipped == 0


# ---------------------------------------------------------------------------
# Secret violation blocks doc
# ---------------------------------------------------------------------------


def test_secret_violation_fails_doc_run_continues() -> None:
    violation = ScanViolation(
        pattern_name="password_assignment",
        matched_value="password=secret",
        line_number=1,
        line_content="password=secret",
    )
    docs = [_make_doc("docs/secret.md"), _make_doc("docs/clean.md")]
    # Only first doc has violation
    orch = _make_orchestrator(documents=docs)
    orch._scanner.scan.side_effect = [
        [violation],   # first doc — blocked
        [],            # second doc — clean
    ]
    cfg = _make_config()

    result = orch.run(cfg)

    assert result.failed == 1
    assert result.synced == 1
    assert result.exit_code == 1


# ---------------------------------------------------------------------------
# Conflict surfaces in report
# ---------------------------------------------------------------------------


def test_conflict_surfaces_in_report() -> None:
    orch = _make_orchestrator(
        conflict_status=ConflictStatus.CONFLICT,
        conflict_diff="--- a\n+++ b\n",
    )
    cfg = _make_config()

    result = orch.run(cfg)

    assert result.conflicts == 1
    assert result.exit_code == 1
    # Confluence must NOT be called when conflict detected
    orch._confluence.create_page.assert_not_called()
    orch._confluence.update_page.assert_not_called()
    # Report was still written
    orch._reporter.write.assert_called_once()
    # Inspect doc_results
    conflict_results = [r for r in result.doc_results if r.status == DocStatus.CONFLICT]
    assert len(conflict_results) == 1
    assert conflict_results[0].conflict_diff == "--- a\n+++ b\n"


# ---------------------------------------------------------------------------
# Per-doc failure isolated (REQ-019)
# ---------------------------------------------------------------------------


def test_per_doc_exception_isolated() -> None:
    docs = [_make_doc("docs/bad.md"), _make_doc("docs/good.md")]
    orch = _make_orchestrator(
        documents=docs,
        confluence_create_raises=RuntimeError("network error"),
    )
    # Second doc should succeed; override side_effect after first call
    orch._confluence.create_page.side_effect = [
        RuntimeError("network error"),
        _make_page("created-456"),
    ]
    cfg = _make_config()

    result = orch.run(cfg)

    assert result.failed == 1
    assert result.synced == 1
    assert result.exit_code == 1
    # State only recorded for the successful doc
    assert orch._state.record.call_count == 1


# ---------------------------------------------------------------------------
# Deleted docs flagged (FND-003)
# ---------------------------------------------------------------------------


def test_deleted_docs_flagged_pending_review() -> None:
    deleted = [
        DeletedDocResult(
            doc_path="docs/old.md",
            confluence_page_id="del-001",
        )
    ]
    orch = _make_orchestrator(deleted=deleted)
    cfg = _make_config()

    result = orch.run(cfg)

    assert result.deleted_review == 1
    pending = [r for r in result.doc_results if r.status == DocStatus.PENDING_DELETION_REVIEW]
    assert len(pending) == 1
    assert pending[0].source_path == "docs/old.md"


# ---------------------------------------------------------------------------
# Unhandled exception returns exit_code=2 (FND-007)
# ---------------------------------------------------------------------------


def test_unhandled_exception_returns_exit_code_2() -> None:
    orch = _make_orchestrator()
    orch._collector.collect.side_effect = RuntimeError("catastrophic failure")
    cfg = _make_config()

    result = orch.run(cfg)

    assert result.exit_code == 2


# ---------------------------------------------------------------------------
# Exit code 0 when no failures or conflicts
# ---------------------------------------------------------------------------


def test_exit_code_0_on_clean_run() -> None:
    orch = _make_orchestrator()
    cfg = _make_config()

    result = orch.run(cfg)

    assert result.exit_code == 0


# ---------------------------------------------------------------------------
# Update path: existing page, no conflict
# ---------------------------------------------------------------------------


def test_update_existing_page_no_conflict() -> None:
    orch = _make_orchestrator(conflict_status=ConflictStatus.NO_CONFLICT)
    # Set up state to have a known page_id
    orch._detector.check.return_value = ConflictResult(
        doc_path="docs/readme.md",
        status=ConflictStatus.NO_CONFLICT,
        page_id="existing-123",
        page_url="https://confluence.example.com/pages/existing-123",
    )
    cfg = _make_config()

    result = orch.run(cfg)

    assert result.synced == 1
    orch._confluence.update_page.assert_called_once()
    orch._confluence.create_page.assert_not_called()
