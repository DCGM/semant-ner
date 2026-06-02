"""Create Weaviate collections required by semant-ne (idempotent).

This module is imported by both the ``semant-ne init-weaviate`` CLI command
and the standalone script at ``scripts/init_weaviate.py``.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Collection schemas
# ---------------------------------------------------------------------------

ENTITY_RECORD_PROPERTIES: list[dict[str, Any]] = [
    {"name": "db_entity_id",    "dataType": "text"},
    {"name": "entity_type",     "dataType": "text"},
    {"name": "canonical_label", "dataType": "text"},
    {"name": "aliases",         "dataType": "text[]"},
    {"name": "search_text",     "dataType": "text"},
    {"name": "short_description", "dataType": "text"},
    {"name": "markdown_text",   "dataType": "text"},
    {"name": "labels_by_language",  "dataType": "text"},
    {"name": "facts",               "dataType": "text"},
    {"name": "external_ids",        "dataType": "text"},
    {"name": "evidence_document_ids", "dataType": "text[]"},
    {"name": "evidence_refs",         "dataType": "text"},
    {"name": "review_status",    "dataType": "text"},
    {"name": "updated_at",       "dataType": "date"},
    {"name": "semant_revision",  "dataType": "int"},
]

ENTITY_DOCUMENT_EVIDENCE_PROPERTIES: list[dict[str, Any]] = [
    {"name": "evidence_id",     "dataType": "text"},
    {"name": "document_id",     "dataType": "text"},
    {"name": "local_entity_id", "dataType": "text"},
    {"name": "db_entity_id",    "dataType": "text"},
    {"name": "entity_type",              "dataType": "text"},
    {"name": "canonical_label_in_document", "dataType": "text"},
    {"name": "surface_forms",            "dataType": "text[]"},
    {"name": "mention_count",            "dataType": "int"},
    {"name": "page_ids",                 "dataType": "text[]"},
    {"name": "context_summary",          "dataType": "text"},
    {"name": "mention_ids",              "dataType": "text[]"},
    {"name": "claim_ids",                "dataType": "text[]"},
    {"name": "confidence",  "dataType": "number"},
    {"name": "run_id",      "dataType": "text"},
    {"name": "created_at",  "dataType": "date"},
    {"name": "updated_at",  "dataType": "date"},
]

_BM25_ENTITY_RECORD = [
    "canonical_label", "aliases", "short_description", "search_text", "markdown_text",
]

_BM25_EVIDENCE = [
    "canonical_label_in_document", "context_summary", "surface_forms",
]


def _collection_exists(client: Any, name: str) -> bool:
    try:
        client.collections.get(name)
        return True
    except Exception:  # noqa: BLE001
        return False


# Properties to include in the Weaviate-hosted embedding vector (text2vec_weaviate).
_EMBED_ENTITY_RECORD = [
    "canonical_label", "aliases", "short_description", "search_text",
]
_EMBED_EVIDENCE = [
    "canonical_label_in_document", "surface_forms", "context_summary",
]


def _create_collection(
    client: Any,
    name: str,
    properties: list[dict[str, Any]],
    bm25_properties: list[str],
    embed_properties: list[str] | None = None,
    embeddings_model: str | None = None,
) -> None:
    """Create a Weaviate v4 collection with BM25-indexed text properties.

    When *embeddings_model* is given the collection is created with a
    ``text2vec_weaviate`` named vector targeting *embed_properties*.
    """
    import weaviate.classes.config as wvc  # type: ignore[import-untyped]

    data_type_map = {
        "text":    wvc.DataType.TEXT,
        "text[]":  wvc.DataType.TEXT_ARRAY,
        "int":     wvc.DataType.INT,
        "number":  wvc.DataType.NUMBER,
        "date":    wvc.DataType.DATE,
    }

    embed_set = set(embed_properties or [])
    wv_props = []
    for p in properties:
        dt = data_type_map.get(p["dataType"], wvc.DataType.TEXT)
        tokenize = p["name"] in bm25_properties
        # Skip vectorization for properties not in the embed set when a model is
        # configured; always skip for non-text types.
        skip_vec = (
            embeddings_model is None
            or p["name"] not in embed_set
            or p["dataType"] not in ("text", "text[]")
        )
        wv_props.append(
            wvc.Property(
                name=p["name"],
                data_type=dt,
                index_filterable=True,
                index_searchable=tokenize,
                skip_vectorization=skip_vec,
            )
        )

    if embeddings_model:
        vector_cfg = [
            wvc.Configure.Vectors.text2vec_weaviate(
                name="default",
                model=embeddings_model,
                source_properties=list(embed_set),
                vectorize_collection_name=False,
            )
        ]
        # Use vector_config (new API) to avoid deprecation warning
        client.collections.create(
            name=name,
            properties=wv_props,
            vector_config=vector_cfg,
        )
    else:
        client.collections.create(
            name=name,
            properties=wv_props,
            vectorizer_config=wvc.Configure.Vectorizer.none(),
        )
    logger.info("Created collection '%s' (embeddings_model=%s).", name, embeddings_model or "none")


def init_weaviate(
    url: str = "http://localhost:8080",
    api_key: str | None = None,
    grpc_host: str | None = None,
    entity_record_collection: str = "EntityRecord",
    evidence_collection: str = "EntityDocumentEvidence",
    force: bool = False,
    embeddings_model: str | None = None,
) -> None:
    """Create Weaviate collections for semant-ne (idempotent).

    Parameters
    ----------
    url:
        Weaviate server URL.
    api_key:
        Optional API key.
    grpc_host:
        Optional gRPC host override (required for Weaviate Cloud Service).
    entity_record_collection:
        Name of the EntityRecord collection.
    evidence_collection:
        Name of the EntityDocumentEvidence collection.
    force:
        Drop and recreate existing collections if ``True``.
    embeddings_model:
        Weaviate-hosted embedding model name, e.g.
        ``'Snowflake/snowflake-arctic-embed-l-v2.0'``.  When set, the
        ``EntityRecord`` and ``EntityDocumentEvidence`` collections are
        configured with a ``text2vec_weaviate`` named vector so that objects
        are automatically embedded on insert/update.
    """
    from semant_ne.config import WeaviateConfig
    from semant_ne.weaviate.client import open_weaviate

    cfg = WeaviateConfig(
        url=url,
        api_key=api_key,
        grpc_host=grpc_host,
        entity_record_collection=entity_record_collection,
        evidence_collection=evidence_collection,
        embeddings_model=embeddings_model,
    )

    with open_weaviate(cfg) as client:
        for col_name, properties, bm25_props, embed_props in [
            (entity_record_collection, ENTITY_RECORD_PROPERTIES, _BM25_ENTITY_RECORD, _EMBED_ENTITY_RECORD),
            (evidence_collection, ENTITY_DOCUMENT_EVIDENCE_PROPERTIES, _BM25_EVIDENCE, _EMBED_EVIDENCE),
        ]:
            exists = _collection_exists(client, col_name)
            if exists and force:
                logger.warning("Dropping existing collection '%s' (--force).", col_name)
                client.collections.delete(col_name)
                exists = False

            if exists:
                logger.info(
                    "Collection '%s' already exists – skipping (use --force to recreate).",
                    col_name,
                )
            else:
                _create_collection(
                    client, col_name, properties, bm25_props,
                    embed_properties=embed_props,
                    embeddings_model=embeddings_model,
                )

    logger.info("Weaviate initialisation complete.")
