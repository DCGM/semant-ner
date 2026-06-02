"""Document loader: discovers and validates a local document directory.

A document directory may contain:

- ``document.json`` – optional document-level metadata
- ``pages.json``    – optional pre-built page list
- ``pages/``        – subdirectory with page files
- Or page files directly in the root (flat layout)

If neither ``document.json`` nor ``pages.json`` exist, the loader
auto-discovers page files by scanning for recognised OCR files.

Page files follow the naming convention::

    <page_id>.<ext>

where ``<ext>`` is one of:

- ``page.xml``  → PAGE XML
- ``alto.xml``  → ALTO XML
- ``jpg / jpeg / png / tif / tiff`` → page image

The loader sorts pages and assigns ``page_index`` values starting at 1.
Sorting is by the numeric suffix embedded in the filename when present,
falling back to alphanumeric order.
"""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from semant_ne.models import DocumentMetadata, PageMetadata

logger = logging.getLogger(__name__)

# Recognised OCR file extensions mapped to their type.
_PAGEXML_SUFFIXES = frozenset([".page.xml"])
_ALTO_SUFFIXES = frozenset([".alto.xml"])
_IMAGE_SUFFIXES = frozenset([".jpg", ".jpeg", ".png", ".tif", ".tiff"])

# Namespace strings used to auto-detect PAGE XML / ALTO from bare .xml files.
_PAGEXML_NAMESPACES = (
    "http://schema.primaresearch.org/PAGE/gts/pagecontent/",
)
_ALTO_NAMESPACES = (
    "http://www.loc.gov/standards/alto/",
    "http://schema.ccs-gmbh.com/ALTO",
)

# Files that are definitely not page files.
_NON_PAGE_FILES = frozenset(["document.json", "pages.json"])


def _numeric_sort_key(path: Path) -> tuple[str, int, str]:
    """Return a sort key that orders page files naturally.

    Tries to extract a trailing integer (e.g. ``page_000001``, ``0001``,
    ``-1``) from the stem so that numeric ordering is used.  Falls back to
    alphanumeric ordering of the full stem.
    """
    stem = path.stem
    # Strip a common double-suffix like ".page" from "page_001.page"
    if "." in stem:
        stem = stem.split(".")[0]
    # Try to find a trailing integer
    m = re.search(r"(\d+)$", stem)
    if m:
        prefix = stem[: m.start()]
        number = int(m.group(1))
        return (prefix, number, stem)
    return ("", 0, stem)


def _is_double_suffixed(path: Path, suffixes: frozenset[str]) -> bool:
    """Check if *path* ends with any double suffix like ``.page.xml``."""
    name = path.name.lower()
    return any(name.endswith(s) for s in suffixes)


def _sniff_xml_type(path: Path) -> str | None:
    """Peek at the first 2 KiB of an XML file to detect PAGE XML or ALTO.

    Returns ``'pagexml'``, ``'alto'``, or ``None``.
    """
    try:
        header = path.read_bytes()[:2048].decode("utf-8", errors="replace")
    except OSError:
        return None
    for ns in _PAGEXML_NAMESPACES:
        if ns in header:
            return "pagexml"
    for ns in _ALTO_NAMESPACES:
        if ns in header:
            return "alto"
    return None


def _stem_without_ocr_suffix(path: Path) -> str:
    """Return the page ID stem, stripping known OCR/image suffixes."""
    name = path.name
    for suffix in sorted(_PAGEXML_SUFFIXES | _ALTO_SUFFIXES, key=len, reverse=True):
        if name.lower().endswith(suffix):
            return name[: -len(suffix)]
    return path.stem


def _collect_page_files(base_dir: Path) -> dict[str, dict[str, Path]]:
    """Scan *base_dir* and group files by page-ID stem.

    Returns a dict mapping page-stem → {``pagexml``, ``alto``, ``image``} paths.
    The scan is non-recursive.
    """
    pages: dict[str, dict[str, Path]] = {}

    for f in sorted(base_dir.iterdir(), key=_numeric_sort_key):
        if not f.is_file():
            continue
        if f.name.lower() in _NON_PAGE_FILES:
            continue

        name_lower = f.name.lower()

        if _is_double_suffixed(f, _PAGEXML_SUFFIXES):
            stem = _stem_without_ocr_suffix(f)
            pages.setdefault(stem, {})["pagexml"] = f
        elif _is_double_suffixed(f, _ALTO_SUFFIXES):
            stem = _stem_without_ocr_suffix(f)
            pages.setdefault(stem, {})["alto"] = f
        elif name_lower.endswith(".xml"):
            # Bare .xml: sniff the namespace to determine type.
            xml_type = _sniff_xml_type(f)
            if xml_type == "pagexml":
                stem = f.stem
                pages.setdefault(stem, {})["pagexml"] = f
            elif xml_type == "alto":
                stem = f.stem
                pages.setdefault(stem, {})["alto"] = f
            else:
                logger.debug("Skipping unrecognised XML file: %s", f.name)
        elif any(name_lower.endswith(ext) for ext in _IMAGE_SUFFIXES):
            stem = f.stem
            pages.setdefault(stem, {})["image"] = f

    return pages


def _sort_page_stems(stems: list[str]) -> list[str]:
    """Sort page stems in natural numeric order."""

    def key(s: str) -> tuple[str, int, str]:
        m = re.search(r"(\d+)$", s)
        if m:
            return (s[: m.start()], int(m.group(1)), s)
        return ("", 0, s)

    return sorted(stems, key=key)


def load_document(
    doc_root: Path,
    doc_id: str | None = None,
) -> DocumentMetadata:
    """Load and validate the document directory at *doc_root*.

    If ``document.json`` exists it is read and merged with any auto-discovered
    pages.  If ``pages.json`` exists it is used as the page list.  Otherwise,
    page files are auto-discovered from the directory.

    Parameters
    ----------
    doc_root:
        Path to the document directory.
    doc_id:
        Override for the document ID.  If omitted the directory name is used
        unless ``document.json`` provides an ID.

    Returns
    -------
    DocumentMetadata
        Fully populated metadata object; page indices start at 1.
    """
    if not doc_root.is_dir():
        raise FileNotFoundError(f"Document directory not found: {doc_root}")

    # ------------------------------------------------------------------ #
    # 1. Try to load document.json
    # ------------------------------------------------------------------ #
    doc_json_path = doc_root / "document.json"
    base_meta: dict = {}
    if doc_json_path.exists():
        try:
            base_meta = json.loads(doc_json_path.read_text(encoding="utf-8"))
            logger.debug("Loaded document.json from %s", doc_root)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not parse document.json: %s", exc)

    # ------------------------------------------------------------------ #
    # 2. Determine document ID
    # ------------------------------------------------------------------ #
    if doc_id:
        resolved_id = doc_id
    elif base_meta.get("document_id"):
        resolved_id = base_meta["document_id"]
    else:
        resolved_id = doc_root.name
        logger.info("document_id derived from directory name: %s", resolved_id)

    # ------------------------------------------------------------------ #
    # 3. Try to load pages.json
    # ------------------------------------------------------------------ #
    pages_json_path = doc_root / "pages.json"
    explicit_pages: list[dict] | None = None
    if pages_json_path.exists():
        try:
            raw = json.loads(pages_json_path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                explicit_pages = raw
            else:
                logger.warning("pages.json is not a list – ignoring")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not parse pages.json: %s", exc)

    # ------------------------------------------------------------------ #
    # 4. Discover pages from the directory
    # ------------------------------------------------------------------ #
    # Determine where page files live.
    pages_subdir = doc_root / "pages"
    search_dir = pages_subdir if pages_subdir.is_dir() else doc_root

    discovered = _collect_page_files(search_dir)
    sorted_stems = _sort_page_stems(list(discovered.keys()))

    # ------------------------------------------------------------------ #
    # 5. Build PageMetadata list
    # ------------------------------------------------------------------ #
    def _rel(p: Path | None) -> str | None:
        if p is None:
            return None
        return str(p.relative_to(doc_root))

    if explicit_pages is not None:
        # Trust the explicit page list but fill in any missing paths from discovery.
        page_list: list[PageMetadata] = []
        for idx, page_dict in enumerate(explicit_pages, start=1):
            stem = page_dict.get("page_id", f"page_{idx:06d}")
            disc = discovered.get(stem, {})

            page_list.append(
                PageMetadata(
                    page_id=page_dict.get("page_id", stem),
                    page_index=page_dict.get("page_index", idx),
                    alto_path=page_dict.get("alto_path") or _rel(disc.get("alto")),
                    pagexml_path=page_dict.get("pagexml_path") or _rel(disc.get("pagexml")),
                    image_path=page_dict.get("image_path") or _rel(disc.get("image")),
                    width=page_dict.get("width"),
                    height=page_dict.get("height"),
                )
            )
    else:
        page_list = []
        for idx, stem in enumerate(sorted_stems, start=1):
            disc = discovered[stem]
            if "pagexml" not in disc and "alto" not in disc:
                # Skip stems that only have images (no OCR source).
                logger.debug("Skipping stem %s: no OCR source found", stem)
                continue
            page_list.append(
                PageMetadata(
                    page_id=stem,
                    page_index=idx,
                    alto_path=_rel(disc.get("alto")),
                    pagexml_path=_rel(disc.get("pagexml")),
                    image_path=_rel(disc.get("image")),
                )
            )

    if not page_list:
        logger.warning("No pages found in %s", doc_root)

    # ------------------------------------------------------------------ #
    # 6. Assemble DocumentMetadata
    # ------------------------------------------------------------------ #
    return DocumentMetadata(
        document_id=resolved_id,
        title=base_meta.get("title"),
        date=base_meta.get("date"),
        language=base_meta.get("language", []),
        authors=base_meta.get("authors", []),
        source_system=base_meta.get("source_system"),
        source_record_id=base_meta.get("source_record_id"),
        pages=page_list,
    )
