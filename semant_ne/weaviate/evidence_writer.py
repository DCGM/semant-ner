"""Write ``EntityDocumentEvidence`` objects to Weaviate – Phase 5.

``WeaviateEvidenceWriter.write_evidence()`` creates or updates one evidence
object per linked entity per document run.

Evidence objects are idempotent: the ``evidence_id`` is deterministic
(``ev_{document_id}_{local_entity_id}_{db_entity_id}``) so repeated runs
overwrite the previous evidence rather than creating duplicates.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any

from semant_ne.config import UpdateConfig, WeaviateConfig
from semant_ne.ledger import EntityLedger
from semant_ne.models import (
    DocumentMetadata,
    LocalEntity,
    Mention,
    WeaviateUpdateRecord,
)
from semant_ne.weaviate.client import open_weaviate

logger = logging.getLogger(__name__)


def _build_evidence_id(document_id: str, local_entity_id: str, db_entity_id: str) -> str:
    return f"ev_{document_id}_{local_entity_id}_{db_entity_id}"


def _now_iso() -> str:
    return datetime.datetime.now(tz=datetime.timezone.utc).isoformat()


class WeaviateEvidenceWriter:
    """Upsert ``EntityDocumentEvidence`` records for linked entities.

    Parameters
    ----------
    weaviate_cfg:
        Weaviate connection settings.
    update_cfg:
        Controls which write operations are performed.
    """

    def __init__(self, weaviate_cfg: WeaviateConfig, update_cfg: UpdateConfig) -> None:
        self._wcfg = weaviate_cfg
        self._ucfg = update_cfg

    def write_evidence(
        self,
        document: DocumentMetadata,
        ledger: EntityLedger,
        run_id: str,
        mentions: list[Mention] | None = None,
    ) -> list[WeaviateUpdateRecord]:
        """Write evidence objects for all linked entities in *ledger*.

        Returns
        -------
        list[WeaviateUpdateRecord]
            One record per write attempt.
        """
        if not self._ucfg.write_entity_document_evidence:
            return []

        logs: list[WeaviateUpdateRecord] = []
        entities = [
            e for e in ledger.entities.values()
            if e.resolution and e.resolution.status == "linked" and e.resolution.db_entity_id
        ]

        if not entities:
            logger.info("EvidenceWriter: no linked entities – nothing to write.")
            return []

        mention_by_entity: dict[str, list[Mention]] = {}
        for m in (mentions or []):
            mention_by_entity.setdefault(m.local_entity_id, []).append(m)

        with open_weaviate(self._wcfg) as wv:
            collection_name = self._wcfg.evidence_collection
            try:
                collection = wv.collections.get(collection_name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Cannot access Weaviate collection '%s': %s",
                    collection_name,
                    exc,
                )
                return []

            for entity in entities:
                log = self._upsert_evidence(
                    entity=entity,
                    document=document,
                    collection=collection,
                    run_id=run_id,
                    entity_mentions=mention_by_entity.get(entity.local_entity_id, []),
                )
                logs.append(log)

        return logs

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _upsert_evidence(
        self,
        entity: LocalEntity,
        document: DocumentMetadata,
        collection: Any,
        run_id: str,
        entity_mentions: list[Mention],
    ) -> WeaviateUpdateRecord:
        assert entity.resolution is not None
        assert entity.resolution.db_entity_id is not None

        db_id = entity.resolution.db_entity_id
        evidence_id = _build_evidence_id(document.document_id, entity.local_entity_id, db_id)
        now = _now_iso()

        page_ids = sorted({
            m.anchor.page_id for m in entity_mentions if m.anchor
        })
        mention_ids = [m.mention_id for m in entity_mentions]
        claim_ids = [c.claim_id for c in entity.extracted_claims]

        props: dict[str, Any] = {
            "evidence_id": evidence_id,
            "document_id": document.document_id,
            "local_entity_id": entity.local_entity_id,
            "db_entity_id": db_id,
            "entity_type": entity.entity_type,
            "canonical_label_in_document": entity.canonical_label,
            "surface_forms": list({entity.canonical_label} | set(entity.surface_forms)),
            "mention_count": len(entity_mentions),
            "page_ids": page_ids,
            "context_summary": entity.document_context_summary or "",
            "mention_ids": mention_ids,
            "claim_ids": claim_ids,
            "confidence": entity.resolution.confidence,
            "run_id": run_id,
            "updated_at": now,
        }

        # Try to fetch existing by evidence_id
        from weaviate.classes.query import Filter  # type: ignore[import-untyped]

        try:
            existing = collection.query.fetch_objects(
                filters=Filter.by_property("evidence_id").equal(evidence_id),
                limit=1,
            )
            if existing.objects:
                wv_id = str(existing.objects[0].uuid)
                # Preserve created_at
                existing_props = existing.objects[0].properties
                props["created_at"] = existing_props.get("created_at", now)
                collection.data.update(uuid=wv_id, properties=props)
                logger.debug("Updated evidence %s.", evidence_id)
                return WeaviateUpdateRecord(
                    update_id=f"upd_{evidence_id}",
                    update_type="upsert_evidence",
                    db_entity_id=db_id,
                    local_entity_id=entity.local_entity_id,
                    collection=self._wcfg.evidence_collection,
                    object_id=wv_id,
                    fields_changed=list(props.keys()),
                    status="success",
                )
            else:
                props["created_at"] = now
                new_id = collection.data.insert(properties=props)
                logger.info("Created evidence %s.", evidence_id)
                return WeaviateUpdateRecord(
                    update_id=f"upd_{evidence_id}",
                    update_type="create_evidence",
                    db_entity_id=db_id,
                    local_entity_id=entity.local_entity_id,
                    collection=self._wcfg.evidence_collection,
                    object_id=str(new_id),
                    fields_changed=list(props.keys()),
                    status="success",
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Evidence write failed for %s: %s", evidence_id, exc)
            return WeaviateUpdateRecord(
                update_id=f"upd_{evidence_id}",
                update_type="upsert_evidence",
                db_entity_id=db_id,
                local_entity_id=entity.local_entity_id,
                collection=self._wcfg.evidence_collection,
                object_id=None,
                fields_changed=[],
                status="failed",
                error=str(exc),
            )
