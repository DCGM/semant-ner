"""Integration tests against a live Weaviate Cloud Service instance.

These tests talk to a real Weaviate cluster and are not mocked.
They create isolated test collections (prefixed ``CloudTest_``) so they
cannot interfere with production data, and they clean up after themselves.

Run with::

    pytest tests/test_weaviate_cloud_integration.py -v

Environment / constants
-----------------------
The cloud credentials are embedded as module-level constants below.
You can override them with environment variables::

    WEAVIATE_URL, WEAVIATE_GRPC_HOST, WEAVIATE_API_KEY
"""

from __future__ import annotations

import os
import uuid
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# Cloud credentials
# ---------------------------------------------------------------------------

_DEFAULT_URL = "https://bz1gxrtqbkcmbjptuwyg.c0.eu-central-1.aws.weaviate.cloud"
_DEFAULT_GRPC_HOST = "grpc-bz1gxrtqbkcmbjptuwyg.c0.eu-central-1.aws.weaviate.cloud"
_DEFAULT_API_KEY = "bHcrbTZWaEV3MVE1N2RxWl8vUTZiWmxyN1pjT0pxRHdpbHJ2aHFQVWFiNXR2UGZmN2gvYytJQjh1dVRjPV92MjAw"

CLOUD_URL = os.environ.get("WEAVIATE_URL", _DEFAULT_URL)
CLOUD_GRPC_HOST = os.environ.get("WEAVIATE_GRPC_HOST", _DEFAULT_GRPC_HOST)
CLOUD_API_KEY = os.environ.get("WEAVIATE_API_KEY", _DEFAULT_API_KEY)

# Unique suffix so parallel test runs never clash
_RUN_SUFFIX = uuid.uuid4().hex[:8]
TEST_ENTITY_COLLECTION = f"CloudTest_EntityRecord_{_RUN_SUFFIX}"
TEST_EVIDENCE_COLLECTION = f"CloudTest_Evidence_{_RUN_SUFFIX}"

# ---------------------------------------------------------------------------
# Shared config fixture
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def weaviate_cfg():
    from semant_ne.config import WeaviateConfig

    return WeaviateConfig(
        url=CLOUD_URL,
        api_key=CLOUD_API_KEY,
        grpc_host=CLOUD_GRPC_HOST,
        entity_record_collection=TEST_ENTITY_COLLECTION,
        evidence_collection=TEST_EVIDENCE_COLLECTION,
    )


@pytest.fixture(scope="module")
def cloud_client(weaviate_cfg):
    """Yield a connected WeaviateClient and ensure collections are cleaned up."""
    from semant_ne.weaviate.client import open_weaviate

    with open_weaviate(weaviate_cfg) as client:
        yield client

    # Teardown – delete test collections
    from semant_ne.weaviate.client import open_weaviate as _open

    with _open(weaviate_cfg) as client:
        for name in (TEST_ENTITY_COLLECTION, TEST_EVIDENCE_COLLECTION):
            try:
                client.collections.delete(name)
            except Exception:  # noqa: BLE001
                pass


# ---------------------------------------------------------------------------
# 1. Connectivity
# ---------------------------------------------------------------------------


class TestConnection:
    def test_client_connects(self, cloud_client):
        """open_weaviate yields a connected client."""
        assert cloud_client is not None

    def test_cluster_is_ready(self, cloud_client):
        """The cloud cluster reports as ready."""
        assert cloud_client.is_ready()

    def test_list_collections(self, cloud_client):
        """We can list collections without error."""
        cols = cloud_client.collections.list_all()
        assert isinstance(cols, dict)


# ---------------------------------------------------------------------------
# 2. Collection initialisation
# ---------------------------------------------------------------------------


class TestInitCollections:
    def test_init_creates_entity_record_collection(self, weaviate_cfg):
        """init_weaviate creates the EntityRecord test collection."""
        from semant_ne.weaviate.init_collections import init_weaviate

        init_weaviate(
            url=weaviate_cfg.url,
            api_key=weaviate_cfg.api_key,
            grpc_host=weaviate_cfg.grpc_host,
            entity_record_collection=TEST_ENTITY_COLLECTION,
            evidence_collection=TEST_EVIDENCE_COLLECTION,
            force=False,
        )
        from semant_ne.weaviate.client import open_weaviate

        with open_weaviate(weaviate_cfg) as client:
            col = client.collections.get(TEST_ENTITY_COLLECTION)
            assert col is not None

    def test_init_creates_evidence_collection(self, weaviate_cfg):
        """init_weaviate creates the EntityDocumentEvidence test collection."""
        from semant_ne.weaviate.client import open_weaviate

        with open_weaviate(weaviate_cfg) as client:
            col = client.collections.get(TEST_EVIDENCE_COLLECTION)
            assert col is not None

    def test_init_is_idempotent(self, weaviate_cfg):
        """Running init_weaviate twice does not raise an error."""
        from semant_ne.weaviate.init_collections import init_weaviate

        # Should not raise
        init_weaviate(
            url=weaviate_cfg.url,
            api_key=weaviate_cfg.api_key,
            grpc_host=weaviate_cfg.grpc_host,
            entity_record_collection=TEST_ENTITY_COLLECTION,
            evidence_collection=TEST_EVIDENCE_COLLECTION,
            force=False,
        )

    def test_init_force_recreates(self, weaviate_cfg):
        """force=True drops and recreates the collections."""
        from semant_ne.weaviate.init_collections import init_weaviate
        from semant_ne.weaviate.client import open_weaviate

        init_weaviate(
            url=weaviate_cfg.url,
            api_key=weaviate_cfg.api_key,
            grpc_host=weaviate_cfg.grpc_host,
            entity_record_collection=TEST_ENTITY_COLLECTION,
            evidence_collection=TEST_EVIDENCE_COLLECTION,
            force=True,
        )
        with open_weaviate(weaviate_cfg) as client:
            col = client.collections.get(TEST_ENTITY_COLLECTION)
            assert col is not None


# ---------------------------------------------------------------------------
# Helpers: seed a minimal EntityRecord
# ---------------------------------------------------------------------------


def _seed_entity_record(client: Any, collection_name: str) -> tuple[str, str]:
    """Insert one EntityRecord and return (wv_uuid, db_entity_id)."""
    db_id = f"test_entity_{uuid.uuid4().hex[:10]}"
    col = client.collections.get(collection_name)
    wv_uuid = col.data.insert(
        properties={
            "db_entity_id": db_id,
            "entity_type": "person",
            "canonical_label": "Jan Novák",
            "aliases": ["J. Novák", "Novák Jan"],
            "search_text": "Jan Novák J. Novák person",
            "short_description": "Czech athlete, member of Sokol, born 1910.",
            "evidence_document_ids": [],
            "evidence_refs": "[]",
            "semant_revision": 0,
        }
    )
    return str(wv_uuid), db_id


# ---------------------------------------------------------------------------
# 3. EntityRecord CRUD
# ---------------------------------------------------------------------------


class TestEntityRecordCRUD:
    def test_insert_and_fetch(self, cloud_client, weaviate_cfg):
        """Insert an EntityRecord and fetch it back by db_entity_id."""
        from weaviate.classes.query import Filter  # type: ignore[import-untyped]

        wv_uuid, db_id = _seed_entity_record(cloud_client, TEST_ENTITY_COLLECTION)

        col = cloud_client.collections.get(TEST_ENTITY_COLLECTION)
        result = col.query.fetch_objects(
            filters=Filter.by_property("db_entity_id").equal(db_id),
            limit=1,
        )
        assert len(result.objects) == 1
        props = result.objects[0].properties
        assert props["canonical_label"] == "Jan Novák"
        assert props["entity_type"] == "person"

        # Cleanup
        col.data.delete_by_id(wv_uuid)

    def test_bm25_search_finds_inserted_record(self, cloud_client, weaviate_cfg):
        """BM25 search on search_text returns the inserted record."""
        from weaviate.classes.query import MetadataQuery  # type: ignore[import-untyped]

        wv_uuid, db_id = _seed_entity_record(cloud_client, TEST_ENTITY_COLLECTION)

        col = cloud_client.collections.get(TEST_ENTITY_COLLECTION)
        result = col.query.bm25(
            query="Jan Novák Sokol person",
            query_properties=["search_text", "canonical_label"],
            limit=10,
            return_metadata=MetadataQuery(score=True),
        )
        db_ids_found = [o.properties["db_entity_id"] for o in result.objects]
        assert db_id in db_ids_found

        # Cleanup
        col.data.delete_by_id(wv_uuid)


# ---------------------------------------------------------------------------
# 4. WeaviateEntityResolver
# ---------------------------------------------------------------------------


class TestEntityResolver:
    def test_resolve_no_candidates(self, weaviate_cfg):
        """Resolver handles empty collections gracefully → new_entity_candidate."""
        from semant_ne.config import ResolutionConfig
        from semant_ne.weaviate.resolver import WeaviateEntityResolver
        from semant_ne.models import LocalEntity
        from semant_ne.ledger import EntityLedger

        resolver = WeaviateEntityResolver(
            weaviate_cfg=weaviate_cfg,
            resolution_cfg=ResolutionConfig(
                auto_link_threshold=0.92,
                review_threshold=0.75,
                min_margin_for_auto_link=0.08,
                use_llm_resolver=False,
            ),
        )

        entity = LocalEntity(
            local_entity_id="le_test_001",
            entity_type="person",
            canonical_label="Neznámý Člověk",
            surface_forms=[],
        )
        ledger = EntityLedger()
        ledger.entities[entity.local_entity_id] = entity

        resolver.resolve_all(ledger)

        assert entity.resolution is not None
        # Empty collection → new_entity_candidate or unresolved
        assert entity.resolution.status in ("new_entity_candidate", "unresolved")

    def test_resolve_finds_seeded_entity(self, weaviate_cfg, cloud_client):
        """Resolver BM25-matches a seeded EntityRecord at high similarity."""
        from semant_ne.config import ResolutionConfig
        from semant_ne.weaviate.resolver import WeaviateEntityResolver
        from semant_ne.models import LocalEntity
        from semant_ne.ledger import EntityLedger

        # Seed a record
        wv_uuid, db_id = _seed_entity_record(cloud_client, TEST_ENTITY_COLLECTION)

        try:
            resolver = WeaviateEntityResolver(
                weaviate_cfg=weaviate_cfg,
                resolution_cfg=ResolutionConfig(
                    auto_link_threshold=0.5,   # low threshold to guarantee link in test
                    review_threshold=0.2,
                    min_margin_for_auto_link=0.0,
                    use_llm_resolver=False,
                    max_candidates=5,
                ),
            )

            entity = LocalEntity(
                local_entity_id="le_test_002",
                entity_type="person",
                canonical_label="Jan Novák",
                surface_forms=["J. Novák"],
                document_context_summary="Czech athlete Sokol",
            )
            ledger = EntityLedger()
            ledger.entities[entity.local_entity_id] = entity

            resolver.resolve_all(ledger)

            assert entity.resolution is not None
            # Should be linked or at least find our candidate
            if entity.resolution.status == "linked":
                assert entity.resolution.db_entity_id == db_id
            else:
                db_ids_in_candidates = [
                    c.db_entity_id
                    for c in (entity.resolution.candidate_scores or [])
                ]
                assert db_id in db_ids_in_candidates

        finally:
            cloud_client.collections.get(TEST_ENTITY_COLLECTION).data.delete_by_id(wv_uuid)


# ---------------------------------------------------------------------------
# 5. WeaviateEvidenceWriter
# ---------------------------------------------------------------------------


class TestEvidenceWriter:
    def _make_linked_ledger(self, db_id: str):
        """Return a ledger with one entity linked to db_id."""
        from semant_ne.models import LocalEntity, ResolutionDecision
        from semant_ne.ledger import EntityLedger

        entity = LocalEntity(
            local_entity_id="le_ev_001",
            entity_type="person",
            canonical_label="Jan Novák",
            surface_forms=["J. Novák"],
            document_context_summary="Czech athlete.",
        )
        entity.resolution = ResolutionDecision(
            status="linked",
            db_entity_id=db_id,
            confidence=0.95,
            explanation="Test link.",
        )
        ledger = EntityLedger()
        ledger.entities[entity.local_entity_id] = entity
        return ledger

    def test_evidence_write_creates_object(self, weaviate_cfg, cloud_client):
        """EvidenceWriter creates an evidence object in the cloud collection."""
        from weaviate.classes.query import Filter  # type: ignore[import-untyped]
        from semant_ne.config import UpdateConfig
        from semant_ne.models import DocumentMetadata
        from semant_ne.weaviate.evidence_writer import WeaviateEvidenceWriter

        db_id = f"ev_test_{uuid.uuid4().hex[:8]}"
        ledger = self._make_linked_ledger(db_id)
        doc_meta = DocumentMetadata(
            document_id="test_doc_001",
            title="Test Document",
            date="1940",
            language=["cs"],
        )

        writer = WeaviateEvidenceWriter(
            weaviate_cfg=weaviate_cfg,
            update_cfg=UpdateConfig(write_entity_document_evidence=True),
        )
        logs = writer.write_evidence(
            document=doc_meta,
            ledger=ledger,
            run_id="run_test_001",
            mentions=[],
        )

        assert len(logs) == 1
        assert logs[0].status == "success"

        # Verify it was actually written
        evidence_col = cloud_client.collections.get(TEST_EVIDENCE_COLLECTION)
        expected_id = f"ev_test_doc_001_le_ev_001_{db_id}"
        result = evidence_col.query.fetch_objects(
            filters=Filter.by_property("evidence_id").equal(expected_id),
            limit=1,
        )
        assert len(result.objects) == 1
        props = result.objects[0].properties
        assert props["document_id"] == "test_doc_001"
        assert props["db_entity_id"] == db_id
        assert props["confidence"] == pytest.approx(0.95)

    def test_evidence_write_is_idempotent(self, weaviate_cfg, cloud_client):
        """Writing evidence twice updates rather than duplicates the record."""
        from weaviate.classes.query import Filter  # type: ignore[import-untyped]
        from semant_ne.config import UpdateConfig
        from semant_ne.models import DocumentMetadata
        from semant_ne.weaviate.evidence_writer import WeaviateEvidenceWriter

        db_id = f"ev_idem_{uuid.uuid4().hex[:8]}"
        ledger = self._make_linked_ledger(db_id)
        doc_meta = DocumentMetadata(
            document_id="test_doc_002",
            title="Test Document 2",
            language=["cs"],
        )
        writer = WeaviateEvidenceWriter(
            weaviate_cfg=weaviate_cfg,
            update_cfg=UpdateConfig(write_entity_document_evidence=True),
        )

        writer.write_evidence(document=doc_meta, ledger=ledger, run_id="run_a", mentions=[])
        writer.write_evidence(document=doc_meta, ledger=ledger, run_id="run_b", mentions=[])

        evidence_col = cloud_client.collections.get(TEST_EVIDENCE_COLLECTION)
        expected_id = f"ev_test_doc_002_le_ev_001_{db_id}"
        result = evidence_col.query.fetch_objects(
            filters=Filter.by_property("evidence_id").equal(expected_id),
            limit=10,
        )
        # Idempotent: exactly one object, not two
        assert len(result.objects) == 1


# ---------------------------------------------------------------------------
# 6. WeaviateEntityRecordUpdater
# ---------------------------------------------------------------------------


class TestEntityRecordUpdater:
    def test_direct_update_adds_alias_and_description(self, weaviate_cfg, cloud_client):
        """RecordUpdater adds a new alias and fills short_description."""
        from weaviate.classes.query import Filter  # type: ignore[import-untyped]
        from semant_ne.config import UpdateConfig
        from semant_ne.models import DocumentMetadata, LocalEntity, ResolutionDecision
        from semant_ne.ledger import EntityLedger
        from semant_ne.weaviate.record_updater import WeaviateEntityRecordUpdater

        wv_uuid, db_id = _seed_entity_record(cloud_client, TEST_ENTITY_COLLECTION)
        # Seed has short_description filled; clear it so we can test fill_empty
        cloud_client.collections.get(TEST_ENTITY_COLLECTION).data.update(
            uuid=wv_uuid,
            properties={"short_description": ""},
        )

        entity = LocalEntity(
            local_entity_id="le_upd_001",
            entity_type="person",
            canonical_label="Jan Novák",
            surface_forms=["Honza Novák"],  # new alias
            document_context_summary="Famous Czech Sokol gymnast.",
        )
        entity.resolution = ResolutionDecision(
            status="linked",
            db_entity_id=db_id,
            confidence=0.95,
            explanation="test",
        )
        ledger = EntityLedger()
        ledger.entities[entity.local_entity_id] = entity

        doc_meta = DocumentMetadata(
            document_id="upd_doc_001",
            title="Update test doc",
            language=["cs"],
        )

        updater = WeaviateEntityRecordUpdater(weaviate_cfg=weaviate_cfg)
        logs = updater.direct_update_records(
            document=doc_meta,
            ledger=ledger,
            update_cfg=UpdateConfig(
                direct_update_entity_record=True,
                add_aliases=True,
                fill_empty_short_description=True,
                append_markdown_evidence=True,
            ),
        )

        assert len(logs) == 1
        assert logs[0].status == "success"
        assert "aliases" in logs[0].fields_changed
        assert "short_description" in logs[0].fields_changed

        # Verify the actual Weaviate object was updated
        col = cloud_client.collections.get(TEST_ENTITY_COLLECTION)
        result = col.query.fetch_objects(
            filters=Filter.by_property("db_entity_id").equal(db_id),
            limit=1,
        )
        props = result.objects[0].properties
        assert "Honza Novák" in props["aliases"]
        assert props["short_description"] == "Famous Czech Sokol gymnast."
        assert "upd_doc_001" in props.get("evidence_document_ids", [])

        # Cleanup
        col.data.delete_by_id(wv_uuid)

    def test_direct_update_skips_when_no_linked_entities(self, weaviate_cfg):
        """RecordUpdater returns empty list when no linked entities in ledger."""
        from semant_ne.config import UpdateConfig
        from semant_ne.models import DocumentMetadata
        from semant_ne.ledger import EntityLedger
        from semant_ne.weaviate.record_updater import WeaviateEntityRecordUpdater

        ledger = EntityLedger()  # empty

        logs = WeaviateEntityRecordUpdater(weaviate_cfg).direct_update_records(
            document=DocumentMetadata(document_id="empty_doc", language=["cs"]),
            ledger=ledger,
            update_cfg=UpdateConfig(direct_update_entity_record=True),
        )
        assert logs == []

    def test_semant_revision_incremented(self, weaviate_cfg, cloud_client):
        """semant_revision is incremented on each update."""
        from weaviate.classes.query import Filter  # type: ignore[import-untyped]
        from semant_ne.config import UpdateConfig
        from semant_ne.models import DocumentMetadata, LocalEntity, ResolutionDecision
        from semant_ne.ledger import EntityLedger
        from semant_ne.weaviate.record_updater import WeaviateEntityRecordUpdater

        wv_uuid, db_id = _seed_entity_record(cloud_client, TEST_ENTITY_COLLECTION)

        entity = LocalEntity(
            local_entity_id="le_rev_001",
            entity_type="person",
            canonical_label="Jan Novák",
            surface_forms=["Rev Test"],
            document_context_summary="Revision test entity.",
        )
        entity.resolution = ResolutionDecision(
            status="linked",
            db_entity_id=db_id,
            confidence=0.9,
            explanation="test",
        )
        ledger = EntityLedger()
        ledger.entities[entity.local_entity_id] = entity

        updater = WeaviateEntityRecordUpdater(weaviate_cfg)
        update_cfg = UpdateConfig(
            direct_update_entity_record=True,
            add_aliases=True,
            append_markdown_evidence=True,
        )
        doc_meta = DocumentMetadata(document_id="rev_doc_001", language=["cs"])

        updater.direct_update_records(document=doc_meta, ledger=ledger, update_cfg=update_cfg)

        col = cloud_client.collections.get(TEST_ENTITY_COLLECTION)
        result = col.query.fetch_objects(
            filters=Filter.by_property("db_entity_id").equal(db_id),
            limit=1,
        )
        assert result.objects[0].properties["semant_revision"] == 1

        # Cleanup
        col.data.delete_by_id(wv_uuid)
