"""Tests for the Document Collector component.

REQ-001: Supported document types — Markdown, docstrings, OpenAPI.
REQ-002: Configurable exclusion paths — default patterns always honoured.
REQ-003: Git repository as source of truth — complete path set returned.
REQ-025: Traceability — every test references its REQ.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from docs_sync.collector import DocumentCollector, _sha256
from docs_sync.config import DEFAULT_EXCLUDE_PATTERNS, Config
from docs_sync.models import DocType

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def base_config(tmp_path: Path) -> Config:
    """Config pointing at tmp_path with default exclusions."""
    cfg = Config()
    cfg.repo_root = str(tmp_path)
    cfg.exclude_patterns = list(DEFAULT_EXCLUDE_PATTERNS)
    return cfg


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Happy-path: Markdown collection (REQ-001)
# ---------------------------------------------------------------------------


class TestMarkdownCollection:
    """REQ-001 — Markdown files are collected verbatim."""

    def test_single_md_file_collected(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — A single .md file produces one Document."""
        _write(tmp_path / "README.md", "# Hello\n\nWorld")
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 1
        assert docs[0].doc_type == DocType.MARKDOWN
        assert docs[0].path == "README.md"

    def test_md_content_verbatim(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Document.content equals the file content."""
        content = "# Title\n\nSome **bold** text."
        _write(tmp_path / "doc.md", content)
        docs = DocumentCollector().collect(base_config)
        assert docs[0].content == content

    def test_md_checksum_populated(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Document.checksum is the SHA-256 of the content."""
        content = "# Checksum test"
        _write(tmp_path / "check.md", content)
        docs = DocumentCollector().collect(base_config)
        assert docs[0].checksum == _sha256(content)

    def test_nested_md_file_collected(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Markdown files in subdirectories are found."""
        _write(tmp_path / "docs" / "guide.md", "# Guide")
        docs = DocumentCollector().collect(base_config)
        assert any(d.path == "docs/guide.md" for d in docs)

    def test_multiple_md_files(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — All .md files in the tree are returned."""
        _write(tmp_path / "a.md", "a")
        _write(tmp_path / "sub" / "b.md", "b")
        _write(tmp_path / "sub" / "deep" / "c.md", "c")
        docs = DocumentCollector().collect(base_config)
        paths = {d.path for d in docs}
        assert paths == {"a.md", "sub/b.md", "sub/deep/c.md"}


# ---------------------------------------------------------------------------
# Happy-path: Python docstring extraction (REQ-001)
# ---------------------------------------------------------------------------


class TestDocstringExtraction:
    """REQ-001 — Python docstrings extracted via AST."""

    def test_module_docstring_extracted(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Module-level docstring appears in Document.content."""
        _write(
            tmp_path / "mymodule.py",
            '"""Module docstring."""\n\ndef foo(): pass\n',
        )
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 1
        assert docs[0].doc_type == DocType.DOCSTRING
        assert "Module docstring." in docs[0].content

    def test_function_docstring_extracted(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Function-level docstring appears in Document.content."""
        _write(
            tmp_path / "funcs.py",
            'def add(a, b):\n    """Add two numbers."""\n    return a + b\n',
        )
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 1
        assert "Add two numbers." in docs[0].content

    def test_class_docstring_extracted(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Class-level docstring appears in Document.content."""
        _write(
            tmp_path / "cls.py",
            'class Foo:\n    """Foo class."""\n    pass\n',
        )
        docs = DocumentCollector().collect(base_config)
        assert "Foo class." in docs[0].content

    def test_py_file_without_docstrings_skipped(
        self, tmp_path: Path, base_config: Config
    ) -> None:
        """REQ-001 — .py file with no docstrings yields no Document."""
        _write(tmp_path / "nodoc.py", "x = 1\ny = 2\n")
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 0

    def test_source_metadata_module_name(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — source_metadata['module'] is the stem of the .py file."""
        _write(tmp_path / "utils.py", '"""Utility functions."""\n')
        docs = DocumentCollector().collect(base_config)
        assert docs[0].source_metadata.get("module") == "utils"


# ---------------------------------------------------------------------------
# Happy-path: OpenAPI collection (REQ-001)
# ---------------------------------------------------------------------------


class TestOpenAPICollection:
    """REQ-001 — OpenAPI/Swagger specs are collected."""

    def test_openapi_yaml_collected(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — openapi.yaml with 'openapi' key is collected."""
        spec = {"openapi": "3.0.0", "info": {"title": "My API", "version": "1.0"}, "paths": {}}
        _write(tmp_path / "openapi.yaml", yaml.dump(spec))
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 1
        assert docs[0].doc_type == DocType.OPENAPI
        assert docs[0].source_metadata.get("title") == "My API"

    def test_openapi_json_collected(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — openapi.json is collected."""
        import json as _json

        spec = {"openapi": "3.0.0", "info": {"title": "JSON API", "version": "1"}, "paths": {}}
        _write(tmp_path / "openapi.json", _json.dumps(spec))
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 1
        assert docs[0].doc_type == DocType.OPENAPI

    def test_non_openapi_yaml_skipped(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Generic YAML without 'openapi'/'swagger' key is skipped."""
        _write(tmp_path / "config.yaml", "key: value\nother: 123\n")
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 0


# ---------------------------------------------------------------------------
# Happy-path: Exclusion patterns (REQ-002)
# ---------------------------------------------------------------------------


class TestExclusionPatterns:
    """REQ-002 — Default and operator exclusion patterns are honoured."""

    def test_env_dir_excluded(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-002 — Files under .env/ are never collected."""
        _write(tmp_path / ".env" / "jira.env", "JIRA_API_TOKEN=secret")
        _write(tmp_path / "README.md", "# Docs")
        docs = DocumentCollector().collect(base_config)
        paths = {d.path for d in docs}
        assert "README.md" in paths
        assert not any(".env" in p for p in paths)

    def test_node_modules_excluded(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-002 — Files under node_modules/ are never collected."""
        _write(tmp_path / "node_modules" / "pkg" / "README.md", "# pkg")
        _write(tmp_path / "README.md", "# Root")
        docs = DocumentCollector().collect(base_config)
        paths = {d.path for d in docs}
        assert "README.md" in paths
        assert not any("node_modules" in p for p in paths)

    def test_pyc_files_excluded(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-002 — .pyc files (even if renamed to .md) are excluded via pattern."""
        _write(tmp_path / "module.pyc", "bytecode")
        _write(tmp_path / "good.md", "# Good")
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 1
        assert docs[0].path == "good.md"

    def test_custom_exclusion_pattern_respected(
        self, tmp_path: Path, base_config: Config
    ) -> None:
        """REQ-002 — Operator-specified glob patterns are honoured."""
        _write(tmp_path / "docs" / "generated" / "api.md", "# Generated")
        _write(tmp_path / "docs" / "manual.md", "# Manual")
        cfg = replace(
            base_config,
            exclude_patterns=base_config.exclude_patterns + ["docs/generated/**"],
        )
        docs = DocumentCollector().collect(cfg)
        paths = {d.path for d in docs}
        assert "docs/manual.md" in paths
        assert "docs/generated/api.md" not in paths

    def test_venv_excluded(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-002 — .venv/ virtual-environment directory is excluded."""
        _write(tmp_path / ".venv" / "lib" / "site.md", "# site")
        _write(tmp_path / "README.md", "# Root")
        docs = DocumentCollector().collect(base_config)
        paths = {d.path for d in docs}
        assert not any(".venv" in p for p in paths)


# ---------------------------------------------------------------------------
# Happy-path: Complete path set (REQ-003)
# ---------------------------------------------------------------------------


class TestCompletePathSet:
    """REQ-003 — collect() returns the full discovery set for deletion detection."""

    def test_mixed_types_all_returned(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-003 — All supported types returned in one call."""
        _write(tmp_path / "README.md", "# Docs")
        _write(tmp_path / "utils.py", '"""Utils."""\n')
        spec = {"openapi": "3.0.0", "info": {"title": "API", "version": "1"}, "paths": {}}
        _write(tmp_path / "openapi.yaml", yaml.dump(spec))
        docs = DocumentCollector().collect(base_config)
        doc_types = {d.doc_type for d in docs}
        assert DocType.MARKDOWN in doc_types
        assert DocType.DOCSTRING in doc_types
        assert DocType.OPENAPI in doc_types

    def test_empty_directory_returns_empty_list(
        self, tmp_path: Path, base_config: Config
    ) -> None:
        """REQ-003 — Empty repository root yields empty list, no exception."""
        docs = DocumentCollector().collect(base_config)
        assert docs == []

    def test_unsupported_files_not_in_result(
        self, tmp_path: Path, base_config: Config
    ) -> None:
        """REQ-001 — Unsupported file types (.txt, .csv) absent from result."""
        _write(tmp_path / "data.csv", "a,b,c")
        _write(tmp_path / "notes.txt", "some notes")
        _write(tmp_path / "README.md", "# Read me")
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 1
        assert docs[0].path == "README.md"


# ---------------------------------------------------------------------------
# Error-path tests
# ---------------------------------------------------------------------------


class TestErrorHandling:
    """Error paths — per-file failures do not abort collection."""

    def test_syntax_error_py_skipped(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Python file with syntax error is skipped without raising."""
        _write(tmp_path / "broken.py", '"""Docs"""\ndef oops(\n')
        _write(tmp_path / "good.md", "# Good")
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 1
        assert docs[0].path == "good.md"

    def test_invalid_openapi_yaml_skipped(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Malformed OpenAPI YAML is skipped without raising."""
        _write(tmp_path / "openapi.yaml", "openapi: [unclosed")
        _write(tmp_path / "README.md", "# Good")
        docs = DocumentCollector().collect(base_config)
        assert len(docs) == 1
        assert docs[0].path == "README.md"

    def test_checksum_uniqueness(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-001 — Different content produces different checksums."""
        _write(tmp_path / "a.md", "content A")
        _write(tmp_path / "b.md", "content B")
        docs = DocumentCollector().collect(base_config)
        checksums = [d.checksum for d in docs]
        assert len(set(checksums)) == len(checksums), "Checksums should be unique"

    def test_checksum_is_64_hex_chars(self, tmp_path: Path, base_config: Config) -> None:
        """REQ-008 — SHA-256 checksum is a 64-character lowercase hex string."""
        _write(tmp_path / "doc.md", "# Hello")
        docs = DocumentCollector().collect(base_config)
        cs = docs[0].checksum
        assert len(cs) == 64
        assert cs == cs.lower()
        int(cs, 16)  # raises ValueError if not hex
