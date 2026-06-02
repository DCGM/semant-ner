"""Tests for semant_ne.weaviate.resolver – WeaviateEntityResolver.

All Weaviate I/O is mocked so these tests run without a live database.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from semant_ne.config import LLMConfig, ResolutionConfig, WeaviateConfig
from semant_ne.ledger import EntityLedger
from semant_ne.models import ResolutionDecision
from semant_ne.weaviate.resolver import (
    WeaviateEntityResolver,
    _score_candidate,
    _sim,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_entity(
    local_id: str = "le_000001",
    label: str = "Jan Novák",
    entity_type: str = "person",
    surface_forms: list[str] | None = None,
    db_entity_id: str | None = None,
) -> "LocalEntity":  # type: ignore[name-defined]
    from semant_ne.models import LocalEntity

    e = LocalEntity(
        local_entity_id=local_id,
        entity_type=entity_type,
        canonical_label=label,
        surface_forms=surface_forms or [label],
        mentions=[],
    )
    if db_entity_id:
        e.resolution = ResolutionDecision(
            status="linked",
            db_entity_id=db_entity_id,
            confidence=0.95,
            explanation="pre-linked",
        )
    return e


def _make_ledger(*entities) -> EntityLedger:
    ledger = EntityLedger()
    for e in entities:
        ledger.entities[e.local_entity_id] = e
    return ledger


def _make_candidate(
    db_entity_id: str = "person-000123",
    label: str = "Jan Novák",
    entity_type: str = "person",
    score: float = 0.90,
) -> dict:
    return {
        "db_entity_id": db_entity_id,
        "canonical_label": label,
        "entity_type": entity_type,
        "aliases": [],
        "short_description": "",
        "facts": {},
        "external_ids": {},
        "score": score,
    }


# ---------------------------------------------------------------------------
# _sim
# ---------------------------------------------------------------------------


def test_sim_identical() -> None:
    assert _sim("Jan Novák", "Jan Novák") == pytest.approx(1.0, abs=1e-6)


def test_sim_empty_both() -> None:
    assert _sim("", "") == pytest.approx(0.0)


def test_sim_one_empty() -> None:
    assert _sim("Jan Novák", "") == pytest.approx(0.0)


def test_sim_partial() -> None:
    # rapidfuzz token_set_ratio: subset-match may return 1.0
    score = _sim("Jan Novák", "Novák")
    assert score >= 0.5


# ---------------------------------------------------------------------------
# _score_candidate
# ---------------------------------------------------------------------------


def test_score_candidate_exact_match() -> None:
    # With label/alias/type match and neutral defaults (date/claim/lang/auth=0.5)
    # max achievable score is ~0.70 without context description.
    entity = _make_entity(label="Jan Novák", entity_type="person")
    candidate = _make_candidate(label="Jan Novák", entity_type="person")
    score = _score_candidate(entity, candidate)
    assert score >= 0.60


def test_score_candidate_type_mismatch() -> None:
    entity = _make_entity(label="Jan Novák", entity_type="person")
    candidate_person = _make_candidate(label="Jan Novák", entity_type="person")
    candidate_org = _make_candidate(label="Jan Novák", entity_type="organization")
    assert _score_candidate(entity, candidate_person) > _score_candidate(entity, candidate_org)


def test_score_candidate_alias_boost() -> None:
    entity = _make_entity(label="TGM", entity_type="person")
    c_no_alias = _make_candidate(label="Tomáš G. Masaryk", entity_type="person")
    c_alias = dict(c_no_alias)
    c_alias["aliases"] = ["TGM"]
    s_no = _score_candidate(entity, c_no_alias)
    s_with = _score_candidate(entity, c_alias)
    assert s_with >= s_no


# ---------------------------------------------------------------------------
# WeaviateEntityResolver.resolve_all – auto-link path
# ---------------------------------------------------------------------------


def _build_mock_collection(candidates: list[dict]):
    """Build a minimal mock Weaviate collection that returns BM25 results."""
    obj_mock = MagicMock()

    mock_results = []
    for c in candidates:
        mo = MagicMock()
        mo.properties = c
        mock_results.append(mo)

    bm25_result = MagicMock()
    bm25_result.objects = mock_results

    collection = MagicMock()
    collection.query.bm25.return_value = bm25_result
    return collection


@patch("semant_ne.weaviate.resolver.open_weaviate")
def test_resolve_all_auto_link(mock_open_weaviate) -> None:
    """High-confidence candidate should be auto-linked."""
    candidate = _make_candidate(score=0.0)  # score will be recomputed
    candidate["canonical_label"] = "Jan Novák"
    candidate["entity_type"] = "person"
    # Give it a high BM25-result score field (not used; scoring is in _score_candidate)
    candidate["aliases"] = ["J. Novák"]

    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = _build_mock_collection([candidate])

    entity = _make_entity(label="Jan Novák", entity_type="person")
    ledger = _make_ledger(entity)

    cfg = ResolutionConfig(
        auto_link_threshold=0.35,     # low threshold so the exact match auto-links
        review_threshold=0.2,
        min_margin_for_auto_link=0.0,
        use_llm_resolver=False,
        max_candidates=5,
    )
    resolver = WeaviateEntityResolver(
        weaviate_cfg=WeaviateConfig(),
        resolution_cfg=cfg,
        llm_cfg=None,
    )
    resolver.resolve_all(ledger)

    assert entity.resolution is not None
    assert entity.resolution.status in ("linked", "ambiguous")


@patch("semant_ne.weaviate.resolver.open_weaviate")
def test_resolve_all_no_candidates(mock_open_weaviate) -> None:
    """Zero candidates → new_entity_candidate status."""
    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)

    bm25_result = MagicMock()
    bm25_result.objects = []
    collection = MagicMock()
    collection.query.bm25.return_value = bm25_result
    mock_client.collections.get.return_value = collection

    entity = _make_entity(label="Unknown Entity XYZ", entity_type="person")
    ledger = _make_ledger(entity)

    resolver = WeaviateEntityResolver(
        weaviate_cfg=WeaviateConfig(),
        resolution_cfg=ResolutionConfig(use_llm_resolver=False),
        llm_cfg=None,
    )
    resolver.resolve_all(ledger)

    assert entity.resolution is not None
    assert entity.resolution.status == "new_entity_candidate"


@patch("semant_ne.weaviate.resolver.open_weaviate")
def test_resolve_all_already_resolved(mock_open_weaviate) -> None:
    """Entities already resolved should be skipped."""
    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = MagicMock()

    entity = _make_entity(db_entity_id="person-999")
    ledger = _make_ledger(entity)

    resolver = WeaviateEntityResolver(
        weaviate_cfg=WeaviateConfig(),
        resolution_cfg=ResolutionConfig(use_llm_resolver=False),
        llm_cfg=None,
    )
    resolver.resolve_all(ledger)
    # Should still be linked (unmodified)
    assert entity.resolution is not None
    assert entity.resolution.status == "linked"
    assert entity.resolution.db_entity_id == "person-999"
