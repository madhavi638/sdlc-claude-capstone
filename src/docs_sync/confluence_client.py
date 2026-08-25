"""Confluence Client — httpx-based Confluence REST API v2 client.

REQ-013: Write rendered Markdown to Confluence pages (create or update).
REQ-014: Confluence space / page routing read from config.
REQ-015: Credentials loaded from Config (never hardcoded).
REQ-016: Retry on transient failures via RetryManager.
REQ-019: Dry-run mode — log intent but make no API writes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NoReturn

import httpx

from docs_sync.config import Config
from docs_sync.logger import get_logger
from docs_sync.retry import RetryManager

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ConfluenceAuthError(Exception):
    """Raised when Confluence returns HTTP 401 (bad credentials)."""


class ConfluenceNotFoundError(Exception):
    """Raised when a requested Confluence resource returns HTTP 404."""


class ConfluenceConflictError(Exception):
    """Raised when Confluence returns HTTP 409 (version conflict on update)."""


# ---------------------------------------------------------------------------
# Typed result dataclass
# ---------------------------------------------------------------------------


@dataclass
class ConfluencePage:
    """Flat representation of a Confluence page."""

    page_id: str
    title: str
    space_key: str
    version: int
    body: str = ""


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class ConfluenceClient:
    """Thin wrapper around the Confluence REST API v2.

    All HTTP calls are routed through :class:`~docs_sync.retry.RetryManager`.
    Credentials are sourced exclusively from ``config`` and transmitted via
    HTTP Basic Auth — they are never written to logs or repr output.

    Dry-run mode
    ------------
    When ``config.dry_run`` is True, :meth:`create_page` and :meth:`update_page`
    log their intent at INFO level and return immediately without touching the API.
    """

    def __init__(self, config: Config, http_client: httpx.Client | None = None) -> None:
        self._config = config
        self._dry_run = config.dry_run
        self._logger = get_logger("confluence_client")
        self._retry = RetryManager(config.retry)
        self._http = http_client or httpx.Client(
            base_url=config.confluence_base_url.rstrip("/"),
            auth=(config.confluence_email, config.confluence_api_token.get_secret_value()),
            headers={"Accept": "application/json", "Content-Type": "application/json"},
            timeout=30.0,
        )

    # ------------------------------------------------------------------
    # Public read API
    # ------------------------------------------------------------------

    def get_page_by_title(self, title: str, space_key: str | None = None) -> ConfluencePage | None:
        """Find a page by title within a space.

        Args:
            title: Exact page title.
            space_key: Confluence space key.  Defaults to
                ``config.confluence.default_space_key``.

        Returns:
            :class:`ConfluencePage` if found, else ``None``.

        Raises:
            ConfluenceAuthError: On HTTP 401.
        """
        key = space_key or self._config.confluence.default_space_key
        params: dict[str, Any] = {
            "title": title,
            "spaceKey": key,
            "expand": "version,body.storage",
        }
        data = self._retry.call(self._get, "/rest/api/content", params)
        results = data.get("results", [])
        if not results:
            return None
        return self._map_page(results[0])

    def get_page_content(self, page_id: str) -> ConfluencePage:
        """Fetch a single page by ID with body content.

        Args:
            page_id: Confluence page ID.

        Returns:
            Populated :class:`ConfluencePage`.

        Raises:
            ConfluenceAuthError: On HTTP 401.
            ConfluenceNotFoundError: On HTTP 404.
        """
        params: dict[str, Any] = {"expand": "version,body.storage,space"}
        data = self._retry.call(self._get, f"/rest/api/content/{page_id}", params)
        return self._map_page(data)

    # ------------------------------------------------------------------
    # Public write API
    # ------------------------------------------------------------------

    def create_page(
        self,
        title: str,
        body: str,
        space_key: str | None = None,
        parent_page_id: str | None = None,
    ) -> ConfluencePage:
        """Create a new Confluence page.

        When ``dry_run=True``, logs intent and returns a stub
        :class:`ConfluencePage` with ``page_id="dry-run"``.

        Args:
            title: Page title (must be unique within the space).
            body: Page body in Confluence Storage Format (XHTML) or plain text.
            space_key: Target space.  Defaults to config default.
            parent_page_id: Optional parent page for hierarchy.

        Returns:
            :class:`ConfluencePage` for the newly created page.

        Raises:
            ConfluenceAuthError: On HTTP 401.
            ConfluenceConflictError: On HTTP 409 (title already exists).
        """
        key = space_key or self._config.confluence.default_space_key

        if self._dry_run:
            self._logger.info(
                "[dry-run] Would create Confluence page",
                extra={"title": title, "space_key": key},
            )
            return ConfluencePage(
                page_id="dry-run", title=title, space_key=key, version=1, body=body
            )

        payload: dict[str, Any] = {
            "type": "page",
            "title": title,
            "space": {"key": key},
            "body": {
                "storage": {
                    "value": body,
                    "representation": "storage",
                }
            },
        }
        if parent_page_id:
            payload["ancestors"] = [{"id": parent_page_id}]

        data = self._retry.call(self._post, "/rest/api/content", payload)
        page = self._map_page(data)
        self._logger.info(
            "Created Confluence page",
            extra={"page_id": page.page_id, "title": title},
        )
        return page

    def update_page(
        self,
        page_id: str,
        title: str,
        body: str,
        version: int,
        space_key: str | None = None,
    ) -> ConfluencePage:
        """Update an existing Confluence page.

        When ``dry_run=True``, logs intent and returns a stub
        :class:`ConfluencePage`.

        Args:
            page_id: ID of the page to update.
            title: New (or unchanged) page title.
            body: New page body.
            version: Current version number (Confluence requires this for optimistic
                locking; supply ``page.version`` from a prior fetch).
            space_key: Space key.  Defaults to config default.

        Returns:
            Updated :class:`ConfluencePage`.

        Raises:
            ConfluenceAuthError: On HTTP 401.
            ConfluenceNotFoundError: On HTTP 404.
            ConfluenceConflictError: On HTTP 409 (stale version).
        """
        key = space_key or self._config.confluence.default_space_key

        if self._dry_run:
            self._logger.info(
                "[dry-run] Would update Confluence page",
                extra={"page_id": page_id, "title": title, "version": version + 1},
            )
            return ConfluencePage(
                page_id=page_id,
                title=title,
                space_key=key,
                version=version + 1,
                body=body,
            )

        payload: dict[str, Any] = {
            "type": "page",
            "title": title,
            "space": {"key": key},
            "version": {"number": version + 1},
            "body": {
                "storage": {
                    "value": body,
                    "representation": "storage",
                }
            },
        }
        data = self._retry.call(self._put, f"/rest/api/content/{page_id}", payload)
        page = self._map_page(data)
        self._logger.info(
            "Updated Confluence page",
            extra={"page_id": page_id, "title": title},
        )
        return page

    # ------------------------------------------------------------------
    # Private HTTP helpers
    # ------------------------------------------------------------------

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http.get(path, params=params)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            self._translate_error(exc, path)
        return response.json()

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http.post(path, json=payload)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            self._translate_error(exc, path)
        return response.json()

    def _put(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            response = self._http.put(path, json=payload)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            self._translate_error(exc, path)
        return response.json()

    @staticmethod
    def _translate_error(exc: httpx.HTTPStatusError, path: str) -> NoReturn:
        """Translate HTTP status errors to typed exceptions and always raises.

        CR-002 fix: annotated NoReturn; accepts exc explicitly so it is safe to
        call from any context, not just from within an active except block.
        """
        status = exc.response.status_code
        if status == 401:
            raise ConfluenceAuthError(
                f"Confluence authentication failed (401) for {path!r}. "
                "Check CONFLUENCE_EMAIL and CONFLUENCE_API_TOKEN."
            ) from exc
        if status == 404:
            raise ConfluenceNotFoundError(
                f"Confluence resource not found (404): {path!r}"
            ) from exc
        if status == 409:
            raise ConfluenceConflictError(
                f"Confluence conflict (409) for {path!r}: version mismatch or duplicate title."
            ) from exc
        raise exc  # re-raise original for RetryManager to handle 5xx

    @staticmethod
    def _map_page(raw: dict[str, Any]) -> ConfluencePage:
        """Map a raw Confluence REST response to a :class:`ConfluencePage`."""
        space_key = ""
        space = raw.get("space") or {}
        if space:
            space_key = space.get("key", "")

        version_obj = raw.get("version") or {}
        version_num: int = version_obj.get("number", 1) if version_obj else 1

        body_obj = raw.get("body") or {}
        storage = body_obj.get("storage") or {}
        body_text: str = storage.get("value", "") if storage else ""

        return ConfluencePage(
            page_id=str(raw.get("id", "")),
            title=raw.get("title", ""),
            space_key=space_key,
            version=version_num,
            body=body_text,
        )

    # ------------------------------------------------------------------
    # Context manager
    # ------------------------------------------------------------------

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._http.close()

    def __enter__(self) -> ConfluenceClient:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()
