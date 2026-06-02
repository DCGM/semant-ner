"""Validation utilities for semant-ne outputs.

Currently provides:
- JSON schema validation of output files
- Internal consistency checks on :class:`~semant_ne.models.DocumentResult`
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import ValidationError

from semant_ne.models import DocumentResult


class ValidationReport:
    """Collection of errors and warnings produced by validation."""

    def __init__(self) -> None:
        self.errors: list[str] = []
        self.warnings: list[str] = []

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0

    def __str__(self) -> str:
        lines = []
        for e in self.errors:
            lines.append(f"ERROR: {e}")
        for w in self.warnings:
            lines.append(f"WARNING: {w}")
        return "\n".join(lines) if lines else "OK"


def validate_document_result(result: DocumentResult) -> ValidationReport:
    """Run internal consistency checks on a :class:`DocumentResult`.

    Checks include:
    - All mention_ids referenced by local entities exist in ``result.mentions``.
    - All local_entity_ids referenced by mentions exist in ``result.unique_entities``.
    - No duplicate mention_ids.
    - No duplicate local_entity_ids.
    - Every prepared_page has at least one block.
    """
    report = ValidationReport()

    mention_ids = {m.mention_id for m in result.mentions}
    entity_ids = {e.local_entity_id for e in result.unique_entities}

    # Duplicate checks
    if len(mention_ids) < len(result.mentions):
        report.errors.append("Duplicate mention_ids detected.")

    if len(entity_ids) < len(result.unique_entities):
        report.errors.append("Duplicate local_entity_ids detected.")

    # Cross-reference mentions → entities
    for mention in result.mentions:
        if mention.local_entity_id and mention.local_entity_id not in entity_ids:
            report.errors.append(
                f"Mention {mention.mention_id!r} references unknown "
                f"local_entity_id {mention.local_entity_id!r}."
            )

    # Cross-reference entities → mentions
    for entity in result.unique_entities:
        for mid in entity.mentions:
            if mid not in mention_ids:
                report.errors.append(
                    f"Entity {entity.local_entity_id!r} references unknown mention_id {mid!r}."
                )

    # Prepared pages
    for pp in result.prepared_pages:
        if not pp.blocks:
            report.warnings.append(f"Page {pp.page_id!r} has no prepared blocks.")

    return report


def validate_output_file(path: Path) -> ValidationReport:
    """Load and validate a saved document result JSON file at *path*."""
    report = ValidationReport()

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        report.errors.append(f"Cannot read or parse file: {exc}")
        return report

    # Check schema_version
    sv = raw.get("schema_version")
    if sv != "semant-ne-document-v2":
        report.warnings.append(f"Unexpected schema_version: {sv!r}")

    try:
        result = DocumentResult.model_validate(raw)
    except ValidationError as exc:
        for error in exc.errors():
            loc = " → ".join(str(l) for l in error["loc"])
            report.errors.append(f"Schema error at {loc}: {error['msg']}")
        return report

    # Run internal checks
    internal = validate_document_result(result)
    report.errors.extend(internal.errors)
    report.warnings.extend(internal.warnings)

    return report
