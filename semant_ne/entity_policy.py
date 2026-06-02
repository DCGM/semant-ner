"""Entity type policy – validation and normalisation.

Maps raw, model-returned entity type strings to the canonical ``EntityType``
values defined in ``semant_ne.models``.  Handles common variations such as
uppercase, hyphens instead of underscores, and common aliases returned by LLMs.
"""

from __future__ import annotations

from typing import get_args

from semant_ne.models import EntityType

# Build the set of canonical values from the Literal type alias.
_CANONICAL: frozenset[str] = frozenset(get_args(EntityType))

# Mapping from aliases → canonical value.
# Handles uppercase, legacy CONLL-style tags, and common LLM variations.
_ALIAS_MAP: dict[str, str] = {
    # Upper-case passthrough (handled generically below via .lower())
    # Explicit aliases for common LLM outputs that differ from the spec:
    "per": "person",
    "org": "organization",
    "loc": "location",
    "gpe": "geopolitical_entity",
    "fac": "facility",
    "eve": "event",
    "eve": "event",
    "date": "absolute_date",
    "work_of_art": "work_of_art_or_cultural_artifact",
    "art": "work_of_art_or_cultural_artifact",
    "prod": "product",
    "law": "law_norm_or_standard",
    "norp": "nationality_religion_or_political_group",
    "substance": "specific_substance",
    "chem": "specific_substance",
    "med": "drug",
    "concept": "academic_named_concept",
    "misc": "other_unique_named_entity",
    "other": "other_unique_named_entity",
}


def normalise_entity_type(raw: str) -> str | None:
    """Return the canonical ``EntityType`` for *raw*, or ``None`` if unknown.

    The normalisation pipeline:
    1. Strip whitespace, replace spaces/hyphens with underscores, lowercase.
    2. Check canonical set.
    3. Check alias map.
    4. Return ``None`` if nothing matches.
    """
    if not raw:
        return None

    normalised = raw.strip().lower().replace(" ", "_").replace("-", "_")

    if normalised in _CANONICAL:
        return normalised  # type: ignore[return-value]

    alias = _ALIAS_MAP.get(normalised)
    if alias in _CANONICAL:
        return alias  # type: ignore[return-value]

    # Last resort: try prefix matching (e.g. "work_of_art_or_cultural_artifact…")
    for canonical in _CANONICAL:
        if canonical.startswith(normalised) or normalised.startswith(canonical):
            return canonical  # type: ignore[return-value]

    return None


def is_allowed_entity(raw: str) -> bool:
    """Return ``True`` iff *raw* can be normalised to a known ``EntityType``."""
    return normalise_entity_type(raw) is not None
