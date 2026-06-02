"""Entity ledger – accumulates unique entities across document pages.

Phase 3 additions on top of the Phase 2 base:

* ``mention_to_entity`` mapping (mention_id → local_entity_id).
* ``page_summaries`` dict exposed publicly.
* Contained-entity handling: nested entities from each mention are registered
  as first-class ``LocalEntity`` objects and attached via ``ContainedEntityRef``.
* ``add_claims(claims)`` stores validated ``Claim`` objects on the owning entity.
* ``build_entity_summaries()`` assembles ``document_context_summary`` from page
  summaries, mention contexts and claims.
* ``merge_entities(keep_id, drop_id)`` collapses two entities (used by
  consolidation step).
* ``python_conservative_check(surface_a, surface_b)`` helper for callers that
  implement the conservative merge strategy.
"""

from __future__ import annotations

import itertools
import logging
import unicodedata
import uuid
from typing import Any

from rapidfuzz import fuzz

from semant_ne.models import (
    Claim,
    ContainedEntityRef,
    EntityType,
    LocalEntity,
    Mention,
    TextAnchor,
)
from semant_ne.entity_policy import normalise_entity_type
from semant_ne.llm.schemas import LLMContainedEntity, LLMExtractedMention

logger = logging.getLogger(__name__)

_COUNTER = itertools.count(1)


def _new_entity_id() -> str:
    return f"le_{next(_COUNTER):06d}"


def _new_mention_id() -> str:
    return f"m_{uuid.uuid4().hex[:12]}"


def _normalise_for_compare(text: str) -> str:
    """Lightweight normalisation for surface-form comparison only.

    Applies NFC, strips whitespace, collapses internal spaces, lowercases.
    Does NOT remove diacritics or rewrite text – that would violate the spec's
    normalisation policy.
    """
    s = unicodedata.normalize("NFC", text).strip().lower()
    return " ".join(s.split())


class EntityLedger:
    """Accumulates named entities across all pages of a document.

    Public attributes match the spec's ``EntityLedger`` model fields:

    * ``entities``       -- ``dict[str, LocalEntity]``
    * ``mention_to_entity`` -- ``dict[str, str]``  (mention_id → local_entity_id)
    * ``page_summaries`` -- ``dict[str, str]``

    Usage
    -----
    >>> ledger = EntityLedger()
    >>> for page_result in ...:
    ...     for mention_data in page_result.mentions:
    ...         ledger.attach_or_create(mention_data, anchor)
    >>> ledger.build_entity_summaries()
    """

    def __init__(self) -> None:
        self._entities: dict[str, LocalEntity] = {}
        self._mentions: dict[str, Mention] = {}
        # Spec-defined public mappings
        self.mention_to_entity: dict[str, str] = {}
        self.page_summaries: dict[str, str] = {}
        # Internal: surface normalised → local_entity_id
        self._surface_index: dict[str, str] = {}

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def entities(self) -> dict[str, LocalEntity]:
        return self._entities

    @property
    def mentions(self) -> dict[str, Mention]:
        return self._mentions

    # ------------------------------------------------------------------
    # Core public API
    # ------------------------------------------------------------------

    def record_page_summary(self, page_id: str, summary: str) -> None:
        """Store the LLM-generated summary for *page_id*."""
        if summary:
            self.page_summaries[page_id] = summary

    # alias used in spec pseudocode
    add_page_summary = record_page_summary

    def attach_or_create(
        self,
        mention_data: LLMExtractedMention,
        anchor: TextAnchor,
    ) -> tuple[str, str]:
        """Attach *mention_data* to the ledger.

        Returns ``(local_entity_id, mention_id)``.

        Decision logic
        --------------
        1. If LLM says ``use_existing`` and IDs resolve, attach there.
        2. Otherwise create a new ``LocalEntity``.
        3. Nested ``contained_entities`` are registered recursively.
        """
        etype = normalise_entity_type(mention_data.entity_type)
        if etype is None:
            logger.warning(
                "Unknown entity type %r for mention %r – skipping.",
                mention_data.entity_type,
                mention_data.surface_text,
            )
            return ("", "")

        local_id = self._resolve_or_create_entity(mention_data, etype)

        # Build ContainedEntityRef list for nested entities
        contained_refs = self._process_contained_entities(
            mention_data.contained_entities,
            anchor,
        )

        mention_id = _new_mention_id()
        mention = Mention(
            mention_id=mention_id,
            local_entity_id=local_id,
            surface_text=mention_data.surface_text,
            entity_type=etype,  # type: ignore[arg-type]
            proposed_canonical_label=mention_data.proposed_canonical_label or None,
            variants_from_context=list(mention_data.variants_from_context),
            small_text_context=mention_data.small_text_context,
            role_in_context=mention_data.role_in_context or None,
            anchor=anchor,
            contained_entities=contained_refs,
            extraction_confidence=mention_data.confidence,
            extraction_method="llm_text",
        )
        self._mentions[mention_id] = mention
        self.mention_to_entity[mention_id] = local_id
        self._entities[local_id].mentions.append(mention_id)
        self._surface_index[_normalise_for_compare(mention_data.surface_text)] = local_id

        return (local_id, mention_id)

    def add_claims(self, claims: list[Claim]) -> None:
        """Attach validated ``Claim`` objects to their subject entities."""
        for claim in claims:
            entity = self._entities.get(claim.subject_local_entity_id)
            if entity is None:
                logger.warning(
                    "Claim %r references unknown entity %r – skipping.",
                    claim.claim_id,
                    claim.subject_local_entity_id,
                )
                continue
            # Avoid duplicate claim IDs
            existing_ids = {c.claim_id for c in entity.extracted_claims}
            if claim.claim_id not in existing_ids:
                entity.extracted_claims.append(claim)

    def merge_entities(self, keep_id: str, drop_id: str) -> bool:
        """Merge entity *drop_id* into *keep_id*.

        Reassigns all mentions, surface forms, variants and claims from
        *drop_id* to *keep_id*, then removes *drop_id* from the ledger.

        Returns ``True`` if successful, ``False`` if either ID is unknown or
        they are the same entity.
        """
        if keep_id == drop_id or keep_id not in self._entities or drop_id not in self._entities:
            return False

        keep = self._entities[keep_id]
        drop = self._entities[drop_id]

        # Type must match (hard constraint per spec)
        if keep.entity_type != drop.entity_type:
            logger.warning(
                "Cannot merge %s (%s) into %s (%s): entity type mismatch.",
                drop_id, drop.entity_type, keep_id, keep.entity_type,
            )
            return False

        # Merge surface forms and variants
        for sf in drop.surface_forms:
            if sf not in keep.surface_forms:
                keep.surface_forms.append(sf)
        for v in drop.variants:
            if v not in keep.variants:
                keep.variants.append(v)

        # Re-assign mentions
        for mid in drop.mentions:
            if mid in self._mentions:
                self._mentions[mid] = self._mentions[mid].model_copy(
                    update={"local_entity_id": keep_id}
                )
            self.mention_to_entity[mid] = keep_id
            if mid not in keep.mentions:
                keep.mentions.append(mid)

        # Move claims
        keep.extracted_claims.extend(drop.extracted_claims)

        # Re-index surface forms
        for sf in drop.surface_forms:
            self._surface_index[_normalise_for_compare(sf)] = keep_id

        del self._entities[drop_id]
        logger.info("Merged entity %s into %s.", drop_id, keep_id)
        return True

    def build_entity_summaries(self) -> None:
        """Populate ``document_context_summary`` on every entity.

        Built from:
        1. Mention role_in_context values (deduplicated).
        2. Page summaries where the entity appears.
        3. Extracted claims (predicate + value).
        """
        # Map page_id → entities mentioned on that page
        page_to_entities: dict[str, set[str]] = {}
        for mid, mention in self._mentions.items():
            pid = mention.anchor.page_id
            eid = self.mention_to_entity.get(mid, "")
            if eid:
                page_to_entities.setdefault(pid, set()).add(eid)

        for eid, entity in self._entities.items():
            parts: list[str] = []

            # Roles from mentions
            roles = sorted({
                m.role_in_context
                for mid in entity.mentions
                if (m := self._mentions.get(mid)) and m.role_in_context
            })
            if roles:
                parts.append("Roles: " + ", ".join(roles) + ".")

            # Claims
            for claim in entity.extracted_claims[:5]:  # cap at 5 for brevity
                parts.append(f"{claim.predicate}: {claim.value_text}")

            # Page summaries where entity appears
            relevant_summaries = [
                self.page_summaries[pid]
                for pid, eids in page_to_entities.items()
                if eid in eids and pid in self.page_summaries
            ]
            if relevant_summaries:
                parts.append("Pages: " + " | ".join(relevant_summaries[:3]))

            entity.document_context_summary = " ".join(parts) if parts else None

    def python_conservative_check(
        self, surface_a: str, surface_b: str, threshold: float = 0.92
    ) -> bool:
        """Return True if *surface_a* and *surface_b* are similar enough to merge.

        Uses ``rapidfuzz.fuzz.token_set_ratio`` which handles partial overlaps
        well (e.g. "T. G. Masaryk" vs "Tomáš G. Masaryk").

        Parameters
        ----------
        threshold:
            Score threshold in range [0, 1].  Default 0.92 is intentionally
            conservative to avoid accidental merges.
        """
        score = fuzz.token_set_ratio(
            _normalise_for_compare(surface_a),
            _normalise_for_compare(surface_b),
        ) / 100.0
        return score >= threshold

    def to_llm_memory(self) -> list[dict[str, Any]]:
        """Serialise the current entity set for inclusion in the next LLM prompt."""
        result: list[dict[str, Any]] = []
        for entity in self._entities.values():
            entry: dict[str, Any] = {
                "local_entity_id": entity.local_entity_id,
                "entity_type": entity.entity_type,
                "canonical_label": entity.canonical_label,
                "surface_forms": entity.surface_forms[:10],
                "mention_count": len(entity.mentions),
            }
            if entity.document_context_summary:
                entry["known_information_from_document"] = [entity.document_context_summary]
            result.append(entry)
        return result

    def to_entity_list(self) -> list[LocalEntity]:
        """Return all entities as a list."""
        return list(self._entities.values())

    def to_mention_list(self) -> list[Mention]:
        """Return all mentions as a list."""
        return list(self._mentions.values())

    def summary_stats(self) -> dict[str, int]:
        """Return simple statistics for logging."""
        return {
            "entities": len(self._entities),
            "mentions": len(self._mentions),
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _resolve_or_create_entity(
        self, mention_data: LLMExtractedMention, etype: str
    ) -> str:
        """Find or create a ``LocalEntity`` and return its ID."""
        decision = mention_data.document_local_entity_decision

        if decision.decision == "use_existing" and decision.local_entity_id:
            candidate = self._entities.get(decision.local_entity_id)
            if candidate is not None:
                # Hard constraint: entity type must match or be compatible
                if candidate.entity_type != etype:
                    logger.debug(
                        "LLM use_existing %r rejected: type mismatch (%s vs %s). Creating new.",
                        decision.local_entity_id,
                        candidate.entity_type,
                        etype,
                    )
                else:
                    # Accept the LLM decision; merge surface forms / variants
                    if mention_data.surface_text not in candidate.surface_forms:
                        candidate.surface_forms.append(mention_data.surface_text)
                    for v in mention_data.variants_from_context:
                        if v not in candidate.variants:
                            candidate.variants.append(v)
                    return decision.local_entity_id
            else:
                logger.debug(
                    "LLM use_existing %r not found in ledger – creating new.",
                    decision.local_entity_id,
                )

        # Create new entity
        local_id = _new_entity_id()
        canonical = mention_data.proposed_canonical_label or mention_data.surface_text
        entity = LocalEntity(
            local_entity_id=local_id,
            entity_type=etype,  # type: ignore[arg-type]
            canonical_label=canonical,
            surface_forms=[mention_data.surface_text],
            variants=list(mention_data.variants_from_context),
        )
        self._entities[local_id] = entity
        logger.debug("Created entity %s (%s) '%s'.", local_id, etype, canonical)
        return local_id

    def _process_contained_entities(
        self,
        contained: list[LLMContainedEntity],
        parent_anchor: TextAnchor,
    ) -> list[ContainedEntityRef]:
        """Register each nested entity and return ``ContainedEntityRef`` list."""
        refs: list[ContainedEntityRef] = []
        for ce in contained:
            etype = normalise_entity_type(ce.entity_type)
            if etype is None:
                logger.debug(
                    "Contained entity type %r unknown – skipping.", ce.entity_type
                )
                continue

            # Check if already known (by LLM-provided local_entity_id or surface)
            local_id: str | None = None
            if ce.local_entity_id and ce.local_entity_id in self._entities:
                local_id = ce.local_entity_id
            else:
                norm = _normalise_for_compare(ce.surface_text)
                local_id = self._surface_index.get(norm)

            if local_id is None:
                # Create a new entity for this contained entity
                local_id = _new_entity_id()
                canonical = ce.proposed_canonical_label or ce.surface_text
                entity = LocalEntity(
                    local_entity_id=local_id,
                    entity_type=etype,  # type: ignore[arg-type]
                    canonical_label=canonical,
                    surface_forms=[ce.surface_text],
                )
                self._entities[local_id] = entity
                self._surface_index[norm] = local_id
                logger.debug(
                    "Created contained entity %s (%s) '%s'.", local_id, etype, ce.surface_text
                )

            # Map relationship string to ContainedEntityRef enum
            rel = ce.relationship if ce.relationship in (
                "contains", "located_in", "affiliated_with",
                "jurisdiction_of", "part_of_name", "other",
            ) else "other"

            refs.append(
                ContainedEntityRef(
                    surface_text=ce.surface_text,
                    entity_type=etype,  # type: ignore[arg-type]
                    local_entity_id=local_id,
                    relationship=rel,  # type: ignore[arg-type]
                    confidence=ce.confidence,
                )
            )
        return refs
