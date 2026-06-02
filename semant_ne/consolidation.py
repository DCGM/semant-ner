"""Entity consolidation – Phase 3 deduplication step.

Two strategies are provided:

``python_conservative_merge``
    Pure-Python pairwise comparison using rapidfuzz.  Groups entities of the
    same type whose canonical labels / surface forms are sufficiently similar,
    then merges each group into a single representative.  Threshold default
    ``0.92`` is intentionally tight to avoid accidental merges.

``FinalEntityConsolidator``
    After all pages have been extracted the complete ledger is serialised and
    sent to the LLM.  The model proposes a list of merge and rename operations.
    Python validates each proposal (type-match guard) before applying it.
"""

from __future__ import annotations

import itertools
import json
import logging
from typing import Any

from semant_ne.config import LLMConfig, MergingConfig
from semant_ne.ledger import EntityLedger, _normalise_for_compare
from semant_ne.models import Claim, Mention
from semant_ne.llm.client import LLMClient

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# System prompt / instructions for consolidation LLM call
# ---------------------------------------------------------------------------

_CONSOLIDATION_SYSTEM = """\
You are an expert at deduplicating named entity lists extracted from digitised
historical documents. Your task is to review the entity list and identify:

1. Pairs / groups of entries that refer to the SAME real-world entity (e.g.
   "Jan Novák", "prof. Jan Novák", "J. Novák" → should be merged).
2. Entries whose canonical_label should be normalised without merging.

IMPORTANT RULES:
- Only merge entities of the SAME entity_type.
- Do NOT merge entities of different types even if the names look similar.
- Output ONLY valid JSON – no prose, no Markdown fences.
- Be conservative: when uncertain, do NOT propose a merge.
"""

_CONSOLIDATION_INSTRUCTIONS = """\
Return a JSON object with two optional lists:
{
  "merges": [
    {
      "keep_id": "le_XXXXXX",
      "drop_ids": ["le_YYYYYY", ...],
      "reason": "short explanation"
    }
  ],
  "renames": [
    {
      "local_entity_id": "le_XXXXXX",
      "new_canonical_label": "corrected canonical form",
      "reason": "short explanation"
    }
  ]
}
Both lists may be empty or omitted.
"""


# ---------------------------------------------------------------------------
# Python-conservative strategy
# ---------------------------------------------------------------------------


def python_conservative_merge(
    ledger: EntityLedger,
    threshold: float | None = None,
) -> int:
    """Merge highly-similar entities using only Python / rapidfuzz.

    For each entity type, compare all pairs of canonical labels using
    ``ledger.python_conservative_check()``.  Groups are computed by union-find
    and the entity with the most mentions is kept as the representative.

    Parameters
    ----------
    ledger:
        The ledger to mutate in-place.
    threshold:
        Similarity threshold in [0, 1].  Defaults to ``ledger``'s configured
        value if it has one, otherwise 0.92.

    Returns
    -------
    int
        Number of merge operations performed.
    """
    thr = threshold if threshold is not None else 0.92
    entities = list(ledger.entities.values())
    # Group by entity type to avoid cross-type comparisons
    by_type: dict[str, list[str]] = {}
    for ent in entities:
        by_type.setdefault(ent.entity_type, []).append(ent.local_entity_id)

    merges_done = 0
    for etype, ids in by_type.items():
        if len(ids) < 2:
            continue
        # Union-find: find connected components where pairs pass threshold
        parent: dict[str, str] = {eid: eid for eid in ids}

        def find(x: str) -> str:
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for a, b in itertools.combinations(ids, 2):
            ea = ledger.entities.get(a)
            eb = ledger.entities.get(b)
            if ea is None or eb is None:
                continue
            # Compare canonical labels and all surface forms
            surfaces_a = [ea.canonical_label] + ea.surface_forms[:5]
            surfaces_b = [eb.canonical_label] + eb.surface_forms[:5]
            matched = any(
                ledger.python_conservative_check(sa, sb, thr)
                for sa in surfaces_a
                for sb in surfaces_b
            )
            if matched and find(a) != find(b):
                parent[find(b)] = find(a)

        # Collect groups
        groups: dict[str, list[str]] = {}
        for eid in ids:
            root = find(eid)
            groups.setdefault(root, []).append(eid)

        # Merge each group: keep the one with most mentions
        for root, group in groups.items():
            if len(group) < 2:
                continue
            present = [e for e in group if e in ledger.entities]
            if len(present) < 2:
                continue
            # Representative = entity with most mentions
            keep_id = max(present, key=lambda eid: len(ledger.entities[eid].mentions))
            for drop_id in present:
                if drop_id != keep_id:
                    if ledger.merge_entities(keep_id, drop_id):
                        merges_done += 1

    logger.info("python_conservative_merge: %d merges.", merges_done)
    return merges_done


# ---------------------------------------------------------------------------
# LLM-based final consolidation
# ---------------------------------------------------------------------------


class FinalEntityConsolidator:
    """Send the full entity ledger to the LLM and apply proposed merges.

    Parameters
    ----------
    cfg:
        LLM configuration (endpoint, model, limits).
    merging_cfg:
        Merging configuration (cap on entities sent to LLM).
    """

    def __init__(self, cfg: LLMConfig, merging_cfg: MergingConfig | None = None) -> None:
        self._cfg = cfg
        self._merging_cfg = merging_cfg or MergingConfig()
        self._client = LLMClient(cfg)

    def consolidate(
        self,
        ledger: EntityLedger,
        mentions: list[Mention] | None = None,
        claims: list[Claim] | None = None,
    ) -> EntityLedger:
        """Run final LLM consolidation and apply approved merges in-place.

        Parameters
        ----------
        ledger:
            The entity ledger to consolidate (mutated in-place).
        mentions:
            All extracted mentions (used to enrich entity summaries before
            sending to the LLM).
        claims:
            All extracted claims (same purpose).

        Returns
        -------
        EntityLedger
            The same ledger object, mutated.
        """
        entities = list(ledger.entities.values())
        if not entities:
            logger.info("FinalEntityConsolidator: ledger is empty – nothing to do.")
            return ledger

        # Build entity summaries before serialising
        ledger.build_entity_summaries()

        cap = self._merging_cfg.max_entities_in_consolidation_prompt
        if len(entities) > cap:
            logger.warning(
                "Ledger has %d entities; capping at %d for consolidation prompt.",
                len(entities), cap,
            )
            entities = entities[:cap]

        entity_dicts = [self._entity_to_dict(e) for e in entities]

        payload = {
            "task": "consolidate_document_local_entities",
            "entities": entity_dicts,
            "instructions": _CONSOLIDATION_INSTRUCTIONS,
        }

        messages = [
            {"role": "system", "content": _CONSOLIDATION_SYSTEM},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False, indent=2)},
        ]

        logger.info(
            "FinalEntityConsolidator: sending %d entities to LLM for consolidation.",
            len(entity_dicts),
        )

        thinking = getattr(self._cfg, "thinking_budget_tokens", None)
        max_tokens = max(1024, getattr(self._cfg, "max_tokens_per_request", 4096) // 2)

        try:
            raw = self._client.chat_json(
                messages=messages,
                max_tokens=max_tokens,
                temperature=0.0,
                thinking_budget=thinking,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("FinalEntityConsolidator LLM call failed: %s", exc)
            return ledger

        merges_applied = self._apply_merges(ledger, raw.get("merges") or [])
        renames_applied = self._apply_renames(ledger, raw.get("renames") or [])

        logger.info(
            "FinalEntityConsolidator: %d merges, %d renames applied.",
            merges_applied,
            renames_applied,
        )
        return ledger

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _entity_to_dict(entity: Any) -> dict[str, Any]:
        return {
            "local_entity_id": entity.local_entity_id,
            "entity_type": entity.entity_type,
            "canonical_label": entity.canonical_label,
            "surface_forms": entity.surface_forms[:10],
            "mention_count": len(entity.mentions),
            "document_context_summary": entity.document_context_summary or "",
        }

    @staticmethod
    def _apply_merges(ledger: EntityLedger, merges: list[Any]) -> int:
        count = 0
        for proposal in merges:
            if not isinstance(proposal, dict):
                continue
            keep_id = proposal.get("keep_id", "")
            drop_ids = proposal.get("drop_ids") or []
            if not keep_id or keep_id not in ledger.entities:
                logger.debug("Consolidation merge: keep_id %r not found.", keep_id)
                continue
            for drop_id in drop_ids:
                if drop_id == keep_id:
                    continue
                if drop_id not in ledger.entities:
                    logger.debug("Consolidation merge: drop_id %r not found.", drop_id)
                    continue
                if ledger.merge_entities(keep_id, drop_id):
                    count += 1
        return count

    @staticmethod
    def _apply_renames(ledger: EntityLedger, renames: list[Any]) -> int:
        count = 0
        for proposal in renames:
            if not isinstance(proposal, dict):
                continue
            eid = proposal.get("local_entity_id", "")
            new_label = (proposal.get("new_canonical_label") or "").strip()
            if not eid or not new_label or eid not in ledger.entities:
                continue
            old = ledger.entities[eid].canonical_label
            ledger.entities[eid].canonical_label = new_label
            logger.debug("Renamed %s: %r → %r", eid, old, new_label)
            count += 1
        return count
