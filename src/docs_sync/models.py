"""Shared data models used across the docs_sync pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class DocType(StrEnum):
    """Classification of a collected document."""

    MARKDOWN = "markdown"
    DOCSTRING = "docstring"
    OPENAPI = "openapi"
    JIRA = "jira"
    UNKNOWN = "unknown"


@dataclass
class Document:
    """Normalised representation of a documentation artefact.

    Attributes:
        path: Repository-relative path string (forward-slash separated).
        content: Decoded text content of the document.
        doc_type: Classification of the document source.
        checksum: SHA-256 hex digest of *content* (set by the collector).
        source_metadata: Optional dict for extra source-specific data
            (e.g. JIRA issue key, module name for docstrings).
    """

    path: str
    content: str
    doc_type: DocType
    checksum: str = ""
    source_metadata: dict[str, str] = field(default_factory=dict)
