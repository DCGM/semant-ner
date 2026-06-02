"""Tests for semant_ne.weaviate.record_updater – WeaviateEntityRecordUpdater.

Weaviate I/O is fully mocked.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from semant_ne.config import UpdateConfig, WeaviateConfig
from semant_ne.ledger import EntityLedger
from semant_ne.models import DocumentMetadata, LocalEntity, PageMetadata, ResolutionDecision
from semant_ne.weaviate.record_updater import (
    WeaviateEntityRecordUpdater,
    _recompute_search_text,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _doc() -> DocumentMetadata:
    return DocumentMetadata(
        document_id="doc-test-999",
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


def _entity(
    local_id: str = "le_000001",
    db_id: str = "person-000123",
    label: str = "Jan Novák",
    surface_forms: list[str] | None = None,
) -> LocalEntity:
    e = LocalEntity(
        local_entity_id=local_id,
        entity_type="person",
        canonical_label=label,
        surface_forms=surface_forms or [label, "Novák"],
        variants=["J. Novák"],
        mentions=[],
        document_context_summary="Speaker at the academy event.",
    )
    e.resolution = ResolutionDecision(
        status="linked",
        db_entity_id=db_id,
        confidence=0.94,
        explanation="auto",
    )
    return e


def _existing_record(db_id: str = "person-000123") -> dict:
    return {
        "db_entity_id": db_id,
        "canonical_label": "Jan Novák",
        "entity_type": "person",
        "aliases": ["Jana Nováková"],
        "short_description": "",
        "markdown_text": "## Jan Novák\nCzech scientist.\n",
        "labels_by_language": {},
        "external_ids": {},
        "facts": {},
        "evidence_document_ids": [],
        "evidence_refs": [],
        "search_text": "Jan Novák Jana Nováková",
        "updated_at": "2025-01-01T00:00:00+00:00",
        "semant_revision": 5,
    }


def _make_collection(record_or_none: dict | None):
    collection = MagicMock()
    existing = MagicMock()
    if record_or_none is not None:
        obj = MagicMock()
        obj.uuid = "bbbbbbbb-0000-0000-0000-000000000002"
        obj.properties = record_or_none
        existing.objects = [obj]
    else:
        existing.objects = []
    collection.query.fetch_objects.return_value = existing
    return collection


# ---------------------------------------------------------------------------
# _recompute_search_text
# ---------------------------------------------------------------------------


def test_recompute_search_text_basic() -> None:
    record = {
        "canonical_label": "Jan Novák",
        "aliases": ["Novák", "J. Novák"],
        "short_description": "Czech scientist",
        "labels_by_language": {},
        "external_ids": {},
    }
    text = _recompute_search_text(record)
    assert "Jan Novák" in text
    assert "Novák" in text
    assert "Czech scientist" in text


def test_recompute_search_text_deduplicates() -> None:
    record = {
        "canonical_label": "Novák",
        "aliases": ["Novák"],
        "short_description": "",
        "labels_by_language": {},
        "external_ids": {},
    }
    text = _recompute_search_text(record)
    # "Novák" should appear only once
    assert text.count("Novák") == 1


# ---------------------------------------------------------------------------
# WeaviateEntityRecordUpdater
# ---------------------------------------------------------------------------


@patch("semant_ne.weaviate.record_updater.open_weaviate")
def test_direct_update_adds_aliases(mock_open_weaviate) -> None:
    """New surface forms should be added to the aliases list."""
    record = _existing_record()
    collection = _make_collection(record)

    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = collection

    cfg = UpdateConfig(
        direct_update_entity_record=True,
        add_aliases=True,
        fill_empty_short_description=True,
        append_markdown_evidence=True,
    )
    updater = WeaviateEntityRecordUpdater(WeaviateConfig())
    e = _entity(surface_forms=["Jan Novák", "Novák", "prof. Novák"])
    ledger = EntityLedger()
    ledger.entities[e.local_entity_id] = e

    logs = updater.direct_update_records(_doc(), ledger, cfg)
    assert len(logs) == 1
    assert logs[0].status == "success"
    assert "aliases" in logs[0].fields_changed
    # aliases should include the new form
    call_kwargs = collection.data.update.call_args[1]["properties"]
    assert "prof. Novák" in call_kwargs["aliases"]


@patch("semant_ne.weaviate.record_updater.open_weaviate")
def test_direct_update_fills_empty_description(mock_open_weaviate) -> None:
    record = _existing_record()
    record["short_description"] = ""
    collection = _make_collection(record)

    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = collection

    cfg = UpdateConfig(
        direct_update_entity_record=True,
        add_aliases=False,
        fill_empty_short_description=True,
        append_markdown_evidence=False,
    )
    updater = WeaviateEntityRecordUpdater(WeaviateConfig())
    e = _entity()
    ledger = EntityLedger()
    ledger.entities[e.local_entity_id] = e

    logs = updater.direct_update_records(_doc(), ledger, cfg)
    assert logs[0].status == "success"
    assert "short_description" in logs[0].fields_changed
    props = collection.data.update.call_args[1]["properties"]
    assert props["short_description"] == e.document_context_summary


@patch("semant_ne.weaviate.record_updater.open_weaviate")
def test_direct_update_appends_markdown(mock_open_weaviate) -> None:
    record = _existing_record()
    collection = _make_collection(record)

    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = collection

    cfg = UpdateConfig(
        direct_update_entity_record=True,
        add_aliases=False,
        fill_empty_short_description=False,
        append_markdown_evidence=True,
    )
    updater = WeaviateEntityRecordUpdater(WeaviateConfig())
    e = _entity()
    ledger = EntityLedger()
    ledger.entities[e.local_entity_id] = e

    logs = updater.direct_update_records(_doc(), ledger, cfg)
    assert "markdown_text" in logs[0].fields_changed
    props = collection.data.update.call_args[1]["properties"]
    assert "doc-test-999" in props["markdown_text"]


@patch("semant_ne.weaviate.record_updater.open_weaviate")
def test_direct_update_disabled(mock_open_weaviate) -> None:
    cfg = UpdateConfig(direct_update_entity_record=False)
    updater = WeaviateEntityRecordUpdater(WeaviateConfig())
    ledger = EntityLedger()
    ledger.entities["le_000001"] = _entity()
    logs = updater.direct_update_records(_doc(), ledger, cfg)
    assert logs == []
    mock_open_weaviate.assert_not_called()


@patch("semant_ne.weaviate.record_updater.open_weaviate")
def test_direct_update_record_not_found_returns_skipped(mock_open_weaviate) -> None:
    collection = _make_collection(None)  # no existing record

    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = collection

    cfg = UpdateConfig(direct_update_entity_record=True)
    updater = WeaviateEntityRecordUpdater(WeaviateConfig())
    e = _entity()
    ledger = EntityLedger()
    ledger.entities[e.local_entity_id] = e

    logs = updater.direct_update_records(_doc(), ledger, cfg)
    assert len(logs) == 1
    assert logs[0].status == "skipped"


@patch("semant_ne.weaviate.record_updater.open_weaviate")
def test_direct_update_increments_semant_revision(mock_open_weaviate) -> None:
    record = _existing_record()
    record["semant_revision"] = 5
    collection = _make_collection(record)

    mock_client = MagicMock()
    mock_open_weaviate.return_value.__enter__ = MagicMock(return_value=mock_client)
    mock_open_weaviate.return_value.__exit__ = MagicMock(return_value=False)
    mock_client.collections.get.return_value = collection

    cfg = UpdateConfig(direct_update_entity_record=True, add_aliases=True)
    updater = WeaviateEntityRecordUpdater(WeaviateConfig())
    e = _entity(surface_forms=["Jan Novák", "totally new form"])
    ledger = EntityLedger()
    ledger.entities[e.local_entity_id] = e

    logs = updater.direct_update_records(_doc(), ledger, cfg)
    assert logs[0].status == "success"
    props = collection.data.update.call_args[1]["properties"]
    assert props["semant_revision"] == 6
