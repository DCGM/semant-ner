"""Tests for semant_ne.entity_policy."""

from __future__ import annotations

import pytest

from semant_ne.entity_policy import is_allowed_entity, normalise_entity_type


@pytest.mark.parametrize(
    "raw, expected",
    [
        # Canonical lowercase
        ("person", "person"),
        ("organization", "organization"),
        ("geopolitical_entity", "geopolitical_entity"),
        ("location", "location"),
        ("facility", "facility"),
        ("event", "event"),
        ("absolute_date", "absolute_date"),
        ("work_of_art_or_cultural_artifact", "work_of_art_or_cultural_artifact"),
        ("product", "product"),
        ("law_norm_or_standard", "law_norm_or_standard"),
        ("nationality_religion_or_political_group", "nationality_religion_or_political_group"),
        ("specific_substance", "specific_substance"),
        ("disease", "disease"),
        ("drug", "drug"),
        ("therapy", "therapy"),
        ("academic_named_concept", "academic_named_concept"),
        ("language", "language"),
        ("other_unique_named_entity", "other_unique_named_entity"),
        # Uppercase variants from LLM
        ("PERSON", "person"),
        ("ORGANIZATION", "organization"),
        ("LOCATION", "location"),
        ("FACILITY", "facility"),
        ("EVENT", "event"),
        ("DISEASE", "disease"),
        ("DRUG", "drug"),
        ("LANGUAGE", "language"),
        # Aliases
        ("per", "person"),
        ("org", "organization"),
        ("loc", "location"),
        ("gpe", "geopolitical_entity"),
        ("fac", "facility"),
        ("date", "absolute_date"),
        ("work_of_art", "work_of_art_or_cultural_artifact"),
        ("art", "work_of_art_or_cultural_artifact"),
        ("law", "law_norm_or_standard"),
        ("norp", "nationality_religion_or_political_group"),
        ("substance", "specific_substance"),
        ("misc", "other_unique_named_entity"),
        ("other", "other_unique_named_entity"),
        # Mixed case alias
        ("PER", "person"),
        ("ORG", "organization"),
        ("GPE", "geopolitical_entity"),
    ],
)
def test_normalise_entity_type_known(raw: str, expected: str) -> None:
    assert normalise_entity_type(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "banana",
        "unknown_type",
        "xyz",
        "12345",
    ],
)
def test_normalise_entity_type_unknown(raw: str) -> None:
    assert normalise_entity_type(raw) is None


def test_is_allowed_entity_true() -> None:
    assert is_allowed_entity("person") is True
    assert is_allowed_entity("PERSON") is True
    assert is_allowed_entity("per") is True


def test_is_allowed_entity_false() -> None:
    assert is_allowed_entity("banana") is False
    assert is_allowed_entity("") is False
