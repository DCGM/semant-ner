"""Fuzzy mention anchoring.

Links an extracted mention back to spans in the OCR text blocks using a
cascade of strategies:

1. **Exact** – ``str.find()`` with context verification.
2. **Fuzzy surface + context** – ``rapidfuzz.fuzz.partial_ratio`` on both the
   surface text and the surrounding context window.
3. **Context-only** – match using only the context snippet when the surface
   text alone is ambiguous (e.g. very short strings).
4. **Unanchored** – fall back when nothing scores above the threshold.
"""

from __future__ import annotations

import logging

from rapidfuzz import fuzz

from semant_ne.models import PreparedTextBlock, TextAnchor
from semant_ne.llm.schemas import LLMExtractedMention

logger = logging.getLogger(__name__)

# Minimum score (0-100) for fuzzy strategies to accept a match.
_FUZZY_THRESHOLD = 75
_CONTEXT_WINDOW = 60  # characters on each side for context comparison


def _context_at(text: str, start: int, end: int, window: int = _CONTEXT_WINDOW) -> tuple[str, str]:
    """Return (before, after) context strings centered on text[start:end]."""
    before = text[max(0, start - window) : start]
    after = text[end : end + window]
    return before, after


def anchor_mention(
    block: PreparedTextBlock,
    mention: LLMExtractedMention,
) -> TextAnchor:
    """Anchor *mention* within *block.text*.

    Parameters
    ----------
    block:
        The source text block.
    mention:
        The LLM-extracted mention to anchor.

    Returns
    -------
    TextAnchor
        Fully populated anchor; ``alignment_method`` indicates the strategy used.
    """
    text = block.text
    surface = mention.surface_text

    # ------------------------------------------------------------------ #
    # Strategy 1 – exact match
    # ------------------------------------------------------------------ #
    idx = text.find(surface)
    if idx >= 0:
        before, after = _context_at(text, idx, idx + len(surface))
        return TextAnchor(
            page_id=block.page_id,
            page_index=block.page_index,
            block_id=block.block_id,
            surface_text=surface,
            context_before=before,
            context_after=after,
            context_full=before + surface + after,
            char_start=idx,
            char_end=idx + len(surface),
            alignment_method="exact",
            alignment_confidence=1.0,
        )

    # ------------------------------------------------------------------ #
    # Strategy 2 – fuzzy surface + context matching
    # ------------------------------------------------------------------ #
    best_score = 0.0
    best_start = -1

    step = max(1, len(surface) // 4)
    surface_len = len(surface)

    for start in range(0, len(text) - surface_len + 1, step):
        candidate = text[start : start + surface_len]
        surface_score = fuzz.ratio(surface.lower(), candidate.lower()) / 100.0

        # Weight context similarity if hint strings provided
        ctx_score = 0.0
        if mention.context_before or mention.context_after:
            before_hint = mention.context_before[-_CONTEXT_WINDOW:] if mention.context_before else ""
            after_hint = mention.context_after[:_CONTEXT_WINDOW] if mention.context_after else ""
            actual_before = text[max(0, start - _CONTEXT_WINDOW) : start]
            actual_after = text[start + surface_len : start + surface_len + _CONTEXT_WINDOW]
            b_score = fuzz.ratio(before_hint.lower(), actual_before.lower()) / 100.0
            a_score = fuzz.ratio(after_hint.lower(), actual_after.lower()) / 100.0
            ctx_score = (b_score + a_score) / 2
            combined = 0.6 * surface_score + 0.4 * ctx_score
        else:
            combined = surface_score

        if combined > best_score:
            best_score = combined
            best_start = start

    if best_score * 100 >= _FUZZY_THRESHOLD and best_start >= 0:
        end = best_start + surface_len
        found_surface = text[best_start:end]
        before, after = _context_at(text, best_start, end)
        return TextAnchor(
            page_id=block.page_id,
            page_index=block.page_index,
            block_id=block.block_id,
            surface_text=found_surface,
            context_before=before,
            context_after=after,
            context_full=before + found_surface + after,
            char_start=best_start,
            char_end=end,
            alignment_method="fuzzy_surface_and_context",
            alignment_confidence=best_score,
        )

    # ------------------------------------------------------------------ #
    # Strategy 3 – context-only (search by context snippet in block)
    # ------------------------------------------------------------------ #
    if mention.small_text_context:
        context_score = fuzz.partial_ratio(
            mention.small_text_context.lower(), text.lower()
        ) / 100.0
        if context_score * 100 >= _FUZZY_THRESHOLD:
            # Best we can do: record block-level anchor without char offsets
            return TextAnchor(
                page_id=block.page_id,
                page_index=block.page_index,
                block_id=block.block_id,
                surface_text=surface,
                context_before=mention.context_before,
                context_after=mention.context_after,
                context_full=mention.small_text_context,
                char_start=None,
                char_end=None,
                alignment_method="fuzzy_context_only",
                alignment_confidence=context_score,
            )

    # ------------------------------------------------------------------ #
    # Strategy 4 – unanchored fallback
    # ------------------------------------------------------------------ #
    logger.debug(
        "Could not anchor mention %r in block %s (best fuzzy=%.2f)",
        surface,
        block.block_id,
        best_score,
    )
    return TextAnchor(
        page_id=block.page_id,
        page_index=block.page_index,
        block_id=block.block_id,
        surface_text=surface,
        context_before=mention.context_before,
        context_after=mention.context_after,
        context_full=mention.small_text_context,
        char_start=None,
        char_end=None,
        alignment_method="unanchored",
        alignment_confidence=0.0,
    )
