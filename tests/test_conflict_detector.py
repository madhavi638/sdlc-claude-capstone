"""Tests for docs_sync.conflict_detector.

Covers:
- NO_CONFLICT when live Confluence body checksum matches stored checksum
- NEW_PAGE when no page ID in state
- NEW_PAGE when page ID stored but Confluence fetch fails
- CONFLICT when live body differs from stored checksum (diff returned)
- find_deleted: paths in state but absent from collection
- find_deleted: empty when all paths present
- page URL constructed correctly
- diff string content is non-empty on conflict
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from docs_sync.conflict_detector import (
    ConflictDetector,
    ConflictStatus,
    DeletedDocResult,
)
from docs_sync.confluence_client import ConfluenceNotFoundError, ConfluencePage
from docs_sync.state import StateManager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_state(tmp_path: Path) -> StateManager:
    return StateManager(tmp_path / "state" / "sync.state.json")


def _mock_confluence(body: str = "<p>synced content</p>", page_id: str = "42") -> MagicMock:
    """Return a mock ConfluenceClient whose get_page_content returns a fixed body."""
    client = MagicMock()
    client.get_page_content.return_value = ConfluencePage(
        page_id=page_id,
        title="My Page",
        space_key="DOCS",
        version=1,
        body=body,
    )
    return client


# ---------------------------------------------------------------------------
# NEW_PAGE — no page ID in state
# ---------------------------------------------------------------------------


def test_new_page_when_no_page_id_in_state(tmp_path: Path) -> None:
    state = _make_state(tmp_path)
    client = _mock_confluence()
    detector = ConflictDetector(client, state, confluence_base_url="https://wiki.example.com")

    result = detector.check("docs/readme.md", "rendered content")

    assert result.status == ConflictStatus.NEW_PAGE
    assert result.page_id == ""
    assert result.diff == ""
    # No Confluence call needed for a new page
    client.get_page_content.assert_not_called()


# ---------------------------------------------------------------------------
# NEW_PAGE — page ID stored but Confluence fetch fails
# ---------------------------------------------------------------------------


def test_new_page_when_confluence_fetch_fails(tmp_path: Path) -> None:
    state = _make_state(tmp_path)
    state.record("docs/readme.md", "old content", confluence_page_id="99")

    client = MagicMock()
    client.get_page_content.side_effect = ConfluenceNotFoundError("404")
    detector = ConflictDetector(client, state)

    result = detector.check("docs/readme.md", "rendered content")

    assert result.status == ConflictStatus.NEW_PAGE
    assert result.page_id == "99"


def test_new_page_on_any_confluence_exception(tmp_path: Path) -> None:
    state = _make_state(tmp_path)
    state.record("docs/readme.md", "old content", confluence_page_id="10")

    client = MagicMock()
    client.get_page_content.side_effect = RuntimeError("unexpected")
    detector = ConflictDetector(client, state)

    result = detector.check("docs/readme.md", "rendered content")

    assert result.status == ConflictStatus.NEW_PAGE


# ---------------------------------------------------------------------------
# NO_CONFLICT — checksums match
# ---------------------------------------------------------------------------


def test_no_conflict_when_checksums_match(tmp_path: Path) -> None:
    body = "<p>synced content</p>"
    state = _make_state(tmp_path)
    # Record the body itself as the synced content (checksum of body == checksum stored)
    state.record("docs/readme.md", body, confluence_page_id="42")

    client = _mock_confluence(body=body, page_id="42")
    detector = ConflictDetector(client, state, confluence_base_url="https://wiki.example.com")

    result = detector.check("docs/readme.md", body)

    assert result.status == ConflictStatus.NO_CONFLICT
    assert result.page_id == "42"
    assert result.diff == ""


def test_no_conflict_page_url_constructed(tmp_path: Path) -> None:
    body = "<p>content</p>"
    state = _make_state(tmp_path)
    state.record("docs/readme.md", body, confluence_page_id="55")

    client = _mock_confluence(body=body, page_id="55")
    detector = ConflictDetector(client, state, confluence_base_url="https://wiki.example.com")

    result = detector.check("docs/readme.md", body)

    assert result.page_url == "https://wiki.example.com/pages/55"


def test_no_conflict_trailing_slash_stripped_from_base_url(tmp_path: Path) -> None:
    body = "<p>content</p>"
    state = _make_state(tmp_path)
    state.record("docs/readme.md", body, confluence_page_id="7")

    client = _mock_confluence(body=body, page_id="7")
    detector = ConflictDetector(client, state, confluence_base_url="https://wiki.example.com/")

    result = detector.check("docs/readme.md", body)

    assert result.page_url == "https://wiki.example.com/pages/7"


# ---------------------------------------------------------------------------
# CONFLICT — live body differs from stored checksum
# ---------------------------------------------------------------------------


def test_conflict_when_live_body_differs(tmp_path: Path) -> None:
    synced_body = "<p>original content</p>"
    live_body = "<p>someone edited this in Confluence</p>"

    state = _make_state(tmp_path)
    # Store checksum of synced_body
    state.record("docs/readme.md", synced_body, confluence_page_id="42")

    # Confluence now returns a different body
    client = _mock_confluence(body=live_body, page_id="42")
    detector = ConflictDetector(client, state, confluence_base_url="https://wiki.example.com")

    result = detector.check("docs/readme.md", synced_body)

    assert result.status == ConflictStatus.CONFLICT
    assert result.page_id == "42"
    assert result.page_url == "https://wiki.example.com/pages/42"


def test_conflict_diff_is_non_empty(tmp_path: Path) -> None:
    synced_body = "<p>original content</p>"
    live_body = "<p>edited content</p>"

    state = _make_state(tmp_path)
    state.record("docs/readme.md", synced_body, confluence_page_id="42")

    client = _mock_confluence(body=live_body, page_id="42")
    detector = ConflictDetector(client, state)

    result = detector.check("docs/readme.md", synced_body)

    assert result.status == ConflictStatus.CONFLICT
    assert len(result.diff) > 0
    assert "---" in result.diff or "+++" in result.diff


def test_conflict_diff_contains_changed_text(tmp_path: Path) -> None:
    synced_body = "line one\noriginal line\nline three"
    live_body = "line one\nmodified line\nline three"

    state = _make_state(tmp_path)
    state.record("docs/page.md", synced_body, confluence_page_id="10")

    client = _mock_confluence(body=live_body, page_id="10")
    detector = ConflictDetector(client, state)

    result = detector.check("docs/page.md", synced_body)

    assert "original line" in result.diff or "modified line" in result.diff


def test_conflict_rendered_content_used_as_diff_from_side(tmp_path: Path) -> None:
    """The 'from' side of the diff should reflect rendered_content, not stored body."""
    synced_body = "<p>v1</p>"
    live_body = "<p>v2 edited in Confluence</p>"
    new_rendered = "<p>v3 new rendered content</p>"

    state = _make_state(tmp_path)
    state.record("docs/x.md", synced_body, confluence_page_id="5")

    client = _mock_confluence(body=live_body, page_id="5")
    detector = ConflictDetector(client, state)

    result = detector.check("docs/x.md", new_rendered)

    # Status is CONFLICT because live_body checksum != stored checksum (of synced_body)
    assert result.status == ConflictStatus.CONFLICT
    # Diff uses new_rendered as "from" side
    assert "v3" in result.diff


# ---------------------------------------------------------------------------
# find_deleted — FND-003
# ---------------------------------------------------------------------------


def test_find_deleted_returns_missing_paths(tmp_path: Path) -> None:
    state = _make_state(tmp_path)
    state.record("docs/a.md", "content a", confluence_page_id="PA")
    state.record("docs/b.md", "content b", confluence_page_id="PB")
    state.record("docs/c.md", "content c", confluence_page_id="PC")

    client = MagicMock()
    detector = ConflictDetector(client, state)

    # Only "docs/a.md" and "docs/b.md" were collected; "docs/c.md" was deleted
    deleted = detector.find_deleted(collected_paths={"docs/a.md", "docs/b.md"})

    assert len(deleted) == 1
    assert deleted[0].doc_path == "docs/c.md"
    assert deleted[0].confluence_page_id == "PC"
    assert deleted[0].suggested_status == "pending-deletion-review"


def test_find_deleted_empty_when_all_paths_present(tmp_path: Path) -> None:
    state = _make_state(tmp_path)
    state.record("docs/a.md", "content a", confluence_page_id="PA")

    client = MagicMock()
    detector = ConflictDetector(client, state)

    deleted = detector.find_deleted({"docs/a.md"})

    assert deleted == []


def test_find_deleted_returns_all_when_collection_empty(tmp_path: Path) -> None:
    state = _make_state(tmp_path)
    state.record("docs/a.md", "content a", confluence_page_id="PA")
    state.record("docs/b.md", "content b", confluence_page_id="PB")

    client = MagicMock()
    detector = ConflictDetector(client, state)

    deleted = detector.find_deleted(set())

    assert len(deleted) == 2
    paths = {d.doc_path for d in deleted}
    assert paths == {"docs/a.md", "docs/b.md"}


def test_find_deleted_empty_state_returns_empty(tmp_path: Path) -> None:
    state = _make_state(tmp_path)

    client = MagicMock()
    detector = ConflictDetector(client, state)

    deleted = detector.find_deleted({"docs/a.md"})

    assert deleted == []


def test_find_deleted_suggested_status_is_pending_deletion_review(tmp_path: Path) -> None:
    state = _make_state(tmp_path)
    state.record("docs/gone.md", "body", confluence_page_id="X")

    client = MagicMock()
    detector = ConflictDetector(client, state)

    deleted = detector.find_deleted(set())

    assert deleted[0].suggested_status == "pending-deletion-review"


# ---------------------------------------------------------------------------
# DeletedDocResult dataclass
# ---------------------------------------------------------------------------


def test_deleted_doc_result_fields() -> None:
    r = DeletedDocResult(doc_path="docs/x.md", confluence_page_id="P1")
    assert r.doc_path == "docs/x.md"
    assert r.confluence_page_id == "P1"
    assert r.suggested_status == "pending-deletion-review"
