"""Output writer: serialise a :class:`~semant_ne.models.DocumentResult` to JSON."""

from __future__ import annotations

import json
from pathlib import Path

from semant_ne.models import DocumentResult


def write_document_result(result: DocumentResult, output_path: Path) -> None:
    """Write *result* to *output_path* as indented JSON.

    The parent directory is created if it does not exist.
    The file is written atomically via a temporary name and then renamed
    to avoid partially-written outputs on errors.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".tmp.json")
    data = result.model_dump(mode="json", exclude_none=False)
    tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp_path.replace(output_path)


def load_document_result(path: Path) -> DocumentResult:
    """Load a previously saved :class:`DocumentResult` from *path*."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return DocumentResult.model_validate(raw)
