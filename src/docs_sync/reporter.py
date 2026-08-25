"""Report Generator — produces Markdown and JSON sync reports after each run.

REQ-020: Generate a human-readable Markdown report after every sync run.
REQ-021: Generate a machine-readable JSON report after every sync run.
REQ-023: Report must include per-document status, conflict diffs, and run metadata.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path

from docs_sync.logger import get_logger

# ---------------------------------------------------------------------------
# Enums and result dataclasses
# ---------------------------------------------------------------------------


class DocStatus(StrEnum):
    SYNCED = "synced"
    SKIPPED = "skipped"
    FAILED = "failed"
    CONFLICT = "conflict"
    PENDING_DELETION_REVIEW = "pending-deletion-review"


@dataclass
class DocumentResult:
    """The outcome of processing a single document during a sync run."""

    source_path: str
    status: DocStatus
    confluence_url: str = ""
    error_message: str = ""
    conflict_diff: str = ""


@dataclass
class ReportPaths:
    """Paths of the two report files written by :class:`ReportGenerator`."""

    markdown_path: Path
    json_path: Path


# ---------------------------------------------------------------------------
# Report Generator
# ---------------------------------------------------------------------------


class ReportGenerator:
    """Writes timestamped Markdown and JSON reports to an output directory.

    Usage
    -----
    rg = ReportGenerator()
    paths = rg.write(results, output_dir=Path("reports"))
    # paths.markdown_path, paths.json_path
    """

    def __init__(self) -> None:
        self._logger = get_logger("reporter")

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def write(
        self,
        results: list[DocumentResult],
        output_dir: Path | str,
    ) -> ReportPaths:
        """Write Markdown and JSON reports for *results* into *output_dir*.

        The output directory is created if it does not exist.

        Args:
            results: List of per-document outcomes from the sync run.
            output_dir: Directory where report files will be written.

        Returns:
            :class:`ReportPaths` with the paths of both files.

        Raises:
            OSError: If the files cannot be written (e.g. permission denied).
        """
        out = Path(output_dir)
        out.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now(tz=UTC)
        ts_str = timestamp.strftime("%Y%m%dT%H%M%SZ")
        git_branch = _git_branch()

        md_path = out / f"docs-sync-report-{ts_str}.md"
        json_path = out / f"docs-sync-report-{ts_str}.json"

        md_content = self._render_markdown(results, timestamp, git_branch)
        json_content = self._render_json(results, timestamp, git_branch)

        md_path.write_text(md_content, encoding="utf-8")
        json_path.write_text(json_content, encoding="utf-8")

        self._logger.info(
            "Reports written",
            extra={
                "markdown": str(md_path),
                "json": str(json_path),
                "doc_count": len(results),
            },
        )
        return ReportPaths(markdown_path=md_path, json_path=json_path)

    # ------------------------------------------------------------------
    # Markdown rendering
    # ------------------------------------------------------------------

    def _render_markdown(
        self,
        results: list[DocumentResult],
        timestamp: datetime,
        git_branch: str,
    ) -> str:
        counts = _count_statuses(results)
        lines: list[str] = []

        # Header / run metadata
        lines.append("# Docs Sync Report\n")
        lines.append(f"**Timestamp:** {timestamp.strftime('%Y-%m-%d %H:%M:%S UTC')}  ")
        lines.append(f"**Branch:** {git_branch}  ")
        lines.append(f"**Total documents:** {len(results)}  ")
        lines.append(
            f"**Synced:** {counts[DocStatus.SYNCED]}  "
            f"**Skipped:** {counts[DocStatus.SKIPPED]}  "
            f"**Failed:** {counts[DocStatus.FAILED]}  "
            f"**Conflicts:** {counts[DocStatus.CONFLICT]}  "
            f"**Pending deletion review:** {counts[DocStatus.PENDING_DELETION_REVIEW]}"
        )
        lines.append("")

        # Summary table
        lines.append("## Summary\n")
        lines.append("| Source Path | Status | Confluence URL | Notes |")
        lines.append("|---|---|---|---|")
        for r in results:
            url_cell = f"[link]({r.confluence_url})" if r.confluence_url else ""
            notes = r.error_message if r.error_message else ""
            lines.append(
                f"| `{r.source_path}` | {r.status} | {url_cell} | {notes} |"
            )
        lines.append("")

        # Conflict diff sections
        conflicts = [r for r in results if r.status == DocStatus.CONFLICT and r.conflict_diff]
        if conflicts:
            lines.append("## Conflict Diffs\n")
            for r in conflicts:
                lines.append(f"### `{r.source_path}`\n")
                lines.append("```diff")
                lines.append(r.conflict_diff)
                lines.append("```")
                lines.append("")

        # Failed documents
        failed = [r for r in results if r.status == DocStatus.FAILED and r.error_message]
        if failed:
            lines.append("## Failed Documents\n")
            for r in failed:
                lines.append(f"- `{r.source_path}`: {r.error_message}")
            lines.append("")

        # Pending deletion review
        pending = [r for r in results if r.status == DocStatus.PENDING_DELETION_REVIEW]
        if pending:
            lines.append("## Pending Deletion Review\n")
            lines.append(
                "The following documents were removed from the repository "
                "but their Confluence pages have **not** been deleted automatically.\n"
            )
            for r in pending:
                url_part = f" — [Confluence page]({r.confluence_url})" if r.confluence_url else ""
                lines.append(f"- `{r.source_path}`{url_part}")
            lines.append("")

        return "\n".join(lines)

    # ------------------------------------------------------------------
    # JSON rendering
    # ------------------------------------------------------------------

    @staticmethod
    def _render_json(
        results: list[DocumentResult],
        timestamp: datetime,
        git_branch: str,
    ) -> str:
        counts = _count_statuses(results)
        payload = {
            "timestamp": timestamp.isoformat(),
            "git_branch": git_branch,
            "summary": {
                "total": len(results),
                "synced": counts[DocStatus.SYNCED],
                "skipped": counts[DocStatus.SKIPPED],
                "failed": counts[DocStatus.FAILED],
                "conflict": counts[DocStatus.CONFLICT],
                "pending_deletion_review": counts[DocStatus.PENDING_DELETION_REVIEW],
            },
            "documents": [asdict(r) for r in results],
        }
        return json.dumps(payload, indent=2)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _count_statuses(results: list[DocumentResult]) -> dict[DocStatus, int]:
    counts: dict[DocStatus, int] = {s: 0 for s in DocStatus}
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1
    return counts


_logger_reporter = get_logger("reporter.git")


def _git_branch() -> str:
    """Return the current Git branch name, sanitized, or 'unknown' if unavailable.

    CR-006 fix: added encoding="utf-8", sanitized branch name to remove Markdown
    control characters, replaced bare except with a debug log.
    """
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
        )
        if result.returncode == 0:
            raw = result.stdout.strip()
            # Sanitize characters that would corrupt Markdown table rows or headings
            return re.sub(r"[|`#\[\]<>]", "_", raw)
    except Exception as exc:  # noqa: BLE001
        _logger_reporter.debug("git branch unavailable: %s", exc)
    return "unknown"
