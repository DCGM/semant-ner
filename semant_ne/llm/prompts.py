"""Prompt builder for LLM entity extraction.

Constructs the JSON payload that is serialised and sent as the user message.
"""

from __future__ import annotations

import json
from typing import Any

from semant_ne.models import DocumentMetadata, PreparedPage, PreparedTextBlock
from semant_ne.llm.schemas import LLMBlockInput, LLMPageInput

# ---------------------------------------------------------------------------
# Allowed entity types (canonical, lowercase)
# ---------------------------------------------------------------------------

ALLOWED_ENTITY_TYPES: list[str] = [
    "person",
    "organization",
    "geopolitical_entity",
    "location",
    "facility",
    "event",
    "absolute_date",
    "work_of_art_or_cultural_artifact",
    "product",
    "law_norm_or_standard",
    "nationality_religion_or_political_group",
    "specific_substance",
    "disease",
    "drug",
    "therapy",
    "academic_named_concept",
    "language",
    "other_unique_named_entity",
]

_SYSTEM_PROMPT = """\
You are an expert named entity extractor. Your task is to identify named
entities in the provided OCR text blocks from a digitised document page.

IMPORTANT RULES:
1. Output ONLY valid JSON – no prose, no Markdown fences.
2. Normalise entity_type to one of the allowed values (lowercase).
3. Extract only specific, named entities – skip generic common nouns.
4. For every mention, include context_before and context_after (up to 50
   characters each) and a small_text_context (up to 150 characters).
5. Follow the document_local_entity_decision instructions to link or create
   ledger entries.
6. If uncertain, lower the confidence score rather than omitting the entity.
"""

_TASK_DESCRIPTION = (
    "Extract all named entities from the OCR text blocks provided. "
    "For each recognised entity mention, record the surface text, entity type, "
    "a proposed canonical label, the block where it was found, surrounding "
    "context, and a decision on how to link it to the document entity ledger."
)

_INSTRUCTIONS = """\
- surface_text: exact string from the OCR text.
- entity_type: one of allowed_entity_types (lowercase, underscore-separated).
- proposed_canonical_label: normalised / full name of the entity.
- block_id: id of the block containing the mention.
- context_before / context_after: up to 50 characters before/after the mention.
- small_text_context: a sentence or short phrase (≤150 chars) around the mention.
- document_local_entity_decision.decision: "use_existing" if this matches an
  entity already in current_document_entity_memory, otherwise "create_new".
- document_local_entity_decision.local_entity_id: copy from memory when
  use_existing; leave null for create_new.
- confidence: 0.0–1.0.
Return a JSON object matching this schema:
{
  "page_id": "<string>",
  "mentions": [ { ... } ],
  "claims": [ { ... } ],
  "page_summary": "<string>",
  "uncertainties": ["<string>", ...]
}
"""


def _block_to_input(block: PreparedTextBlock) -> LLMBlockInput:
    return LLMBlockInput(
        block_id=block.block_id,
        text=block.text,
        page_id=block.page_id,
        char_offset_start=block.char_start_in_page_text or 0,
        char_offset_end=block.char_end_in_page_text or 0,
        block_index=block.block_index,
        language_hints=block.language_hints,
        is_overlap=False,
    )


def build_page_extraction_messages(
    document_meta: DocumentMetadata,
    prepared_page: PreparedPage,
    entity_memory: list[dict[str, Any]],
    allowed_entity_types: list[str] | None = None,
) -> list[dict]:
    """Build OpenAI-format messages for page entity extraction.

    Parameters
    ----------
    document_meta:
        Document-level metadata.
    prepared_page:
        The page whose blocks are to be extracted.
    entity_memory:
        Serialised entity ledger for context (from ``EntityLedger.to_llm_memory()``).
    allowed_entity_types:
        Override the default list of allowed entity types.

    Returns
    -------
    list[dict]
        List of ``{"role": ..., "content": ...}`` dicts ready for the API.
    """
    types = allowed_entity_types or ALLOWED_ENTITY_TYPES

    doc_dict = {
        "document_id": document_meta.document_id,
        "title": document_meta.title,
        "language": document_meta.language,
    }
    page_dict = {
        "page_id": prepared_page.page_id,
        "page_index": prepared_page.page_index,
    }
    blocks = [_block_to_input(b) for b in prepared_page.blocks]

    payload = LLMPageInput(
        task=_TASK_DESCRIPTION,
        document=doc_dict,
        page=page_dict,
        current_document_entity_memory=entity_memory,
        prepared_blocks=blocks,
        instructions=_INSTRUCTIONS,
        allowed_entity_types=types,
    )

    user_content = json.dumps(payload.model_dump(), ensure_ascii=False, indent=2)

    return [
        {"role": "system", "content": _SYSTEM_PROMPT},
        {"role": "user", "content": user_content},
    ]
