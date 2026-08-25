"""Tests for CLI entry point (TASK-014).

Covers:
  - --version prints version and exits 0
  - --help exits 0
  - --dry-run flag is forwarded to config
  - Missing / invalid config file causes exit 1
  - Unhandled exception in _run causes exit 2 (FND-007)
  - Valid config + dry-run produces exit code 0
  - ConfigError from ConfigLoader returns exit 1
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from docs_sync import __version__

# ---------------------------------------------------------------------------
# --version
# ---------------------------------------------------------------------------


def test_version_flag_prints_version_and_exits(capsys: pytest.CaptureFixture[str]) -> None:
    from docs_sync.cli import main

    with pytest.raises(SystemExit) as exc_info:
        main(["--version"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert __version__ in captured.out


# ---------------------------------------------------------------------------
# --help
# ---------------------------------------------------------------------------


def test_help_flag_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    from docs_sync.cli import main

    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0
    captured = capsys.readouterr()
    assert "docs-sync" in captured.out


# ---------------------------------------------------------------------------
# Missing config file → exit 1
# ---------------------------------------------------------------------------


def test_missing_config_exits_1() -> None:
    from docs_sync.cli import main

    with pytest.raises(SystemExit) as exc_info:
        main(["--config", "nonexistent/path/sync.yaml"])
    assert exc_info.value.code == 1


# ---------------------------------------------------------------------------
# ConfigError → exit 1
# ---------------------------------------------------------------------------


def test_config_error_exits_1() -> None:
    from docs_sync.cli import main
    from docs_sync.config import ConfigError

    with (
        patch("docs_sync.cli.ConfigLoader") as mock_loader_cls,
        pytest.raises(SystemExit) as exc_info,
    ):
        mock_loader_cls.return_value.resolve.side_effect = ConfigError("bad config")
        main(["--config", "config/sync.yaml"])
    assert exc_info.value.code == 1


# ---------------------------------------------------------------------------
# Unhandled exception in _run → exit 2 (FND-007)
# ---------------------------------------------------------------------------


def test_unhandled_exception_exits_2() -> None:
    from docs_sync.cli import main

    with (
        patch("docs_sync.cli._run", side_effect=RuntimeError("boom")),
        pytest.raises(SystemExit) as exc_info,
    ):
        main(["--config", "config/sync.yaml"])
    assert exc_info.value.code == 2


# ---------------------------------------------------------------------------
# Happy path: dry-run with mocked orchestrator → exit 0
# ---------------------------------------------------------------------------


def test_dry_run_exits_0() -> None:
    from docs_sync.cli import main
    from docs_sync.orchestrator import RunResult

    mock_config = MagicMock()
    mock_config.dry_run = True
    mock_config.reports_dir = "reports"
    mock_config.state_file = "state/docs_sync_state.json"
    mock_config.confluence_base_url = "https://confluence.example.com"

    mock_result = RunResult(exit_code=0, total=2, synced=2)

    with (
        patch("docs_sync.cli.ConfigLoader") as mock_loader_cls,
        patch("docs_sync.cli.StateManager"),
        patch("docs_sync.cli.ConfluenceClient"),
        patch("docs_sync.cli.ConflictDetector"),
        patch("docs_sync.cli.SyncOrchestrator") as mock_orch_cls,
        pytest.raises(SystemExit) as exc_info,
    ):
        mock_loader_cls.return_value.resolve.return_value = mock_config
        mock_orch_cls.return_value.run.return_value = mock_result
        main(["--dry-run"])
    assert exc_info.value.code == 0


# ---------------------------------------------------------------------------
# Happy path: failures/conflicts → exit 1
# ---------------------------------------------------------------------------


def test_failures_exit_1() -> None:
    from docs_sync.cli import main
    from docs_sync.orchestrator import RunResult

    mock_config = MagicMock()
    mock_config.reports_dir = "reports"
    mock_config.state_file = "state/docs_sync_state.json"
    mock_config.confluence_base_url = "https://confluence.example.com"

    mock_result = RunResult(exit_code=1, total=2, synced=1, failed=1)

    with (
        patch("docs_sync.cli.ConfigLoader") as mock_loader_cls,
        patch("docs_sync.cli.StateManager"),
        patch("docs_sync.cli.ConfluenceClient"),
        patch("docs_sync.cli.ConflictDetector"),
        patch("docs_sync.cli.SyncOrchestrator") as mock_orch_cls,
        pytest.raises(SystemExit) as exc_info,
    ):
        mock_loader_cls.return_value.resolve.return_value = mock_config
        mock_orch_cls.return_value.run.return_value = mock_result
        main([])
    assert exc_info.value.code == 1


# ---------------------------------------------------------------------------
# --output-dir override applied to config
# ---------------------------------------------------------------------------


def test_output_dir_override_applied() -> None:
    from docs_sync.cli import main
    from docs_sync.orchestrator import RunResult

    mock_config = MagicMock()
    mock_config.reports_dir = "reports"
    mock_config.state_file = "state/docs_sync_state.json"
    mock_config.confluence_base_url = "https://confluence.example.com"

    mock_result = RunResult(exit_code=0)

    with (
        patch("docs_sync.cli.ConfigLoader") as mock_loader_cls,
        patch("docs_sync.cli.StateManager"),
        patch("docs_sync.cli.ConfluenceClient"),
        patch("docs_sync.cli.ConflictDetector"),
        patch("docs_sync.cli.SyncOrchestrator") as mock_orch_cls,
        pytest.raises(SystemExit),
    ):
        mock_loader_cls.return_value.resolve.return_value = mock_config
        mock_orch_cls.return_value.run.return_value = mock_result
        main(["--output-dir", "custom/reports"])

    assert mock_config.reports_dir == "custom/reports"


# ---------------------------------------------------------------------------
# --dry-run flag forwarded to argparse Namespace (config.dry_run)
# ---------------------------------------------------------------------------


def test_dry_run_flag_sets_config_dry_run() -> None:
    from docs_sync.cli import _build_parser

    parser = _build_parser()
    args = parser.parse_args(["--dry-run"])
    assert args.dry_run is True


def test_dry_run_false_by_default() -> None:
    from docs_sync.cli import _build_parser

    parser = _build_parser()
    args = parser.parse_args([])
    assert args.dry_run is False


def test_force_flag_sets_config_force() -> None:
    from docs_sync.cli import _build_parser

    parser = _build_parser()
    args = parser.parse_args(["--force"])
    assert args.force is True


def test_log_level_flag_accepted() -> None:
    from docs_sync.cli import _build_parser

    parser = _build_parser()
    args = parser.parse_args(["--log-level", "DEBUG"])
    assert args.log_level == "DEBUG"
