"""Direct update of ``EntityRecord`` objects in Weaviate – Phase 5.

``WeaviateEntityRecordUpdater.direct_update_records()`` applies safe direct
writes to canonical entity records: adding aliases, appending evidence
sections to ``markdown_text``, maintaining ``evidence_document_ids`` and
``evidence_refs``, and recomputing the BM25 ``search_text`` field.

All writes are best-effort idempotent: set-union is used for list-valued
fields so repeated runs do not duplicate data.
"""

from __future__ import annotations

import datetime
import logging
from typing import Any

from semant_ne.config import UpdateConfig, WeaviateConfig
from semant_ne.ledger import EntityLedger
from semant_ne.models import (
    Claim,
    DocumentMetadata,
    LocalEntity,
    Mention,
    ResolutionDecision,
    WeaviateUpdateRecord,
)
from semant_ne.weaviate.client import open_weaviate

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.datetime.now(tz=datetime.timezone.utc).isoformat()


def _recompute_search_text(record: dict[str, Any]) -> str:
    """Build a flat search string from the EntityRecord fields."""
    import json as _json

    def _parse_json_field(val: Any, default: Any) -> Any:
        """Parse a field that may be stored as a JSON string."""
        if isinstance(val, str):
            try:
                return _json.loads(val)
            except (ValueError, TypeError):
                return default
        return val if val is not None else default

    parts: list[str] = []
    parts.append(record.get("canonical_label", ""))

    for alias in (record.get("aliases") or []):
        parts.append(alias)

    short_desc = record.get("short_description", "")
    if short_desc:
        parts.append(short_desc)

    labels_by_language = _parse_json_field(record.get("labels_by_language"), {})
    for _lang, labels in labels_by_language.items():
        parts.extend(labels)

    ext = _parse_json_field(record.get("external_ids"), {})
    for _k, v in ext.items():
        if isinstance(v, str) and v:
            parts.append(v)

    # Strip empty, deduplicate preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for p in parts:
        if p and p not in seen:
            seen.add(p)
            unique.append(p)

    return " ".join(unique)


def _build_markdown_section(
    entity: LocalEntity,
    document: DocumentMetadata,
    claims: list[Claim],
) -> str:
    """Generate a compact Markdown evidence section for one document."""
    lines = [
        f"\n### Evidence from {document.document_id}",
        f"- **Canonical label in document**: {entity.canonical_label}",
        f"- **Mention count**: {len(entity.mentions)}",
    ]
    if entity.document_context_summary:
        lines.append(f"- **Context**: {entity.document_context_summary}")
    for claim in claims[:10]:  # limit snippet size
        if claim.update_eligibility in ("safe_direct", "direct_with_caution"):
            lines.append(f"- **{claim.predicate}**: {claim.value_text}")
    return "\n".join(lines)


class WeaviateEntityRecordUpdater:
    """Apply direct updates to ``EntityRecord`` objects in Weaviate.

    Parameters
    ----------
    weaviate_cfg:
        Weaviate connection settings.
    """

    def __init__(self, weaviate_cfg: WeaviateConfig) -> None:
        self._wcfg = weaviate_cfg

    def direct_update_records(
        self,
        document: DocumentMetadata,
        ledger: EntityLedger,
        update_cfg: UpdateConfig,
        mentions: list[Mention] | None = None,
        claims: list[Claim] | None = None,
    ) -> list[WeaviateUpdateRecord]:
        """Update ``EntityRecord`` objects for all linked entities in *ledger*.

        Returns
        -------
        list[WeaviateUpdateRecord]
            One record per update attempt.
        """
        if not update_cfg.direct_update_entity_record:
            return []

        entities = [
            e for e in ledger.entities.values()
            if e.resolution and e.resolution.status == "linked" and e.resolution.db_entity_id
        ]

        if not entities:
            logger.info("RecordUpdater: no linked entities – nothing to update.")
            return []

        # Index claims by subject entity
        claims_by_entity: dict[str, list[Claim]] = {}
        for c in (claims or []):
            claims_by_entity.setdefault(c.subject_local_entity_id, []).append(c)

        logs: list[WeaviateUpdateRecord] = []

        with open_weaviate(self._wcfg) as wv:
            collection_name = self._wcfg.entity_record_collection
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
                log = self._update_one(
                    entity=entity,
                    document=document,
                    collection=collection,
                    update_cfg=update_cfg,
                    entity_claims=claims_by_entity.get(entity.local_entity_id, []),
                )
                logs.append(log)

        return logs

    # ------------------------------------------------------------------
    # Create new EntityRecord objects for new_entity_candidate entities
    # ------------------------------------------------------------------

    def create_new_records(
        self,
        document: DocumentMetadata,
        ledger: EntityLedger,
        update_cfg: UpdateConfig,
    ) -> list[WeaviateUpdateRecord]:
        """Create ``EntityRecord`` objects for entities with status ``new_entity_candidate``.

        Each created record is assigned a generated ``db_entity_id`` and the
        entity's resolution is updated to ``linked`` so that subsequent
        evidence writes can reference it.

        Returns
        -------
        list[WeaviateUpdateRecord]
            One record per creation attempt.
        """
        import json
        import uuid

        if not update_cfg.create_new_entity_records:
            return []

        new_entities = [
            e for e in ledger.entities.values()
            if e.resolution and e.resolution.status == "new_entity_candidate"
        ]

        if not new_entities:
            logger.info("EntityRecordCreator: no new entities to create.")
            return []

        logs: list[WeaviateUpdateRecord] = []

        with open_weaviate(self._wcfg) as wv:
            collection_name = self._wcfg.entity_record_collection
            try:
                collection = wv.collections.get(collection_name)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "Cannot access Weaviate collection '%s': %s",
                    collection_name,
                    exc,
                )
                return []

            for entity in new_entities:
                db_entity_id = f"{entity.entity_type}_{uuid.uuid4().hex[:12]}"
                update_id = f"new_{document.document_id}_{entity.local_entity_id}_{db_entity_id}"

                aliases = list(dict.fromkeys(
                    sf for sf in (entity.surface_forms or []) if sf != entity.canonical_label
                ))

                now = _now_iso()
                props: dict[str, Any] = {
                    "db_entity_id": db_entity_id,
                    "entity_type": entity.entity_type,
                    "canonical_label": entity.canonical_label,
                    "aliases": aliases,
                    "short_description": entity.document_context_summary or "",
                    "markdown_text": "",
                    "labels_by_language": json.dumps({}),
                    "facts": json.dumps([]),
                    "external_ids": json.dumps({}),
                    "evidence_document_ids": [],
                    "evidence_refs": json.dumps([]),
                    "review_status": "auto_created",
                    "updated_at": now,
                    "semant_revision": 0,
                }
                props["search_text"] = _recompute_search_text(props)

                try:
                    collection.data.insert(properties=props)
                    logger.info(
                        "Created EntityRecord %s ('%s').",
                        db_entity_id,
                        entity.canonical_label,
                    )
                    # Promote entity to linked so evidence can be written
                    entity.resolution = ResolutionDecision(
                        status="linked",
                        db_entity_id=db_entity_id,
                        confidence=1.0,
                        explanation="auto_created",
                    )
                    logs.append(WeaviateUpdateRecord(
                        update_id=update_id,
                        update_type="create_entity_record",
                        db_entity_id=db_entity_id,
                        local_entity_id=entity.local_entity_id,
                        collection=collection_name,
                        fields_changed=list(props.keys()),
                        status="success",
                    ))
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Failed to create EntityRecord for '%s': %s",
                        entity.canonical_label,
                        exc,
                    )
                    logs.append(WeaviateUpdateRecord(
                        update_id=update_id,
                        update_type="create_entity_record",
                        db_entity_id=db_entity_id,
                        local_entity_id=entity.local_entity_id,
                        collection=collection_name,
                        status="failed",
                        error=str(exc),
                    ))

        return logs

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _update_one(
        self,
        entity: LocalEntity,
        document: DocumentMetadata,
        collection: Any,
        update_cfg: UpdateConfig,
        entity_claims: list[Claim],
    ) -> WeaviateUpdateRecord:
        assert entity.resolution is not None
        assert entity.resolution.db_entity_id is not None

        db_id = entity.resolution.db_entity_id
        update_id = f"upd_{document.document_id}_{entity.local_entity_id}_{db_id}"

        from weaviate.classes.query import Filter  # type: ignore[import-untyped]

        try:
            result = collection.query.fetch_objects(
                filters=Filter.by_property("db_entity_id").equal(db_id),
                limit=1,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to fetch EntityRecord %s: %s", db_id, exc)
            return WeaviateUpdateRecord(
                update_id=update_id,
                update_type="update_entity_record",
                db_entity_id=db_id,
                local_entity_id=entity.local_entity_id,
                collection=self._wcfg.entity_record_collection,
                status="failed",
                error=str(exc),
            )

        if not result.objects:
            logger.warning(
                "EntityRecord not found for db_entity_id=%s, skipping direct update.",
                db_id,
            )
            return WeaviateUpdateRecord(
                update_id=update_id,
                update_type="update_entity_record",
                db_entity_id=db_id,
                local_entity_id=entity.local_entity_id,
                collection=self._wcfg.entity_record_collection,
                status="skipped",
                error="EntityRecord not found.",
            )

        wv_obj = result.objects[0]
        wv_id = str(wv_obj.uuid)
        record: dict[str, Any] = dict(wv_obj.properties)

        changed_fields: list[str] = []

        # ---- aliases ----
        if update_cfg.add_aliases:
            new_aliases = set(record.get("aliases") or [])
            for sf in entity.surface_forms:
                new_aliases.add(sf)
            for v in entity.variants:
                new_aliases.add(v)
            # Only keep explicitly attested forms (surface_forms + variants)
            updated = list(new_aliases)
            if set(updated) != set(record.get("aliases") or []):
                record["aliases"] = updated
                changed_fields.append("aliases")

        # ---- short_description ----
        if update_cfg.fill_empty_short_description:
            existing_desc = record.get("short_description", "")
            if not existing_desc and entity.document_context_summary:
                record["short_description"] = entity.document_context_summary
                changed_fields.append("short_description")
        if update_cfg.overwrite_short_description and entity.document_context_summary:
            record["short_description"] = entity.document_context_summary
            if "short_description" not in changed_fields:
                changed_fields.append("short_description")

        # ---- markdown_text ----
        if update_cfg.append_markdown_evidence:
            section = _build_markdown_section(entity, document, entity_claims)
            existing_md = record.get("markdown_text", "") or ""
            marker = f"Evidence from {document.document_id}"
            if marker not in existing_md:
                record["markdown_text"] = existing_md + section
                changed_fields.append("markdown_text")

        # ---- evidence_document_ids ----
        ev_doc_ids = set(record.get("evidence_document_ids") or [])
        if document.document_id not in ev_doc_ids:
            ev_doc_ids.add(document.document_id)
            record["evidence_document_ids"] = list(ev_doc_ids)
            changed_fields.append("evidence_document_ids")

        # ---- evidence_refs ----
        evidence_id = f"ev_{document.document_id}_{entity.local_entity_id}_{db_id}"
        # evidence_refs is stored as a JSON-encoded text field; parse it first
        raw_refs = record.get("evidence_refs") or "[]"
        if isinstance(raw_refs, str):
            import json as _json
            try:
                existing_refs: list = _json.loads(raw_refs)
            except (ValueError, TypeError):
                existing_refs = []
        else:
            existing_refs = list(raw_refs) if raw_refs else []
        ref_ids = {r.get("evidence_id") for r in existing_refs if isinstance(r, dict)}
        if evidence_id not in ref_ids:
            new_ref = {
                "document_id": document.document_id,
                "local_entity_id": entity.local_entity_id,
                "evidence_id": evidence_id,
                "last_seen_run_id": "",  # caller can update separately
            }
            updated_refs = existing_refs + [new_ref]
            import json as _json
            record["evidence_refs"] = _json.dumps(updated_refs, ensure_ascii=False)
            changed_fields.append("evidence_refs")

        # ---- search_text ----
        new_search = _recompute_search_text(record)
        if new_search != record.get("search_text", ""):
            record["search_text"] = new_search
            changed_fields.append("search_text")

        # ---- semant_revision ----
        if "semant_revision" in record:
            record["semant_revision"] = (record.get("semant_revision") or 0) + 1
            changed_fields.append("semant_revision")

        # ---- updated_at ----
        record["updated_at"] = _now_iso()
        changed_fields.append("updated_at")

        if not changed_fields or changed_fields == ["updated_at"]:
            return WeaviateUpdateRecord(
                update_id=update_id,
                update_type="update_entity_record",
                db_entity_id=db_id,
                local_entity_id=entity.local_entity_id,
                collection=self._wcfg.entity_record_collection,
                object_id=wv_id,
                fields_changed=[],
                status="skipped",
            )

        try:
            collection.data.update(uuid=wv_id, properties=record)
            logger.info(
                "Updated EntityRecord %s: %s",
                db_id,
                ", ".join(changed_fields),
            )
            return WeaviateUpdateRecord(
                update_id=update_id,
                update_type="update_entity_record",
                db_entity_id=db_id,
                local_entity_id=entity.local_entity_id,
                collection=self._wcfg.entity_record_collection,
                object_id=wv_id,
                fields_changed=changed_fields,
                status="success",
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("EntityRecord update failed for %s: %s", db_id, exc)
            return WeaviateUpdateRecord(
                update_id=update_id,
                update_type="update_entity_record",
                db_entity_id=db_id,
                local_entity_id=entity.local_entity_id,
                collection=self._wcfg.entity_record_collection,
                object_id=wv_id,
                fields_changed=[],
                status="failed",
                error=str(exc),
            )
