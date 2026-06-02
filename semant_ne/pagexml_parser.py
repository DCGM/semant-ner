"""PAGE XML parser (PrimA Research PAGE-XML 2019-07-15).

Extracts text regions, text lines, and optional word-level elements from a
PAGE XML file and returns them as ``OcrToken`` objects and structural
metadata ready for block preparation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from semant_ne.models import BoundingBox, OcrToken

logger = logging.getLogger(__name__)

# PAGE XML namespace
_NS = "http://schema.primaresearch.org/PAGE/gts/pagecontent/2019-07-15"
_NS_MAP = {"p": _NS}

_SUPPORTED_NAMESPACES = {
    "http://schema.primaresearch.org/PAGE/gts/pagecontent/2019-07-15",
    "http://schema.primaresearch.org/PAGE/gts/pagecontent/2013-07-15",
}


@dataclass
class PageXmlLine:
    """A single text line extracted from PAGE XML."""

    element_id: str
    index: int
    text: str
    bbox: BoundingBox | None
    confidence: float | None
    word_ids: list[str] = field(default_factory=list)


@dataclass
class PageXmlRegion:
    """A text region (TextRegion) extracted from PAGE XML."""

    element_id: str
    region_type: str  # always "TextRegion" for now
    bbox: BoundingBox | None
    reading_order: int | None
    lines: list[PageXmlLine] = field(default_factory=list)


@dataclass
class PageXmlPage:
    """Parsed content of one PAGE XML file."""

    page_id: str
    image_filename: str
    image_width: int | None
    image_height: int | None
    regions: list[PageXmlRegion] = field(default_factory=list)


def _parse_namespace(root: etree._Element) -> str:
    """Return the PAGE XML namespace URI from the root element."""
    tag = root.tag
    if tag.startswith("{"):
        return tag[1 : tag.index("}")]
    return ""


def _parse_points(points_str: str | None) -> list[tuple[int, int]]:
    """Parse a ``points`` attribute string into a list of (x, y) tuples."""
    if not points_str:
        return []
    result = []
    for token in points_str.split():
        parts = token.split(",")
        if len(parts) == 2:
            try:
                result.append((int(parts[0]), int(parts[1])))
            except ValueError:
                pass
    return result


def _bbox_from_points(points_str: str | None) -> BoundingBox | None:
    """Compute an axis-aligned bounding box from a PAGE XML ``points`` string."""
    pts = _parse_points(points_str)
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x, y = min(xs), min(ys)
    return BoundingBox(
        x=x,
        y=y,
        w=max(xs) - x,
        h=max(ys) - y,
        coordinate_system="pagexml",
    )


def _get_text_equiv(element: etree._Element, ns: str) -> tuple[str | None, float | None]:
    """Return (unicode_text, confidence) from the first TextEquiv child."""
    te = element.find(f"{{{ns}}}TextEquiv")
    if te is None:
        return None, None
    conf_str = te.get("conf")
    confidence = float(conf_str) if conf_str is not None else None
    unicode_el = te.find(f"{{{ns}}}Unicode")
    text = unicode_el.text if unicode_el is not None else None
    return text, confidence


def parse_pagexml(path: Path, page_id: str) -> PageXmlPage:
    """Parse a PAGE XML file and return a structured :class:`PageXmlPage`.

    Parameters
    ----------
    path:
        Path to the ``.page.xml`` file.
    page_id:
        Logical page identifier to embed in tokens.

    Raises
    ------
    ValueError
        If the file cannot be parsed or does not look like a PAGE XML document.
    """
    try:
        tree = etree.parse(str(path))
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"XML syntax error in {path}: {exc}") from exc

    root = tree.getroot()
    ns = _parse_namespace(root)

    if ns not in _SUPPORTED_NAMESPACES:
        logger.warning("Unrecognised PAGE XML namespace %r in %s – proceeding anyway", ns, path)

    # ------------------------------------------------------------------
    # Locate the <Page> element
    # ------------------------------------------------------------------
    page_el = root.find(f"{{{ns}}}Page")
    if page_el is None:
        raise ValueError(f"No <Page> element found in {path}")

    image_filename = page_el.get("imageFilename", "")
    try:
        image_width = int(page_el.get("imageWidth", 0)) or None
        image_height = int(page_el.get("imageHeight", 0)) or None
    except ValueError:
        image_width = image_height = None

    # ------------------------------------------------------------------
    # Reading order (optional)
    # ------------------------------------------------------------------
    reading_order: dict[str, int] = {}
    ro_el = page_el.find(f"{{{ns}}}ReadingOrder")
    if ro_el is not None:
        group = ro_el.find(f"{{{ns}}}OrderedGroup")
        if group is not None:
            for gr_item in group.findall(f"{{{ns}}}RegionRefIndexed"):
                ref = gr_item.get("regionRef")
                idx_str = gr_item.get("index")
                if ref and idx_str is not None:
                    try:
                        reading_order[ref] = int(idx_str)
                    except ValueError:
                        pass

    # ------------------------------------------------------------------
    # Text regions
    # ------------------------------------------------------------------
    regions: list[PageXmlRegion] = []

    for region_el in page_el.findall(f"{{{ns}}}TextRegion"):
        region_id = region_el.get("id", "")
        coords_el = region_el.find(f"{{{ns}}}Coords")
        region_bbox = _bbox_from_points(coords_el.get("points") if coords_el is not None else None)
        if region_bbox and image_width:
            region_bbox.image_width = image_width
            region_bbox.image_height = image_height

        ro_idx = reading_order.get(region_id)

        # ---- Text lines --------------------------------------------------
        lines: list[PageXmlLine] = []
        for line_el in region_el.findall(f"{{{ns}}}TextLine"):
            line_id = line_el.get("id", "")
            line_idx_str = line_el.get("index", "0")
            try:
                line_idx = int(line_idx_str)
            except ValueError:
                line_idx = 0

            line_coords_el = line_el.find(f"{{{ns}}}Coords")
            line_bbox = _bbox_from_points(
                line_coords_el.get("points") if line_coords_el is not None else None
            )
            if line_bbox and image_width:
                line_bbox.image_width = image_width
                line_bbox.image_height = image_height

            line_text, line_conf = _get_text_equiv(line_el, ns)
            if line_text is None:
                line_text = ""

            # Collect word element IDs for token-level references
            word_ids = [
                w.get("id", "")
                for w in line_el.findall(f"{{{ns}}}Word")
                if w.get("id")
            ]

            lines.append(
                PageXmlLine(
                    element_id=line_id,
                    index=line_idx,
                    text=line_text,
                    bbox=line_bbox,
                    confidence=line_conf,
                    word_ids=word_ids,
                )
            )

        # Sort lines by their index attribute
        lines.sort(key=lambda ln: ln.index)

        regions.append(
            PageXmlRegion(
                element_id=region_id,
                region_type="TextRegion",
                bbox=region_bbox,
                reading_order=ro_idx,
                lines=lines,
            )
        )

    # Sort regions by reading order when available, otherwise by vertical position
    def _region_sort_key(r: PageXmlRegion) -> tuple[int, int, int]:
        if r.reading_order is not None:
            return (0, r.reading_order, 0)
        if r.bbox:
            return (1, r.bbox.y, r.bbox.x)
        return (2, 0, 0)

    regions.sort(key=_region_sort_key)

    return PageXmlPage(
        page_id=page_id,
        image_filename=image_filename,
        image_width=image_width,
        image_height=image_height,
        regions=regions,
    )


def pagexml_to_tokens(page: PageXmlPage) -> list[OcrToken]:
    """Convert a parsed PAGE XML page to a flat list of :class:`OcrToken` objects.

    Tokens correspond to text lines.  Character offsets are computed relative
    to the full page text (regions joined with double newlines, lines joined
    with single newlines).
    """
    tokens: list[OcrToken] = []
    char_offset = 0
    first_region = True

    for region in page.regions:
        if not first_region:
            char_offset += 2  # two newlines between regions
        first_region = False
        first_line = True

        for line in region.lines:
            if not first_line:
                char_offset += 1  # one newline between lines
            first_line = False

            text = line.text
            token = OcrToken(
                token_id=f"page_{line.element_id}",
                source="PAGE",
                element_id=line.element_id,
                text=text,
                page_id=page.page_id,
                char_start=char_offset,
                char_end=char_offset + len(text),
                bbox=line.bbox,
                confidence=line.confidence,
            )
            tokens.append(token)
            char_offset += len(text)

    return tokens
