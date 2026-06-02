"""Tests for the output schema – end-to-end block preparation output."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from semant_ne.block_preparation.simple_ocr_blocks import prepare_blocks_for_page
from semant_ne.config import BlockConfig
from semant_ne.document_loader import load_document
from semant_ne.models import DocumentResult, PreparedPage, RunInfo
from semant_ne.output_writer import load_document_result, write_document_result
from semant_ne.validation import validate_document_result, validate_output_file

FIXTURES = Path(__file__).parent / "fixtures"


def _make_minimal_result() -> DocumentResult:
    """Build a minimal valid DocumentResult for testing."""
    from semant_ne.models import DocumentMetadata, PageMetadata

    meta = DocumentMetadata(
        document_id="test-doc",
        pages=[
            PageMetadata(
                page_id="page_000001",
                page_index=1,
                pagexml_path="test_page.page.xml",
                image_path=None,
            )
        ],
    )
    blocks = prepare_blocks_for_page(
        doc_root=FIXTURES,
        page_id="page_000001",
        page_index=1,
        pagexml_path="test_page.page.xml",
        alto_path=None,
        cfg=BlockConfig(),
    )
    prepared_pages = [
        PreparedPage(
            page_id="page_000001",
            page_index=1,
            blocks=blocks,
        )
    ]
    return DocumentResult(
        document_id="test-doc",
        run=RunInfo(
            run_id="test-run-001",
            started_at="2026-01-01T00:00:00Z",
            finished_at="2026-01-01T00:00:01Z",
            tool_version="0.1.0",
            block_preparation_mode="ocr_blocks_simple",
            weaviate_update_mode="none",
        ),
        document_metadata=meta,
        prepared_pages=prepared_pages,
    )


# ---------------------------------------------------------------------------
# Schema version
# ---------------------------------------------------------------------------


def test_schema_version():
    result = _make_minimal_result()
    assert result.schema_version == "semant-ne-document-v2"


# ---------------------------------------------------------------------------
# Round-trip write / load
# ---------------------------------------------------------------------------


def test_write_and_load(tmp_path: Path):
    result = _make_minimal_result()
    out = tmp_path / "output.json"
    write_document_result(result, out)
    assert out.exists()
    loaded = load_document_result(out)
    assert loaded.document_id == result.document_id
    assert loaded.schema_version == result.schema_version


def test_output_is_valid_json(tmp_path: Path):
    result = _make_minimal_result()
    out = tmp_path / "output.json"
    write_document_result(result, out)
    raw = json.loads(out.read_text())
    assert "schema_version" in raw
    assert "prepared_pages" in raw


def test_prepared_pages_in_output(tmp_path: Path):
    result = _make_minimal_result()
    out = tmp_path / "output.json"
    write_document_result(result, out)
    loaded = load_document_result(out)
    assert len(loaded.prepared_pages) == 1
    assert len(loaded.prepared_pages[0].blocks) > 0


def test_block_text_preserved_in_output(tmp_path: Path):
    result = _make_minimal_result()
    out = tmp_path / "output.json"
    write_document_result(result, out)
    loaded = load_document_result(out)
    all_text = " ".join(b.text for pp in loaded.prepared_pages for b in pp.blocks)
    assert "Hello World" in all_text


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_validation_passes_on_minimal_result():
    result = _make_minimal_result()
    report = validate_document_result(result)
    assert report.ok


def test_validate_output_file(tmp_path: Path):
    result = _make_minimal_result()
    out = tmp_path / "output.json"
    write_document_result(result, out)
    report = validate_output_file(out)
    assert report.ok


def test_validate_detects_invalid_mention_ref():
    from semant_ne.models import (
        DocumentMetadata, EntityType, Mention, TextAnchor, LocalEntity
    )
    result = _make_minimal_result()
    result.mentions = [
        Mention(
            mention_id="m_001",
            local_entity_id="le_999_nonexistent",
            surface_text="Test",
            entity_type="person",
            small_text_context="Test context",
            anchor=TextAnchor(
                page_id="page_000001",
                page_index=1,
                surface_text="Test",
                context_before="",
                context_after="",
                context_full="Test",
                alignment_method="unanchored",
                alignment_confidence=0.0,
            ),
            extraction_confidence=0.9,
            extraction_method="llm_text",
        )
    ]
    report = validate_document_result(result)
    assert not report.ok
    assert any("le_999_nonexistent" in e for e in report.errors)


def test_validate_warns_on_empty_page():
    result = _make_minimal_result()
    result.prepared_pages[0].blocks = []
    report = validate_document_result(result)
    assert not report.ok or len(report.warnings) > 0
