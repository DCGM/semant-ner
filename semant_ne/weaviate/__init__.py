"""Weaviate integration – Phase 4 (resolution) and Phase 5 (direct updates).

Sub-modules
-----------
client
    Low-level connection wrapper around the v4 weaviate-client.
resolver
    Search Weaviate candidates and resolve local entities (Phase 4).
evidence_writer
    Write ``EntityDocumentEvidence`` objects (Phase 5).
record_updater
    Directly update ``EntityRecord`` objects (Phase 5).
"""
