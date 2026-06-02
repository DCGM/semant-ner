"""Pydantic schemas for LLM extraction input/output.

These models represent the *LLM-facing* data structures and are intentionally
permissive (``extra="ignore"``) so that future model output additions do not
break parsing.  Domain models live in ``semant_ne.models``.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Permissive(BaseModel):
    """Base class that silently ignores extra fields from the LLM."""

    model_config = ConfigDict(extra="ignore")


# ---------------------------------------------------------------------------
# Input-side helpers (what we send as JSON)
# ---------------------------------------------------------------------------


class LLMBlockInput(_Permissive):
    """A single text block sent to the LLM."""

    block_id: str
    text: str
    page_id: str
    char_offset_start: int = 0
    char_offset_end: int = 0
    block_index: int = 0
    language_hints: list[str] = Field(default_factory=list)
    is_overlap: bool = False


class LLMPageInput(_Permissive):
    """The full JSON payload sent to the LLM for one page."""

    task: str
    document: dict[str, Any]
    page: dict[str, Any]
    current_document_entity_memory: list[dict[str, Any]]
    prepared_blocks: list[LLMBlockInput]
    instructions: str
    allowed_entity_types: list[str]


# ---------------------------------------------------------------------------
# Output-side (what the LLM returns)
# ---------------------------------------------------------------------------


class LLMLocalEntityDecision(_Permissive):
    """How the LLM decided to attach a mention to the document entity ledger."""

    decision: Literal["use_existing", "create_new"] = "create_new"
    local_entity_id: str | None = None
    confidence: float = 0.0
    reason: str = ""


class LLMContainedEntity(_Permissive):
    """An entity nested inside a larger mention (e.g. a person inside an org)."""

    surface_text: str
    entity_type: str
    relationship: str = ""
    proposed_canonical_label: str = ""
    local_entity_id: str | None = None
    confidence: float = 0.0


class LLMExtractedMention(_Permissive):
    """A single entity mention as returned by the LLM."""

    surface_text: str
    entity_type: str
    proposed_canonical_label: str = ""
    block_id: str = ""
    # Context snippets – small windows around the mention
    small_text_context: str = ""
    context_before: str = ""
    context_after: str = ""
    # Ledger decision
    document_local_entity_decision: LLMLocalEntityDecision = Field(
        default_factory=LLMLocalEntityDecision
    )
    # Alternative surface forms found in this page
    variants_from_context: list[str] = Field(default_factory=list)
    role_in_context: str = ""
    contained_entities: list[LLMContainedEntity] = Field(default_factory=list)
    confidence: float = 0.0


class LLMExtractedClaim(_Permissive):
    """A relational claim extracted by the LLM."""

    subject_surface_text: str = ""
    subject_local_entity_id: str | None = None
    predicate: str = ""
    value_text: str = ""
    value_local_entity_id: str | None = None
    evidence_surface_text: str = ""
    evidence_block_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.0


class LLMImageObservation(_Permissive):
    """Structured observation about a page image (vision extraction)."""

    observation_type: str = ""
    description: str = ""
    confidence: float = 0.0
    bounding_region: dict[str, Any] | None = None


class LLMPageExtractionOutput(_Permissive):
    """The full structured output that the LLM returns for one page."""

    page_id: str = ""
    mentions: list[LLMExtractedMention] = Field(default_factory=list)
    claims: list[LLMExtractedClaim] = Field(default_factory=list)
    image_observations: list[LLMImageObservation] = Field(default_factory=list)
    page_summary: str = ""
    uncertainties: list[str] = Field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LLMPageExtractionOutput":
        """Parse from a raw dict, tolerating missing or extra fields."""
        return cls.model_validate(data)
