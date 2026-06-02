"""Tests for semant_ne.consolidation."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from semant_ne.config import LLMConfig, MergingConfig
from semant_ne.consolidation import FinalEntityConsolidator, python_conservative_merge
from semant_ne.ledger import EntityLedger
from semant_ne.llm.schemas import LLMExtractedMention, LLMLocalEntityDecision
from semant_ne.models import TextAnchor


def _anchor(page_id: str = "p1", block_id: str = "b1") -> TextAnchor:
    return TextAnchor(
        page_id=page_id,
        page_index=0,
        block_id=block_id,
        surface_text="text",
        context_before="",
        context_after="",
        context_full="text",
        alignment_method="unanchored",
        alignment_confidence=0.0,
    )


def _mention(
    surface: str,
    entity_type: str = "person",
    canonical: str = "",
    decision: str = "create_new",
    local_id: str | None = None,
) -> LLMExtractedMention:
    dec = LLMLocalEntityDecision(decision=decision, local_entity_id=local_id)  # type: ignore[arg-type]
    return LLMExtractedMention(
        surface_text=surface,
        entity_type=entity_type,
        proposed_canonical_label=canonical or surface,
        document_local_entity_decision=dec,
        variants_from_context=[],
        small_text_context=surface,
    )


def _add(ledger: EntityLedger, surface: str, entity_type: str = "person", canonical: str = "") -> str:
    local_id, _ = ledger.attach_or_create(
        _mention(surface, entity_type, canonical or surface), _anchor()
    )
    return local_id


# ---------------------------------------------------------------------------
# python_conservative_merge
# ---------------------------------------------------------------------------

class TestPythonConservativeMerge:
    def test_exact_match_merges(self) -> None:
        ledger = EntityLedger()
        id1 = _add(ledger, "Jan Novák", "person", "Jan Novák")
        id2 = _add(ledger, "Jan Novák", "person", "Jan Novák")
        # Before merge: 2 entities
        assert len(ledger.entities) == 2
        merges = python_conservative_merge(ledger, threshold=0.95)
        assert merges == 1
        assert len(ledger.entities) == 1

    def test_similar_label_merges(self) -> None:
        ledger = EntityLedger()
        _add(ledger, "prof. Jan Novák", "person", "Jan Novák")
        _add(ledger, "Jan Novák", "person", "Jan Novák")
        merges = python_conservative_merge(ledger, threshold=0.85)
        assert merges >= 1

    def test_different_types_not_merged(self) -> None:
        ledger = EntityLedger()
        _add(ledger, "Jan Novák", "person", "Jan Novák")
        _add(ledger, "Jan Novák", "organization", "Jan Novák")
        merges = python_conservative_merge(ledger, threshold=0.95)
        assert merges == 0
        assert len(ledger.entities) == 2

    def test_dissimilar_names_not_merged(self) -> None:
        ledger = EntityLedger()
        _add(ledger, "Antonín Dvořák", "person")
        _add(ledger, "Bedřich Smetana", "person")
        merges = python_conservative_merge(ledger, threshold=0.92)
        assert merges == 0
        assert len(ledger.entities) == 2

    def test_returns_zero_on_empty_ledger(self) -> None:
        ledger = EntityLedger()
        assert python_conservative_merge(ledger, 0.92) == 0

    def test_returns_zero_on_single_entity(self) -> None:
        ledger = EntityLedger()
        _add(ledger, "Único Ente", "person")
        assert python_conservative_merge(ledger, 0.92) == 0

    def test_default_threshold_is_conservative(self) -> None:
        """Very different names must not be merged at default threshold."""
        ledger = EntityLedger()
        _add(ledger, "Alfa Beta", "person")
        _add(ledger, "Gamma Delta", "person")
        assert python_conservative_merge(ledger) == 0


# ---------------------------------------------------------------------------
# FinalEntityConsolidator (with mocked LLM client)
# ---------------------------------------------------------------------------

def _make_cfg() -> tuple[LLMConfig, MergingConfig]:
    llm_cfg = LLMConfig(
        base_url="http://localhost:99999/v1",
        api_key="dummy",
        text_model="dummy-model",
    )
    merging_cfg = MergingConfig(max_entities_in_consolidation_prompt=50)
    return llm_cfg, merging_cfg


class TestFinalEntityConsolidator:
    def _consolidator_with_response(self, response: dict) -> FinalEntityConsolidator:
        llm_cfg, merging_cfg = _make_cfg()
        consolidator = FinalEntityConsolidator(llm_cfg, merging_cfg)
        consolidator._client = MagicMock()
        consolidator._client.chat_json.return_value = response
        return consolidator

    def test_applies_merges(self) -> None:
        ledger = EntityLedger()
        id1 = _add(ledger, "Jan Novák", "person", "Jan Novák")
        id2 = _add(ledger, "J. Novák", "person", "J. Novák")

        consolidator = self._consolidator_with_response(
            {"merges": [{"keep_id": id1, "drop_ids": [id2], "reason": "same person"}]}
        )
        result = consolidator.consolidate(ledger)

        assert len(result.entities) == 1
        assert id1 in result.entities

    def test_applies_renames(self) -> None:
        ledger = EntityLedger()
        id1 = _add(ledger, "TGM", "person", "TGM")

        consolidator = self._consolidator_with_response(
            {"renames": [{"local_entity_id": id1, "new_canonical_label": "Tomáš Masaryk", "reason": "full name"}]}
        )
        result = consolidator.consolidate(ledger)
        assert result.entities[id1].canonical_label == "Tomáš Masaryk"

    def test_no_cross_type_merge(self) -> None:
        ledger = EntityLedger()
        id1 = _add(ledger, "Masaryk", "person")
        id2 = _add(ledger, "Masaryk", "organization")

        # LLM tries to merge across types — should be rejected
        consolidator = self._consolidator_with_response(
            {"merges": [{"keep_id": id1, "drop_ids": [id2], "reason": "same name"}]}
        )
        result = consolidator.consolidate(ledger)
        assert len(result.entities) == 2

    def test_handles_empty_ledger(self) -> None:
        ledger = EntityLedger()
        consolidator = self._consolidator_with_response({})
        result = consolidator.consolidate(ledger)
        assert len(result.entities) == 0

    def test_handles_llm_failure_gracefully(self) -> None:
        ledger = EntityLedger()
        _add(ledger, "Some Entity", "person")

        llm_cfg, merging_cfg = _make_cfg()
        consolidator = FinalEntityConsolidator(llm_cfg, merging_cfg)
        consolidator._client = MagicMock()
        consolidator._client.chat_json.side_effect = Exception("network error")

        result = consolidator.consolidate(ledger)
        assert len(result.entities) == 1  # unchanged

    def test_ignores_unknown_keep_id(self) -> None:
        ledger = EntityLedger()
        id1 = _add(ledger, "Real Entity", "person")

        consolidator = self._consolidator_with_response(
            {"merges": [{"keep_id": "le_PHANTOM", "drop_ids": [id1], "reason": "x"}]}
        )
        result = consolidator.consolidate(ledger)
        assert id1 in result.entities  # untouched

    def test_caps_entities_in_prompt(self) -> None:
        """Entities beyond the cap must not cause a crash."""
        llm_cfg, merging_cfg = _make_cfg()
        merging_cfg.max_entities_in_consolidation_prompt = 3
        ledger = EntityLedger()
        for i in range(5):
            _add(ledger, f"Entity{i}", "person")

        captured: list[dict] = []

        def capture_call(**kwargs):  # type: ignore[override]
            captured.append(kwargs)
            return {}

        consolidator = FinalEntityConsolidator(llm_cfg, merging_cfg)
        consolidator._client = MagicMock()
        consolidator._client.chat_json.side_effect = capture_call
        consolidator.consolidate(ledger)

        import json as _json
        payload = _json.loads(consolidator._client.chat_json.call_args[1]["messages"][1]["content"])
        assert len(payload["entities"]) == 3
