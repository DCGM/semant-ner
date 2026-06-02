"""Tests for semant_ne.weaviate.evidence_writer – WeaviateEvidenceWriter.

Weaviate I/O is fully mocked.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from semant_ne.config import UpdateConfig, WeaviateConfig
from semant_ne.ledger import EntityLedger
from semant_ne.models import DocumentMetadata, LocalEntity, PageMetadata, ResolutionDecision
from semant_ne.weaviate.evidence_writer import WeaviateEvidenceWriter, _build_evidence_id


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _doc() -> DocumentMetadata:
    return DocumentMetadata(
        document_id="doc-test-001",
        pages=[
            PageMetadata(
                page_id="page-000001",
                page_index=1,
                image_path=None,
                width=None,
                height=None,
                alto_path=None,
                pagexml_path=None,
            )
        ],
    )


def _entity(local_id: str = "le_000001", db_id: str = "person-000123") -> LocalEntity:
    e = LocalEntity(
        local_entity_id=local_id,
        entity_type="person",
        canonical_label="Jan Novák",
        surface_forms=["Jan Novák", "Novák"],
        mentions=[],
    )
    e.resolution = ResolutionDecision(
        status="linked",
        db_entity_id=db_id,
        confidence=0.94,
        explanation="auto-linked",
    )
    return e


def _ledger(*entities) -> EntityLedger:
    ledger = EntityLedger()
    for e in entities:
        ledger.entities[e.local_entity_id] = e
    return ledger


def _make_collection(existing_objects: list | None = None):
    """Return a mock Weaviate collection."""
    collection = MagicMock()
    result = MagicMock()
    result.objects = existing_objects or []
    collection.query.fetch_objects.return_value = result
    new_uuid = "aaaaaaaa-0000-0000-0000-000000000001"
    collection.data.insert.return_value = new_uuid
    return collection


# ---------------------------------------------------------------------------
# _build_evidence_id
# ---------------------------------------------------------------------------


def test_evidence_id_format() -> None:
    eid = _build_evidence_id("doc-123", "le_000001", "person-000123")
    assert eid == "ev_doc-123_le_000001_person-000123"


# ---------------------------------------------------------------------------
# WeaviateEvidenceWriter
# ---------------------------------------------------------------------------


@patch("semant_ne.weaviate.evidence_writer.open_weaviate")
def test_write_evidence_creates_new(mock_open_weaviate) -> None:
    """Writing evidence for a new entity should call collection.data.insert."""
    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = _make_collection()

    cfg = UpdateConfig(write_entity_document_evidence=True)
    writer = WeaviateEvidenceWriter(WeaviateConfig(), cfg)
    logs = writer.write_evidence(_doc(), _ledger(_entity()), run_id="run-001")

    assert len(logs) == 1
    assert logs[0].status == "success"
    assert logs[0].update_type == "create_evidence"
    mock_client.collections.get.return_value.data.insert.assert_called_once()


@patch("semant_ne.weaviate.evidence_writer.open_weaviate")
def test_write_evidence_updates_existing(mock_open_weaviate) -> None:
    """Writing evidence when an object already exists should call update."""
    existing_obj = MagicMock()
    existing_obj.uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    existing_obj.properties = {"created_at": "2026-01-01T00:00:00+00:00"}
    collection = _make_collection(existing_objects=[existing_obj])

    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = collection

    cfg = UpdateConfig(write_entity_document_evidence=True)
    writer = WeaviateEvidenceWriter(WeaviateConfig(), cfg)
    logs = writer.write_evidence(_doc(), _ledger(_entity()), run_id="run-002")

    assert len(logs) == 1
    assert logs[0].status == "success"
    assert logs[0].update_type == "upsert_evidence"
    collection.data.update.assert_called_once()


@patch("semant_ne.weaviate.evidence_writer.open_weaviate")
def test_write_evidence_disabled(mock_open_weaviate) -> None:
    """When write_entity_document_evidence is False, no writes should occur."""
    cfg = UpdateConfig(write_entity_document_evidence=False)
    writer = WeaviateEvidenceWriter(WeaviateConfig(), cfg)
    logs = writer.write_evidence(_doc(), _ledger(_entity()), run_id="run-003")
    assert logs == []
    mock_open_weaviate.assert_not_called()


@patch("semant_ne.weaviate.evidence_writer.open_weaviate")
def test_write_evidence_no_linked_entities(mock_open_weaviate) -> None:
    """No linked entities → empty result without connecting to Weaviate."""
    from semant_ne.models import LocalEntity

    unresolved = LocalEntity(
        local_entity_id="le_000099",
        entity_type="person",
        canonical_label="Unknown",
        surface_forms=["Unknown"],
        mentions=[],
    )
    cfg = UpdateConfig(write_entity_document_evidence=True)
    writer = WeaviateEvidenceWriter(WeaviateConfig(), cfg)
    logs = writer.write_evidence(_doc(), _ledger(unresolved), run_id="run-004")
    assert logs == []


@patch("semant_ne.weaviate.evidence_writer.open_weaviate")
def test_write_evidence_handles_weaviate_error(mock_open_weaviate) -> None:
    """Weaviate error → failed record returned, no exception raised."""
    collection = MagicMock()
    result = MagicMock()
    result.objects = []
    collection.query.fetch_objects.return_value = result
    collection.data.insert.side_effect = RuntimeError("connection refused")

    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = collection

    cfg = UpdateConfig(write_entity_document_evidence=True)
    writer = WeaviateEvidenceWriter(WeaviateConfig(), cfg)
    logs = writer.write_evidence(_doc(), _ledger(_entity()), run_id="run-005")

    assert len(logs) == 1
    assert logs[0].status == "failed"
    assert "connection refused" in logs[0].error
