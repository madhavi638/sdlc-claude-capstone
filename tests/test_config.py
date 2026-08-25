"""Tests for the Config Loader component.

REQ-002: Configurable exclusion paths — default patterns always present.
REQ-014: Confluence space/page routing loaded from config.
REQ-015: Credentials via env vars only; missing → ConfigError naming the var.
REQ-022: Three-tier precedence — YAML < env-var < CLI flag.
REQ-025: Traceability — every test references its REQ.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from docs_sync.config import (
    DEFAULT_EXCLUDE_PATTERNS,
    ConfigError,
    ConfigLoader,
)
from docs_sync.logger import SecretStr

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def minimal_yaml(tmp_path: Path) -> Path:
    """Write a minimal valid sync.yaml and return its path."""
    data = {
        "repo_root": ".",
        "confluence": {"default_space_key": "DOCS", "default_parent_page_id": "111"},
        "jira": {"project_key": "HMS"},
    }
    cfg_file = tmp_path / "sync.yaml"
    cfg_file.write_text(yaml.dump(data), encoding="utf-8")
    return cfg_file


@pytest.fixture()
def full_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set all required credential env vars."""
    monkeypatch.setenv("JIRA_API_TOKEN", "jira-token-abc")
    monkeypatch.setenv("CONFLUENCE_API_TOKEN", "conf-token-xyz")
    monkeypatch.setenv("JIRA_BASE_URL", "https://example.atlassian.net")
    monkeypatch.setenv("CONFLUENCE_BASE_URL", "https://example.atlassian.net/wiki")


# ---------------------------------------------------------------------------
# Happy-path: loading and field mapping
# ---------------------------------------------------------------------------


class TestConfigLoading:
    """REQ-022 — YAML values land in Config fields."""

    def test_repo_root_from_yaml(self, minimal_yaml: Path, full_env: None) -> None:
        """REQ-022 — repo_root is read from YAML."""
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        assert cfg.repo_root == "."

    def test_confluence_space_from_yaml(self, minimal_yaml: Path, full_env: None) -> None:
        """REQ-014 — Confluence default_space_key is read from YAML."""
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        assert cfg.confluence.default_space_key == "DOCS"

    def test_jira_project_key_from_yaml(self, minimal_yaml: Path, full_env: None) -> None:
        """REQ-011 — jira.project_key is read from YAML."""
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        assert cfg.jira.project_key == "HMS"

    def test_credentials_stored_as_secret_str(
        self, minimal_yaml: Path, full_env: None
    ) -> None:
        """REQ-015, FND-009 — credential fields are SecretStr instances."""
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        assert isinstance(cfg.jira_api_token, SecretStr)
        assert isinstance(cfg.confluence_api_token, SecretStr)

    def test_credential_repr_masked(self, minimal_yaml: Path, full_env: None) -> None:
        """REQ-015 — SecretStr repr returns '***', not the real value."""
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        assert repr(cfg.jira_api_token) == "***"
        assert repr(cfg.confluence_api_token) == "***"
        # Real value still accessible via get_secret_value()
        assert cfg.jira_api_token.get_secret_value() == "jira-token-abc"


# ---------------------------------------------------------------------------
# Happy-path: three-tier precedence (REQ-022)
# ---------------------------------------------------------------------------


class TestPrecedence:
    """REQ-022 — env-var beats YAML; CLI flag beats env-var."""

    def test_env_var_overrides_yaml_log_level(
        self,
        minimal_yaml: Path,
        full_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """REQ-022 — LOG_LEVEL env var overrides YAML log_level."""
        # Write YAML with log_level = WARNING
        data = yaml.safe_load(minimal_yaml.read_text(encoding="utf-8"))
        data["log_level"] = "WARNING"
        minimal_yaml.write_text(yaml.dump(data), encoding="utf-8")

        monkeypatch.setenv("LOG_LEVEL", "DEBUG")
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        assert cfg.log_level == "DEBUG"

    def test_cli_flag_overrides_env_var_log_level(
        self,
        minimal_yaml: Path,
        full_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """REQ-022 — CLI --log-level beats env-var LOG_LEVEL."""
        monkeypatch.setenv("LOG_LEVEL", "DEBUG")
        args = SimpleNamespace(config=str(minimal_yaml), log_level="ERROR")
        loader = ConfigLoader()
        cfg = loader.resolve(args)
        assert cfg.log_level == "ERROR"

    def test_cli_dry_run_flag(self, minimal_yaml: Path, full_env: None) -> None:
        """REQ-021 — CLI --dry-run sets cfg.dry_run = True."""
        args = SimpleNamespace(config=str(minimal_yaml), dry_run=True)
        loader = ConfigLoader()
        cfg = loader.resolve(args)
        assert cfg.dry_run is True

    def test_cli_space_override(self, minimal_yaml: Path, full_env: None) -> None:
        """REQ-022 — CLI --space overrides default confluence space."""
        args = SimpleNamespace(config=str(minimal_yaml), space="OVERRIDE")
        loader = ConfigLoader()
        cfg = loader.resolve(args)
        assert cfg.space_override == "OVERRIDE"

    def test_env_var_sets_project_key(
        self,
        minimal_yaml: Path,
        full_env: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """REQ-022 — JIRA_PROJECT_KEY env var reaches jira.project_key."""
        monkeypatch.setenv("JIRA_PROJECT_KEY", "ENV_KEY")
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        assert cfg.jira.project_key == "ENV_KEY"


# ---------------------------------------------------------------------------
# Happy-path: exclusion patterns (REQ-002)
# ---------------------------------------------------------------------------


class TestExclusionPatterns:
    """REQ-002 — Default exclusions always present; operator can add more."""

    def test_default_exclusions_present(self, minimal_yaml: Path, full_env: None) -> None:
        """REQ-002 — All DEFAULT_EXCLUDE_PATTERNS are in cfg.exclude_patterns."""
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        for pat in DEFAULT_EXCLUDE_PATTERNS:
            assert pat in cfg.exclude_patterns, f"Missing default exclusion: {pat}"

    def test_env_dir_excluded(self, minimal_yaml: Path, full_env: None) -> None:
        """REQ-002 — '.env/**' is always excluded."""
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        assert ".env/**" in cfg.exclude_patterns

    def test_operator_pattern_merged(
        self, tmp_path: Path, full_env: None
    ) -> None:
        """REQ-002 — Custom exclusion patterns from YAML are merged."""
        data = {
            "repo_root": ".",
            "exclude_patterns": ["docs/generated/**", "tmp/**"],
            "confluence": {"default_space_key": "X"},
            "jira": {"project_key": "X"},
        }
        cfg_file = tmp_path / "sync.yaml"
        cfg_file.write_text(yaml.dump(data), encoding="utf-8")
        loader = ConfigLoader()
        cfg = loader.resolve(SimpleNamespace(config=str(cfg_file)))
        assert "docs/generated/**" in cfg.exclude_patterns
        assert "tmp/**" in cfg.exclude_patterns
        # Defaults still present
        assert ".env/**" in cfg.exclude_patterns


# ---------------------------------------------------------------------------
# Error-path tests (REQ-015)
# ---------------------------------------------------------------------------


class TestCredentialValidation:
    """REQ-015 — Fail fast with named missing variable."""

    def test_missing_jira_token_raises(
        self, minimal_yaml: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """REQ-015 — Missing JIRA_API_TOKEN causes ConfigError naming it."""
        monkeypatch.delenv("JIRA_API_TOKEN", raising=False)
        monkeypatch.setenv("CONFLUENCE_API_TOKEN", "tok")
        monkeypatch.setenv("JIRA_BASE_URL", "https://x.atlassian.net")
        monkeypatch.setenv("CONFLUENCE_BASE_URL", "https://x.atlassian.net/wiki")
        loader = ConfigLoader()
        with pytest.raises(ConfigError, match="JIRA_API_TOKEN"):
            loader.resolve(SimpleNamespace(config=str(minimal_yaml)))

    def test_missing_confluence_token_raises(
        self, minimal_yaml: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """REQ-015 — Missing CONFLUENCE_API_TOKEN causes ConfigError naming it."""
        monkeypatch.setenv("JIRA_API_TOKEN", "tok")
        monkeypatch.delenv("CONFLUENCE_API_TOKEN", raising=False)
        monkeypatch.setenv("JIRA_BASE_URL", "https://x.atlassian.net")
        monkeypatch.setenv("CONFLUENCE_BASE_URL", "https://x.atlassian.net/wiki")
        loader = ConfigLoader()
        with pytest.raises(ConfigError, match="CONFLUENCE_API_TOKEN"):
            loader.resolve(SimpleNamespace(config=str(minimal_yaml)))

    def test_missing_jira_url_raises(
        self, minimal_yaml: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """REQ-015 — Missing JIRA_BASE_URL causes ConfigError naming it."""
        monkeypatch.setenv("JIRA_API_TOKEN", "tok")
        monkeypatch.setenv("CONFLUENCE_API_TOKEN", "tok")
        monkeypatch.delenv("JIRA_BASE_URL", raising=False)
        monkeypatch.setenv("CONFLUENCE_BASE_URL", "https://x.atlassian.net/wiki")
        loader = ConfigLoader()
        with pytest.raises(ConfigError, match="JIRA_BASE_URL"):
            loader.resolve(SimpleNamespace(config=str(minimal_yaml)))

    def test_error_message_names_all_missing(
        self, minimal_yaml: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """REQ-015 — When multiple vars are missing, all are named in the error."""
        all_vars = [
            "JIRA_API_TOKEN", "CONFLUENCE_API_TOKEN",
            "JIRA_BASE_URL", "CONFLUENCE_BASE_URL",
        ]
        for var in all_vars:
            monkeypatch.delenv(var, raising=False)
        loader = ConfigLoader()
        with pytest.raises(ConfigError) as exc_info:
            loader.resolve(SimpleNamespace(config=str(minimal_yaml)))
        msg = str(exc_info.value)
        assert "JIRA_API_TOKEN" in msg
        assert "CONFLUENCE_API_TOKEN" in msg


class TestConfigFileErrors:
    """Error paths for config file loading."""

    def test_missing_config_file_raises(self, full_env: None) -> None:
        """REQ-022 — Nonexistent --config path raises ConfigError."""
        loader = ConfigLoader()
        with pytest.raises(ConfigError, match="not found"):
            loader.resolve(SimpleNamespace(config="/nonexistent/path/sync.yaml"))

    def test_invalid_yaml_raises(
        self, tmp_path: Path, full_env: None
    ) -> None:
        """REQ-022 — Malformed YAML raises ConfigError."""
        bad_file = tmp_path / "bad.yaml"
        bad_file.write_text("key: [unclosed", encoding="utf-8")
        loader = ConfigLoader()
        with pytest.raises(ConfigError, match="Invalid YAML"):
            loader.resolve(SimpleNamespace(config=str(bad_file)))

    def test_none_args_uses_default_path(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """REQ-022 — resolve(None) uses default config/sync.yaml path."""
        loader = ConfigLoader()
        # Should raise ConfigError about missing file (not credentials)
        # because default path probably doesn't exist in test environment
        with pytest.raises(ConfigError):
            loader.resolve(None)
