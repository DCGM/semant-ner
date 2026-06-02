"""Tests for block preparation (ocr_blocks_simple mode)."""

from __future__ import annotations

from pathlib import Path

import pytest

from semant_ne.block_preparation.simple_ocr_blocks import (
    blocks_from_pagexml,
    blocks_from_alto,
    prepare_blocks_for_page,
)
from semant_ne.config import BlockConfig
from semant_ne.models import PreparedTextBlock
from semant_ne.pagexml_parser import parse_pagexml
from semant_ne.alto_parser import parse_alto

FIXTURES = Path(__file__).parent / "fixtures"
PAGEXML = FIXTURES / "test_page.page.xml"
ALTO = FIXTURES / "test_page.alto.xml"


# ---------------------------------------------------------------------------
# from PAGE XML
# ---------------------------------------------------------------------------


def test_blocks_from_pagexml_returns_list():
    page = parse_pagexml(PAGEXML, page_id="p")
    cfg = BlockConfig()
    blocks = blocks_from_pagexml(page, page_index=1, cfg=cfg)
    assert isinstance(blocks, list)
    assert len(blocks) >= 1


def test_blocks_from_pagexml_type():
    page = parse_pagexml(PAGEXML, page_id="p")
    blocks = blocks_from_pagexml(page, page_index=1, cfg=BlockConfig())
    assert all(isinstance(b, PreparedTextBlock) for b in blocks)


def test_blocks_from_pagexml_page_id():
    page = parse_pagexml(PAGEXML, page_id="mypage")
    blocks = blocks_from_pagexml(page, page_index=3, cfg=BlockConfig())
    assert all(b.page_id == "mypage" for b in blocks)
    assert all(b.page_index == 3 for b in blocks)


def test_blocks_from_pagexml_source():
    page = parse_pagexml(PAGEXML, page_id="p")
    blocks = blocks_from_pagexml(page, page_index=1, cfg=BlockConfig())
    assert all(b.source == "pagexml" for b in blocks)
    assert all(b.preparation_mode == "ocr_blocks_simple" for b in blocks)


def test_blocks_from_pagexml_char_offsets():
    page = parse_pagexml(PAGEXML, page_id="p")
    blocks = blocks_from_pagexml(page, page_index=1, cfg=BlockConfig())
    for b in blocks:
        assert b.char_start_in_page_text is not None
        assert b.char_end_in_page_text is not None
        assert b.char_end_in_page_text == b.char_start_in_page_text + len(b.text)


def test_blocks_contain_line_text():
    page = parse_pagexml(PAGEXML, page_id="p")
    blocks = blocks_from_pagexml(page, page_index=1, cfg=BlockConfig())
    full_text = " ".join(b.text for b in blocks)
    assert "Hello World" in full_text
    assert "Second line" in full_text
    assert "Third line" in full_text


def test_blocks_with_language_hints():
    page = parse_pagexml(PAGEXML, page_id="p")
    blocks = blocks_from_pagexml(page, page_index=1, cfg=BlockConfig(), language_hints=["cs", "de"])
    for b in blocks:
        assert "cs" in b.language_hints
        assert "de" in b.language_hints


def test_large_region_gets_split(tmp_path: Path):
    """A region exceeding max_chars should be split into multiple blocks."""
    # Build a minimal PAGE XML with a very long region
    long_text = "word " * 600  # ~3000 chars
    lines = [f"word word word word word word word word word word word word"] * 30
    lines_xml = "\n".join(
        f'<TextLine id="l{i}" index="{i}"><Coords points="10,{10+i*20} 800,{10+i*20} 800,{30+i*20} 10,{30+i*20}"/>'
        f'<TextEquiv conf="0.99"><Unicode>{line}</Unicode></TextEquiv></TextLine>'
        for i, line in enumerate(lines)
    )
    xml = f"""<?xml version='1.0' encoding='utf-8'?>
<PcGts xmlns="http://schema.primaresearch.org/PAGE/gts/pagecontent/2019-07-15">
  <Metadata><Creator>test</Creator><Created>2026-01-01T00:00:00+00:00</Created></Metadata>
  <Page imageFilename="t.jpg" imageWidth="900" imageHeight="3000">
    <TextRegion id="r1"><Coords points="10,10 800,10 800,700 10,700"/>
    {lines_xml}
    </TextRegion>
  </Page>
</PcGts>"""
    p = tmp_path / "long.page.xml"
    p.write_text(xml, encoding="utf-8")
    page = parse_pagexml(p, page_id="long")
    cfg = BlockConfig(target_chars=500, max_chars=1000, overlap_chars=50)
    blocks = blocks_from_pagexml(page, page_index=1, cfg=cfg)
    assert len(blocks) > 1
    for b in blocks:
        assert len(b.text) <= cfg.max_chars


# ---------------------------------------------------------------------------
# from ALTO
# ---------------------------------------------------------------------------


def test_blocks_from_alto_returns_list():
    page = parse_alto(ALTO, page_id="p")
    blocks = blocks_from_alto(page, page_index=1, cfg=BlockConfig())
    assert len(blocks) >= 1


def test_blocks_from_alto_source():
    page = parse_alto(ALTO, page_id="p")
    blocks = blocks_from_alto(page, page_index=1, cfg=BlockConfig())
    assert all(b.source == "alto" for b in blocks)


# ---------------------------------------------------------------------------
# prepare_blocks_for_page
# ---------------------------------------------------------------------------


def test_prepare_blocks_prefers_pagexml():
    blocks = prepare_blocks_for_page(
        doc_root=FIXTURES,
        page_id="test_page",
        page_index=1,
        pagexml_path="test_page.page.xml",
        alto_path="test_page.alto.xml",
        cfg=BlockConfig(),
    )
    assert all(b.source == "pagexml" for b in blocks)


def test_prepare_blocks_fallback_to_alto():
    blocks = prepare_blocks_for_page(
        doc_root=FIXTURES,
        page_id="test_page",
        page_index=1,
        pagexml_path=None,
        alto_path="test_page.alto.xml",
        cfg=BlockConfig(),
    )
    assert all(b.source == "alto" for b in blocks)


def test_prepare_blocks_no_source_raises():
    with pytest.raises(ValueError, match="No OCR source"):
        prepare_blocks_for_page(
            doc_root=FIXTURES,
            page_id="test_page",
            page_index=1,
            pagexml_path=None,
            alto_path=None,
            cfg=BlockConfig(),
        )
