"""Tests for docs_sync.confluence_client.

Covers:
- Happy path: get_page_by_title, get_page_content, create_page, update_page
- Dry-run: create_page and update_page skip API calls
- Error paths: 401 -> ConfluenceAuthError, 404 -> ConfluenceNotFoundError,
  409 -> ConfluenceConflictError, network error -> retry,
  max retries exhausted -> RetryExhaustedError
"""

from __future__ import annotations

import re

import httpx
import pytest
from pytest_httpx import HTTPXMock

from docs_sync.config import Config, ConfluenceConfig, RetryConfig
from docs_sync.confluence_client import (
    ConfluenceAuthError,
    ConfluenceClient,
    ConfluenceConflictError,
    ConfluenceNotFoundError,
    ConfluencePage,
)
from docs_sync.logger import SecretStr
from docs_sync.retry import RetryExhaustedError

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_BASE = "https://wiki.example.com"


def _make_config(dry_run: bool = False, max_attempts: int = 1) -> Config:
    cfg = Config()
    cfg.confluence_base_url = _BASE
    cfg.confluence_email = "user@example.com"
    cfg.confluence_api_token = SecretStr("token456")
    cfg.dry_run = dry_run
    cfg.retry = RetryConfig(max_attempts=max_attempts, max_wait_seconds=0)
    cfg.confluence = ConfluenceConfig(
        default_space_key="DOCS",
        default_parent_page_id="",
    )
    return cfg


def _raw_page(
    page_id: str = "12345",
    title: str = "My Page",
    space_key: str = "DOCS",
    version: int = 3,
    body: str = "<p>content</p>",
) -> dict:
    return {
        "id": page_id,
        "title": title,
        "space": {"key": space_key},
        "version": {"number": version},
        "body": {"storage": {"value": body, "representation": "storage"}},
    }


def _search_results(pages: list[dict]) -> dict:
    return {"results": pages, "size": len(pages)}


# ---------------------------------------------------------------------------
# get_page_by_title
# ---------------------------------------------------------------------------


def test_get_page_by_title_returns_page(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    raw = _raw_page(page_id="42", title="Design Doc")
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/content.*"),
        json=_search_results([raw]),
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        page = client.get_page_by_title("Design Doc")

    assert isinstance(page, ConfluencePage)
    assert page.page_id == "42"
    assert page.title == "Design Doc"
    assert page.space_key == "DOCS"
    assert page.version == 3
    assert page.body == "<p>content</p>"


def test_get_page_by_title_returns_none_when_not_found(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/content.*"),
        json=_search_results([]),
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        result = client.get_page_by_title("Nonexistent Page")

    assert result is None


def test_get_page_by_title_uses_default_space_key(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/content.*"),
        json=_search_results([_raw_page()]),
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        page = client.get_page_by_title("My Page")

    assert page is not None
    assert page.space_key == "DOCS"


# ---------------------------------------------------------------------------
# get_page_content
# ---------------------------------------------------------------------------


def test_get_page_content_returns_populated_page(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    raw = _raw_page(page_id="99", title="API Reference", version=7)
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/content/99.*"),
        json=raw,
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        page = client.get_page_content("99")

    assert page.page_id == "99"
    assert page.title == "API Reference"
    assert page.version == 7


# ---------------------------------------------------------------------------
# create_page
# ---------------------------------------------------------------------------


def test_create_page_returns_new_page(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="POST",
        url=re.compile(r".*/rest/api/content.*"),
        json=_raw_page(page_id="200", title="New Page", version=1),
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        page = client.create_page(title="New Page", body="<p>Hello</p>")

    assert page.page_id == "200"
    assert page.title == "New Page"
    assert page.version == 1


def test_create_page_sends_parent_when_provided(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="POST",
        url=re.compile(r".*/rest/api/content.*"),
        json=_raw_page(page_id="201"),
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        page = client.create_page(
            title="Child Page", body="<p>child</p>", parent_page_id="100"
        )

    assert page.page_id == "201"


# ---------------------------------------------------------------------------
# update_page
# ---------------------------------------------------------------------------


def test_update_page_returns_updated_page(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="PUT",
        url=re.compile(r".*/rest/api/content/55.*"),
        json=_raw_page(page_id="55", title="Updated Title", version=4),
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        page = client.update_page(
            page_id="55", title="Updated Title", body="<p>new body</p>", version=3
        )

    assert page.page_id == "55"
    assert page.title == "Updated Title"


# ---------------------------------------------------------------------------
# Dry-run mode
# ---------------------------------------------------------------------------


def test_create_page_dry_run_skips_api(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config(dry_run=True)
    with ConfluenceClient(cfg) as client:
        page = client.create_page(title="Dry Run Page", body="body")

    assert page.page_id == "dry-run"
    assert page.title == "Dry Run Page"
    # No HTTP request should have been made
    assert httpx_mock.get_requests() == []


def test_update_page_dry_run_skips_api(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config(dry_run=True)
    with ConfluenceClient(cfg) as client:
        page = client.update_page(
            page_id="10", title="Title", body="body", version=2
        )

    assert page.page_id == "10"
    assert page.version == 3  # version + 1
    assert httpx_mock.get_requests() == []


def test_get_page_by_title_not_skipped_in_dry_run(httpx_mock: HTTPXMock) -> None:
    """Read operations must still execute even in dry-run mode."""
    cfg = _make_config(dry_run=True)
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/content.*"),
        json=_search_results([_raw_page()]),
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        page = client.get_page_by_title("My Page")

    assert page is not None


# ---------------------------------------------------------------------------
# Error paths
# ---------------------------------------------------------------------------


def test_get_page_content_401_raises_auth_error(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/content/1.*"),
        status_code=401,
        json={"message": "Unauthorized"},
    )
    with ConfluenceClient(cfg) as client:
        with pytest.raises(ConfluenceAuthError, match="401"):
            client.get_page_content("1")


def test_get_page_content_404_raises_not_found(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/content/999.*"),
        status_code=404,
        json={"message": "Not found"},
    )
    with ConfluenceClient(cfg) as client:
        with pytest.raises(ConfluenceNotFoundError, match="404"):
            client.get_page_content("999")


def test_create_page_409_raises_conflict(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="POST",
        url=re.compile(r".*/rest/api/content.*"),
        status_code=409,
        json={"message": "title already exists"},
    )
    with ConfluenceClient(cfg) as client:
        with pytest.raises(ConfluenceConflictError, match="409"):
            client.create_page(title="Duplicate Page", body="body")


def test_update_page_409_raises_conflict(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="PUT",
        url=re.compile(r".*/rest/api/content/77.*"),
        status_code=409,
        json={"message": "version mismatch"},
    )
    with ConfluenceClient(cfg) as client:
        with pytest.raises(ConfluenceConflictError, match="409"):
            client.update_page(page_id="77", title="T", body="B", version=1)


def test_network_error_triggers_retry(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config(max_attempts=2)
    httpx_mock.add_exception(httpx.ConnectError("connection refused"))
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/content/5.*"),
        json=_raw_page(page_id="5"),
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        page = client.get_page_content("5")

    assert page.page_id == "5"


def test_max_retries_raises_retry_exhausted(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config(max_attempts=2)
    httpx_mock.add_exception(httpx.ConnectError("connection refused"))
    httpx_mock.add_exception(httpx.ConnectError("connection refused"))

    with ConfluenceClient(cfg) as client:
        with pytest.raises(RetryExhaustedError):
            client.get_page_content("5")


def test_get_page_by_title_401_raises_auth_error(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config()
    httpx_mock.add_response(
        method="GET",
        url=re.compile(r".*/rest/api/content.*"),
        status_code=401,
        json={"message": "Unauthorized"},
    )
    with ConfluenceClient(cfg) as client:
        with pytest.raises(ConfluenceAuthError):
            client.get_page_by_title("Some Page")


def test_update_page_500_retried_then_success(httpx_mock: HTTPXMock) -> None:
    cfg = _make_config(max_attempts=2)
    httpx_mock.add_response(
        method="PUT",
        url=re.compile(r".*/rest/api/content/20.*"),
        status_code=500,
        json={"message": "internal error"},
    )
    httpx_mock.add_response(
        method="PUT",
        url=re.compile(r".*/rest/api/content/20.*"),
        json=_raw_page(page_id="20", version=2),
        status_code=200,
    )
    with ConfluenceClient(cfg) as client:
        page = client.update_page(page_id="20", title="T", body="B", version=1)

    assert page.page_id == "20"
