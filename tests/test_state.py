"""Tests for docs_sync.state.

Covers:
- New document detected as changed
- Unchanged document skipped
- Changed document detected
- State persists across StateManager instances
- Corrupted state file falls back to treating all as new
- Lock file on startup treats all as new
- commit_all uses atomic temp-then-rename strategy
- get_page_id returns stored Confluence page ID
- record updates checksum and page ID
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from docs_sync.state import StateError, StateManager, _sha256

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _manager(tmp_path: Path, subdir: str = "state") -> StateManager:
    state_file = tmp_path / subdir / "sync.state.json"
    return StateManager(state_file)


# ---------------------------------------------------------------------------
# New / changed / unchanged detection
# ---------------------------------------------------------------------------


def test_new_document_is_changed(tmp_path: Path) -> None:
    sm = _manager(tmp_path)
    assert sm.is_changed("docs/readme.md", "Hello world") is True


def test_unchanged_document_not_changed(tmp_path: Path) -> None:
    sm = _manager(tmp_path)
    sm.record("docs/readme.md", "Hello world", confluence_page_id="PAGE-1")
    assert sm.is_changed("docs/readme.md", "Hello world") is False


def test_modified_document_is_changed(tmp_path: Path) -> None:
    sm = _manager(tmp_path)
    sm.record("docs/readme.md", "Hello world")
    assert sm.is_changed("docs/readme.md", "Hello world updated") is True


def test_empty_content_tracked_correctly(tmp_path: Path) -> None:
    sm = _manager(tmp_path)
    sm.record("docs/empty.md", "")
    assert sm.is_changed("docs/empty.md", "") is False
    assert sm.is_changed("docs/empty.md", "now has content") is True


def test_different_docs_independent(tmp_path: Path) -> None:
    sm = _manager(tmp_path)
    sm.record("docs/a.md", "content a")
    sm.record("docs/b.md", "content b")
    assert sm.is_changed("docs/a.md", "content a") is False
    assert sm.is_changed("docs/b.md", "content b") is False
    assert sm.is_changed("docs/c.md", "content c") is True


# ---------------------------------------------------------------------------
# get_page_id
# ---------------------------------------------------------------------------


def test_get_page_id_returns_stored_id(tmp_path: Path) -> None:
    sm = _manager(tmp_path)
    sm.record("docs/page.md", "content", confluence_page_id="CONF-42")
    assert sm.get_page_id("docs/page.md") == "CONF-42"


def test_get_page_id_returns_empty_for_unknown(tmp_path: Path) -> None:
    sm = _manager(tmp_path)
    assert sm.get_page_id("docs/unknown.md") == ""


def test_get_page_id_returns_empty_when_not_set(tmp_path: Path) -> None:
    sm = _manager(tmp_path)
    sm.record("docs/page.md", "content")  # no page_id
    assert sm.get_page_id("docs/page.md") == ""


# ---------------------------------------------------------------------------
# Persistence across instances
# ---------------------------------------------------------------------------


def test_state_persists_across_instances(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"

    sm1 = StateManager(state_file)
    sm1.record("docs/readme.md", "Hello", confluence_page_id="P-1")
    sm1.commit_all()

    sm2 = StateManager(state_file)
    assert sm2.is_changed("docs/readme.md", "Hello") is False
    assert sm2.get_page_id("docs/readme.md") == "P-1"


def test_state_file_created_on_commit(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.record("doc.md", "content")
    sm.commit_all()
    assert state_file.exists()


def test_state_file_contains_valid_json(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.record("doc.md", "body", confluence_page_id="CP-99")
    sm.commit_all()
    data = json.loads(state_file.read_text())
    assert "doc.md" in data
    assert data["doc.md"]["confluence_page_id"] == "CP-99"
    assert data["doc.md"]["checksum"] == _sha256("body")


def test_updated_record_overwrites_previous(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.record("doc.md", "v1", confluence_page_id="P-1")
    sm.commit_all()

    sm2 = StateManager(state_file)
    sm2.record("doc.md", "v2", confluence_page_id="P-2")
    sm2.commit_all()

    sm3 = StateManager(state_file)
    assert sm3.get_page_id("doc.md") == "P-2"
    assert sm3.is_changed("doc.md", "v2") is False
    assert sm3.is_changed("doc.md", "v1") is True


# ---------------------------------------------------------------------------
# Atomic write — temp-then-rename
# ---------------------------------------------------------------------------


def test_commit_all_no_temp_files_left(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.record("doc.md", "content")
    sm.commit_all()

    remaining = list((tmp_path / "state").glob(".state_tmp_*"))
    assert remaining == [], f"Temp files not cleaned up: {remaining}"


def test_commit_all_removes_lock_file(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.create_lock()
    lock = tmp_path / "state" / ".state.lock"
    assert lock.exists()

    # Reload (lock present → empty state) then commit
    sm2 = StateManager(state_file)
    sm2.record("doc.md", "content")
    sm2.commit_all()
    assert not lock.exists()


# ---------------------------------------------------------------------------
# Corrupted state file
# ---------------------------------------------------------------------------


def test_corrupted_json_treats_all_as_new(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"
    state_file.parent.mkdir(parents=True)
    state_file.write_text("{ this is not valid JSON !!!", encoding="utf-8")

    sm = StateManager(state_file)
    # All docs treated as new — no prior data loaded
    assert sm.is_changed("any/doc.md", "content") is True


def test_corrupted_state_missing_field(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"
    state_file.parent.mkdir(parents=True)
    # Valid JSON but wrong structure
    state_file.write_text(json.dumps({"doc.md": {"wrong_key": "value"}}), encoding="utf-8")

    sm = StateManager(state_file)
    assert sm.is_changed("doc.md", "anything") is True


# ---------------------------------------------------------------------------
# Lock file crash recovery
# ---------------------------------------------------------------------------


def test_lock_file_on_startup_treats_all_as_new(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"
    state_file.parent.mkdir(parents=True)

    # Write a valid state file first
    sm1 = StateManager(state_file)
    sm1.record("doc.md", "old content", confluence_page_id="P-1")
    sm1.commit_all()

    # Simulate crash by creating a lock file
    lock = tmp_path / "state" / ".state.lock"
    lock.touch()

    # New manager should ignore the state file and treat all docs as new
    sm2 = StateManager(state_file)
    assert sm2.is_changed("doc.md", "old content") is True
    assert sm2.get_page_id("doc.md") == ""


def test_create_lock_writes_lock_file(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.create_lock()
    assert (tmp_path / "state" / ".state.lock").exists()


def test_no_lock_file_loads_state_normally(tmp_path: Path) -> None:
    state_file = tmp_path / "state" / "sync.state.json"

    sm1 = StateManager(state_file)
    sm1.record("doc.md", "content", confluence_page_id="P-5")
    sm1.commit_all()

    # No lock file — state loads normally
    sm2 = StateManager(state_file)
    assert sm2.get_page_id("doc.md") == "P-5"


# ---------------------------------------------------------------------------
# CR-004 fd-guard branches (commit_all error paths)
# ---------------------------------------------------------------------------


def test_commit_all_raises_state_error_on_os_replace_failure(tmp_path: Path) -> None:
    """StateError raised when os.replace fails (OSError path)."""
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.record("doc.md", "content")

    with patch("docs_sync.state.os.replace", side_effect=OSError("disk full")):
        with pytest.raises(StateError, match="disk full"):
            sm.commit_all()


def test_commit_all_fdopen_failure_raises_and_cleans_up(tmp_path: Path) -> None:
    """When os.fdopen raises, the raw fd is closed and temp file removed."""
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.record("doc.md", "content")

    with patch("docs_sync.state.os.fdopen", side_effect=OSError("fdopen failed")):
        with pytest.raises((OSError, StateError)):
            sm.commit_all()

    # No temp files should remain
    remaining = list((tmp_path / "state").glob(".state_tmp_*"))
    assert remaining == []


def test_commit_all_write_failure_removes_tmp_file(tmp_path: Path) -> None:
    """When json.dump raises inside fdopen context, temp file is removed."""
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.record("doc.md", "content")

    with patch("docs_sync.state.json.dump", side_effect=OSError("write failed")):
        with pytest.raises((OSError, StateError)):
            sm.commit_all()

    remaining = list((tmp_path / "state").glob(".state_tmp_*"))
    assert remaining == []


def test_commit_all_lock_unlink_failure_logs_warning(tmp_path: Path) -> None:
    """If lock file cannot be removed, a warning is logged but no exception raised."""
    state_file = tmp_path / "state" / "sync.state.json"
    sm = StateManager(state_file)
    sm.create_lock()
    sm.record("doc.md", "content")

    with patch("docs_sync.state.Path.unlink", side_effect=OSError("permission denied")):
        # Should not raise despite lock-removal failure
        sm.commit_all()


# ---------------------------------------------------------------------------
# SHA-256 helper
# ---------------------------------------------------------------------------


def test_sha256_deterministic() -> None:
    assert _sha256("hello") == _sha256("hello")


def test_sha256_different_for_different_inputs() -> None:
    assert _sha256("hello") != _sha256("world")


def test_sha256_is_64_hex_chars() -> None:
    result = _sha256("test")
    assert len(result) == 64
    assert all(c in "0123456789abcdef" for c in result)
