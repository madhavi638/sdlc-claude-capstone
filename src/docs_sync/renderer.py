"""Template Renderer — converts JiraIssue dataclasses into Markdown strings.

REQ-010: Render JIRA issue data into Markdown using Jinja2 templates.
REQ-011: Support Epic, Story, Task, and Bug issue types.
REQ-012: Operator-overridable templates; fall back to bundled defaults.
REQ-013: Sandbox rendering to prevent code injection from template content.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from jinja2 import (
    Environment,
    FileSystemLoader,
    TemplateNotFound,
    TemplateSyntaxError,
    select_autoescape,
)
from jinja2.sandbox import SandboxedEnvironment

from docs_sync.jira_client import JiraIssue
from docs_sync.logger import get_logger

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class RendererError(Exception):
    """Raised when template rendering fails for a non-recoverable reason."""


class TemplateSyntaxError(TemplateSyntaxError):  # type: ignore[no-redef]
    """Re-exported so callers can import from this module."""


# ---------------------------------------------------------------------------
# Built-in template directory
# ---------------------------------------------------------------------------

_BUILTIN_TEMPLATE_DIR = Path(__file__).parent / "templates"

# Maps JIRA issue type (lowercase) to bundled template filename
_ISSUE_TYPE_MAP: dict[str, str] = {
    "epic": "epic.md.j2",
    "story": "story.md.j2",
    "task": "task.md.j2",
    "bug": "bug.md.j2",
}

# Fallback for unknown issue types
_DEFAULT_TEMPLATE_NAME = "story.md.j2"


# ---------------------------------------------------------------------------
# Renderer
# ---------------------------------------------------------------------------


class TemplateRenderer:
    """Jinja2-based renderer for converting :class:`~docs_sync.jira_client.JiraIssue`
    objects into Markdown strings.

    Template resolution order
    -------------------------
    1. ``custom_template_dir/<issue_type>.md.j2`` (if *custom_template_dir* given)
    2. Bundled template in ``src/docs_sync/templates/<issue_type>.md.j2``
    3. Bundled ``story.md.j2`` as final fallback

    All rendering runs inside a :class:`jinja2.sandbox.SandboxedEnvironment` so
    that operator-supplied templates cannot execute arbitrary Python code.
    """

    def __init__(self, custom_template_dir: str | Path | None = None) -> None:
        self._logger = get_logger("renderer")
        self._custom_dir: Path | None = (
            Path(custom_template_dir) if custom_template_dir else None
        )
        self._builtin_env = self._build_env(_BUILTIN_TEMPLATE_DIR)
        self._custom_env: Environment | None = (
            self._build_env(self._custom_dir) if self._custom_dir else None
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def render(self, issue: JiraIssue) -> str:
        """Render *issue* to a Markdown string.

        Args:
            issue: Populated :class:`~docs_sync.jira_client.JiraIssue`.

        Returns:
            Rendered Markdown text (trailing whitespace stripped).

        Raises:
            RendererError: If no template can be found or rendering fails
                unexpectedly.
        """
        template_name = self._resolve_template_name(issue.issue_type)
        template = self._load_template(template_name)
        context: dict[str, Any] = {"issue": issue}

        try:
            result: str = template.render(context)
        except Exception as exc:
            raise RendererError(
                f"Rendering failed for issue {issue.key!r} "
                f"with template {template_name!r}: {exc}"
            ) from exc

        self._logger.debug(
            "Rendered issue",
            extra={"key": issue.key, "template": template_name},
        )
        return result.strip()

    def render_many(self, issues: list[JiraIssue]) -> list[tuple[JiraIssue, str]]:
        """Render a list of issues.

        Returns:
            List of ``(issue, rendered_markdown)`` tuples in the same order.
        """
        return [(issue, self.render(issue)) for issue in issues]

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _resolve_template_name(self, issue_type: str) -> str:
        """Map an issue type string to a template filename."""
        return _ISSUE_TYPE_MAP.get(issue_type.lower(), _DEFAULT_TEMPLATE_NAME)

    def _load_template(self, template_name: str):  # type: ignore[return]
        """Load template from custom dir first, then fall back to builtins."""
        if self._custom_env is not None:
            try:
                return self._custom_env.get_template(template_name)
            except TemplateNotFound:
                self._logger.debug(
                    "Custom template not found, using builtin",
                    extra={"template": template_name},
                )

        try:
            return self._builtin_env.get_template(template_name)
        except TemplateNotFound:
            # Final fallback: use story template
            self._logger.warning(
                "Template not found, falling back to default",
                extra={"template": template_name},
            )
            return self._builtin_env.get_template(_DEFAULT_TEMPLATE_NAME)

    @staticmethod
    def _build_env(template_dir: Path) -> SandboxedEnvironment:
        """Build a sandboxed Jinja2 environment pointing at *template_dir*."""
        return SandboxedEnvironment(
            loader=FileSystemLoader(str(template_dir)),
            autoescape=select_autoescape([]),  # Markdown output — no HTML escaping
            keep_trailing_newline=True,
            trim_blocks=True,
            lstrip_blocks=True,
        )


# ---------------------------------------------------------------------------
# Template validation helper (used by operators to pre-validate custom files)
# ---------------------------------------------------------------------------


def validate_template_syntax(template_source: str) -> None:
    """Parse *template_source* and raise :class:`jinja2.TemplateSyntaxError` if invalid.

    Args:
        template_source: Raw Jinja2 template string.

    Raises:
        jinja2.TemplateSyntaxError: On syntax errors.
    """
    env = SandboxedEnvironment()
    env.parse(template_source)
