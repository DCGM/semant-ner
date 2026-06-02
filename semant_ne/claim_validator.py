"""Claim validator – converts raw LLM claim output into domain ``Claim`` objects.

Validates that referenced entity IDs exist in the ledger, normalises
predicates (the LLM may use natural-language variants), and assigns stable
claim IDs.

Only claims whose ``subject_local_entity_id`` can be resolved in the ledger
are returned; others are silently dropped with a WARNING log entry.
"""

from __future__ import annotations

import logging
import uuid
from typing import Literal

from semant_ne.models import Claim
from semant_ne.llm.schemas import LLMExtractedClaim

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Predicate normalisation
# ---------------------------------------------------------------------------

# Maps natural-language predicate strings the LLM might return to the
# canonical set defined in ``Claim.predicate``.
_PREDICATE_MAP: dict[str, str] = {
    # exact canonical values pass through
    "alias": "alias",
    "role": "role",
    "occupation": "occupation",
    "birth_date": "birth_date",
    "death_date": "death_date",
    "birth_place": "birth_place",
    "death_place": "death_place",
    "affiliation": "affiliation",
    "affiliated_with": "affiliation",
    "member_of": "affiliation",
    "related_person": "related_person",
    "related_to_person": "related_person",
    "related_organization": "related_organization",
    "related_to_organization": "related_organization",
    "related_place": "related_place",
    "located_in": "related_place",
    "created_work": "created_work",
    "author_of": "created_work",
    "participated_in_event": "participated_in_event",
    "participated_in": "participated_in_event",
    "attended": "participated_in_event",
    "external_identifier": "external_identifier",
    "external_id": "external_identifier",
    "description": "description",
    "note": "note",
    "comment": "note",
}

_CANONICAL_PREDICATES = frozenset(
    [
        "alias", "role", "occupation", "birth_date", "death_date",
        "birth_place", "death_place", "affiliation", "related_person",
        "related_organization", "related_place", "created_work",
        "participated_in_event", "external_identifier", "description", "note",
    ]
)


def _normalise_predicate(raw: str) -> str:
    """Return the canonical predicate for *raw*, or ``"note"`` as fallback."""
    key = raw.strip().lower().replace(" ", "_").replace("-", "_")
    if key in _CANONICAL_PREDICATES:
        return key
    mapped = _PREDICATE_MAP.get(key)
    if mapped:
        return mapped
    logger.debug("Unknown predicate %r – mapping to 'note'.", raw)
    return "note"


def _new_claim_id() -> str:
    return f"c_{uuid.uuid4().hex[:12]}"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def validate_and_build_claims(
    extracted_claims: list[LLMExtractedClaim],
    entity_ids: set[str],
) -> list[Claim]:
    """Convert LLM-extracted claims to validated ``Claim`` domain objects.

    Parameters
    ----------
    extracted_claims:
        Raw claim objects from ``LLMPageExtractionOutput.claims``.
    entity_ids:
        Set of known ``local_entity_id`` strings from the current ledger.
        Claims whose subject is not in this set are dropped.

    Returns
    -------
    list[Claim]
        Validated claims ready to be passed to ``EntityLedger.add_claims()``.
    """
    results: list[Claim] = []

    for ec in extracted_claims:
        # Resolve subject entity
        subject_id = ec.subject_local_entity_id
        if not subject_id or subject_id not in entity_ids:
            logger.debug(
                "Dropping claim: subject_local_entity_id %r not in ledger.",
                subject_id,
            )
            continue

        # Resolve optional value entity (OK if missing)
        value_id = ec.value_local_entity_id
        if value_id and value_id not in entity_ids:
            logger.debug(
                "Claim value_local_entity_id %r not in ledger – clearing.",
                value_id,
            )
            value_id = None

        predicate = _normalise_predicate(ec.predicate or "note")

        claim = Claim(
            claim_id=_new_claim_id(),
            subject_local_entity_id=subject_id,
            predicate=predicate,  # type: ignore[arg-type]
            value_text=ec.value_text or "",
            value_local_entity_id=value_id,
            evidence_block_ids=list(ec.evidence_block_ids),
            confidence=ec.confidence,
            source="document_text",
            update_eligibility="direct_with_caution",
        )
        results.append(claim)

    return results
