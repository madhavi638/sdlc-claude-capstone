"""Sync Orchestrator — coordinates all pipeline components for a single sync run.

REQ-019: Per-document exception isolation — one failing doc must not abort the run.
FND-003: Deleted-document detection and pending-deletion-review flagging.
FND-007: Top-level exception handler; exit codes 0=success, 1=failures/conflicts,
         2=unhandled exception.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from docs_sync.conflict_detector import ConflictDetector, ConflictStatus
from docs_sync.logger import get_logger
from docs_sync.reporter import DocStatus, DocumentResult, ReportGenerator
from docs_sync.secret_scanner import SecretScanner

if TYPE_CHECKING:
    from docs_sync.collector import DocumentCollector
    from docs_sync.config import Config
    from docs_sync.confluence_client import ConfluenceClient
    from docs_sync.models import Document
    from docs_sync.state import StateManager

# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------


@dataclass
class RunResult:
    """Aggregate outcome of a sync run."""

    total: int = 0
    synced: int = 0
    skipped: int = 0
    failed: int = 0
    conflicts: int = 0
    deleted_review: int = 0
    exit_code: int = 0
    doc_results: list[DocumentResult] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------


class SyncOrchestrator:
    """Coordinates all pipeline components to perform a complete documentation sync.

    Processing loop (per document):
      1. SecretScanner — block if secrets detected
      2. StateManager.is_changed() — skip if unchanged
      3. ConflictDetector.check() — surface conflicts (still write if no conflict)
      4. ConfluenceClient.create_page / update_page — write to Confluence
      5. StateManager.record() — record success

    Post-loop (atomic):
      * StateManager.commit_all()
      * ConflictDetector.find_deleted() — flag deleted docs (FND-003)
      * ReportGenerator.write()

    Exit codes (FND-007):
      0 — all documents synced successfully
      1 — one or more failures or conflicts
      2 — unhandled exception in the top-level handler
    """

    def __init__(
        self,
        collector: DocumentCollector,
        state_manager: StateManager,
        confluence_client: ConfluenceClient,
        conflict_detector: ConflictDetector,
        secret_scanner: SecretScanner | None = None,
        report_generator: ReportGenerator | None = None,
    ) -> None:
        self._collector = collector
        self._state = state_manager
        self._confluence = confluence_client
        self._detector = conflict_detector
        self._scanner = secret_scanner or SecretScanner()
        self._reporter = report_generator or ReportGenerator()
        self._logger = get_logger("orchestrator")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def run(self, config: Config) -> RunResult:
        """Execute the full sync pipeline for *config*.

        Args:
            config: Fully resolved :class:`~docs_sync.config.Config`.

        Returns:
            :class:`RunResult` with aggregate counts and exit code.
        """
        try:
            return self._run_pipeline(config)
        except Exception as exc:  # noqa: BLE001
            self._logger.error(
                "Unhandled exception in sync orchestrator",
                extra={"error": str(exc)},
                exc_info=True,
            )
            return RunResult(exit_code=2)

    # ------------------------------------------------------------------
    # Private: pipeline
    # ------------------------------------------------------------------

    def _run_pipeline(self, config: Config) -> RunResult:
        result = RunResult()
        doc_results: list[DocumentResult] = []

        # Collect all documents
        documents: list[Document] = self._collector.collect(config)
        result.total = len(documents)
        collected_paths: set[str] = {doc.path for doc in documents}

        self._logger.info(
            "Sync started",
            extra={"total_docs": result.total, "dry_run": config.dry_run},
        )

        # Write lock before processing (FND-001)
        self._state.create_lock()

        # --- Per-document processing loop ---
        for doc in documents:
            doc_result = self._process_document(doc, config)
            doc_results.append(doc_result)
            if doc_result.status == DocStatus.SYNCED:
                result.synced += 1
            elif doc_result.status == DocStatus.SKIPPED:
                result.skipped += 1
            elif doc_result.status == DocStatus.FAILED:
                result.failed += 1
            elif doc_result.status == DocStatus.CONFLICT:
                result.conflicts += 1

        # --- Atomic state commit ---
        if not config.dry_run:
            self._state.commit_all()
        else:
            self._logger.info("[dry-run] Skipping state commit")

        # --- Deleted document detection (FND-003) ---
        deleted = self._detector.find_deleted(collected_paths)
        for del_doc in deleted:
            result.deleted_review += 1
            doc_results.append(
                DocumentResult(
                    source_path=del_doc.doc_path,
                    status=DocStatus.PENDING_DELETION_REVIEW,
                    confluence_url=self._page_url(config, del_doc.confluence_page_id),
                )
            )

        result.doc_results = doc_results

        # --- Report generation ---
        reports_dir = Path(config.reports_dir)
        self._reporter.write(doc_results, output_dir=reports_dir)

        # --- Determine exit code ---
        if result.failed > 0 or result.conflicts > 0:
            result.exit_code = 1
        else:
            result.exit_code = 0

        self._logger.info(
            "Sync completed",
            extra={
                "total": result.total,
                "synced": result.synced,
                "skipped": result.skipped,
                "failed": result.failed,
                "conflicts": result.conflicts,
                "deleted_review": result.deleted_review,
                "exit_code": result.exit_code,
            },
        )
        return result

    # ------------------------------------------------------------------
    # Private: per-document processing (REQ-019 isolation)
    # ------------------------------------------------------------------

    def _process_document(self, doc: Document, config: Config) -> DocumentResult:
        """Process a single document, isolating any exception so the run continues."""
        try:
            return self._sync_document(doc, config)
        except Exception as exc:  # noqa: BLE001
            self._logger.error(
                "Per-document exception — isolated, run continues",
                extra={"doc_path": doc.path, "error": str(exc)},
                exc_info=True,
            )
            return DocumentResult(
                source_path=doc.path,
                status=DocStatus.FAILED,
                error_message=str(exc),
            )

    def _sync_document(self, doc: Document, config: Config) -> DocumentResult:
        """Core sync logic for one document.  May raise; caller handles isolation."""

        # Step 1: Secret scan — block if violations found (REQ-015)
        violations = self._scanner.scan(doc.content, source_path=doc.path)
        if violations:
            names = ", ".join(v.pattern_name for v in violations[:3])
            msg = f"Secret scan blocked: {names} (and {len(violations) - 3} more)" \
                if len(violations) > 3 else f"Secret scan blocked: {names}"
            self._logger.warning(
                "Document blocked by secret scanner",
                extra={"doc_path": doc.path, "violation_count": len(violations)},
            )
            return DocumentResult(
                source_path=doc.path,
                status=DocStatus.FAILED,
                error_message=msg,
            )

        # Step 2: Skip unchanged documents (REQ-006)
        if not config.force and not self._state.is_changed(doc.path, doc.content):
            self._logger.debug(
                "Document unchanged — skipping",
                extra={"doc_path": doc.path},
            )
            return DocumentResult(source_path=doc.path, status=DocStatus.SKIPPED)

        # Step 3: Conflict detection (REQ-008)
        conflict_result = self._detector.check(doc.path, doc.content)

        if conflict_result.status == ConflictStatus.CONFLICT:
            self._logger.warning(
                "Conflict detected — document not written",
                extra={"doc_path": doc.path, "page_id": conflict_result.page_id},
            )
            return DocumentResult(
                source_path=doc.path,
                status=DocStatus.CONFLICT,
                confluence_url=conflict_result.page_url,
                conflict_diff=conflict_result.diff,
            )

        # Step 4: Write to Confluence (dry_run skips all writes) (REQ-013, REQ-019)
        title = Path(doc.path).stem
        page_id = conflict_result.page_id

        if page_id and conflict_result.status == ConflictStatus.NO_CONFLICT:
            # Update existing page
            existing_page = self._confluence.get_page_content(page_id)
            page = self._confluence.update_page(
                page_id=page_id,
                title=title,
                body=doc.content,
                version=existing_page.version,
            )
        else:
            # Create new page
            space_key = (
                config.space_override
                or config.confluence.default_space_key
            )
            parent_id = config.confluence.default_parent_page_id or None
            page = self._confluence.create_page(
                title=title,
                body=doc.content,
                space_key=space_key,
                parent_page_id=parent_id,
            )

        page_url = self._page_url(config, page.page_id)

        # Step 5: Record state (skipped in dry_run since no real page was written)
        if not config.dry_run:
            self._state.record(doc.path, doc.content, page.page_id)

        return DocumentResult(
            source_path=doc.path,
            status=DocStatus.SYNCED,
            confluence_url=page_url,
        )

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _page_url(self, config: Config, page_id: str) -> str:
        if not page_id:
            return ""
        base = config.confluence_base_url.rstrip("/")
        return f"{base}/pages/{page_id}" if base else ""


# ---------------------------------------------------------------------------
# Top-level entry point helper (FND-007)
# ---------------------------------------------------------------------------


def run_sync(config: Config, orchestrator: SyncOrchestrator) -> int:
    """Run the sync and return the exit code.

    Wraps :meth:`SyncOrchestrator.run` so the CLI can call ``sys.exit(run_sync(...))``.
    Any unhandled exception that escapes the orchestrator is caught here and returns 2.

    Args:
        config: Resolved configuration.
        orchestrator: Configured :class:`SyncOrchestrator` instance.

    Returns:
        Integer exit code (0, 1, or 2).
    """
    logger = get_logger("orchestrator.entry")
    try:
        result = orchestrator.run(config)
        return result.exit_code
    except Exception as exc:  # noqa: BLE001
        logger.error("Fatal error in run_sync", extra={"error": str(exc)}, exc_info=True)
        return 2


def main(config: Config, orchestrator: SyncOrchestrator) -> None:
    """CLI-style entry point: run the sync and call ``sys.exit`` with the result code."""
    sys.exit(run_sync(config, orchestrator))
