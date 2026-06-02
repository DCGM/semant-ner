"""Core Pydantic data models for semant-ne.

All domain objects used throughout the pipeline are defined here to ensure
a single source of truth for data shapes and validation.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Entity types
# ---------------------------------------------------------------------------

EntityType = Literal[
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

# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------


class BoundingBox(BaseModel):
    """Axis-aligned bounding box in a specific coordinate system."""

    x: int
    y: int
    w: int
    h: int
    coordinate_system: Literal["pixel", "alto", "pagexml"]
    image_width: int | None = None
    image_height: int | None = None


# ---------------------------------------------------------------------------
# OCR token
# ---------------------------------------------------------------------------


class OcrToken(BaseModel):
    """Atomic text token extracted from an OCR source."""

    token_id: str
    source: Literal["ALTO", "PAGE", "TEXT"]
    element_id: str | None = None
    text: str
    page_id: str
    char_start: int
    char_end: int
    bbox: BoundingBox | None = None
    confidence: float | None = None


# ---------------------------------------------------------------------------
# Prepared text block
# ---------------------------------------------------------------------------


class PreparedTextBlock(BaseModel):
    """Unit of text passed to the LLM during entity extraction.

    A block corresponds roughly to a paragraph or coherent OCR region.
    """

    block_id: str
    page_id: str
    page_index: int
    block_index: int

    source: Literal["alto", "pagexml", "plain_text", "visual_llm_corrected"]
    preparation_mode: Literal["ocr_blocks_simple", "visual_correction"]

    text: str
    text_lines: list[str]

    original_ocr_text: str | None = None
    corrected_text: str | None = None
    correction_notes: list[str] = Field(default_factory=list)

    language_hints: list[str] = Field(default_factory=list)

    source_alto_element_ids: list[str] = Field(default_factory=list)
    source_pagexml_element_ids: list[str] = Field(default_factory=list)
    source_token_ids: list[str] = Field(default_factory=list)

    bbox: BoundingBox | None = None

    char_start_in_page_text: int | None = None
    char_end_in_page_text: int | None = None

    confidence: float | None = None


# ---------------------------------------------------------------------------
# Prepared page
# ---------------------------------------------------------------------------


class PreparedPage(BaseModel):
    """All prepared text blocks for a single document page."""

    page_id: str
    page_index: int
    image_path: str | None = None
    width: int | None = None
    height: int | None = None
    blocks: list[PreparedTextBlock] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Mention anchor and mention
# ---------------------------------------------------------------------------


class TextAnchor(BaseModel):
    """Fuzzy anchor linking an extracted mention back to OCR elements."""

    page_id: str
    page_index: int
    block_id: str | None = None

    surface_text: str
    context_before: str
    context_after: str
    context_full: str

    char_start: int | None = None
    char_end: int | None = None

    alignment_method: Literal[
        "exact",
        "fuzzy_surface_and_context",
        "fuzzy_context_only",
        "llm_visual",
        "unanchored",
    ]
    alignment_confidence: float

    alto_element_ids: list[str] = Field(default_factory=list)
    pagexml_element_ids: list[str] = Field(default_factory=list)
    token_ids: list[str] = Field(default_factory=list)

    bbox: BoundingBox | None = None
    crop_path: str | None = None


class ContainedEntityRef(BaseModel):
    """Reference to a nested entity within a mention."""

    surface_text: str
    entity_type: EntityType
    local_entity_id: str | None = None
    mention_id: str | None = None
    relationship: Literal[
        "contains",
        "located_in",
        "affiliated_with",
        "jurisdiction_of",
        "part_of_name",
        "other",
    ] = "contains"
    confidence: float


class Mention(BaseModel):
    """A single occurrence of a named entity in the document."""

    mention_id: str
    local_entity_id: str | None = None

    surface_text: str
    entity_type: EntityType

    proposed_canonical_label: str | None = None
    variants_from_context: list[str] = Field(default_factory=list)

    small_text_context: str

    role_in_context: str | None = None

    anchor: TextAnchor

    contained_entities: list[ContainedEntityRef] = Field(default_factory=list)

    extraction_confidence: float
    extraction_method: Literal["llm_text", "llm_vision", "rule", "manual"]


# ---------------------------------------------------------------------------
# Claims
# ---------------------------------------------------------------------------


class Claim(BaseModel):
    """A structured factual assertion extracted from the document."""

    claim_id: str
    subject_local_entity_id: str

    predicate: Literal[
        "alias",
        "role",
        "occupation",
        "birth_date",
        "death_date",
        "birth_place",
        "death_place",
        "affiliation",
        "related_person",
        "related_organization",
        "related_place",
        "created_work",
        "participated_in_event",
        "external_identifier",
        "description",
        "note",
    ]

    value_text: str
    value_normalized: str | None = None
    value_local_entity_id: str | None = None
    value_db_entity_id: str | None = None

    evidence_mention_ids: list[str] = Field(default_factory=list)
    evidence_block_ids: list[str] = Field(default_factory=list)

    confidence: float

    source: Literal["document_text", "document_image", "authority", "llm_inference"]

    update_eligibility: Literal[
        "safe_direct", "direct_with_caution", "do_not_write"
    ] = "direct_with_caution"


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------


class CandidateScore(BaseModel):
    """A Weaviate entity candidate with a similarity score."""

    db_entity_id: str
    canonical_label: str
    entity_type: EntityType
    score: float
    explanation: str | None = None


class AuthorityLink(BaseModel):
    """External authority reference for an entity."""

    authority: Literal["wikidata", "viaf", "aut", "other"]
    external_id: str
    label: str | None = None
    confidence: float
    search_query: str | None = None


class ResolutionDecision(BaseModel):
    """Outcome of matching a local entity against the Weaviate entity database."""

    status: Literal["linked", "ambiguous", "new_entity_candidate", "unresolved"]
    db_entity_id: str | None = None
    confidence: float
    candidate_scores: list[CandidateScore] = Field(default_factory=list)
    authority_links: list[AuthorityLink] = Field(default_factory=list)
    explanation: str


# ---------------------------------------------------------------------------
# Document-local entity
# ---------------------------------------------------------------------------


class LocalEntity(BaseModel):
    """Document-scoped named entity grouping all its mentions."""

    local_entity_id: str
    entity_type: EntityType

    canonical_label: str
    labels_by_language: dict[str, list[str]] = Field(default_factory=dict)

    surface_forms: list[str] = Field(default_factory=list)
    variants: list[str] = Field(default_factory=list)

    mentions: list[str] = Field(default_factory=list)  # mention_ids

    document_context_summary: str | None = None
    multilingual_notes: list[str] = Field(default_factory=list)

    extracted_claims: list[Claim] = Field(default_factory=list)
    image_observations: list[str] = Field(default_factory=list)

    resolution: ResolutionDecision | None = None


# ---------------------------------------------------------------------------
# Image observation
# ---------------------------------------------------------------------------


class ImageObservation(BaseModel):
    """An observation about an image region on a page."""

    observation_id: str
    page_id: str
    page_index: int
    description: str
    bbox: BoundingBox | None = None
    crop_path: str | None = None
    linked_entity_ids: list[str] = Field(default_factory=list)
    confidence: float


# ---------------------------------------------------------------------------
# Weaviate update log
# ---------------------------------------------------------------------------


class WeaviateUpdateRecord(BaseModel):
    """Record of a write performed (or attempted) against Weaviate.

    Used as the per-update entry in ``DocumentResult.weaviate_updates``.
    """

    update_id: str
    update_type: Literal[
        "update_entity_record",
        "create_entity_record",
        "upsert_evidence",
        "create_evidence",
    ]
    db_entity_id: str | None = None
    local_entity_id: str | None = None
    collection: str
    object_id: str | None = None
    fields_changed: list[str] = Field(default_factory=list)
    status: Literal["success", "skipped", "failed"] = "success"
    error: str | None = None


# ---------------------------------------------------------------------------
# Run metadata
# ---------------------------------------------------------------------------


class RunInfo(BaseModel):
    """Metadata about a processing run."""

    run_id: str
    started_at: str
    finished_at: str | None = None
    tool_version: str
    text_llm_model: str | None = None
    vision_llm_model: str | None = None
    block_preparation_mode: Literal["ocr_blocks_simple", "visual_correction"]
    weaviate_update_mode: Literal["none", "evidence", "direct"]


# ---------------------------------------------------------------------------
# Page metadata (input)
# ---------------------------------------------------------------------------


class PageMetadata(BaseModel):
    """Metadata for one page in the input document directory."""

    page_id: str
    page_index: int
    alto_path: str | None = None
    pagexml_path: str | None = None
    image_path: str | None = None
    width: int | None = None
    height: int | None = None


# ---------------------------------------------------------------------------
# Document metadata (input)
# ---------------------------------------------------------------------------


class DocumentMetadata(BaseModel):
    """Optional metadata provided with the input document directory."""

    document_id: str
    title: str | None = None
    date: str | None = None
    language: list[str] = Field(default_factory=list)
    authors: list[str] = Field(default_factory=list)
    source_system: str | None = None
    source_record_id: str | None = None
    pages: list[PageMetadata] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Top-level output document
# ---------------------------------------------------------------------------


class DocumentResult(BaseModel):
    """Complete output produced for one processed document."""

    schema_version: str = "semant-ne-document-v2"
    document_id: str
    run: RunInfo
    document_metadata: DocumentMetadata
    prepared_pages: list[PreparedPage] = Field(default_factory=list)
    document_summary: str | None = None
    unique_entities: list[LocalEntity] = Field(default_factory=list)
    mentions: list[Mention] = Field(default_factory=list)
    image_observations: list[ImageObservation] = Field(default_factory=list)
    weaviate_updates: list[WeaviateUpdateRecord] = Field(default_factory=list)
    authority_queries: list[dict] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
