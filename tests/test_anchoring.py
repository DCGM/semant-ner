"""Tests for semant_ne.anchoring."""

from __future__ import annotations

import pytest

from semant_ne.anchoring import anchor_mention
from semant_ne.llm.schemas import LLMExtractedMention, LLMLocalEntityDecision
from semant_ne.models import BoundingBox, PreparedTextBlock


def _make_block(text: str, block_id: str = "blk_001") -> PreparedTextBlock:
    return PreparedTextBlock(
        block_id=block_id,
        page_id="page_001",
        page_index=1,
        block_index=0,
        source="alto",
        preparation_mode="ocr_blocks_simple",
        text=text,
        text_lines=[text],
    )


def _make_mention(
    surface: str,
    context_before: str = "",
    context_after: str = "",
    small_context: str = "",
    block_id: str = "blk_001",
) -> LLMExtractedMention:
    return LLMExtractedMention(
        surface_text=surface,
        entity_type="person",
        block_id=block_id,
        context_before=context_before,
        context_after=context_after,
        small_text_context=small_context,
    )


class TestExactAnchor:
    def test_simple_match(self) -> None:
        block = _make_block("The quick brown fox jumps over the lazy dog.")
        mention = _make_mention("brown fox")
        anchor = anchor_mention(block, mention)
        assert anchor.alignment_method == "exact"
        assert anchor.alignment_confidence == 1.0
        assert anchor.char_start == 10
        assert anchor.char_end == 19
        assert anchor.surface_text == "brown fox"

    def test_match_at_start(self) -> None:
        block = _make_block("Abraham Lincoln was the 16th president.")
        mention = _make_mention("Abraham Lincoln")
        anchor = anchor_mention(block, mention)
        assert anchor.alignment_method == "exact"
        assert anchor.char_start == 0

    def test_match_at_end(self) -> None:
        block = _make_block("The capital of France is Paris")
        mention = _make_mention("Paris")
        anchor = anchor_mention(block, mention)
        assert anchor.alignment_method == "exact"
        assert anchor.char_start == 25


class TestFuzzyAnchor:
    def test_fuzzy_surface_match(self) -> None:
        # OCR error: 'Linco1n' instead of 'Lincoln'
        block = _make_block("The president Linco1n signed the proclamation.")
        mention = _make_mention(
            "Lincoln",
            context_before="The president ",
            context_after=" signed",
        )
        anchor = anchor_mention(block, mention)
        assert anchor.alignment_method in ("fuzzy_surface_and_context", "exact")
        assert anchor.alignment_confidence > 0.5

    def test_context_only_anchor(self) -> None:
        block = _make_block("The Emancipation Proclamation was signed in eighteen sixty.")
        mention = _make_mention(
            "Emancipation Proclamation",
            small_context="Emancipation Proclamation was signed",
        )
        anchor = anchor_mention(block, mention)
        assert anchor.alignment_method in ("exact", "fuzzy_surface_and_context", "fuzzy_context_only")

    def test_unanchored_fallback(self) -> None:
        block = _make_block("Completely unrelated text about nothing at all.")
        mention = _make_mention("XYZ Corporation")
        anchor = anchor_mention(block, mention)
        assert anchor.alignment_method == "unanchored"
        assert anchor.alignment_confidence == 0.0
        assert anchor.char_start is None
        assert anchor.char_end is None


class TestAnchorFields:
    def test_page_and_block_ids_set(self) -> None:
        block = _make_block("Some text with EntityName here.", block_id="blk_test")
        mention = _make_mention("EntityName", block_id="blk_test")
        anchor = anchor_mention(block, mention)
        assert anchor.page_id == "page_001"
        assert anchor.page_index == 1
        assert anchor.block_id == "blk_test"

    def test_context_captured(self) -> None:
        block = _make_block("The city of Berlin is beautiful.")
        mention = _make_mention("Berlin")
        anchor = anchor_mention(block, mention)
        assert "Berlin" in anchor.context_full
        assert anchor.context_before.endswith("of ")
        assert anchor.context_after.startswith(" is")
