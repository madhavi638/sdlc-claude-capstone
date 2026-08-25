"""State Manager — tracks per-document checksums and Confluence page IDs.

REQ-006: Skip documents whose content has not changed since the last sync.
REQ-007: Record Confluence page IDs so subsequent syncs update rather than create.
FND-001: Atomic state writes — accumulate in memory, write temp file, rename atomically;
         use a .state.lock marker to detect crashes and force a full re-sync on restart.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path

from docs_sync.logger import get_logger

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class StateError(Exception):
    """Raised when the state file cannot be read or written."""


# ---------------------------------------------------------------------------
# Per-document record
# ---------------------------------------------------------------------------


@dataclass
class DocState:
    """Persisted state for a single document."""

    checksum: str
    confluence_page_id: str = ""


# ---------------------------------------------------------------------------
# StateManager
# ---------------------------------------------------------------------------

_LOCK_FILENAME = ".state.lock"


class StateManager:
    """Manages a JSON state file that tracks document checksums and Confluence page IDs.

    Atomic write strategy (FND-001)
    --------------------------------
    All mutations are accumulated in an in-memory dict during a run.
    At the end of the run the caller invokes :meth:`commit_all`, which:

    1. Writes the new state to a sibling temp file.
    2. Uses :func:`os.replace` (atomic on POSIX; best-effort on Windows) to
       swap the temp file over the real state file.
    3. Removes the ``.state.lock`` marker.

    Crash recovery
    --------------
    :meth:`_create_lock` writes a ``.state.lock`` file adjacent to the state file
    before any sync begins.  On startup, if the lock file exists it means the
    previous run crashed mid-write.  :meth:`_check_lock` detects this and clears
    the in-memory state so every document is treated as new (safe re-sync).
    """

    def __init__(self, state_file_path: str | Path) -> None:
        self._path = Path(state_file_path)
        self._lock_path = self._path.parent / _LOCK_FILENAME
        self._logger = get_logger("state_manager")
        # In-memory working copy — loaded from disk (or empty)
        self._data: dict[str, DocState] = {}
        self._load()

    # ------------------------------------------------------------------
    # Public query API
    # ------------------------------------------------------------------

    def is_changed(self, doc_path: str, content: str) -> bool:
        """Return True if *content* differs from the last recorded checksum.

        A document that has never been synced is always considered changed.

        Args:
            doc_path: Stable identifier for the document (e.g. relative file path).
            content: Current document content.

        Returns:
            True if the document should be synced; False if it can be skipped.
        """
        current = _sha256(content)
        prior = self._data.get(doc_path)
        if prior is None:
            return True
        return prior.checksum != current

    def get_page_id(self, doc_path: str) -> str:
        """Return the Confluence page ID recorded for *doc_path*, or empty string."""
        rec = self._data.get(doc_path)
        return rec.confluence_page_id if rec else ""

    # ------------------------------------------------------------------
    # Public mutation API
    # ------------------------------------------------------------------

    def record(self, doc_path: str, content: str, confluence_page_id: str = "") -> None:
        """Record that *doc_path* was successfully synced with the given *content*.

        The checksum is computed here from *content*.  Call this after a
        successful Confluence write so the next run can skip unchanged docs.

        Args:
            doc_path: Stable document identifier.
            content: The document content that was synced.
            confluence_page_id: The Confluence page ID that was created/updated.
        """
        self._data[doc_path] = DocState(
            checksum=_sha256(content),
            confluence_page_id=confluence_page_id,
        )
        self._logger.debug(
            "State recorded",
            extra={"doc_path": doc_path, "page_id": confluence_page_id},
        )

    def commit_all(self) -> None:
        """Atomically persist all in-memory state to disk and remove the lock.

        Writes to a temp file then uses :func:`os.replace` to swap it over
        the real state file.  Removes the ``.state.lock`` marker on success.

        Raises:
            StateError: If the write fails.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {k: asdict(v) for k, v in self._data.items()}

        try:
            fd, tmp_path = tempfile.mkstemp(
                dir=self._path.parent, prefix=".state_tmp_", suffix=".json"
            )
            # CR-004 fix: guard raw fd so it is closed on os.fdopen failure.
            try:
                fh = os.fdopen(fd, "w", encoding="utf-8")
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            try:
                with fh:
                    json.dump(payload, fh, indent=2)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                raise
            os.replace(tmp_path, self._path)
        except OSError as exc:
            raise StateError(f"Failed to write state file {self._path}: {exc}") from exc

        # Remove lock marker — run completed cleanly
        if self._lock_path.exists():
            try:
                self._lock_path.unlink()
            except OSError:
                self._logger.warning(
                    "Could not remove state lock file",
                    extra={"path": str(self._lock_path)},
                )

        self._logger.info(
            "State committed",
            extra={"path": str(self._path), "doc_count": len(self._data)},
        )

    def create_lock(self) -> None:
        """Write the ``.state.lock`` marker before a sync run begins."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._lock_path.touch()
        except OSError as exc:
            raise StateError(f"Cannot create lock file {self._lock_path}: {exc}") from exc
        self._logger.debug("State lock created", extra={"path": str(self._lock_path)})

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _load(self) -> None:
        """Load state from disk.  Handles missing file and corruption gracefully."""
        # Crash recovery: if lock exists the previous run crashed — treat all docs as new
        if self._lock_path.exists():
            self._logger.warning(
                "State lock file found — previous run may have crashed; treating all docs as new",
                extra={"lock_path": str(self._lock_path)},
            )
            self._data = {}
            return

        if not self._path.exists():
            self._data = {}
            return

        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            self._data = {
                k: DocState(**v) for k, v in raw.items()
            }
            self._logger.debug(
                "State loaded",
                extra={"path": str(self._path), "doc_count": len(self._data)},
            )
        except (json.JSONDecodeError, TypeError, KeyError) as exc:
            self._logger.warning(
                "State file corrupted — treating all docs as new",
                extra={"path": str(self._path), "error": str(exc)},
            )
            self._data = {}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _sha256(text: str) -> str:
    """Return the hex-encoded SHA-256 digest of *text* (UTF-8 encoded)."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
