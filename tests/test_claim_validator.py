"""Tests for semant_ne.claim_validator."""

from __future__ import annotations

import pytest

from semant_ne.claim_validator import validate_and_build_claims, _normalise_predicate
from semant_ne.llm.schemas import LLMExtractedClaim


def _raw_claim(
    predicate: str = "role",
    subject_id: str = "le_000001",
    value_text: str = "doctor",
    value_id: str | None = None,
) -> LLMExtractedClaim:
    return LLMExtractedClaim(
        subject_local_entity_id=subject_id,
        predicate=predicate,
        value_text=value_text,
        value_local_entity_id=value_id,
        evidence_block_ids=[],
        confidence=0.9,
    )


class TestNormalisePredicate:
    def test_canonical_passthrough(self) -> None:
        assert _normalise_predicate("role") == "role"
        assert _normalise_predicate("alias") == "alias"
        assert _normalise_predicate("affiliation") == "affiliation"

    def test_synonym_mapping(self) -> None:
        assert _normalise_predicate("affiliated_with") == "affiliation"
        assert _normalise_predicate("author_of") == "created_work"
        assert _normalise_predicate("attended") == "participated_in_event"

    def test_case_normalised(self) -> None:
        assert _normalise_predicate("ROLE") == "role"
        assert _normalise_predicate("Birth_Date") == "birth_date"

    def test_spaces_normalised(self) -> None:
        assert _normalise_predicate("birth date") == "birth_date"

    def test_unknown_falls_back_to_note(self) -> None:
        assert _normalise_predicate("totally_unknown_xyz") == "note"

    def test_empty_string_falls_back_to_note(self) -> None:
        assert _normalise_predicate("") == "note"


class TestValidateAndBuildClaims:
    def test_happy_path(self) -> None:
        claims = [_raw_claim("role", "le_000001", "mayor")]
        result = validate_and_build_claims(claims, {"le_000001"})
        assert len(result) == 1
        c = result[0]
        assert c.subject_local_entity_id == "le_000001"
        assert c.predicate == "role"
        assert c.value_text == "mayor"
        assert c.claim_id.startswith("c_")

    def test_drops_unknown_subject(self) -> None:
        claims = [_raw_claim("role", "le_UNKNOWN", "mayor")]
        result = validate_and_build_claims(claims, {"le_000001"})
        assert result == []

    def test_clears_unknown_value_entity(self) -> None:
        claims = [_raw_claim("related_person", "le_000001", "John", "le_MISSING")]
        result = validate_and_build_claims(claims, {"le_000001"})
        assert len(result) == 1
        assert result[0].value_local_entity_id is None

    def test_keeps_valid_value_entity(self) -> None:
        claims = [_raw_claim("related_person", "le_000001", "John", "le_000002")]
        result = validate_and_build_claims(claims, {"le_000001", "le_000002"})
        assert result[0].value_local_entity_id == "le_000002"

    def test_normalises_predicate(self) -> None:
        claims = [_raw_claim("affiliated_with", "le_000001", "Academy")]
        result = validate_and_build_claims(claims, {"le_000001"})
        assert result[0].predicate == "affiliation"

    def test_unique_claim_ids(self) -> None:
        claims = [
            _raw_claim("role", "le_000001", "doctor"),
            _raw_claim("role", "le_000001", "professor"),
        ]
        result = validate_and_build_claims(claims, {"le_000001"})
        ids = [c.claim_id for c in result]
        assert len(set(ids)) == 2

    def test_empty_input(self) -> None:
        assert validate_and_build_claims([], set()) == []

    def test_empty_subject_id_dropped(self) -> None:
        claims = [_raw_claim("role", "", "mayor")]
        result = validate_and_build_claims(claims, {"le_000001"})
        assert result == []
