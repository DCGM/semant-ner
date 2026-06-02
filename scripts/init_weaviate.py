#!/usr/bin/env python3
"""Standalone script to initialise Weaviate collections for semant-ne.

Delegates to :func:`semant_ne.weaviate.init_collections.init_weaviate`.

Usage::

    python scripts/init_weaviate.py [--url http://localhost:8080] [--api-key KEY]

Options
-------
--url TEXT        Weaviate server URL.  Default: http://localhost:8080.
--api-key TEXT    Optional Weaviate API key.
--entity-record-collection TEXT    Default: EntityRecord.
--evidence-collection TEXT         Default: EntityDocumentEvidence.
--force           Drop and recreate existing collections.
"""
from __future__ import annotations

import argparse
import logging
import sys

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Initialise Weaviate collections for semant-ne.",
    )
    parser.add_argument("--url", default="http://localhost:8080")
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--entity-record-collection", default="EntityRecord")
    parser.add_argument("--evidence-collection", default="EntityDocumentEvidence")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    from semant_ne.weaviate.init_collections import init_weaviate

    try:
        init_weaviate(
            url=args.url,
            api_key=args.api_key,
            entity_record_collection=args.entity_record_collection,
            evidence_collection=args.evidence_collection,
            force=args.force,
        )
    except Exception as exc:  # noqa: BLE001
        logger.error("Initialisation failed: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
