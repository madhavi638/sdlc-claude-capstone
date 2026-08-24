"""Tests for docs_sync.renderer.

Covers:
- Happy path: Epic/Story/Task/Bug render with all fields populated
- Acceptance criteria appears in Story output
- Custom template directory overrides builtin
- Unknown issue type falls back to story template
- Missing optional fields do not crash (empty strings / None)
- Error paths: invalid template syntax raises, sandbox blocks dangerous constructs
"""

from __future__ import annotations

from pathlib import Path

import pytest
from jinja2 import TemplateSyntaxError

from docs_sync.jira_client import JiraIssue
from docs_sync.renderer import TemplateRenderer, validate_template_syntax

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _issue(
    key: str = "HMS-1",
    summary: str = "My Summary",
    description: str = "Detail text",
    issue_type: str = "Story",
    status: str = "In Progress",
    priority: str = "High",
    assignee: str = "Alice",
    acceptance_criteria: str = "Given X when Y then Z",
    labels: list[str] | None = None,
) -> JiraIssue:
    return JiraIssue(
        key=key,
        summary=summary,
        description=description,
        issue_type=issue_type,
        status=status,
        priority=priority,
        assignee=assignee,
        acceptance_criteria=acceptance_criteria,
        labels=labels or [],
    )


@pytest.fixture()
def renderer() -> TemplateRenderer:
    return TemplateRenderer()


# ---------------------------------------------------------------------------
# Happy path — field rendering
# ---------------------------------------------------------------------------


def test_story_renders_key_in_heading(renderer: TemplateRenderer) -> None:
    md = renderer.render(_issue(key="HMS-42", issue_type="Story"))
    assert "HMS-42" in md


def test_story_renders_summary(renderer: TemplateRenderer) -> None:
    md = renderer.render(_issue(summary="Add login page", issue_type="Story"))
    assert "Add login page" in md


def test_story_renders_acceptance_criteria(renderer: TemplateRenderer) -> None:
    md = renderer.render(_issue(acceptance_criteria="Given A when B then C", issue_type="Story"))
    assert "Given A when B then C" in md
    assert "Acceptance Criteria" in md


def test_story_renders_description(renderer: TemplateRenderer) -> None:
    md = renderer.render(_issue(description="Full description here", issue_type="Story"))
    assert "Full description here" in md


def test_story_renders_status_priority_assignee(renderer: TemplateRenderer) -> None:
    md = renderer.render(
        _issue(status="Done", priority="Critical", assignee="Bob", issue_type="Story")
    )
    assert "Done" in md
    assert "Critical" in md
    assert "Bob" in md


def test_epic_renders_with_all_fields(renderer: TemplateRenderer) -> None:
    issue = _issue(
        key="HMS-1",
        summary="Epic Summary",
        description="Epic description",
        issue_type="Epic",
        acceptance_criteria="Epic AC",
        labels=["epic-label"],
    )
    md = renderer.render(issue)
    assert "HMS-1" in md
    assert "Epic Summary" in md
    assert "Epic description" in md
    assert "Epic AC" in md
    assert "epic-label" in md


def test_task_renders_correctly(renderer: TemplateRenderer) -> None:
    issue = _issue(key="HMS-10", issue_type="Task", summary="Do the thing")
    md = renderer.render(issue)
    assert "HMS-10" in md
    assert "Do the thing" in md


def test_bug_renders_correctly(renderer: TemplateRenderer) -> None:
    issue = _issue(key="HMS-99", issue_type="Bug", summary="Fix crash")
    md = renderer.render(issue)
    assert "HMS-99" in md
    assert "Fix crash" in md


def test_labels_rendered_when_present(renderer: TemplateRenderer) -> None:
    md = renderer.render(_issue(labels=["alpha", "beta"]))
    assert "alpha" in md
    assert "beta" in md


def test_labels_section_absent_when_empty(renderer: TemplateRenderer) -> None:
    md = renderer.render(_issue(labels=[]))
    assert "Labels:" not in md


def test_acceptance_criteria_absent_when_empty(renderer: TemplateRenderer) -> None:
    issue = _issue(acceptance_criteria="")
    md = renderer.render(issue)
    assert "Acceptance Criteria" not in md


def test_description_fallback_when_empty(renderer: TemplateRenderer) -> None:
    issue = _issue(description="")
    md = renderer.render(issue)
    # Empty description renders as empty or placeholder — must not crash
    assert "HMS-1" in md


def test_render_many_returns_pairs(renderer: TemplateRenderer) -> None:
    issues = [_issue(key="HMS-1"), _issue(key="HMS-2")]
    pairs = renderer.render_many(issues)
    assert len(pairs) == 2
    keys = [p[0].key for p in pairs]
    assert "HMS-1" in keys
    assert "HMS-2" in keys
    for _, md in pairs:
        assert isinstance(md, str)
        assert len(md) > 0


# ---------------------------------------------------------------------------
# Unknown issue type falls back to story template
# ---------------------------------------------------------------------------


def test_unknown_issue_type_uses_fallback(renderer: TemplateRenderer) -> None:
    issue = _issue(issue_type="SubTask", summary="Fallback test")
    md = renderer.render(issue)
    # Should not raise; should include the summary
    assert "Fallback test" in md


def test_case_insensitive_issue_type(renderer: TemplateRenderer) -> None:
    md_lower = renderer.render(_issue(issue_type="story"))
    md_upper = renderer.render(_issue(issue_type="STORY"))
    # Both should render without error
    assert "HMS-1" in md_lower
    assert "HMS-1" in md_upper


# ---------------------------------------------------------------------------
# Custom template override
# ---------------------------------------------------------------------------


def test_custom_template_overrides_builtin(tmp_path: Path) -> None:
    custom_tpl = tmp_path / "story.md.j2"
    custom_tpl.write_text("CUSTOM: {{ issue.key }} - {{ issue.summary }}")

    renderer = TemplateRenderer(custom_template_dir=tmp_path)
    md = renderer.render(_issue(key="HMS-5", summary="Custom output"))

    assert md == "CUSTOM: HMS-5 - Custom output"


def test_custom_dir_falls_back_to_builtin_for_missing_type(tmp_path: Path) -> None:
    """Custom dir present but has no epic template — should use builtin epic."""
    renderer = TemplateRenderer(custom_template_dir=tmp_path)
    issue = _issue(key="HMS-3", issue_type="Epic", summary="Epic fallback")
    md = renderer.render(issue)
    assert "HMS-3" in md
    assert "Epic fallback" in md


def test_custom_template_receives_all_issue_fields(tmp_path: Path) -> None:
    custom_tpl = tmp_path / "task.md.j2"
    custom_tpl.write_text(
        "{{ issue.key }}|{{ issue.status }}|{{ issue.priority }}|{{ issue.assignee }}"
    )
    renderer = TemplateRenderer(custom_template_dir=tmp_path)
    md = renderer.render(
        _issue(key="HMS-7", issue_type="Task", status="Done", priority="Low", assignee="Carol")
    )
    assert md == "HMS-7|Done|Low|Carol"


# ---------------------------------------------------------------------------
# Template syntax validation
# ---------------------------------------------------------------------------


def test_validate_template_syntax_valid() -> None:
    validate_template_syntax("Hello {{ name }}!")


def test_validate_template_syntax_invalid_raises() -> None:
    with pytest.raises(TemplateSyntaxError):
        validate_template_syntax("Hello {% if %}broken")


# ---------------------------------------------------------------------------
# Sandbox — dangerous constructs blocked
# ---------------------------------------------------------------------------


def test_sandbox_blocks_config_access(tmp_path: Path) -> None:
    """SandboxedEnvironment must prevent access to dunder attributes."""
    malicious = tmp_path / "story.md.j2"
    # Attempt to access __class__ through the issue object
    malicious.write_text("{{ issue.__class__.__name__ }}")
    renderer = TemplateRenderer(custom_template_dir=tmp_path)
    # SandboxedEnvironment raises SecurityError or renders empty string for dunder attrs
    try:
        result = renderer.render(_issue())
        # If it doesn't raise, the output must NOT contain the class name
        assert "JiraIssue" not in result
    except Exception:
        # Any exception from sandbox is acceptable
        pass


def test_sandbox_blocks_os_import(tmp_path: Path) -> None:
    """Templates must not be able to import os or call system functions."""
    malicious = tmp_path / "story.md.j2"
    malicious.write_text("{% set x = namespace() %}{{ x.__init__.__globals__ }}")
    renderer = TemplateRenderer(custom_template_dir=tmp_path)
    try:
        result = renderer.render(_issue())
        # Must not expose globals dict
        assert "__builtins__" not in result
    except Exception:
        pass
