"""Mode A block preparation: ``ocr_blocks_simple``.

Takes OCR text regions (from PAGE XML or ALTO) and packages them into
:class:`~semant_ne.models.PreparedTextBlock` objects suitable for LLM input.

Splitting strategy (in priority order):
1. One OCR region → one block (if within ``max_chars``).
2. If a region exceeds ``max_chars``, split at blank lines, then at sentence
   boundaries (``.``, ``!``, ``?`` followed by whitespace), then by
   ``target_chars`` window with ``overlap_chars`` overlap.
"""

from __future__ import annotations

import re
import logging
from pathlib import Path

from semant_ne.alto_parser import AltoPage, parse_alto
from semant_ne.config import BlockConfig
from semant_ne.models import BoundingBox, PreparedTextBlock
from semant_ne.pagexml_parser import PageXmlPage, parse_pagexml

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _merge_bboxes(bboxes: list[BoundingBox]) -> BoundingBox | None:
    """Return the smallest bounding box enclosing all supplied boxes."""
    valid = [b for b in bboxes if b is not None]
    if not valid:
        return None
    x = min(b.x for b in valid)
    y = min(b.y for b in valid)
    x2 = max(b.x + b.w for b in valid)
    y2 = max(b.y + b.h for b in valid)
    cs = valid[0].coordinate_system
    iw = valid[0].image_width
    ih = valid[0].image_height
    return BoundingBox(x=x, y=y, w=x2 - x, h=y2 - y, coordinate_system=cs, image_width=iw, image_height=ih)


def _split_text_by_chars(
    text: str,
    lines: list[str],
    target: int,
    max_chars: int,
    overlap: int,
) -> list[tuple[str, list[str]]]:
    """Split *text* into windows of at most *max_chars* characters.

    Tries to split at sentence-ending punctuation first, then falls back to
    a hard split.  Returns a list of (chunk_text, chunk_lines).
    """
    if len(text) <= max_chars:
        return [(text, lines)]

    chunks: list[tuple[str, list[str]]] = []
    start = 0

    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            # Try to find a sentence boundary in the target window
            search_region = text[start + target // 2 : end]
            m = re.search(r"[.!?]\s+", search_region)
            if m:
                end = start + target // 2 + m.end()

        chunk = text[start:end]
        # Re-compute lines for this chunk by matching against the original lines.
        chunk_lines = _extract_lines_for_slice(lines, text, start, end)
        chunks.append((chunk, chunk_lines))

        next_start = end - overlap
        if next_start <= start:
            next_start = start + 1  # guarantee progress
        start = next_start

    return chunks


def _extract_lines_for_slice(
    all_lines: list[str], full_text: str, start: int, end: int
) -> list[str]:
    """Return the subset of *all_lines* that overlaps the character range [start, end)."""
    offset = 0
    selected: list[str] = []
    for line in all_lines:
        line_end = offset + len(line)
        if line_end > start and offset < end:
            selected.append(line)
        offset = line_end + 1  # account for '\n' separator
        if offset >= end:
            break
    return selected if selected else all_lines


def _make_block_id(page_id: str, block_index: int) -> str:
    return f"{page_id}_b{block_index:04d}"


# ---------------------------------------------------------------------------
# PAGE XML → PreparedTextBlock
# ---------------------------------------------------------------------------


def blocks_from_pagexml(
    page: PageXmlPage,
    page_index: int,
    cfg: BlockConfig,
    language_hints: list[str] | None = None,
) -> list[PreparedTextBlock]:
    """Build :class:`PreparedTextBlock` objects from a parsed PAGE XML page."""
    blocks: list[PreparedTextBlock] = []
    block_counter = 0

    for region in page.regions:
        # Build region text and line list
        lines = [ln.text for ln in region.lines if ln.text.strip()]
        if not lines:
            logger.debug("Skipping empty region %s on page %s", region.element_id, page.page_id)
            continue

        region_text = "\n".join(lines)
        region_element_ids = [ln.element_id for ln in region.lines]
        region_bbox = region.bbox

        # Collect bboxes of lines for sub-block bbox estimation
        line_bboxes = [ln.bbox for ln in region.lines]

        if len(region_text) <= cfg.max_chars:
            # Fits in a single block
            block_counter += 1
            blocks.append(
                PreparedTextBlock(
                    block_id=_make_block_id(page.page_id, block_counter),
                    page_id=page.page_id,
                    page_index=page_index,
                    block_index=block_counter,
                    source="pagexml",
                    preparation_mode="ocr_blocks_simple",
                    text=region_text,
                    text_lines=lines,
                    source_pagexml_element_ids=region_element_ids,
                    bbox=region_bbox,
                    language_hints=language_hints or [],
                )
            )
        else:
            # Must split
            chunks = _split_text_by_chars(
                region_text, lines, cfg.target_chars, cfg.max_chars, cfg.overlap_chars
            )
            for chunk_text, chunk_lines in chunks:
                block_counter += 1
                blocks.append(
                    PreparedTextBlock(
                        block_id=_make_block_id(page.page_id, block_counter),
                        page_id=page.page_id,
                        page_index=page_index,
                        block_index=block_counter,
                        source="pagexml",
                        preparation_mode="ocr_blocks_simple",
                        text=chunk_text,
                        text_lines=chunk_lines,
                        source_pagexml_element_ids=region_element_ids,
                        bbox=region_bbox,
                        language_hints=language_hints or [],
                    )
                )

    # Assign char_start_in_page_text by concatenating all finalized blocks
    _assign_page_char_offsets(blocks)
    return blocks


# ---------------------------------------------------------------------------
# ALTO → PreparedTextBlock
# ---------------------------------------------------------------------------


def blocks_from_alto(
    page: AltoPage,
    page_index: int,
    cfg: BlockConfig,
    language_hints: list[str] | None = None,
) -> list[PreparedTextBlock]:
    """Build :class:`PreparedTextBlock` objects from a parsed ALTO page."""
    blocks: list[PreparedTextBlock] = []
    block_counter = 0

    for alto_block in page.blocks:
        lines = [ln.text for ln in alto_block.lines if ln.text.strip()]
        if not lines:
            continue

        block_text = "\n".join(lines)
        alto_element_ids = [
            w.element_id
            for ln in alto_block.lines
            for w in ln.strings
            if w.element_id
        ]

        if len(block_text) <= cfg.max_chars:
            block_counter += 1
            blocks.append(
                PreparedTextBlock(
                    block_id=_make_block_id(page.page_id, block_counter),
                    page_id=page.page_id,
                    page_index=page_index,
                    block_index=block_counter,
                    source="alto",
                    preparation_mode="ocr_blocks_simple",
                    text=block_text,
                    text_lines=lines,
                    source_alto_element_ids=alto_element_ids,
                    bbox=alto_block.bbox,
                    language_hints=language_hints or [],
                )
            )
        else:
            chunks = _split_text_by_chars(
                block_text, lines, cfg.target_chars, cfg.max_chars, cfg.overlap_chars
            )
            for chunk_text, chunk_lines in chunks:
                block_counter += 1
                blocks.append(
                    PreparedTextBlock(
                        block_id=_make_block_id(page.page_id, block_counter),
                        page_id=page.page_id,
                        page_index=page_index,
                        block_index=block_counter,
                        source="alto",
                        preparation_mode="ocr_blocks_simple",
                        text=chunk_text,
                        text_lines=chunk_lines,
                        source_alto_element_ids=alto_element_ids,
                        bbox=alto_block.bbox,
                        language_hints=language_hints or [],
                    )
                )

    _assign_page_char_offsets(blocks)
    return blocks


# ---------------------------------------------------------------------------
# Confidence summary helper
# ---------------------------------------------------------------------------


def _assign_page_char_offsets(blocks: list[PreparedTextBlock]) -> None:
    """Set ``char_start_in_page_text`` and ``char_end_in_page_text`` on each block."""
    offset = 0
    for block in blocks:
        block.char_start_in_page_text = offset
        block.char_end_in_page_text = offset + len(block.text)
        offset += len(block.text) + 2  # blocks separated by \n\n in page text


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def prepare_blocks_for_page(
    doc_root: Path,
    page_id: str,
    page_index: int,
    pagexml_path: str | None,
    alto_path: str | None,
    cfg: BlockConfig,
    language_hints: list[str] | None = None,
) -> list[PreparedTextBlock]:
    """Prepare blocks for one page from its OCR sources.

    PAGE XML is preferred over ALTO when both are available.

    Parameters
    ----------
    doc_root:
        Document root directory (paths are relative to it).
    page_id:
        Logical page identifier.
    page_index:
        1-based page index.
    pagexml_path, alto_path:
        Relative paths to OCR files (as stored in ``PageMetadata``).
    cfg:
        Block configuration.
    language_hints:
        Optional language hints to embed in blocks.

    Returns
    -------
    list[PreparedTextBlock]
        Ready-to-use text blocks for the LLM.

    Raises
    ------
    ValueError
        If no usable OCR source is found.
    """
    if pagexml_path:
        full_path = doc_root / pagexml_path
        logger.debug("Parsing PAGE XML for %s: %s", page_id, full_path)
        page = parse_pagexml(full_path, page_id)
        return blocks_from_pagexml(page, page_index, cfg, language_hints)

    if alto_path:
        full_path = doc_root / alto_path
        logger.debug("Parsing ALTO for %s: %s", page_id, full_path)
        page = parse_alto(full_path, page_id)
        return blocks_from_alto(page, page_index, cfg, language_hints)

    raise ValueError(f"No OCR source available for page {page_id!r}")
