"""Conflict Detector — detects divergence between Confluence page content and last-synced state.

REQ-008: Detect when a Confluence page has been edited directly since the last sync.
FND-003: Detect documents deleted from the repository so they can be flagged for review
         rather than silently removed from Confluence.

Never auto-resolves conflicts — returns results for the Sync Orchestrator to decide.
"""

from __future__ import annotations

import difflib
import hashlib
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from docs_sync.logger import get_logger

if TYPE_CHECKING:
    from docs_sync.confluence_client import ConfluenceClient
    from docs_sync.state import StateManager

# ---------------------------------------------------------------------------
# Enums and result dataclasses
# ---------------------------------------------------------------------------


class ConflictStatus(StrEnum):
    NO_CONFLICT = "no_conflict"
    CONFLICT = "conflict"
    NEW_PAGE = "new_page"


@dataclass
class ConflictResult:
    """Result of a conflict check for a single document."""

    doc_path: str
    status: ConflictStatus
    page_id: str = ""
    page_url: str = ""
    diff: str = ""


@dataclass
class DeletedDocResult:
    """Describes a document present in state but absent from the collected set."""

    doc_path: str
    confluence_page_id: str
    suggested_status: str = "pending-deletion-review"  # FND-003


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------


class ConflictDetector:
    """Detects divergence between live Confluence content and the last-synced state.

    Design
    ------
    * :meth:`check` fetches the current Confluence page body via
      :class:`~docs_sync.confluence_client.ConfluenceClient` and compares it
      against the body stored in :class:`~docs_sync.state.StateManager`.
    * If the stored checksum matches the current page content → ``NO_CONFLICT``.
    * If the page has been edited directly in Confluence → ``CONFLICT`` (with diff).
    * If no page ID is recorded in state (never synced) → ``NEW_PAGE``.
    * Confluence fetch failures are caught and returned as ``NEW_PAGE`` so the
      orchestrator can decide whether to create or skip.

    Deletion detection (FND-003)
    ----------------------------
    :meth:`find_deleted` compares the set of collected doc paths against state keys
    and returns :class:`DeletedDocResult` for every path that is in state but absent
    from the current collection.
    """

    def __init__(
        self,
        confluence_client: ConfluenceClient,
        state_manager: StateManager,
        confluence_base_url: str = "",
    ) -> None:
        self._confluence = confluence_client
        self._state = state_manager
        self._base_url = confluence_base_url.rstrip("/")
        self._logger = get_logger("conflict_detector")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def check(self, doc_path: str, rendered_content: str) -> ConflictResult:
        """Check whether the Confluence page for *doc_path* has diverged from state.

        Args:
            doc_path: Stable document identifier (used to look up state).
            rendered_content: The freshly rendered content that would be synced.
                Used only to build the diff — the comparison is between the
                *stored* post-sync content (via its checksum) and the *live*
                Confluence page body.

        Returns:
            :class:`ConflictResult` with status, page ID, page URL, and diff.
        """
        page_id = self._state.get_page_id(doc_path)

        if not page_id:
            self._logger.debug(
                "No page ID in state — treating as new page",
                extra={"doc_path": doc_path},
            )
            return ConflictResult(
                doc_path=doc_path,
                status=ConflictStatus.NEW_PAGE,
            )

        # Fetch live page content
        try:
            page = self._confluence.get_page_content(page_id)
        except Exception as exc:
            self._logger.warning(
                "Could not fetch Confluence page — treating as new page",
                extra={"doc_path": doc_path, "page_id": page_id, "error": str(exc)},
            )
            return ConflictResult(
                doc_path=doc_path,
                status=ConflictStatus.NEW_PAGE,
                page_id=page_id,
            )

        live_body = page.body
        live_checksum = _sha256(live_body)

        # The stored checksum is the checksum of the content *we last wrote*.
        # We need to compare the live Confluence body against what we stored.
        # StateManager stores the checksum of the rendered content we synced.
        # So we compute the checksum of rendered_content (last sync) to compare.
        # However, for divergence detection we compare:
        #   stored checksum (of last-synced rendered content) vs checksum of live body.
        # We retrieve this via is_changed: if state says "not changed" for the
        # live body's checksum then Confluence content matches what we last wrote.
        #
        # Approach: store the checksum of the rendered content.  If the live body
        # has a different checksum than what is stored — divergence occurred.
        stored_checksum = self._state._data.get(doc_path)  # noqa: SLF001
        if stored_checksum is None:
            return ConflictResult(
                doc_path=doc_path,
                status=ConflictStatus.NEW_PAGE,
                page_id=page_id,
                page_url=self._page_url(page_id),
            )

        if live_checksum == stored_checksum.checksum:
            self._logger.debug(
                "No conflict detected",
                extra={"doc_path": doc_path, "page_id": page_id},
            )
            return ConflictResult(
                doc_path=doc_path,
                status=ConflictStatus.NO_CONFLICT,
                page_id=page_id,
                page_url=self._page_url(page_id),
            )

        # Confluence body differs from what we last wrote → conflict
        diff = self._build_diff(
            a=rendered_content,
            b=live_body,
            fromfile=f"last-synced:{doc_path}",
            tofile=f"confluence:{page_id}",
        )
        self._logger.warning(
            "Conflict detected — Confluence page modified since last sync",
            extra={"doc_path": doc_path, "page_id": page_id},
        )
        return ConflictResult(
            doc_path=doc_path,
            status=ConflictStatus.CONFLICT,
            page_id=page_id,
            page_url=self._page_url(page_id),
            diff=diff,
        )

    def find_deleted(self, collected_paths: set[str]) -> list[DeletedDocResult]:
        """Return documents that are in state but absent from *collected_paths*.

        These represent files deleted from the repository.  Per FND-003, they
        are flagged with ``status='pending-deletion-review'`` rather than
        auto-deleted from Confluence.

        Args:
            collected_paths: Set of doc_path values returned by the current
                collection run.

        Returns:
            List of :class:`DeletedDocResult` for each missing path.
        """
        deleted: list[DeletedDocResult] = []
        for doc_path, doc_state in self._state._data.items():  # noqa: SLF001
            if doc_path not in collected_paths:
                deleted.append(
                    DeletedDocResult(
                        doc_path=doc_path,
                        confluence_page_id=doc_state.confluence_page_id,
                    )
                )
                self._logger.info(
                    "Deleted document detected",
                    extra={"doc_path": doc_path, "page_id": doc_state.confluence_page_id},
                )
        return deleted

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _page_url(self, page_id: str) -> str:
        if not self._base_url or not page_id:
            return ""
        return f"{self._base_url}/pages/{page_id}"

    @staticmethod
    def _build_diff(a: str, b: str, fromfile: str, tofile: str) -> str:
        """Return a unified diff string comparing *a* and *b*."""
        a_lines = a.splitlines(keepends=True)
        b_lines = b.splitlines(keepends=True)
        diff_lines = list(
            difflib.unified_diff(a_lines, b_lines, fromfile=fromfile, tofile=tofile)
        )
        return "".join(diff_lines)


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
