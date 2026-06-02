"""Tests for the document loader."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from semant_ne.document_loader import load_document
from semant_ne.models import DocumentMetadata


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_flat_doc(tmp_path: Path, stems: list[str], include_image: bool = True) -> Path:
    """Create a minimal flat document directory with PAGE XML stubs."""
    for stem in stems:
        (tmp_path / f"{stem}.page.xml").write_text(
            f"""<?xml version='1.0' encoding='utf-8'?>
<PcGts xmlns="http://schema.primaresearch.org/PAGE/gts/pagecontent/2019-07-15">
  <Metadata><Creator>test</Creator><Created>2026-01-01T00:00:00+00:00</Created></Metadata>
  <Page imageFilename="{stem}.jpg" imageWidth="100" imageHeight="100">
    <TextRegion id="r1"><Coords points="0,0 100,0 100,50 0,50"/>
      <TextLine id="l1" index="0">
        <Coords points="0,0 100,0 100,25 0,25"/>
        <TextEquiv conf="0.95"><Unicode>Test line for {stem}.</Unicode></TextEquiv>
      </TextLine>
    </TextRegion>
  </Page>
</PcGts>""",
            encoding="utf-8",
        )
        if include_image:
            (tmp_path / f"{stem}.jpg").write_bytes(b"\xff\xd8\xff")  # minimal JPEG header

    return tmp_path


# ---------------------------------------------------------------------------
# Basic loading
# ---------------------------------------------------------------------------


def test_load_returns_metadata(tmp_path: Path):
    _make_flat_doc(tmp_path, ["page_01"])
    meta = load_document(tmp_path)
    assert isinstance(meta, DocumentMetadata)


def test_doc_id_from_directory_name(tmp_path: Path):
    doc_dir = tmp_path / "my_document"
    doc_dir.mkdir()
    _make_flat_doc(doc_dir, ["p1"])
    meta = load_document(doc_dir)
    assert meta.document_id == "my_document"


def test_doc_id_override(tmp_path: Path):
    _make_flat_doc(tmp_path, ["p1"])
    meta = load_document(tmp_path, doc_id="custom-id")
    assert meta.document_id == "custom-id"


def test_pages_discovered(tmp_path: Path):
    _make_flat_doc(tmp_path, ["p_001", "p_002", "p_003"])
    meta = load_document(tmp_path)
    assert len(meta.pages) == 3


def test_pages_sorted_numerically(tmp_path: Path):
    _make_flat_doc(tmp_path, ["page_003", "page_001", "page_002"])
    meta = load_document(tmp_path)
    ids = [p.page_id for p in meta.pages]
    assert ids == ["page_001", "page_002", "page_003"]


def test_page_index_starts_at_one(tmp_path: Path):
    _make_flat_doc(tmp_path, ["p_01", "p_02"])
    meta = load_document(tmp_path)
    assert meta.pages[0].page_index == 1
    assert meta.pages[1].page_index == 2


def test_pagexml_path_set(tmp_path: Path):
    _make_flat_doc(tmp_path, ["p_01"])
    meta = load_document(tmp_path)
    assert meta.pages[0].pagexml_path is not None
    assert meta.pages[0].pagexml_path.endswith(".page.xml")


def test_image_path_set(tmp_path: Path):
    _make_flat_doc(tmp_path, ["p_01"], include_image=True)
    meta = load_document(tmp_path)
    assert meta.pages[0].image_path is not None


def test_missing_directory_raises(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        load_document(tmp_path / "nonexistent")


# ---------------------------------------------------------------------------
# document.json reading
# ---------------------------------------------------------------------------


def test_document_json_is_read(tmp_path: Path):
    _make_flat_doc(tmp_path, ["p_01"])
    doc_meta = {
        "document_id": "explicit-id",
        "title": "My Document",
        "date": "1900",
        "language": ["cs"],
        "authors": ["Author One"],
    }
    (tmp_path / "document.json").write_text(json.dumps(doc_meta), encoding="utf-8")
    meta = load_document(tmp_path)
    assert meta.document_id == "explicit-id"
    assert meta.title == "My Document"
    assert meta.date == "1900"
    assert "cs" in meta.language


def test_cli_doc_id_overrides_json(tmp_path: Path):
    _make_flat_doc(tmp_path, ["p_01"])
    (tmp_path / "document.json").write_text(
        json.dumps({"document_id": "json-id"}), encoding="utf-8"
    )
    meta = load_document(tmp_path, doc_id="cli-id")
    assert meta.document_id == "cli-id"


# ---------------------------------------------------------------------------
# pages.json
# ---------------------------------------------------------------------------


def test_pages_json_is_respected(tmp_path: Path):
    # Create files with unusual names
    _make_flat_doc(tmp_path, ["AIDWLU-1", "AIGDTW-1"])

    pages = [
        {"page_id": "AIGDTW-1", "page_index": 1, "pagexml_path": "AIGDTW-1.page.xml"},
        {"page_id": "AIDWLU-1", "page_index": 2, "pagexml_path": "AIDWLU-1.page.xml"},
    ]
    (tmp_path / "pages.json").write_text(json.dumps(pages), encoding="utf-8")
    meta = load_document(tmp_path)
    # Order and index from pages.json should be preserved
    assert meta.pages[0].page_id == "AIGDTW-1"
    assert meta.pages[0].page_index == 1
    assert meta.pages[1].page_id == "AIDWLU-1"
    assert meta.pages[1].page_index == 2


# ---------------------------------------------------------------------------
# pages/ subdirectory
# ---------------------------------------------------------------------------


def test_pages_subdir_is_scanned(tmp_path: Path):
    pages_dir = tmp_path / "pages"
    pages_dir.mkdir()
    _make_flat_doc(pages_dir, ["page_001", "page_002"])
    meta = load_document(tmp_path)
    assert len(meta.pages) == 2


# ---------------------------------------------------------------------------
# Empty directory
# ---------------------------------------------------------------------------


def test_empty_directory_returns_no_pages(tmp_path: Path):
    meta = load_document(tmp_path)
    assert meta.pages == []
