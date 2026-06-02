"""Tests for the PAGE XML parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from semant_ne.pagexml_parser import PageXmlLine, PageXmlPage, PageXmlRegion, parse_pagexml, pagexml_to_tokens

FIXTURE = Path(__file__).parent / "fixtures" / "test_page.page.xml"


def test_parse_returns_page_object():
    page = parse_pagexml(FIXTURE, page_id="test_page")
    assert isinstance(page, PageXmlPage)


def test_page_id_is_preserved():
    page = parse_pagexml(FIXTURE, page_id="my_page_01")
    assert page.page_id == "my_page_01"


def test_image_dimensions():
    page = parse_pagexml(FIXTURE, page_id="p")
    assert page.image_width == 2480
    assert page.image_height == 3508


def test_image_filename():
    page = parse_pagexml(FIXTURE, page_id="p")
    assert page.image_filename == "test_page.jpg"


def test_regions_detected():
    page = parse_pagexml(FIXTURE, page_id="p")
    assert len(page.regions) == 2


def test_reading_order_respected():
    """Regions should be in reading order (r1 before r2)."""
    page = parse_pagexml(FIXTURE, page_id="p")
    assert page.regions[0].element_id == "r1"
    assert page.regions[1].element_id == "r2"


def test_lines_per_region():
    page = parse_pagexml(FIXTURE, page_id="p")
    assert len(page.regions[0].lines) == 2
    assert len(page.regions[1].lines) == 1


def test_line_text():
    page = parse_pagexml(FIXTURE, page_id="p")
    assert page.regions[0].lines[0].text == "Hello World from PAGE XML."
    assert page.regions[0].lines[1].text == "Second line of the first region."
    assert page.regions[1].lines[0].text == "Third line in second region."


def test_line_confidence():
    page = parse_pagexml(FIXTURE, page_id="p")
    assert page.regions[0].lines[0].confidence == pytest.approx(0.990)


def test_bbox_extracted():
    page = parse_pagexml(FIXTURE, page_id="p")
    bbox = page.regions[0].bbox
    assert bbox is not None
    assert bbox.x == 10
    assert bbox.y == 10
    assert bbox.coordinate_system == "pagexml"


def test_tokens_have_correct_page_id():
    page = parse_pagexml(FIXTURE, page_id="pg1")
    tokens = pagexml_to_tokens(page)
    assert all(t.page_id == "pg1" for t in tokens)


def test_tokens_count_matches_lines():
    page = parse_pagexml(FIXTURE, page_id="p")
    tokens = pagexml_to_tokens(page)
    # 2 lines in r1 + 1 in r2 = 3 tokens
    assert len(tokens) == 3


def test_token_char_offsets_non_overlapping():
    page = parse_pagexml(FIXTURE, page_id="p")
    tokens = pagexml_to_tokens(page)
    for t in tokens:
        assert t.char_end == t.char_start + len(t.text)


def test_missing_file_raises():
    with pytest.raises(Exception):
        parse_pagexml(Path("/nonexistent/file.page.xml"), page_id="p")


def test_invalid_xml_raises_value_error(tmp_path: Path):
    bad = tmp_path / "bad.page.xml"
    bad.write_text("<not valid xml <<<<", encoding="utf-8")
    with pytest.raises(ValueError, match="XML syntax error"):
        parse_pagexml(bad, page_id="p")
