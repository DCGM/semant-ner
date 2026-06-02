"""Entity resolution against Weaviate – Phase 4.

For each document-local entity the ``WeaviateEntityResolver``:

1. Searches the ``EntityRecord`` collection using BM25 on the ``search_text``
   field with entity type filtering.
2. Scores each candidate against the local entity using weighted heuristics.
3. Makes an auto-link decision when confidence is high, or delegates to the
   LLM resolver when the result is ambiguous.
4. Writes the ``ResolutionDecision`` back onto the ``LocalEntity``.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from rapidfuzz import fuzz

from semant_ne.config import LLMConfig, ResolutionConfig, WeaviateConfig
from semant_ne.ledger import EntityLedger
from semant_ne.models import CandidateScore, LocalEntity, ResolutionDecision
from semant_ne.llm.client import LLMClient
from semant_ne.weaviate.client import open_weaviate

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Candidate scoring
# ---------------------------------------------------------------------------

def _sim(a: str, b: str) -> float:
    """Normalised token_set_ratio in [0, 1]."""
    if not a or not b:
        return 0.0
    return fuzz.token_set_ratio(a.lower(), b.lower()) / 100.0


def _score_candidate(
    local: LocalEntity,
    candidate: dict[str, Any],
) -> float:
    """Return a weighted similarity score in [0, 1].

    Formula from the specification §16.2.
    """
    c_label: str = candidate.get("canonical_label", "")
    c_aliases: list[str] = candidate.get("aliases", []) or []
    c_type: str = candidate.get("entity_type", "")
    c_desc: str = candidate.get("short_description", "") or ""
    c_by_lang: dict[str, list[str]] = candidate.get("labels_by_language", {}) or {}

    # 0.25 – canonical label similarity
    label_sim = _sim(local.canonical_label, c_label)

    # 0.15 – alias similarity (best match across surface forms × db aliases)
    local_surfaces = [local.canonical_label] + local.surface_forms[:10]
    db_labels = [c_label] + c_aliases + [
        lbl for lbls in c_by_lang.values() for lbl in lbls
    ]
    alias_sim = max(
        (_sim(s, a) for s in local_surfaces for a in db_labels),
        default=0.0,
    )

    # 0.15 – entity type match
    type_match = 1.0 if local.entity_type == c_type else 0.0

    # 0.15 – context similarity (short description vs document_context_summary)
    ctx_sim = _sim(local.document_context_summary or "", c_desc)

    # Remaining weights: date, claim, language, authority – unimplemented → 0.5
    date_compat = 0.5
    claim_compat = 0.5
    lang_match = 0.5
    auth_match = 0.5

    score = (
        0.25 * label_sim
        + 0.15 * alias_sim
        + 0.15 * type_match
        + 0.15 * ctx_sim
        + 0.10 * date_compat
        + 0.10 * claim_compat
        + 0.05 * lang_match
        + 0.05 * auth_match
    )
    return round(score, 4)


# ---------------------------------------------------------------------------
# LLM resolver prompt
# ---------------------------------------------------------------------------

_RESOLVE_SYSTEM = """\
You are an expert at resolving named entities found in digitised historical
documents against a named entity database.

Given a local entity and a list of database candidates, decide which (if any)
database record this local entity refers to.

RULES:
- Only use the provided evidence.
- Do NOT invent external information.
- Return ONLY valid JSON.
- If you are not sure, return "ambiguous".
"""


def _build_resolve_payload(
    local: LocalEntity,
    candidates: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """Return [system, user] messages for the LLM resolver."""
    local_dict = {
        "local_entity_id": local.local_entity_id,
        "entity_type": local.entity_type,
        "canonical_label": local.canonical_label,
        "surface_forms": local.surface_forms[:10],
        "document_context_summary": local.document_context_summary or "",
        "claims": [
            {
                "predicate": c.predicate,
                "value_text": c.value_text,
            }
            for c in local.extracted_claims[:5]
        ],
    }

    payload = {
        "task": "resolve_document_local_entity_to_database_record",
        "local_entity": local_dict,
        "database_candidates": candidates,
        "instructions": {
            "use_only_given_evidence": True,
            "return_ambiguous_if_not_clear": True,
            "do_not_invent_external_information": True,
            "return_json_only": True,
        },
    }

    return [
        {"role": "system", "content": _RESOLVE_SYSTEM},
        {
            "role": "user",
            "content": json.dumps(payload, ensure_ascii=False, indent=2),
        },
    ]


# ---------------------------------------------------------------------------
# Main resolver class
# ---------------------------------------------------------------------------


class WeaviateEntityResolver:
    """Search and resolve document-local entities against the Weaviate database.

    Parameters
    ----------
    weaviate_cfg:
        Weaviate connection settings.
    resolution_cfg:
        Scoring thresholds.
    llm_cfg:
        LLM configuration for the resolver (optional; required only when
        ``resolution_cfg.use_llm_resolver`` is True).
    """

    def __init__(
        self,
        weaviate_cfg: WeaviateConfig,
        resolution_cfg: ResolutionConfig,
        llm_cfg: LLMConfig | None = None,
    ) -> None:
        self._wcfg = weaviate_cfg
        self._rcfg = resolution_cfg
        self._llm: LLMClient | None = LLMClient(llm_cfg) if llm_cfg else None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def resolve_all(self, ledger: EntityLedger) -> None:
        """Resolve every entity in *ledger* in-place.

        Sets ``entity.resolution`` on each ``LocalEntity``.
        Skips entities that are already linked.
        """
        entities = list(ledger.entities.values())
        if not entities:
            return

        with open_weaviate(self._wcfg) as wv:
            collection_name = self._wcfg.entity_record_collection
            try:
                collection = wv.collections.get(collection_name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Cannot access Weaviate collection '%s': %s – skipping resolution.",
                    collection_name,
                    exc,
                )
                return

            for entity in entities:
                if entity.resolution and entity.resolution.status == "linked":
                    continue
                try:
                    self._resolve_entity(entity, collection)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Resolution failed for %s (%s): %s",
                        entity.local_entity_id,
                        entity.canonical_label,
                        exc,
                    )
                    entity.resolution = ResolutionDecision(
                        status="unresolved",
                        confidence=0.0,
                        explanation=f"Resolution error: {exc}",
                    )

    def search_candidates(
        self,
        entity: LocalEntity,
        collection: Any,
    ) -> list[dict[str, Any]]:
        """Return scored database candidates for *entity*.

        Uses hybrid (BM25 + vector) search when ``use_hybrid_search`` is
        enabled in the resolution config, otherwise falls back to pure BM25.
        """
        from weaviate.classes.query import Filter, MetadataQuery  # type: ignore[import-untyped]

        # Build query string from canonical label + surface forms
        query_terms = " ".join(
            [entity.canonical_label] + entity.surface_forms[:5]
        )

        # Filter by entity type when possible
        filter_obj = Filter.by_property("entity_type").equal(entity.entity_type)

        use_hybrid = getattr(self._rcfg, "use_hybrid_search", False)
        alpha = getattr(self._rcfg, "hybrid_alpha", 0.5)

        def _run_query(with_filter: bool) -> Any:
            f = filter_obj if with_filter else None
            if use_hybrid:
                try:
                    return collection.query.hybrid(
                        query=query_terms,
                        query_properties=["search_text", "canonical_label", "aliases"],
                        filters=f,
                        limit=self._rcfg.max_candidates,
                        return_metadata=MetadataQuery(score=True),
                        alpha=alpha,
                        target_vector="default",
                    )
                except Exception:  # noqa: BLE001
                    # Fall back to BM25 if hybrid fails (e.g. no vector index)
                    return collection.query.bm25(
                        query=query_terms,
                        query_properties=["search_text", "canonical_label", "aliases"],
                        filters=f,
                        limit=self._rcfg.max_candidates,
                        return_metadata=MetadataQuery(score=True),
                    )
            else:
                return collection.query.bm25(
                    query=query_terms,
                    query_properties=["search_text", "canonical_label", "aliases"],
                    filters=f,
                    limit=self._rcfg.max_candidates,
                    return_metadata=MetadataQuery(score=True),
                )

        try:
            result = _run_query(with_filter=True)
        except Exception:  # noqa: BLE001
            result = _run_query(with_filter=False)

        candidates: list[dict[str, Any]] = []
        for obj in result.objects:
            props = dict(obj.properties)
            props["_weaviate_id"] = str(obj.uuid)
            props["candidate_score"] = _score_candidate(entity, props)
            candidates.append(props)

        # Sort by our computed score (descending)
        candidates.sort(key=lambda c: c["candidate_score"], reverse=True)
        return candidates

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _resolve_entity(self, entity: LocalEntity, collection: Any) -> None:
        candidates = self.search_candidates(entity, collection)

        if not candidates:
            entity.resolution = ResolutionDecision(
                status="new_entity_candidate",
                confidence=0.0,
                explanation="No database candidates found.",
            )
            return

        top = candidates[0]
        top_score = top["candidate_score"]
        second_score = candidates[1]["candidate_score"] if len(candidates) > 1 else 0.0
        margin = top_score - second_score

        candidate_scores = [
            CandidateScore(
                db_entity_id=c.get("db_entity_id", ""),
                canonical_label=c.get("canonical_label", ""),
                entity_type=c.get("entity_type", entity.entity_type),
                score=c["candidate_score"],
                explanation=(
                    f"label_sim={_sim(entity.canonical_label, c.get('canonical_label','')):.2f} "
                    f"type_match={entity.entity_type == c.get('entity_type')}"
                ),
            )
            for c in candidates[:5]
        ]

        # Auto-link rule
        if (
            top_score >= self._rcfg.auto_link_threshold
            and margin >= self._rcfg.min_margin_for_auto_link
        ):
            entity.resolution = ResolutionDecision(
                status="linked",
                db_entity_id=top.get("db_entity_id"),
                confidence=top_score,
                candidate_scores=candidate_scores,
                explanation=(
                    f"Auto-linked: score={top_score:.3f} (margin={margin:.3f}) "
                    f"to '{top.get('canonical_label')}'."
                ),
            )
            logger.info(
                "Auto-linked %s → %s (score=%.3f).",
                entity.local_entity_id,
                top.get("db_entity_id"),
                top_score,
            )
            return

        # LLM resolver for ambiguous cases
        if self._rcfg.use_llm_resolver and self._llm and top_score >= self._rcfg.review_threshold:
            entity.resolution = self._llm_resolve(entity, candidates[:self._rcfg.max_candidates], candidate_scores)
            return

        # Below review threshold
        if top_score >= self._rcfg.review_threshold:
            entity.resolution = ResolutionDecision(
                status="ambiguous",
                db_entity_id=top.get("db_entity_id"),
                confidence=top_score,
                candidate_scores=candidate_scores,
                explanation=f"Ambiguous: top score={top_score:.3f}, margin={margin:.3f}.",
            )
        else:
            entity.resolution = ResolutionDecision(
                status="new_entity_candidate",
                confidence=0.0,
                candidate_scores=candidate_scores,
                explanation=f"No candidate above review threshold (best={top_score:.3f}).",
            )

    def _llm_resolve(
        self,
        entity: LocalEntity,
        candidates: list[dict[str, Any]],
        candidate_scores: list[CandidateScore],
    ) -> ResolutionDecision:
        """Use the LLM to choose between ambiguous candidates."""
        assert self._llm is not None

        # Strip internal-only keys before sending to LLM
        clean = [
            {k: v for k, v in c.items() if not k.startswith("_") and k != "weaviate_id"}
            for c in candidates
        ]

        messages = _build_resolve_payload(entity, clean)

        try:
            raw = self._llm.chat_json(
                messages=messages,
                max_tokens=512,
                temperature=0.0,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "LLM resolver failed for %s: %s – falling back to ambiguous.",
                entity.local_entity_id,
                exc,
            )
            return ResolutionDecision(
                status="ambiguous",
                confidence=candidate_scores[0].score if candidate_scores else 0.0,
                candidate_scores=candidate_scores,
                explanation=f"LLM resolver error: {exc}",
            )

        decision = raw.get("decision", "ambiguous")
        selected_id = raw.get("selected_db_entity_id")
        confidence = float(raw.get("confidence", 0.5))
        explanation = raw.get("explanation", "")

        if decision == "candidate" and selected_id:
            logger.info(
                "LLM linked %s → %s (confidence=%.2f).",
                entity.local_entity_id,
                selected_id,
                confidence,
            )
            return ResolutionDecision(
                status="linked",
                db_entity_id=selected_id,
                confidence=confidence,
                candidate_scores=candidate_scores,
                explanation=explanation,
            )
        elif decision == "none":
            return ResolutionDecision(
                status="new_entity_candidate",
                confidence=confidence,
                candidate_scores=candidate_scores,
                explanation=explanation,
            )
        else:
            return ResolutionDecision(
                status="ambiguous",
                confidence=confidence,
                candidate_scores=candidate_scores,
                explanation=explanation,
            )
