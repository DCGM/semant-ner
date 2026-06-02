"""ALTO XML parser (ALTO 2.x / 3.x).

ALTO (Analyzed Layout and Text Object) is a common OCR output format.
This parser extracts text blocks, lines, and strings from ALTO XML files
and returns structured data ready for block preparation.

ALTO coordinate system uses the top-left corner as the origin.
Coordinates are in units as specified by the MeasurementUnit element
(typically, 1/10 mm or pixels).  We do not convert units here – callers
should normalise if needed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from semant_ne.models import BoundingBox, OcrToken

logger = logging.getLogger(__name__)


@dataclass
class AltoString:
    """An individual word/token in ALTO (``<String>`` element)."""

    element_id: str
    text: str
    bbox: BoundingBox | None
    confidence: float | None  # 0.0 – 1.0 after normalisation


@dataclass
class AltoLine:
    """A text line (``<TextLine>``) in ALTO."""

    element_id: str
    bbox: BoundingBox | None
    strings: list[AltoString] = field(default_factory=list)

    @property
    def text(self) -> str:
        """Reconstruct line text from constituent strings."""
        return " ".join(s.text for s in self.strings if s.text)


@dataclass
class AltoBlock:
    """A text block (``<TextBlock>``) in ALTO."""

    element_id: str
    bbox: BoundingBox | None
    lines: list[AltoLine] = field(default_factory=list)


@dataclass
class AltoPage:
    """Parsed content of one ALTO XML file."""

    page_id: str
    image_filename: str | None
    image_width: int | None
    image_height: int | None
    blocks: list[AltoBlock] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _strip_ns(tag: str) -> str:
    """Strip XML namespace prefix from a tag name."""
    if tag.startswith("{"):
        return tag[tag.index("}") + 1 :]
    return tag


def _int_attr(element: etree._Element, name: str) -> int | None:
    val = element.get(name)
    if val is None:
        return None
    try:
        return int(round(float(val)))
    except (ValueError, TypeError):
        return None


def _float_attr(element: etree._Element, name: str) -> float | None:
    val = element.get(name)
    if val is None:
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _bbox_from_element(element: etree._Element) -> BoundingBox | None:
    """Build a :class:`BoundingBox` from HPOS/VPOS/WIDTH/HEIGHT attributes."""
    x = _int_attr(element, "HPOS")
    y = _int_attr(element, "VPOS")
    w = _int_attr(element, "WIDTH")
    h = _int_attr(element, "HEIGHT")
    if x is None or y is None or w is None or h is None:
        return None
    return BoundingBox(x=x, y=y, w=w, h=h, coordinate_system="alto")


def _normalise_confidence(value: float | None) -> float | None:
    """ALTO confidence may be given as 0–100.  Normalise to 0–1."""
    if value is None:
        return None
    if value > 1.0:
        return value / 100.0
    return value


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def parse_alto(path: Path, page_id: str) -> AltoPage:
    """Parse an ALTO XML file and return a structured :class:`AltoPage`.

    Parameters
    ----------
    path:
        Path to the ``.alto.xml`` file.
    page_id:
        Logical page identifier to embed in tokens.

    Raises
    ------
    ValueError
        If the file cannot be parsed as ALTO XML.
    """
    try:
        tree = etree.parse(str(path))
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"XML syntax error in {path}: {exc}") from exc

    root = tree.getroot()

    # ------------------------------------------------------------------
    # Page element – locate image dimensions
    # ------------------------------------------------------------------
    page_els = root.iter()
    image_filename: str | None = None
    image_width: int | None = None
    image_height: int | None = None

    for el in page_els:
        local = _strip_ns(el.tag)
        if local == "Page":
            image_filename = el.get("ID") or el.get("PHYSICAL_IMG_NR")
            image_width = _int_attr(el, "WIDTH")
            image_height = _int_attr(el, "HEIGHT")
            break

    # ------------------------------------------------------------------
    # Collect text blocks
    # ------------------------------------------------------------------
    blocks: list[AltoBlock] = []

    for block_el in root.iter():
        if _strip_ns(block_el.tag) != "TextBlock":
            continue

        block_id = block_el.get("ID", "")
        block_bbox = _bbox_from_element(block_el)
        if block_bbox and image_width:
            block_bbox.image_width = image_width
            block_bbox.image_height = image_height

        lines: list[AltoLine] = []
        for line_el in block_el:
            if _strip_ns(line_el.tag) != "TextLine":
                continue

            line_id = line_el.get("ID", "")
            line_bbox = _bbox_from_element(line_el)
            if line_bbox and image_width:
                line_bbox.image_width = image_width
                line_bbox.image_height = image_height

            strings: list[AltoString] = []
            for child in line_el:
                local = _strip_ns(child.tag)
                if local == "String":
                    word_text = child.get("CONTENT", "")
                    word_id = child.get("ID", "")
                    word_bbox = _bbox_from_element(child)
                    if word_bbox and image_width:
                        word_bbox.image_width = image_width
                        word_bbox.image_height = image_height
                    wc = _normalise_confidence(_float_attr(child, "WC"))
                    strings.append(
                        AltoString(
                            element_id=word_id,
                            text=word_text,
                            bbox=word_bbox,
                            confidence=wc,
                        )
                    )

            lines.append(
                AltoLine(
                    element_id=line_id,
                    bbox=line_bbox,
                    strings=strings,
                )
            )

        blocks.append(AltoBlock(element_id=block_id, bbox=block_bbox, lines=lines))

    return AltoPage(
        page_id=page_id,
        image_filename=image_filename,
        image_width=image_width,
        image_height=image_height,
        blocks=blocks,
    )


# ---------------------------------------------------------------------------
# Token extraction
# ---------------------------------------------------------------------------


def alto_to_tokens(page: AltoPage) -> list[OcrToken]:
    """Convert a parsed ALTO page to a flat list of :class:`OcrToken` objects.

    Tokens correspond to ALTO ``<String>`` (word) elements.  Character
    offsets are relative to the full page text reconstructed by joining
    blocks with double newlines and lines with single newlines.  Words
    within a line are joined with spaces.
    """
    tokens: list[OcrToken] = []
    char_offset = 0
    first_block = True

    for block in page.blocks:
        if not first_block:
            char_offset += 2  # double newline between blocks
        first_block = False
        first_line = True

        for line in block.lines:
            if not first_line:
                char_offset += 1  # newline between lines
            first_line = False

            for i, string in enumerate(line.strings):
                if i > 0:
                    char_offset += 1  # space between words
                text = string.text
                token = OcrToken(
                    token_id=f"alto_{string.element_id}" if string.element_id else f"alto_{char_offset}",
                    source="ALTO",
                    element_id=string.element_id or None,
                    text=text,
                    page_id=page.page_id,
                    char_start=char_offset,
                    char_end=char_offset + len(text),
                    bbox=string.bbox,
                    confidence=string.confidence,
                )
                tokens.append(token)
                char_offset += len(text)

            # Account for the reconstructed line text (spaces already counted).
            # We already advanced; nothing extra needed.

    return tokens
