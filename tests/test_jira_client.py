"""Tests for docs_sync.jira_client.

Covers:
- Happy path: single issue fetch, paginated multi-issue fetch
- Error paths: 401 -> JiraAuthError, 404 -> JiraNotFoundError,
  network error -> retry, max retries -> RetryExhaustedError
- ADF text extraction helper
"""

from __future__ import annotations

import re

import httpx
import pytest
from pytest_httpx import HTTPXMock

from docs_sync.config import Config, RetryConfig
from docs_sync.jira_client import (
    JiraAuthError,
    JiraClient,
    JiraIssue,
    JiraNotFoundError,
    _extract_adf_text,
)
from docs_sync.logger import SecretStr
from docs_sync.retry import RetryExhaustedError

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE = "https://jira.example.com"


def _make_config(max_attempts: int = 1) -> Config:
    cfg = Config()
    cfg.jira_base_url = _BASE
    cfg.jira_email = "user@example.com"
    cfg.jira_api_token = SecretStr("token123")
    cfg.retry = RetryConfig(max_attempts=max_attempts, max_wait_seconds=0)
    return cfg


def _raw_issue(
    key: str = "HMS-1",
    summary: str = "Test Issue",
    description: str = "A description",
    issue_type: str = "Story",
    status: str = "To Do",
    priority: str = "Medium",
    assignee: str = "Jane Doe",
    acceptance_criteria: str = "AC text",
    labels: list[str] | None = None,
) -> dict:
    return {
        "key": key,
        "fields": {
            "summary": summary,
            "description": description,
            "issuetype": {"name": issue_type},
            "status": {"name": status},
            "priority": {"name": priority},
            "assignee": {"displayName": assignee},
            "customfield_10315": acceptance_criteria,
            "labels": labels or [],
        },
    }


def _search_page(issues: list[dict], total: int, start_at: int = 0) -> dict:
    return {"issues": issues, "total": total, "startAt": start_at, "maxResults": 50}


# ---------------------------------------------------------------------------
# fetch_issue — happy path
# ---------------------------------------------------------------------------


def test_fetch_issue_returns_populated_dataclass(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/issue/HMS-1.*"),
        json=_raw_issue(),
        status_code=200,
    )
    with JiraClient(cfg) as client:
        issue = client.fetch_issue("HMS-1")

    assert isinstance(issue, JiraIssue)
    assert issue.key == "HMS-1"
    assert issue.summary == "Test Issue"
    assert issue.description == "A description"
    assert issue.issue_type == "Story"
    assert issue.status == "To Do"
    assert issue.priority == "Medium"
    assert issue.assignee == "Jane Doe"
    assert issue.acceptance_criteria == "AC text"


def test_fetch_issue_labels_populated(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/issue/HMS-2.*"),
        json=_raw_issue(key="HMS-2", labels=["backend", "docs"]),
        status_code=200,
    )
    with JiraClient(cfg) as client:
        issue = client.fetch_issue("HMS-2")

    assert issue.labels == ["backend", "docs"]


def test_fetch_issue_adf_description(httpx_mock: HTTPXMock) -> None:
    """Description as Atlassian Document Format dict is extracted to plain text."""
    cfg = _make_config()
    adf_desc = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "Hello "}]},
            {"type": "paragraph", "content": [{"type": "text", "text": "World"}]},
        ],
    }
    raw = _raw_issue(key="HMS-3")
    raw["fields"]["description"] = adf_desc
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/issue/HMS-3.*"),
        json=raw,
        status_code=200,
    )
    with JiraClient(cfg) as client:
        issue = client.fetch_issue("HMS-3")

    assert "Hello" in issue.description
    assert "World" in issue.description


def test_fetch_issue_none_fields_become_empty_strings(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    raw = {
        "key": "HMS-4",
        "fields": {
            "summary": None,
            "description": None,
            "issuetype": None,
            "status": None,
            "priority": None,
            "assignee": None,
            "customfield_10315": None,
            "labels": None,
        },
    }
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/issue/HMS-4.*"),
        json=raw,
        status_code=200,
    )
    with JiraClient(cfg) as client:
        issue = client.fetch_issue("HMS-4")

    assert issue.summary == ""
    assert issue.description == ""
    assert issue.issue_type == ""
    assert issue.labels == []


# ---------------------------------------------------------------------------
# fetch_issues — pagination
# ---------------------------------------------------------------------------


def test_fetch_issues_single_page(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/search.*"),
        json=_search_page([_raw_issue("HMS-1"), _raw_issue("HMS-2")], total=2),
        status_code=200,
    )
    with JiraClient(cfg) as client:
        issues = client.fetch_issues("HMS")

    assert len(issues) == 2
    assert issues[0].key == "HMS-1"
    assert issues[1].key == "HMS-2"


def test_fetch_issues_paginates_all_pages(httpx_mock: HTTPXMock) -> None:
    """When total > page size, client fetches subsequent pages."""
    cfg = _make_config()
    # Page 1: 2 issues, total=3
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/search.*"),
        json=_search_page([_raw_issue("HMS-1"), _raw_issue("HMS-2")], total=3, start_at=0),
        status_code=200,
    )
    # Page 2: 1 issue, total=3
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/search.*"),
        json=_search_page([_raw_issue("HMS-3")], total=3, start_at=2),
        status_code=200,
    )
    with JiraClient(cfg) as client:
        issues = client.fetch_issues("HMS")

    assert len(issues) == 3
    assert [i.key for i in issues] == ["HMS-1", "HMS-2", "HMS-3"]


def test_fetch_issues_empty_project(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/search.*"),
        json=_search_page([], total=0),
        status_code=200,
    )
    with JiraClient(cfg) as client:
        issues = client.fetch_issues("EMPTY")

    assert issues == []


# ---------------------------------------------------------------------------
# Error paths
# ---------------------------------------------------------------------------


def test_fetch_issue_401_raises_auth_error(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/issue/HMS-1.*"),
        status_code=401,
        json={"errorMessages": ["Unauthorized"]},
    )
    with JiraClient(cfg) as client:
        with pytest.raises(JiraAuthError, match="401"):
            client.fetch_issue("HMS-1")


def test_fetch_issue_404_raises_not_found(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/issue/MISSING-999.*"),
        status_code=404,
        json={"errorMessages": ["Issue does not exist"]},
    )
    with JiraClient(cfg) as client:
        with pytest.raises(JiraNotFoundError, match="404"):
            client.fetch_issue("MISSING-999")


def test_fetch_issues_401_raises_auth_error(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/search.*"),
        status_code=401,
        json={"errorMessages": ["Unauthorized"]},
    )
    with JiraClient(cfg) as client:
        with pytest.raises(JiraAuthError):
            client.fetch_issues("HMS")


def test_fetch_issues_network_error_triggers_retry(httpx_mock: HTTPXMock) -> None:
    """A transport-level error causes RetryManager to retry; second attempt succeeds."""
    cfg = _make_config(max_attempts=2)

    # First call: transport error
    httpx_mock.add_exception(httpx.ConnectError("connection refused"))
    # Second call: success
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/search.*"),
        json=_search_page([_raw_issue("HMS-1")], total=1),
        status_code=200,
    )

    with JiraClient(cfg) as client:
        issues = client.fetch_issues("HMS")

    assert len(issues) == 1


def test_fetch_issues_max_retries_raises_retry_exhausted(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config(max_attempts=2)

    httpx_mock.add_exception(httpx.ConnectError("connection refused"))
    httpx_mock.add_exception(httpx.ConnectError("connection refused"))

    with JiraClient(cfg) as client:
        with pytest.raises(RetryExhaustedError):
            client.fetch_issues("HMS")


def test_fetch_issue_500_retried_then_success(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config(max_attempts=2)

    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/issue/HMS-1.*"),
        status_code=500,
        json={"errorMessages": ["Internal Server Error"]},
    )
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/3/issue/HMS-1.*"),
        json=_raw_issue(),
        status_code=200,
    )

    with JiraClient(cfg) as client:
        issue = client.fetch_issue("HMS-1")

    assert issue.key == "HMS-1"


# ---------------------------------------------------------------------------
# ADF helper unit tests
# ---------------------------------------------------------------------------


def test_extract_adf_text_flat_paragraph() -> None:
    doc = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "Hello world"}]}
        ],
    }
    assert _extract_adf_text(doc) == "Hello world"


def test_extract_adf_text_multiple_paragraphs() -> None:
    doc = {
        "type": "doc",
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": "Line 1"}]},
            {"type": "paragraph", "content": [{"type": "text", "text": "Line 2"}]},
        ],
    }
    result = _extract_adf_text(doc)
    assert "Line 1" in result
    assert "Line 2" in result


def test_extract_adf_text_empty_doc() -> None:
    assert _extract_adf_text({"type": "doc", "content": []}) == ""


def test_extract_adf_text_nested_content() -> None:
    doc = {
        "type": "doc",
        "content": [
            {
                "type": "bulletList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": "bullet item"}],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    assert "bullet item" in _extract_adf_text(doc)
