"""Tests for the ALTO XML parser."""

from __future__ import annotations

from pathlib import Path

import pytest

from semant_ne.alto_parser import AltoPage, parse_alto, alto_to_tokens

FIXTURE = Path(__file__).parent / "fixtures" / "test_page.alto.xml"


def test_parse_returns_alto_page():
    page = parse_alto(FIXTURE, page_id="alto_page")
    assert isinstance(page, AltoPage)


def test_page_id_preserved():
    page = parse_alto(FIXTURE, page_id="ap01")
    assert page.page_id == "ap01"


def test_image_dimensions():
    page = parse_alto(FIXTURE, page_id="p")
    assert page.image_width == 2480
    assert page.image_height == 3508


def test_blocks_detected():
    page = parse_alto(FIXTURE, page_id="p")
    assert len(page.blocks) == 2


def test_lines_in_blocks():
    page = parse_alto(FIXTURE, page_id="p")
    assert len(page.blocks[0].lines) == 2
    assert len(page.blocks[1].lines) == 1


def test_line_text_reconstruction():
    page = parse_alto(FIXTURE, page_id="p")
    line = page.blocks[0].lines[0]
    assert "Hello" in line.text
    assert "World" in line.text
    assert "ALTO." in line.text


def test_string_confidence_normalised():
    page = parse_alto(FIXTURE, page_id="p")
    string = page.blocks[0].lines[0].strings[0]
    # Confidence is stored as 0.99 (already ≤ 1.0)
    assert string.confidence is not None
    assert 0.0 <= string.confidence <= 1.0


def test_tokens_have_correct_source():
    page = parse_alto(FIXTURE, page_id="p")
    tokens = alto_to_tokens(page)
    assert all(t.source == "ALTO" for t in tokens)


def test_tokens_cover_all_words():
    page = parse_alto(FIXTURE, page_id="p")
    tokens = alto_to_tokens(page)
    texts = [t.text for t in tokens]
    assert "Hello" in texts
    assert "Third" in texts
    assert "block." in texts


def test_token_char_offsets():
    page = parse_alto(FIXTURE, page_id="p")
    tokens = alto_to_tokens(page)
    for t in tokens:
        assert t.char_end == t.char_start + len(t.text)


def test_invalid_xml_raises(tmp_path: Path):
    bad = tmp_path / "bad.alto.xml"
    bad.write_text("<<not xml!", encoding="utf-8")
    with pytest.raises(ValueError, match="XML syntax error"):
        parse_alto(bad, page_id="p")
