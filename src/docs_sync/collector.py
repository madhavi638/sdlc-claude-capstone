"""Document Collector — discovers and normalises documentation artefacts.

REQ-001: Supports Markdown (.md), Python docstrings (.py via AST),
         and OpenAPI specs (openapi.yaml / openapi.json).
REQ-002: Applies configurable exclusion patterns; default exclusions always
         present (guaranteed by ConfigLoader).
REQ-003: Git repository file system is the authoritative source of truth.
         Returns the complete discovered path set for deletion detection.
"""

from __future__ import annotations

import ast
import fnmatch
import hashlib
import json
import logging
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from docs_sync.models import DocType, Document

if TYPE_CHECKING:
    from docs_sync.config import Config

logger = logging.getLogger("docs_sync.collector")

# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


class DocumentCollector:
    """Walks the repository file system and yields :class:`~docs_sync.models.Document` objects.

    Unsupported file types are silently skipped and logged at DEBUG level.
    File read errors are caught per-file, logged at WARNING level, and the
    file is recorded as ``skipped``.
    """

    def collect(self, config: Config) -> list[Document]:
        """Discover all documentation artefacts under *config.repo_root*.

        Args:
            config: Resolved :class:`~docs_sync.config.Config`.

        Returns:
            A list of :class:`~docs_sync.models.Document` objects for every
            supported file found, in filesystem-traversal order.  The list is
            the authoritative set used by the Sync Orchestrator for deletion
            detection (REQ-003).
        """
        root = Path(config.repo_root).resolve()
        exclude_patterns: list[str] = config.exclude_patterns
        documents: list[Document] = []

        for file_path in self._walk(root):
            rel = file_path.relative_to(root)
            rel_str = rel.as_posix()

            if self._is_excluded(rel_str, exclude_patterns):
                logger.debug("Excluded: %s", rel_str)
                continue

            doc = self._process_file(file_path, rel_str)
            if doc is not None:
                documents.append(doc)

        logger.info(
            "Document collection complete",
            extra={"component": "collector", "count": len(documents)},
        )
        return documents

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _walk(self, root: Path) -> list[Path]:
        """Return all files under *root* in deterministic order."""
        paths: list[Path] = []
        try:
            for item in sorted(root.rglob("*")):
                if item.is_file():
                    paths.append(item)
        except PermissionError as exc:
            logger.warning("Permission denied walking %s: %s", root, exc)
        return paths

    def _is_excluded(self, rel_str: str, patterns: list[str]) -> bool:
        """Return True if *rel_str* matches any exclusion pattern.

        CR-005 fix: added per-component matching so patterns like
        ``**/__pycache__/**`` and ``node_modules/**`` correctly exclude deeply
        nested paths that fnmatch cannot handle with ``**`` semantics.
        """
        parts = rel_str.split("/")
        for pattern in patterns:
            # 1. Direct fnmatch on full relative path (handles simple globs)
            if fnmatch.fnmatch(rel_str, pattern):
                return True
            # 2. Prefix match for "dir/**" patterns
            if pattern.endswith("/**"):
                prefix = pattern[:-3]
                if rel_str == prefix or rel_str.startswith(prefix + "/"):
                    return True
            # 3. Per-component match: extract bare name from "**/<name>/**" and
            #    "**/.<name>" style patterns so any path component can match.
            bare = pattern.lstrip("*").strip("/").rstrip("/**").strip("/")
            if bare:
                for part in parts:
                    if fnmatch.fnmatch(part, bare):
                        return True
        return False

    def _process_file(self, file_path: Path, rel_str: str) -> Document | None:
        """Attempt to read and parse *file_path*; return a Document or None."""
        suffix = file_path.suffix.lower()
        name = file_path.name.lower()

        try:
            if suffix == ".md":
                return self._read_markdown(file_path, rel_str)
            if suffix == ".py":
                return self._extract_docstrings(file_path, rel_str)
            if name in ("openapi.yaml", "openapi.yml", "openapi.json") or (
                suffix in (".yaml", ".yml", ".json")
                and "openapi" in name
            ):
                return self._read_openapi(file_path, rel_str)
        except PermissionError as exc:
            logger.warning("Cannot read %s (permission denied): %s", rel_str, exc)
            return None
        except OSError as exc:
            logger.warning("Cannot read %s (OS error): %s", rel_str, exc)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("Skipping %s due to unexpected error: %s", rel_str, exc)
            return None

        # Unsupported file type — skip silently
        logger.debug("Skipping unsupported file type: %s", rel_str)
        return None

    # ------------------------------------------------------------------
    # File-type handlers
    # ------------------------------------------------------------------

    def _read_markdown(self, file_path: Path, rel_str: str) -> Document:
        content = file_path.read_text(encoding="utf-8", errors="replace")
        return Document(
            path=rel_str,
            content=content,
            doc_type=DocType.MARKDOWN,
            checksum=_sha256(content),
        )

    def _extract_docstrings(self, file_path: Path, rel_str: str) -> Document | None:
        source = file_path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            logger.warning("Skipping %s — syntax error: %s", rel_str, exc)
            return None

        sections: list[str] = []
        module_name = file_path.stem

        # Module docstring
        mod_doc = ast.get_docstring(tree)
        if mod_doc:
            sections.append(f"# Module: {module_name}\n\n{textwrap.dedent(mod_doc)}")

        # Class and function docstrings
        for node in ast.walk(tree):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                doc = ast.get_docstring(node)
                if doc:
                    kind = "Class" if isinstance(node, ast.ClassDef) else "Function"
                    sections.append(
                        f"## {kind}: {node.name}\n\n{textwrap.dedent(doc)}"
                    )

        if not sections:
            logger.debug("No docstrings found in %s — skipping", rel_str)
            return None

        content = "\n\n---\n\n".join(sections)
        return Document(
            path=rel_str,
            content=content,
            doc_type=DocType.DOCSTRING,
            checksum=_sha256(content),
            source_metadata={"module": module_name},
        )

    def _read_openapi(self, file_path: Path, rel_str: str) -> Document | None:
        raw = file_path.read_text(encoding="utf-8", errors="replace")
        try:
            if file_path.suffix.lower() == ".json":
                data = json.loads(raw)
            else:
                data = yaml.safe_load(raw)
        except (yaml.YAMLError, json.JSONDecodeError) as exc:
            logger.warning("Skipping %s — parse error: %s", rel_str, exc)
            return None

        if not isinstance(data, dict):
            logger.debug("Skipping %s — not a mapping", rel_str)
            return None

        # Accept OpenAPI 2.x (swagger) and 3.x
        if "openapi" not in data and "swagger" not in data:
            logger.debug("Skipping %s — not an OpenAPI/Swagger document", rel_str)
            return None

        content = raw
        title = data.get("info", {}).get("title", file_path.stem)
        return Document(
            path=rel_str,
            content=content,
            doc_type=DocType.OPENAPI,
            checksum=_sha256(content),
            source_metadata={"title": str(title)},
        )


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
