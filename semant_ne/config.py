"""Configuration loading and defaults for semant-ne."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


class MergingConfig(BaseModel):
    """Controls how document-local entity deduplication is performed."""

    mode: Literal[
        "python_conservative",
        "llm_page",
        "llm_suggest_then_python",
        "final_llm_consolidation",
    ] = "llm_page"
    """Merge strategy.

    python_conservative
        Only merge when surface forms are identical or overlap by >90% (rapidfuzz).
    llm_page
        Accept the LLM's use_existing/create_new decision per mention.
    llm_suggest_then_python
        LLM suggests; Python validates before accepting.
    final_llm_consolidation
        LLM receives the complete ledger after all pages and proposes merges.
    """

    final_consolidation: bool = False
    """Run a final LLM pass that proposes merges across the whole ledger."""

    python_merge_threshold: float = 0.92
    """rapidfuzz token_set_ratio threshold for python_conservative auto-merge."""

    max_entities_in_consolidation_prompt: int = 150
    """Cap entity list sent to the consolidation LLM to avoid context overflow."""


class BlockConfig(BaseModel):
    """Tuning knobs for text-block preparation."""

    target_chars: int = 1200
    max_chars: int = 2500
    overlap_chars: int = 150


class UpdateConfig(BaseModel):
    """Controls which Weaviate writes are performed."""

    update_weaviate: Literal["none", "evidence", "direct"] = "none"
    direct_update_entity_record: bool = True
    write_entity_document_evidence: bool = True
    add_aliases: bool = True
    add_language_labels: bool = True
    add_external_ids: bool = False
    add_facts: bool = False
    fill_empty_short_description: bool = True
    overwrite_short_description: bool = False
    append_markdown_evidence: bool = True
    regenerate_markdown_text: bool = False
    tolerate_parallel_update_loss: bool = True
    create_new_entity_records: bool = False
    """When True and update_weaviate=="direct", creates EntityRecord for new entities."""


class LLMConfig(BaseModel):
    """LLM connection settings."""

    base_url: str = "http://localhost:11434/v1"
    api_key: str = "ollama"
    text_model: str = "qwen3:14b"
    vision_model: str | None = None
    timeout: int = 120
    max_retries: int = 3
    # Extraction tuning
    max_tokens_per_request: int = 4096
    thinking_budget_tokens: int | None = None
    include_page_image: bool = False
    # Max OCR blocks per LLM call; pages with more blocks are split into batches
    max_blocks_per_batch: int = 40


class ResolutionConfig(BaseModel):
    """Thresholds and settings for entity resolution against Weaviate."""

    auto_link_threshold: float = 0.92
    """Accept candidate as the linked entity if score >= this value."""

    review_threshold: float = 0.75
    """Include candidate in output with 'ambiguous' when score >= this value."""

    min_margin_for_auto_link: float = 0.08
    """Top candidate score must exceed 2nd-best by at least this margin to auto-link."""

    use_llm_resolver: bool = True
    """Send ambiguous cases to the LLM resolver."""

    max_candidates: int = 5
    """Maximum number of Weaviate candidates retrieved per entity."""


class WeaviateConfig(BaseModel):
    """Weaviate connection settings."""

    url: str = "http://localhost:8080"
    api_key: str | None = None
    grpc_host: str | None = None
    """Optional gRPC host override (required for Weaviate Cloud Service instances)."""
    embeddings_model: str | None = None
    """Weaviate-hosted embedding model (e.g. 'Snowflake/snowflake-arctic-embed-l-v2.0').
    When set, collections are created with a text2vec_weaviate vectorizer and
    the resolver uses hybrid (BM25 + vector) search instead of pure BM25."""
    entity_record_collection: str = "EntityRecord"
    evidence_collection: str = "EntityDocumentEvidence"


class Config(BaseModel):
    """Root configuration object."""

    block_preparation_mode: Literal["ocr_blocks_simple", "visual_correction"] = (
        "ocr_blocks_simple"
    )
    blocks: BlockConfig = Field(default_factory=BlockConfig)
    merging: MergingConfig = Field(default_factory=MergingConfig)
    updates: UpdateConfig = Field(default_factory=UpdateConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    weaviate: WeaviateConfig = Field(default_factory=WeaviateConfig)
    resolution: ResolutionConfig = Field(default_factory=ResolutionConfig)
    language_hints: list[str] = Field(default_factory=list)


def load_config(path: Path | None) -> Config:
    """Load configuration from a YAML file, or return defaults if path is None."""
    if path is None:
        return Config()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return Config.model_validate(raw)
