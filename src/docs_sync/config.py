"""Config Loader — resolves YAML + env-var + CLI flag overrides into a Config dataclass.

REQ-002: Configurable exclusion paths (default exclusions always present).
REQ-014: Confluence space / page routing read from config.
REQ-015: All credentials via env vars; fail-fast on missing values.
REQ-022: Three-tier precedence — YAML < env-var < CLI flag (highest).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from docs_sync.logger import SecretStr

# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------


class ConfigError(Exception):
    """Raised when configuration is invalid or incomplete."""


# ---------------------------------------------------------------------------
# Sub-configs
# ---------------------------------------------------------------------------


@dataclass
class RetryConfig:
    max_attempts: int = 3
    max_wait_seconds: int = 60


@dataclass
class JiraConfig:
    project_key: str = ""
    issue_types: list[str] = field(default_factory=lambda: ["Epic", "Story", "Task"])


@dataclass
class ConfluenceRouteConfig:
    """Maps a path glob to a Confluence space + parent page."""

    pattern: str
    space_key: str
    parent_page_id: str


@dataclass
class ConfluenceConfig:
    default_space_key: str = ""
    default_parent_page_id: str = ""
    routes: list[ConfluenceRouteConfig] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Default exclusion patterns (REQ-002, REQ-015)
# ---------------------------------------------------------------------------

DEFAULT_EXCLUDE_PATTERNS: list[str] = [
    ".env/**",
    ".env/jira.env",
    "node_modules/**",
    ".venv/**",
    "venv/**",
    "env/**",
    "__pycache__/**",
    "**/__pycache__/**",
    "**/*.pyc",
    "dist/**",
    "build/**",
    ".git/**",
    "*.egg-info/**",
    "**/*.egg-info/**",
    "state/.state.lock",
]

# ---------------------------------------------------------------------------
# Required environment variable names (REQ-015)
# ---------------------------------------------------------------------------

_REQUIRED_ENV_VARS = [
    "JIRA_API_TOKEN",
    "CONFLUENCE_API_TOKEN",
    "JIRA_BASE_URL",
    "CONFLUENCE_BASE_URL",
]

# ---------------------------------------------------------------------------
# Main Config dataclass
# ---------------------------------------------------------------------------


@dataclass
class Config:
    """Fully resolved, immutable-style configuration object.

    Credential fields use :class:`~docs_sync.logger.SecretStr` so that
    accidental logging or repr() of this object never exposes secrets (REQ-015,
    FND-009).
    """

    # Credentials — SecretStr to prevent repr leakage (REQ-015, FND-009)
    jira_api_token: SecretStr = field(default_factory=lambda: SecretStr(""))
    confluence_api_token: SecretStr = field(default_factory=lambda: SecretStr(""))

    # Endpoints
    jira_base_url: str = ""
    confluence_base_url: str = ""
    jira_email: str = ""
    confluence_email: str = ""

    # Source
    repo_root: str = "."

    # Exclusions (REQ-002)
    exclude_patterns: list[str] = field(default_factory=lambda: list(DEFAULT_EXCLUDE_PATTERNS))

    # Sub-configs
    jira: JiraConfig = field(default_factory=JiraConfig)
    confluence: ConfluenceConfig = field(default_factory=ConfluenceConfig)
    retry: RetryConfig = field(default_factory=RetryConfig)

    # Templating
    templates_dir: str = ""

    # State / output
    state_file: str = "state/docs_sync_state.json"
    reports_dir: str = "reports"

    # Logging
    log_level: str = "INFO"
    log_file: str = "reports/docs_sync.log"
    log_max_bytes: int = 10 * 1024 * 1024
    log_backup_count: int = 5

    # Runtime flags
    dry_run: bool = False
    force: bool = False
    skip_secret_scan: bool = False
    space_override: str = ""

    # CLI config path (not written to state, used only during resolution)
    config_path: str = "config/sync.yaml"


# ---------------------------------------------------------------------------
# ConfigLoader
# ---------------------------------------------------------------------------


class ConfigLoader:
    """Resolves configuration from YAML file, env vars, and CLI flags.

    Precedence (lowest → highest):
      1. YAML configuration file
      2. Environment variables (loaded from .env/jira.env via python-dotenv)
      3. CLI flags passed as *args* namespace

    Calls :py:meth:`resolve` to get the final :class:`Config` object.
    """

    _ENV_FILE = ".env/jira.env"

    def resolve(self, args: Any = None) -> Config:  # noqa: ANN401
        """Return a fully resolved :class:`Config`.

        Args:
            args: An :class:`argparse.Namespace` (or any object with optional
                attributes) providing CLI flag overrides.  Pass ``None`` when
                no CLI args are available (e.g. in tests).

        Raises:
            ConfigError: If the config file is missing, unreadable, or invalid
                YAML, or if any required credential env var is absent.
        """
        # 1 — Load env file (silently skip if absent — CI injects vars directly)
        load_dotenv(self._ENV_FILE, override=False)

        # 2 — Determine config file path
        config_path = "config/sync.yaml"
        if args is not None:
            config_path = getattr(args, "config", None) or config_path

        # 3 — Parse YAML
        yaml_data = self._load_yaml(config_path)

        # 4 — Build Config from YAML defaults
        cfg = self._from_yaml(yaml_data)
        cfg.config_path = config_path

        # 5 — Apply env-var overrides
        self._apply_env_vars(cfg)

        # 6 — Apply CLI flag overrides (highest precedence)
        if args is not None:
            self._apply_cli_flags(cfg, args)

        # 7 — Validate required credentials (REQ-015)
        self._validate_credentials(cfg)

        # 8 — Ensure default exclusions are always present (REQ-002)
        self._ensure_default_exclusions(cfg)

        return cfg

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _load_yaml(self, path: str) -> dict[str, Any]:
        p = Path(path)
        if not p.exists():
            raise ConfigError(f"Configuration file not found: {path!r}")
        try:
            with p.open(encoding="utf-8") as fh:
                data = yaml.safe_load(fh)
        except yaml.YAMLError as exc:
            raise ConfigError(f"Invalid YAML in {path!r}: {exc}") from exc
        return data or {}

    def _from_yaml(self, data: dict[str, Any]) -> Config:
        cfg = Config()
        if not data:
            return cfg

        cfg.repo_root = str(data.get("repo_root", cfg.repo_root))
        cfg.state_file = str(data.get("state_file", cfg.state_file))
        cfg.reports_dir = str(data.get("reports_dir", cfg.reports_dir))
        cfg.templates_dir = str(data.get("templates_dir", cfg.templates_dir))
        cfg.log_level = str(data.get("log_level", cfg.log_level)).upper()
        cfg.log_file = str(data.get("log_file", cfg.log_file))
        cfg.log_max_bytes = int(data.get("log_max_bytes", cfg.log_max_bytes))
        cfg.log_backup_count = int(data.get("log_backup_count", cfg.log_backup_count))

        # Exclusion patterns — merge YAML list with defaults
        yaml_excludes: list[str] = data.get("exclude_patterns", [])
        cfg.exclude_patterns = list(DEFAULT_EXCLUDE_PATTERNS)
        for pat in yaml_excludes:
            if pat not in cfg.exclude_patterns:
                cfg.exclude_patterns.append(pat)

        # JIRA sub-config
        jira_data: dict[str, Any] = data.get("jira", {})
        cfg.jira = JiraConfig(
            project_key=str(jira_data.get("project_key", "")),
            issue_types=list(jira_data.get("issue_types", ["Epic", "Story", "Task"])),
        )

        # Confluence sub-config
        conf_data: dict[str, Any] = data.get("confluence", {})
        routes: list[ConfluenceRouteConfig] = []
        for r in conf_data.get("routes", []):
            routes.append(
                ConfluenceRouteConfig(
                    pattern=str(r.get("pattern", "")),
                    space_key=str(r.get("space_key", "")),
                    parent_page_id=str(r.get("parent_page_id", "")),
                )
            )
        cfg.confluence = ConfluenceConfig(
            default_space_key=str(conf_data.get("default_space_key", "")),
            default_parent_page_id=str(conf_data.get("default_parent_page_id", "")),
            routes=routes,
        )

        # Retry sub-config
        retry_data: dict[str, Any] = data.get("retry", {})
        cfg.retry = RetryConfig(
            max_attempts=int(retry_data.get("max_attempts", 3)),
            max_wait_seconds=int(retry_data.get("max_wait_seconds", 60)),
        )

        return cfg

    def _apply_env_vars(self, cfg: Config) -> None:
        """Apply environment-variable overrides (layer 2 of precedence)."""
        if token := os.environ.get("JIRA_API_TOKEN"):
            cfg.jira_api_token = SecretStr(token)
        if token := os.environ.get("CONFLUENCE_API_TOKEN"):
            cfg.confluence_api_token = SecretStr(token)
        if val := os.environ.get("JIRA_BASE_URL"):
            cfg.jira_base_url = val
        if val := os.environ.get("CONFLUENCE_BASE_URL"):
            cfg.confluence_base_url = val
        if val := os.environ.get("JIRA_EMAIL"):
            cfg.jira_email = val
        if val := os.environ.get("CONFLUENCE_EMAIL"):
            cfg.confluence_email = val
        if val := os.environ.get("JIRA_PROJECT_KEY"):
            cfg.jira.project_key = val
        if val := os.environ.get("CONFLUENCE_SPACE_KEY"):
            cfg.confluence.default_space_key = val
        if val := os.environ.get("LOG_LEVEL"):
            cfg.log_level = val.upper()

    def _apply_cli_flags(self, cfg: Config, args: Any) -> None:  # noqa: ANN401
        """Apply CLI flag overrides (layer 3 — highest precedence)."""
        if getattr(args, "dry_run", None):
            cfg.dry_run = True
        if getattr(args, "force", None):
            cfg.force = True
        if getattr(args, "skip_secret_scan", None):
            cfg.skip_secret_scan = True
        if space := getattr(args, "space", None):
            cfg.space_override = space
        if log_level := getattr(args, "log_level", None):
            cfg.log_level = log_level.upper()

    def _validate_credentials(self, cfg: Config) -> None:
        """Fail fast if any required credential env var is absent (REQ-015)."""
        missing: list[str] = []

        if not cfg.jira_api_token.get_secret_value():
            missing.append("JIRA_API_TOKEN")
        if not cfg.confluence_api_token.get_secret_value():
            missing.append("CONFLUENCE_API_TOKEN")
        if not cfg.jira_base_url:
            missing.append("JIRA_BASE_URL")
        if not cfg.confluence_base_url:
            missing.append("CONFLUENCE_BASE_URL")

        if missing:
            raise ConfigError(
                f"Missing required credential(s): {', '.join(missing)}. "
                "Set these as environment variables before running docs-sync."
            )

    def _ensure_default_exclusions(self, cfg: Config) -> None:
        """Guarantee all default exclusion patterns are present (REQ-002)."""
        for pat in DEFAULT_EXCLUDE_PATTERNS:
            if pat not in cfg.exclude_patterns:
                cfg.exclude_patterns.append(pat)
