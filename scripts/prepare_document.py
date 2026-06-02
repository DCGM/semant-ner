#!/usr/bin/env python3
"""prepare_document.py – organise a flat directory of PAGE/ALTO XML + image files
into the semant-ne input directory layout.

Usage
-----
    python scripts/prepare_document.py <source_dir> [<output_dir>] [options]

If <output_dir> is omitted the source directory is used in-place (only a
``document.json`` and a ``pages.json`` are created there; files are NOT moved).

The script:
1. Scans <source_dir> for PAGE XML, ALTO XML and image files.
2. Pairs them by stem (e.g. ``AIDWLU-1.xml`` ↔ ``AIDWLU-1.jpg``).
3. Sorts pages by the numeric suffix in the stem, then alphabetically.
4. Optionally copies / symlinks files into an ``<output_dir>/pages/`` subdirectory
   with normalised names ``page_000001.page.xml``, ``page_000001.jpg``, etc.
5. Writes ``document.json`` and ``pages.json`` into the output directory.

Options
-------
--doc-id ID          Override the document ID (default: output directory name).
--title TEXT         Set document title.
--date TEXT          Set document date.
--language LANG,...  Comma-separated language hints (e.g. en,cs).
--copy               Copy files into output_dir/pages/ with normalised names.
--symlink            Symlink files into output_dir/pages/ (default when --copy is not set).
--dry-run            Print what would be done without writing anything.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# File classification helpers
# ---------------------------------------------------------------------------

_PAGEXML_ENDINGS = (".page.xml",)
_ALTO_ENDINGS = (".alto.xml",)
_IMAGE_ENDINGS = (".jpg", ".jpeg", ".png", ".tif", ".tiff")

_PAGEXML_NS_HINTS = ("http://schema.primaresearch.org/PAGE/gts/pagecontent/",)
_ALTO_NS_HINTS = (
    "http://www.loc.gov/standards/alto/",
    "http://schema.ccs-gmbh.com/ALTO",
)


def _sniff_xml(path: Path) -> str | None:
    """Peek at the first 2 KiB of a bare .xml file to detect PAGE or ALTO."""
    try:
        header = path.read_bytes()[:2048].decode("utf-8", errors="replace")
    except OSError:
        return None
    for ns in _PAGEXML_NS_HINTS:
        if ns in header:
            return "pagexml"
    for ns in _ALTO_NS_HINTS:
        if ns in header:
            return "alto"
    return None


def _classify(name: str, path: Path | None = None) -> str | None:
    """Return 'pagexml', 'alto', 'image', or None."""
    nl = name.lower()
    for e in _PAGEXML_ENDINGS:
        if nl.endswith(e):
            return "pagexml"
    for e in _ALTO_ENDINGS:
        if nl.endswith(e):
            return "alto"
    for e in _IMAGE_ENDINGS:
        if nl.endswith(e):
            return "image"
    if nl.endswith(".xml") and path is not None:
        return _sniff_xml(path)
    return None


def _stem_of(name: str) -> str:
    """Strip known OCR/image suffix and return the stem."""
    nl = name.lower()
    for e in _PAGEXML_ENDINGS + _ALTO_ENDINGS:
        if nl.endswith(e):
            return name[: -len(e)]
    return Path(name).stem


def _scan_directory(source: Path) -> dict[str, dict[str, Path]]:
    """Return {stem: {kind: Path}} mapping for files in *source*."""
    groups: dict[str, dict[str, Path]] = {}
    for f in sorted(source.iterdir()):
        if not f.is_file():
            continue
        kind = _classify(f.name, f)
        if kind is None:
            continue
        stem = _stem_of(f.name)
        groups.setdefault(stem, {})[kind] = f
    return groups


def _sort_stems(stems: list[str]) -> list[str]:
    """Sort stems using natural numeric order on trailing digits."""
    import re

    def key(s: str) -> tuple[str, int, str]:
        m = re.search(r"(\d+)$", s)
        if m:
            return (s[: m.start()], int(m.group(1)), s)
        return ("", 0, s)

    return sorted(stems, key=key)


# ---------------------------------------------------------------------------
# Main logic
# ---------------------------------------------------------------------------


def prepare_document(
    source_dir: Path,
    output_dir: Path,
    doc_id: str | None = None,
    title: str | None = None,
    date: str | None = None,
    languages: list[str] | None = None,
    copy_files: bool = False,
    symlink_files: bool = False,
    dry_run: bool = False,
) -> None:
    if not source_dir.is_dir():
        sys.exit(f"Source directory not found: {source_dir}")

    resolved_id = doc_id or output_dir.name

    print(f"Scanning {source_dir} …")
    groups = _scan_directory(source_dir)

    # Keep only stems that have at least one OCR source
    ocr_stems = [s for s, kinds in groups.items() if "pagexml" in kinds or "alto" in kinds]
    if not ocr_stems:
        sys.exit("No PAGE XML or ALTO XML files found in the source directory.")

    sorted_stems = _sort_stems(ocr_stems)
    print(f"Found {len(sorted_stems)} page(s): {', '.join(sorted_stems)}")

    # ------------------------------------------------------------------
    # Decide whether to create physical pages/ subdirectory
    # ------------------------------------------------------------------
    create_pages_subdir = copy_files or symlink_files
    pages_subdir = output_dir / "pages"

    def _target_name(stem: str, idx: int, kind: str) -> str:
        """Normalised filename like ``page_000003.page.xml``."""
        exts = {
            "pagexml": ".page.xml",
            "alto": ".alto.xml",
            "image": _image_ext(groups[stem].get("image")),
        }
        return f"page_{idx:06d}{exts[kind]}"

    def _image_ext(p: Path | None) -> str:
        if p is None:
            return ".jpg"
        return p.suffix.lower()

    pages_metadata: list[dict] = []
    for idx, stem in enumerate(sorted_stems, start=1):
        kinds = groups[stem]
        page_id = f"page_{idx:06d}"

        pagexml_rel: str | None = None
        alto_rel: str | None = None
        image_rel: str | None = None

        for kind in ("pagexml", "alto", "image"):
            src = kinds.get(kind)
            if src is None:
                continue

            if create_pages_subdir:
                dst_name = _target_name(stem, idx, kind)
                dst = pages_subdir / dst_name
                rel = f"pages/{dst_name}"
                if not dry_run:
                    pages_subdir.mkdir(parents=True, exist_ok=True)
                    if dst.exists() or dst.is_symlink():
                        dst.unlink()
                    if copy_files:
                        print(f"  copy  {src.name} → {dst}")
                        shutil.copy2(src, dst)
                    else:
                        # symlink: make relative symlink from pages/ to source
                        rel_src = Path("..") / src.relative_to(output_dir) if source_dir == output_dir else src.resolve()
                        print(f"  link  {src.name} → {dst}")
                        dst.symlink_to(src.resolve())
                else:
                    print(f"  [dry-run] would place {src.name} → {dst}")
            else:
                # In-place: just reference the existing file relative to output_dir
                try:
                    rel = str(src.relative_to(output_dir))
                except ValueError:
                    rel = str(src)

            if kind == "pagexml":
                pagexml_rel = rel
            elif kind == "alto":
                alto_rel = rel
            elif kind == "image":
                image_rel = rel

        pages_metadata.append(
            {
                "page_id": page_id,
                "page_index": idx,
                "original_stem": stem,
                **({"pagexml_path": pagexml_rel} if pagexml_rel else {}),
                **({"alto_path": alto_rel} if alto_rel else {}),
                **({"image_path": image_rel} if image_rel else {}),
            }
        )

    # ------------------------------------------------------------------
    # Write document.json
    # ------------------------------------------------------------------
    doc_meta = {
        "document_id": resolved_id,
        "title": title,
        "date": date,
        "language": languages or [],
        "authors": [],
        "source_system": "local",
        "source_record_id": None,
    }

    doc_json_path = output_dir / "document.json"
    pages_json_path = output_dir / "pages.json"

    if not dry_run:
        output_dir.mkdir(parents=True, exist_ok=True)
        doc_json_path.write_text(
            json.dumps(doc_meta, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        pages_json_path.write_text(
            json.dumps(pages_metadata, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        print(f"\nWrote {doc_json_path}")
        print(f"Wrote {pages_json_path}")
    else:
        print(f"\n[dry-run] would write {doc_json_path}")
        print(f"[dry-run] would write {pages_json_path}")
        print("\ndocument.json preview:")
        print(json.dumps(doc_meta, indent=2))
        print("\npages.json preview:")
        print(json.dumps(pages_metadata, indent=2))

    print("\nDocument preparation complete.")
    print(f"  document_id : {resolved_id}")
    print(f"  pages       : {len(sorted_stems)}")
    print(f"  output_dir  : {output_dir}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("source_dir", type=Path, help="Directory containing raw page files.")
    parser.add_argument(
        "output_dir",
        type=Path,
        nargs="?",
        help="Output directory (default: same as source_dir).",
    )
    parser.add_argument("--doc-id", default=None, help="Override document ID.")
    parser.add_argument("--title", default=None, help="Document title.")
    parser.add_argument("--date", default=None, help="Document date.")
    parser.add_argument(
        "--language",
        default=None,
        help="Comma-separated language hints, e.g. en,cs.",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--copy",
        action="store_true",
        help="Copy files into output_dir/pages/ with normalised names.",
    )
    mode.add_argument(
        "--symlink",
        action="store_true",
        help="Symlink files into output_dir/pages/ (requires separate output_dir).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what would be done without writing anything.",
    )
    return parser.parse_args()


def main() -> None:
    args = _parse_args()
    source = args.source_dir.resolve()
    output = (args.output_dir or source).resolve()
    langs = [l.strip() for l in args.language.split(",")] if args.language else None

    prepare_document(
        source_dir=source,
        output_dir=output,
        doc_id=args.doc_id,
        title=args.title,
        date=args.date,
        languages=langs,
        copy_files=args.copy,
        symlink_files=args.symlink,
        dry_run=args.dry_run,
    )


if __name__ == "__main__":
    main()
