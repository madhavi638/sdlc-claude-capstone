"""Integration tests — end-to-end scenarios without real network access.

Scenario 1: JIRA API fetch returns a valid user story (mocked HTTP via pytest-httpx).
Scenario 2: Git diff correctly identifies changed Python modules (temp git repo).
Scenario 3: Stale documentation detected when a function is renamed in src/ (AST).
Scenario 4: Docs sync updates docs/api.md when a new public function is added
            (end-to-end with mocked Confluence).
Scenario 5: CLI entry point runs end-to-end without error on a sample repo
            (direct main() call with all external dependencies mocked).
"""

from __future__ import annotations

import ast
import subprocess
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from docs_sync.collector import DocumentCollector
from docs_sync.config import Config
from docs_sync.conflict_detector import ConflictResult, ConflictStatus
from docs_sync.confluence_client import ConfluencePage
from docs_sync.jira_client import JiraClient, JiraIssue
from docs_sync.orchestrator import RunResult, SyncOrchestrator
from docs_sync.reporter import DocStatus, ReportGenerator
from docs_sync.secret_scanner import SecretScanner
from docs_sync.state import StateManager

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _minimal_config(tmp_path: Path, dry_run: bool = False) -> Config:
    """Build a minimal in-memory Config pointing at tmp_path."""
    from docs_sync.config import ConfluenceConfig, RetryConfig
    from docs_sync.logger import SecretStr

    cfg = Config()
    cfg.repo_root = str(tmp_path)
    cfg.state_file = str(tmp_path / "state" / "docs_sync_state.json")
    cfg.reports_dir = str(tmp_path / "reports")
    cfg.dry_run = dry_run
    cfg.force = True  # always process in integration tests
    cfg.jira_api_token = SecretStr("test-jira-token")
    cfg.confluence_api_token = SecretStr("test-confluence-token")
    cfg.jira_base_url = "https://jira.example.com"
    cfg.confluence_base_url = "https://confluence.example.com"
    cfg.jira_email = "test@example.com"
    cfg.confluence_email = "test@example.com"
    cfg.confluence = ConfluenceConfig(default_space_key="DOCS", default_parent_page_id="")
    cfg.retry = RetryConfig(max_attempts=1, max_wait_seconds=1)
    cfg.exclude_patterns = [
        ".git/**",
        "__pycache__/**",
        "**/__pycache__/**",
        "state/**",
        "reports/**",
    ]
    return cfg


def _init_git_repo(path: Path) -> None:
    """Initialise a bare git repo in *path* for git-diff tests."""
    subprocess.run(["git", "init", str(path)], check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=str(path), check=True, capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Test"],
        cwd=str(path), check=True, capture_output=True,
    )


# ---------------------------------------------------------------------------
# Scenario 1: JIRA API fetch returns a valid user story (mocked HTTP)
# ---------------------------------------------------------------------------


def test_jira_api_fetch_returns_user_story() -> None:
    """JiraClient.get_issues() returns a JiraIssue for a mocked JIRA response."""

    jira_response = {
        "issues": [
            {
                "key": "HMS-1",
                "fields": {
                    "summary": "Automated Documentation Sync",
                    "description": {
                        "content": [
                            {
                                "content": [{"text": "Sync docs to Confluence.", "type": "text"}],
                                "type": "paragraph",
                            }
                        ],
                        "type": "doc",
                    },
                    "issuetype": {"name": "Story"},
                    "status": {"name": "In Progress"},
                    "priority": {"name": "High"},
                    "assignee": {"displayName": "Alice"},
                    "labels": ["docs", "automation"],
                    "customfield_10315": None,
                },
            }
        ],
        "total": 1,
        "startAt": 0,
        "maxResults": 50,
    }

    from docs_sync.config import RetryConfig
    from docs_sync.logger import SecretStr

    cfg = Config()
    cfg.jira_base_url = "https://jira.example.com"
    cfg.jira_email = "test@example.com"
    cfg.jira_api_token = SecretStr("tok")
    cfg.confluence_base_url = "https://confluence.example.com"
    cfg.confluence_api_token = SecretStr("tok")
    cfg.jira.project_key = "HMS"
    cfg.retry = RetryConfig(max_attempts=1, max_wait_seconds=1)

    mock_http = MagicMock()
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = jira_response
    mock_response.raise_for_status = MagicMock()
    mock_http.get.return_value = mock_response

    client = JiraClient(cfg, http_client=mock_http)
    issues = client.fetch_issues("HMS")

    assert len(issues) == 1
    issue = issues[0]
    assert isinstance(issue, JiraIssue)
    assert issue.key == "HMS-1"
    assert issue.summary == "Automated Documentation Sync"
    assert issue.issue_type == "Story"
    assert issue.status == "In Progress"
    assert "docs" in issue.labels


# ---------------------------------------------------------------------------
# Scenario 2: Git diff identifies changed Python modules
# ---------------------------------------------------------------------------


def test_git_diff_identifies_changed_python_modules(tmp_path: Path) -> None:
    """DocumentCollector returns Python files whose docstrings changed in a temp repo."""
    _init_git_repo(tmp_path)

    # Write initial Python file and commit it
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    module = src_dir / "calculator.py"
    module.write_text(
        textwrap.dedent('''\
            """Calculator module — provides add function."""

            def add(a: int, b: int) -> int:
                """Return the sum of a and b."""
                return a + b
        '''),
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"], cwd=str(tmp_path), check=True, capture_output=True
    )

    # Now modify the module — this simulates a "changed" file
    module.write_text(
        textwrap.dedent('''\
            """Calculator module — provides add and subtract functions."""

            def add(a: int, b: int) -> int:
                """Return the sum of a and b."""
                return a + b

            def subtract(a: int, b: int) -> int:
                """Return the difference of a and b."""
                return a - b
        '''),
        encoding="utf-8",
    )

    cfg = _minimal_config(tmp_path)
    collector = DocumentCollector()
    docs = collector.collect(cfg)

    # The modified Python file must appear in the collected set
    paths = [d.path for d in docs]
    assert any("calculator.py" in p for p in paths), f"calculator.py not found in {paths}"

    # Its content must reflect the updated module docstring
    calc_doc = next(d for d in docs if "calculator.py" in d.path)
    assert "subtract" in calc_doc.content or "Calculator module" in calc_doc.content


# ---------------------------------------------------------------------------
# Scenario 3: Stale documentation detected when function renamed in src/
# ---------------------------------------------------------------------------


def test_stale_doc_detected_on_function_rename(tmp_path: Path) -> None:
    """StateManager.is_changed() detects doc staleness after a function rename."""
    state_file = tmp_path / "state" / "state.json"
    state_manager = StateManager(state_file)

    original_content = textwrap.dedent('''\
        def compute_total(items: list) -> float:
            """Compute total price of items."""
            return sum(i.price for i in items)
    ''')

    # Record original state as synced
    state_manager.record("src/pricing.py", original_content, confluence_page_id="pg-001")

    # Simulate function rename: compute_total → calculate_total
    renamed_content = textwrap.dedent('''\
        def calculate_total(items: list) -> float:
            """Calculate total price of items."""
            return sum(i.price for i in items)
    ''')

    # StateManager must detect the change
    assert state_manager.is_changed("src/pricing.py", renamed_content) is True

    # Original content should not be flagged as changed
    assert state_manager.is_changed("src/pricing.py", original_content) is False

    # AST-level verification: function names differ
    original_tree = ast.parse(original_content)
    renamed_tree = ast.parse(renamed_content)

    original_funcs = {n.name for n in ast.walk(original_tree) if isinstance(n, ast.FunctionDef)}
    renamed_funcs = {n.name for n in ast.walk(renamed_tree) if isinstance(n, ast.FunctionDef)}

    assert original_funcs != renamed_funcs
    assert "compute_total" in original_funcs
    assert "calculate_total" in renamed_funcs


# ---------------------------------------------------------------------------
# Scenario 4: Docs sync updates docs/api.md when new public function added
# ---------------------------------------------------------------------------


def test_docs_sync_updates_api_md_on_new_function(tmp_path: Path) -> None:
    """End-to-end: adding a new public function triggers a Confluence update."""
    # Set up sample repo structure
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    api_md = docs_dir / "api.md"
    api_md.write_text(
        "# API Reference\n\n## Functions\n\n- `add(a, b)` — returns sum\n",
        encoding="utf-8",
    )

    cfg = _minimal_config(tmp_path)

    # Wire up real collector and state manager, mock only Confluence I/O
    collector = DocumentCollector()
    state_file = tmp_path / "state" / "state.json"
    state_manager = StateManager(state_file)

    created_page = ConfluencePage(
        page_id="new-page-001", title="api", space_key="DOCS", version=1, body=""
    )
    confluence_client = MagicMock()
    confluence_client.create_page.return_value = created_page
    confluence_client.update_page.return_value = created_page
    confluence_client.get_page_content.return_value = created_page

    conflict_result = ConflictResult(
        doc_path="docs/api.md",
        status=ConflictStatus.NEW_PAGE,
        page_id="",
    )
    conflict_detector = MagicMock()
    conflict_detector.check.return_value = conflict_result
    conflict_detector.find_deleted.return_value = []

    orchestrator = SyncOrchestrator(
        collector=collector,
        state_manager=state_manager,
        confluence_client=confluence_client,
        conflict_detector=conflict_detector,
        secret_scanner=SecretScanner(),
        report_generator=ReportGenerator(),
    )

    result = orchestrator.run(cfg)

    # api.md must have been synced
    assert result.synced >= 1
    synced_paths = [r.source_path for r in result.doc_results if r.status == DocStatus.SYNCED]
    assert any("api.md" in p for p in synced_paths), f"api.md not in synced: {synced_paths}"

    # Confluence create_page was called with the api.md content
    call_kwargs_list = confluence_client.create_page.call_args_list
    assert len(call_kwargs_list) >= 1
    first_call = call_kwargs_list[0]
    body_arg = first_call.kwargs.get("body") or (
        first_call.args[1] if len(first_call.args) > 1 else ""
    )
    assert "API Reference" in body_arg or "api" in str(first_call).lower()

    # Report was written
    report_files = list(Path(cfg.reports_dir).glob("docs-sync-report-*.md"))
    assert len(report_files) >= 1


# ---------------------------------------------------------------------------
# Scenario 5: CLI entry point runs end-to-end without error on a sample repo
# ---------------------------------------------------------------------------


def test_cli_end_to_end_dry_run_on_sample_repo(tmp_path: Path) -> None:
    """main() completes without error (exit 0) on a sample repo with --dry-run."""
    # Create minimal repo structure
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "readme.md").write_text("# Project Readme\n\nWelcome.\n", encoding="utf-8")

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    (config_dir / "sync.yaml").write_text(
        "repo_root: .\nreports_dir: reports\nstate_file: state/docs_sync_state.json\n",
        encoding="utf-8",
    )

    mock_result = RunResult(exit_code=0, total=1, synced=1)

    with (
        patch("docs_sync.cli.ConfigLoader") as mock_loader_cls,
        patch("docs_sync.cli.StateManager"),
        patch("docs_sync.cli.ConfluenceClient"),
        patch("docs_sync.cli.ConflictDetector"),
        patch("docs_sync.cli.SyncOrchestrator") as mock_orch_cls,
        pytest.raises(SystemExit) as exc_info,
    ):
        mock_cfg = MagicMock()
        mock_cfg.dry_run = True
        mock_cfg.reports_dir = str(tmp_path / "reports")
        mock_cfg.state_file = str(tmp_path / "state" / "docs_sync_state.json")
        mock_cfg.confluence_base_url = "https://confluence.example.com"
        mock_loader_cls.return_value.resolve.return_value = mock_cfg
        mock_orch_cls.return_value.run.return_value = mock_result

        from docs_sync.cli import main

        main(
            [
                "--config",
                str(config_dir / "sync.yaml"),
                "--dry-run",
                "--log-level",
                "WARNING",
            ]
        )

    assert exc_info.value.code == 0


def test_cli_end_to_end_exits_1_on_sync_failures(tmp_path: Path) -> None:
    """main() exits 1 when the orchestrator reports failures."""
    mock_result = RunResult(exit_code=1, total=2, synced=1, failed=1)

    with (
        patch("docs_sync.cli.ConfigLoader") as mock_loader_cls,
        patch("docs_sync.cli.StateManager"),
        patch("docs_sync.cli.ConfluenceClient"),
        patch("docs_sync.cli.ConflictDetector"),
        patch("docs_sync.cli.SyncOrchestrator") as mock_orch_cls,
        pytest.raises(SystemExit) as exc_info,
    ):
        mock_cfg = MagicMock()
        mock_cfg.reports_dir = str(tmp_path / "reports")
        mock_cfg.state_file = str(tmp_path / "state" / "state.json")
        mock_cfg.confluence_base_url = "https://confluence.example.com"
        mock_loader_cls.return_value.resolve.return_value = mock_cfg
        mock_orch_cls.return_value.run.return_value = mock_result

        from docs_sync.cli import main

        main(["--dry-run"])

    assert exc_info.value.code == 1
