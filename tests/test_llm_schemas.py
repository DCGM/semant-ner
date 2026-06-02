"""Tests for LLM schemas and JSON extraction utilities."""

from __future__ import annotations

import json

import pytest

from semant_ne.llm.client import extract_json_from_reply
from semant_ne.llm.schemas import (
    LLMExtractedMention,
    LLMLocalEntityDecision,
    LLMPageExtractionOutput,
)


# ---------------------------------------------------------------------------
# extract_json_from_reply
# ---------------------------------------------------------------------------


class TestExtractJsonFromReply:
    def test_plain_json(self) -> None:
        data = {"page_id": "p1", "mentions": []}
        result = extract_json_from_reply(json.dumps(data))
        assert result["page_id"] == "p1"

    def test_markdown_fenced_json(self) -> None:
        raw = '```json\n{"page_id": "p1", "mentions": []}\n```'
        result = extract_json_from_reply(raw)
        assert result["page_id"] == "p1"

    def test_markdown_fence_no_lang(self) -> None:
        raw = '```\n{"page_id": "p2"}\n```'
        result = extract_json_from_reply(raw)
        assert result["page_id"] == "p2"

    def test_json_embedded_in_text(self) -> None:
        raw = 'Here is the result:\n{"page_id": "p3", "mentions": []}\nEnd.'
        result = extract_json_from_reply(raw)
        assert result["page_id"] == "p3"

    def test_json_list(self) -> None:
        raw = "```json\n[1, 2, 3]\n```"
        result = extract_json_from_reply(raw)
        assert result == [1, 2, 3]

    def test_raises_on_no_json(self) -> None:
        with pytest.raises(ValueError):
            extract_json_from_reply("This is just plain text with no JSON.")

    def test_whitespace_stripped(self) -> None:
        raw = "  \n" + json.dumps({"a": 1}) + "\n  "
        result = extract_json_from_reply(raw)
        assert result["a"] == 1


# ---------------------------------------------------------------------------
# LLMPageExtractionOutput
# ---------------------------------------------------------------------------


class TestLLMPageExtractionOutput:
    def test_empty_output(self) -> None:
        out = LLMPageExtractionOutput(page_id="p1")
        assert out.page_id == "p1"
        assert out.mentions == []
        assert out.claims == []

    def test_from_dict_permissive(self) -> None:
        data = {
            "page_id": "p1",
            "mentions": [],
            "extra_unknown_field": "ignored",
        }
        out = LLMPageExtractionOutput.from_dict(data)
        assert out.page_id == "p1"
        assert not hasattr(out, "extra_unknown_field")

    def test_mention_parsing(self) -> None:
        data = {
            "page_id": "p1",
            "mentions": [
                {
                    "surface_text": "Abraham Lincoln",
                    "entity_type": "PERSON",
                    "proposed_canonical_label": "Abraham Lincoln",
                    "block_id": "blk_001",
                    "small_text_context": "President Abraham Lincoln signed",
                    "context_before": "President ",
                    "context_after": " signed",
                    "document_local_entity_decision": {
                        "decision": "create_new",
                        "local_entity_id": None,
                        "confidence": 0.95,
                    },
                    "confidence": 0.95,
                }
            ],
        }
        out = LLMPageExtractionOutput.from_dict(data)
        assert len(out.mentions) == 1
        m = out.mentions[0]
        assert m.surface_text == "Abraham Lincoln"
        assert m.entity_type == "PERSON"  # raw, not normalised here
        assert m.confidence == 0.95
        assert m.document_local_entity_decision.decision == "create_new"

    def test_missing_page_id_defaults_empty(self) -> None:
        out = LLMPageExtractionOutput.from_dict({})
        assert out.page_id == ""

    def test_invalid_decision_defaults(self) -> None:
        data = {
            "page_id": "p1",
            "mentions": [
                {
                    "surface_text": "Paris",
                    "entity_type": "location",
                    "document_local_entity_decision": {},
                }
            ],
        }
        out = LLMPageExtractionOutput.from_dict(data)
        assert out.mentions[0].document_local_entity_decision.decision == "create_new"


# ---------------------------------------------------------------------------
# LLMExtractedMention defaults
# ---------------------------------------------------------------------------


class TestLLMExtractedMentionDefaults:
    def test_minimal_mention(self) -> None:
        m = LLMExtractedMention(surface_text="Tesla", entity_type="person")
        assert m.proposed_canonical_label == ""
        assert m.confidence == 0.0
        assert m.variants_from_context == []
        assert m.contained_entities == []

    def test_decision_defaults(self) -> None:
        m = LLMExtractedMention(surface_text="Tesla", entity_type="person")
        assert m.document_local_entity_decision.decision == "create_new"
        assert m.document_local_entity_decision.local_entity_id is None
