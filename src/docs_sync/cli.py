"""CLI Entry Point — argparse-based command-line interface for docs-sync.

Registered as 'docs-sync' in pyproject.toml [project.scripts].

Exit codes (FND-007):
  0 — sync completed, no failures or conflicts
  1 — sync completed with failures or conflicts, or config/validation error
  2 — unhandled exception (full stack trace logged at ERROR level)

Flags:
  --config       Path to sync YAML configuration file (default: config/sync.yaml)
  --dry-run      Log intended Confluence writes without executing them (REQ-019)
  --force        Re-sync all documents even if unchanged
  --output-dir   Override the reports output directory
  --log-level    Override log level (DEBUG, INFO, WARNING, ERROR)
  --version      Print the package version and exit
"""

from __future__ import annotations

import argparse
import sys

from docs_sync import __version__
from docs_sync.collector import DocumentCollector
from docs_sync.config import ConfigError, ConfigLoader
from docs_sync.conflict_detector import ConflictDetector
from docs_sync.confluence_client import ConfluenceClient
from docs_sync.logger import get_logger
from docs_sync.orchestrator import SyncOrchestrator
from docs_sync.reporter import ReportGenerator
from docs_sync.secret_scanner import SecretScanner
from docs_sync.state import StateManager

_logger = get_logger("cli")


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="docs-sync",
        description=(
            "Automated Documentation Sync — synchronises repository documents "
            "to Confluence pages."
        ),
    )
    parser.add_argument(
        "--config",
        default="config/sync.yaml",
        metavar="PATH",
        help="Path to the sync YAML configuration file (default: config/sync.yaml)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Log intended Confluence writes without executing them",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="Re-sync all documents even if content is unchanged",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        metavar="DIR",
        help="Override the reports output directory",
    )
    parser.add_argument(
        "--log-level",
        default=None,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        metavar="LEVEL",
        help="Override log level (DEBUG, INFO, WARNING, ERROR)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    return parser


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> None:
    """Parse CLI arguments, build all pipeline components, run the sync.

    Calls ``sys.exit`` with the result code (0, 1, or 2).

    Args:
        argv: Argument list override.  When ``None``, ``sys.argv[1:]`` is used.
              Injected in tests to avoid touching the real sys.argv.
    """
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        exit_code = _run(args)
    except Exception as exc:  # noqa: BLE001  — FND-007 top-level handler
        _logger.error(
            "Unhandled exception — aborting sync",
            extra={"error": str(exc)},
            exc_info=True,
        )
        sys.exit(2)

    sys.exit(exit_code)


# ---------------------------------------------------------------------------
# Internal orchestration
# ---------------------------------------------------------------------------


def _run(args: argparse.Namespace) -> int:
    """Build config + components, execute sync, return exit code."""
    # Load configuration (may raise ConfigError)
    try:
        config = ConfigLoader().resolve(args)
    except ConfigError as exc:
        _logger.error("Configuration error", extra={"error": str(exc)})
        return 1

    # Apply output-dir override if supplied
    if args.output_dir:
        config.reports_dir = args.output_dir

    # Wire up pipeline components
    state_manager = StateManager(config.state_file)
    confluence_client = ConfluenceClient(config)
    conflict_detector = ConflictDetector(
        confluence_client=confluence_client,
        state_manager=state_manager,
        confluence_base_url=config.confluence_base_url,
    )

    orchestrator = SyncOrchestrator(
        collector=DocumentCollector(),
        state_manager=state_manager,
        confluence_client=confluence_client,
        conflict_detector=conflict_detector,
        secret_scanner=SecretScanner(),
        report_generator=ReportGenerator(),
    )

    result = orchestrator.run(config)
    return result.exit_code
