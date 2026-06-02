"""Integration tests using the real document files in ./document/.

These tests verify the full Phase 1 pipeline against the actual example
PAGE XML and image files provided with the project.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from semant_ne.block_preparation.simple_ocr_blocks import prepare_blocks_for_page
from semant_ne.config import BlockConfig
from semant_ne.document_loader import load_document
from semant_ne.pagexml_parser import parse_pagexml

# Locate the document directory relative to this test file.
# Assumes tests/ is at <project>/tests/ and document/ is at <project>/document/
PROJECT_ROOT = Path(__file__).parent.parent
DOCUMENT_DIR = PROJECT_ROOT / "document"


@pytest.mark.skipif(
    not DOCUMENT_DIR.exists(),
    reason="Example ./document/ directory not found.",
)
class TestRealDocument:
    def test_loader_discovers_pages(self):
        meta = load_document(DOCUMENT_DIR)
        assert len(meta.pages) == 6, f"Expected 6 pages, got {len(meta.pages)}"

    def test_pages_have_pagexml(self):
        meta = load_document(DOCUMENT_DIR)
        for page in meta.pages:
            assert page.pagexml_path is not None, f"Page {page.page_id} has no pagexml_path"

    def test_pages_have_images(self):
        meta = load_document(DOCUMENT_DIR)
        for page in meta.pages:
            assert page.image_path is not None, f"Page {page.page_id} has no image_path"

    def test_pages_indices_sequential(self):
        meta = load_document(DOCUMENT_DIR)
        indices = [p.page_index for p in meta.pages]
        assert indices == list(range(1, len(meta.pages) + 1))

    def test_parse_all_page_xml(self):
        meta = load_document(DOCUMENT_DIR)
        for page_meta in meta.pages:
            path = DOCUMENT_DIR / page_meta.pagexml_path
            parsed = parse_pagexml(path, page_id=page_meta.page_id)
            assert parsed.page_id == page_meta.page_id
            assert len(parsed.regions) > 0, f"Page {page_meta.page_id} has no regions"

    def test_prepare_blocks_all_pages(self):
        meta = load_document(DOCUMENT_DIR)
        cfg = BlockConfig()
        for page_meta in meta.pages:
            blocks = prepare_blocks_for_page(
                doc_root=DOCUMENT_DIR,
                page_id=page_meta.page_id,
                page_index=page_meta.page_index,
                pagexml_path=page_meta.pagexml_path,
                alto_path=page_meta.alto_path,
                cfg=cfg,
            )
            assert len(blocks) > 0, f"Page {page_meta.page_id} produced no blocks"

    def test_blocks_have_text(self):
        meta = load_document(DOCUMENT_DIR)
        cfg = BlockConfig()
        for page_meta in meta.pages:
            blocks = prepare_blocks_for_page(
                doc_root=DOCUMENT_DIR,
                page_id=page_meta.page_id,
                page_index=page_meta.page_index,
                pagexml_path=page_meta.pagexml_path,
                alto_path=page_meta.alto_path,
                cfg=cfg,
            )
            for block in blocks:
                assert block.text.strip(), f"Block {block.block_id} is empty"

    def test_blocks_respect_max_chars(self):
        meta = load_document(DOCUMENT_DIR)
        cfg = BlockConfig(max_chars=2500)
        for page_meta in meta.pages:
            blocks = prepare_blocks_for_page(
                doc_root=DOCUMENT_DIR,
                page_id=page_meta.page_id,
                page_index=page_meta.page_index,
                pagexml_path=page_meta.pagexml_path,
                alto_path=page_meta.alto_path,
                cfg=cfg,
            )
            for block in blocks:
                assert len(block.text) <= cfg.max_chars, (
                    f"Block {block.block_id} exceeds max_chars: {len(block.text)}"
                )

    def test_document_id_derived_from_dirname_or_metadata(self):
        """document_id comes from document.json if present, else the directory name."""
        meta = load_document(DOCUMENT_DIR)
        doc_json = DOCUMENT_DIR / "document.json"
        if doc_json.exists():
            import json
            stored = json.loads(doc_json.read_text())
            expected = stored.get("document_id") or DOCUMENT_DIR.name
        else:
            expected = DOCUMENT_DIR.name
        assert meta.document_id == expected
