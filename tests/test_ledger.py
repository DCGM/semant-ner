"""Tests for semant_ne.ledger.EntityLedger."""

from __future__ import annotations

import pytest

from semant_ne.anchoring import anchor_mention
from semant_ne.ledger import EntityLedger
from semant_ne.llm.schemas import LLMExtractedMention, LLMLocalEntityDecision
from semant_ne.models import PreparedTextBlock, TextAnchor


def _dummy_anchor(surface: str = "test", page_id: str = "p1", block_id: str = "b1") -> TextAnchor:
    return TextAnchor(
        page_id=page_id,
        page_index=1,
        block_id=block_id,
        surface_text=surface,
        context_before="",
        context_after="",
        context_full=surface,
        alignment_method="unanchored",
        alignment_confidence=0.0,
    )


def _mention(
    surface: str,
    entity_type: str = "person",
    canonical: str = "",
    decision: str = "create_new",
    local_id: str | None = None,
    variants: list[str] | None = None,
) -> LLMExtractedMention:
    dec = LLMLocalEntityDecision(decision=decision, local_entity_id=local_id)  # type: ignore[arg-type]
    return LLMExtractedMention(
        surface_text=surface,
        entity_type=entity_type,
        proposed_canonical_label=canonical or surface,
        document_local_entity_decision=dec,
        variants_from_context=variants or [],
        small_text_context=surface,
    )


class TestCreateNew:
    def test_creates_entity(self) -> None:
        ledger = EntityLedger()
        m = _mention("Abraham Lincoln", "person", "Abraham Lincoln")
        local_id, mention_id = ledger.attach_or_create(m, _dummy_anchor("Abraham Lincoln"))
        assert local_id.startswith("le_")
        assert mention_id.startswith("m_")
        assert len(ledger.entities) == 1
        assert len(ledger.mentions) == 1

    def test_entity_has_surface_form(self) -> None:
        ledger = EntityLedger()
        m = _mention("Lincoln", "person", "Abraham Lincoln")
        local_id, _ = ledger.attach_or_create(m, _dummy_anchor("Lincoln"))
        entity = ledger.entities[local_id]
        assert "Lincoln" in entity.surface_forms
        assert entity.canonical_label == "Abraham Lincoln"

    def test_mention_links_to_entity(self) -> None:
        ledger = EntityLedger()
        m = _mention("Paris", "location")
        local_id, mention_id = ledger.attach_or_create(m, _dummy_anchor("Paris"))
        mention = ledger.mentions[mention_id]
        assert mention.local_entity_id == local_id
        assert mention.surface_text == "Paris"


class TestUseExisting:
    def test_attaches_to_existing(self) -> None:
        ledger = EntityLedger()
        m1 = _mention("TGM", "person", "T. G. Masaryk")
        local_id, _ = ledger.attach_or_create(m1, _dummy_anchor("TGM"))

        m2 = _mention("Masaryk", "person", "T. G. Masaryk", decision="use_existing", local_id=local_id)
        local_id2, _ = ledger.attach_or_create(m2, _dummy_anchor("Masaryk"))

        assert local_id2 == local_id
        assert len(ledger.entities) == 1
        assert len(ledger.mentions) == 2

    def test_use_existing_merges_surface_forms(self) -> None:
        ledger = EntityLedger()
        m1 = _mention("TGM", "person", "T. G. Masaryk")
        local_id, _ = ledger.attach_or_create(m1, _dummy_anchor("TGM"))

        m2 = _mention("Masaryk", "person", decision="use_existing", local_id=local_id)
        ledger.attach_or_create(m2, _dummy_anchor("Masaryk"))

        entity = ledger.entities[local_id]
        assert "TGM" in entity.surface_forms
        assert "Masaryk" in entity.surface_forms

    def test_invalid_existing_id_creates_new(self) -> None:
        ledger = EntityLedger()
        m = _mention("Paris", "location", decision="use_existing", local_id="le_999999")
        local_id, _ = ledger.attach_or_create(m, _dummy_anchor("Paris"))
        assert len(ledger.entities) == 1
        assert local_id != "le_999999"


class TestUnknownEntityType:
    def test_skips_unknown_type(self) -> None:
        ledger = EntityLedger()
        m = _mention("something", entity_type="banana_type")
        local_id, mention_id = ledger.attach_or_create(m, _dummy_anchor())
        assert local_id == ""
        assert mention_id == ""
        assert len(ledger.entities) == 0


class TestAddClaims:
    def test_add_claim_to_entity(self) -> None:
        from semant_ne.models import Claim
        ledger = EntityLedger()
        m = _mention("Tesla", "person", "Nikola Tesla")
        local_id, _ = ledger.attach_or_create(m, _dummy_anchor("Tesla"))

        claim = Claim(
            claim_id="c_aaa",
            subject_local_entity_id=local_id,
            predicate="occupation",
            value_text="inventor",
            confidence=0.9,
            source="document_text",
        )
        ledger.add_claims([claim])
        assert len(ledger.entities[local_id].extracted_claims) == 1
        assert ledger.entities[local_id].extracted_claims[0].value_text == "inventor"

    def test_duplicate_claim_id_not_added_twice(self) -> None:
        from semant_ne.models import Claim
        ledger = EntityLedger()
        local_id, _ = ledger.attach_or_create(_mention("X", "person"), _dummy_anchor())
        claim = Claim(
            claim_id="c_dup",
            subject_local_entity_id=local_id,
            predicate="note",
            value_text="info",
            confidence=0.8,
            source="document_text",
        )
        ledger.add_claims([claim, claim])
        assert len(ledger.entities[local_id].extracted_claims) == 1

    def test_unknown_entity_claim_dropped(self) -> None:
        from semant_ne.models import Claim
        ledger = EntityLedger()
        claim = Claim(
            claim_id="c_ghost",
            subject_local_entity_id="le_UNKNOWN",
            predicate="note",
            value_text="x",
            confidence=0.5,
            source="document_text",
        )
        ledger.add_claims([claim])  # should not raise
        assert len(ledger.entities) == 0


class TestMergeEntities:
    def test_merge_same_type(self) -> None:
        ledger = EntityLedger()
        id1, _ = ledger.attach_or_create(_mention("Jan", "person"), _dummy_anchor("Jan"))
        id2, _ = ledger.attach_or_create(_mention("J. Novák", "person"), _dummy_anchor("J. Novák"))
        result = ledger.merge_entities(id1, id2)
        assert result is True
        assert len(ledger.entities) == 1
        assert id1 in ledger.entities

    def test_merge_carries_surface_forms(self) -> None:
        ledger = EntityLedger()
        id1, _ = ledger.attach_or_create(_mention("Jan", "person"), _dummy_anchor("Jan"))
        id2, _ = ledger.attach_or_create(_mention("J. Novák", "person"), _dummy_anchor("J. Novák"))
        ledger.merge_entities(id1, id2)
        assert "J. Novák" in ledger.entities[id1].surface_forms

    def test_merge_reassigns_mentions(self) -> None:
        ledger = EntityLedger()
        id1, _ = ledger.attach_or_create(_mention("Jan", "person"), _dummy_anchor("Jan"))
        id2, mid2 = ledger.attach_or_create(_mention("J. Novák", "person"), _dummy_anchor("J. Novák"))
        ledger.merge_entities(id1, id2)
        assert ledger.mention_to_entity[mid2] == id1

    def test_cross_type_merge_fails(self) -> None:
        ledger = EntityLedger()
        id1, _ = ledger.attach_or_create(_mention("Masaryk", "person"), _dummy_anchor())
        id2, _ = ledger.attach_or_create(_mention("Masaryk", "organization"), _dummy_anchor())
        result = ledger.merge_entities(id1, id2)
        assert result is False
        assert len(ledger.entities) == 2

    def test_merge_same_id_returns_false(self) -> None:
        ledger = EntityLedger()
        id1, _ = ledger.attach_or_create(_mention("X", "person"), _dummy_anchor())
        assert ledger.merge_entities(id1, id1) is False

    def test_merge_unknown_id_returns_false(self) -> None:
        ledger = EntityLedger()
        id1, _ = ledger.attach_or_create(_mention("X", "person"), _dummy_anchor())
        assert ledger.merge_entities(id1, "le_MISSING") is False


class TestBuildEntitySummaries:
    def test_summary_includes_role(self) -> None:
        ledger = EntityLedger()
        m = _mention("Tesla", "person")
        anchor = _dummy_anchor()
        local_id, _ = ledger.attach_or_create(m, anchor)
        # Manually set role
        ledger.mentions[list(ledger.mentions.keys())[0]] = (
            ledger.mentions[list(ledger.mentions.keys())[0]].model_copy(
                update={"role_in_context": "inventor"}
            )
        )
        ledger.build_entity_summaries()
        summary = ledger.entities[local_id].document_context_summary
        assert summary is not None
        assert "inventor" in summary

    def test_summary_includes_page_summary(self) -> None:
        ledger = EntityLedger()
        local_id, _ = ledger.attach_or_create(_mention("Paris", "location"), _dummy_anchor("Paris", "p1"))
        ledger.record_page_summary("p1", "The document discusses Paris extensively.")
        ledger.build_entity_summaries()
        summary = ledger.entities[local_id].document_context_summary
        assert summary is not None
        assert "Paris" in summary

    def test_summary_includes_claim(self) -> None:
        from semant_ne.models import Claim
        ledger = EntityLedger()
        local_id, _ = ledger.attach_or_create(_mention("Curie", "person"), _dummy_anchor())
        claim = Claim(
            claim_id="c_x",
            subject_local_entity_id=local_id,
            predicate="occupation",
            value_text="physicist",
            confidence=0.9,
            source="document_text",
        )
        ledger.add_claims([claim])
        ledger.build_entity_summaries()
        assert "physicist" in (ledger.entities[local_id].document_context_summary or "")


class TestPythonConservativeCheck:
    def test_identical_surfaces(self) -> None:
        ledger = EntityLedger()
        assert ledger.python_conservative_check("Jan Novák", "Jan Novák") is True

    def test_very_different_surfaces(self) -> None:
        ledger = EntityLedger()
        assert ledger.python_conservative_check("Antonín Dvořák", "Bedřich Smetana") is False

    def test_threshold_respected(self) -> None:
        ledger = EntityLedger()
        # At 0.5 threshold a partial overlap should pass
        result_low = ledger.python_conservative_check("Jan Novák", "Jan Novák ml.", threshold=0.5)
        # At 0.999 even close strings should fail
        result_high = ledger.python_conservative_check("Antonín", "Bedřich", threshold=0.999)
        assert result_low is True
        assert result_high is False


class TestLlmMemory:
    def test_memory_contains_entities(self) -> None:
        ledger = EntityLedger()
        m1 = _mention("Berlin", "location")
        m2 = _mention("Masaryk", "person")
        ledger.attach_or_create(m1, _dummy_anchor("Berlin"))
        ledger.attach_or_create(m2, _dummy_anchor("Masaryk"))

        memory = ledger.to_llm_memory()
        assert len(memory) == 2
        ids = {e["local_entity_id"] for e in memory}
        assert len(ids) == 2

    def test_memory_fields(self) -> None:
        ledger = EntityLedger()
        m = _mention("Prague", "location", "Prague")
        local_id, _ = ledger.attach_or_create(m, _dummy_anchor("Prague"))

        memory = ledger.to_llm_memory()
        entry = next(e for e in memory if e["local_entity_id"] == local_id)
        assert entry["entity_type"] == "location"
        assert entry["canonical_label"] == "Prague"
        assert entry["mention_count"] == 1

    def test_stats(self) -> None:
        ledger = EntityLedger()
        m = _mention("Rome", "location")
        ledger.attach_or_create(m, _dummy_anchor("Rome"))
        stats = ledger.summary_stats()
        assert stats["entities"] == 1
        assert stats["mentions"] == 1
