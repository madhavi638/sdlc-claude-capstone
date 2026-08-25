"""JIRA Client — httpx-based REST API v3 client.

REQ-009: Fetch Epic, Story, and Task issues from JIRA with all relevant fields.
REQ-015: Credentials loaded from Config (never hardcoded).
REQ-016: Retry on transient failures via RetryManager.
REQ-017: Paginate through all results until exhausted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from docs_sync.config import Config
from docs_sync.logger import get_logger
from docs_sync.retry import RetryManager

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class JiraAuthError(Exception):
    """Raised when JIRA returns HTTP 401 (bad credentials)."""


class JiraNotFoundError(Exception):
    """Raised when a requested JIRA resource returns HTTP 404."""


# ---------------------------------------------------------------------------
# Typed result dataclasses
# ---------------------------------------------------------------------------


@dataclass
class JiraIssue:
    """Flat representation of a JIRA issue relevant to doc-sync."""

    key: str
    summary: str
    description: str
    issue_type: str
    status: str
    priority: str
    assignee: str
    acceptance_criteria: str
    labels: list[str] = field(default_factory=list)
    custom_fields: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------

_DEFAULT_FIELDS = [
    "summary",
    "description",
    "issuetype",
    "status",
    "priority",
    "assignee",
    "labels",
    "customfield_10014",  # Epic Link (classic projects)
    "customfield_10016",  # Story Points
    "customfield_10315",  # Acceptance Criteria (common custom field name)
]

_PAGE_SIZE = 50


class JiraClient:
    """Thin wrapper around JIRA REST API v3.

    All HTTP calls are routed through :class:`~docs_sync.retry.RetryManager`
    so transient 5xx / 429 responses are retried automatically.

    Credentials are taken from ``config`` and transmitted via HTTP Basic Auth;
    they are never written to logs or repr output (SecretStr wrapping).
    """

    def __init__(self, config: Config, http_client: httpx.Client | None = None) -> None:
        self._config = config
        self._logger = get_logger("jira_client")
        self._retry = RetryManager(config.retry)
        self._http = http_client or httpx.Client(
            base_url=config.jira_base_url.rstrip("/"),
            auth=(config.jira_email, config.jira_api_token.get_secret_value()),
            headers={"Accept": "application/json"},
            timeout=30.0,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def fetch_issues(
        self,
        project_key: str,
        issue_types: list[str] | None = None,
        fields: list[str] | None = None,
    ) -> list[JiraIssue]:
        """Fetch all issues matching *project_key* and *issue_types*.

        Paginates transparently until JIRA signals no more results.

        Args:
            project_key: JIRA project key, e.g. ``"HMS"``.
            issue_types: Issue types to include.  Defaults to
                ``["Epic", "Story", "Task"]`` from config.
            fields: Field names to request from JIRA.  Defaults to
                :data:`_DEFAULT_FIELDS`.

        Returns:
            All matching :class:`JiraIssue` objects collected across all pages.

        Raises:
            JiraAuthError: On HTTP 401.
            JiraNotFoundError: On HTTP 404.
            PermanentAPIError: On other non-retryable 4xx errors.
            RetryExhaustedError: When retries are exhausted for transient errors.
        """
        types = issue_types or self._config.jira.issue_types
        req_fields = fields or _DEFAULT_FIELDS

        type_clause = ", ".join(f'"{t}"' for t in types)
        jql = f'project = "{project_key}" AND issuetype in ({type_clause}) ORDER BY created ASC'

        self._logger.info(
            "Starting JIRA issue fetch",
            extra={"project_key": project_key, "jql": jql},
        )

        issues: list[JiraIssue] = []
        start_at = 0

        while True:
            page = self._fetch_page(jql, req_fields, start_at)
            batch = page.get("issues", [])
            issues.extend(self._map_issue(raw) for raw in batch)

            total = page.get("total", 0)
            start_at += len(batch)

            self._logger.debug(
                "Fetched page",
                extra={"fetched": start_at, "total": total},
            )

            if start_at >= total or not batch:
                break

        self._logger.info(
            "JIRA fetch complete",
            extra={"issue_count": len(issues)},
        )
        return issues

    def fetch_issue(self, issue_key: str, fields: list[str] | None = None) -> JiraIssue:
        """Fetch a single issue by its key (e.g. ``"HMS-1"``).

        Args:
            issue_key: Full JIRA issue key.
            fields: Field names to request.  Defaults to :data:`_DEFAULT_FIELDS`.

        Returns:
            Populated :class:`JiraIssue`.

        Raises:
            JiraAuthError: On HTTP 401.
            JiraNotFoundError: On HTTP 404.
        """
        req_fields = fields or _DEFAULT_FIELDS
        params = {"fields": ",".join(req_fields)}

        raw = self._retry.call(self._get, f"/rest/api/3/issue/{issue_key}", params)
        return self._map_issue(raw)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _fetch_page(self, jql: str, fields: list[str], start_at: int) -> dict[str, Any]:
        params = {
            "jql": jql,
            "fields": ",".join(fields),
            "startAt": start_at,
            "maxResults": _PAGE_SIZE,
        }
        return self._retry.call(self._get, "/rest/api/3/search", params)

    def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        """Execute a single GET and translate HTTP errors to typed exceptions."""
        try:
            response = self._http.get(path, params=params)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status == 401:
                raise JiraAuthError(
                    f"JIRA authentication failed (401) for {path!r}. "
                    "Check JIRA_EMAIL and JIRA_API_TOKEN."
                ) from exc
            if status == 404:
                raise JiraNotFoundError(
                    f"JIRA resource not found (404): {path!r}"
                ) from exc
            # Re-raise so RetryManager can decide whether to retry
            raise
        return response.json()  # type: ignore[no-any-return]

    @staticmethod
    def _map_issue(raw: dict[str, Any]) -> JiraIssue:
        """Map a raw JIRA REST response dict to a :class:`JiraIssue`."""
        f = raw.get("fields", {})

        def _text(obj: Any) -> str:
            """Extract string from a field that may be str, dict, or None."""
            if obj is None:
                return ""
            if isinstance(obj, str):
                return obj
            if isinstance(obj, dict):
                # Atlassian Document Format — grab plain text from paragraphs
                return _extract_adf_text(obj)
            return str(obj)

        def _name(obj: Any) -> str:
            if not obj:
                return ""
            return obj.get("displayName") or obj.get("name") or ""

        # Acceptance criteria can live in customfield_10315 or in the
        # description under a known heading — we try the custom field first.
        ac_raw = f.get("customfield_10315") or ""
        acceptance_criteria = _text(ac_raw)

        custom_fields: dict[str, Any] = {
            k: v
            for k, v in f.items()
            if k.startswith("customfield_") and k not in {"customfield_10315"}
        }

        return JiraIssue(
            key=raw.get("key", ""),
            summary=_text(f.get("summary")),
            description=_text(f.get("description")),
            issue_type=_name(f.get("issuetype")),
            status=_name(f.get("status")),
            priority=_name(f.get("priority")),
            assignee=_name(f.get("assignee")),
            acceptance_criteria=acceptance_criteria,
            labels=list(f.get("labels") or []),
            custom_fields=custom_fields,
        )

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._http.close()

    def __enter__(self) -> JiraClient:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


# ---------------------------------------------------------------------------
# Atlassian Document Format helpers
# ---------------------------------------------------------------------------


def _extract_adf_text(doc: dict[str, Any]) -> str:
    """Recursively extract plain text from an Atlassian Document Format object."""
    parts: list[str] = []
    _walk_adf(doc, parts)
    return "\n".join(parts).strip()


def _walk_adf(node: Any, parts: list[str]) -> None:
    if not isinstance(node, dict):
        return
    if node.get("type") == "text":
        text = node.get("text", "")
        if text:
            parts.append(text)
    for child in node.get("content", []):
        _walk_adf(child, parts)
