# Implementation progress

---

## 2026-05-28 – Phase 1: Core document processor

### What was done

**Package scaffold**
- Created `pyproject.toml` with all Phase 1–6 dependencies declared (pydantic≥2, typer, rich, lxml, pyyaml, pillow, httpx, tenacity, openai, rapidfuzz, python-dateutil, sqlite-utils).
- Package entry point: `semant-ne` → `semant_ne.cli:app`.

**Data models (`semant_ne/models.py`)**
- Implemented all Pydantic v2 models from the specification:
  `BoundingBox`, `OcrToken`, `PreparedTextBlock`, `PreparedPage`,
  `TextAnchor`, `ContainedEntityRef`, `Mention`, `Claim`,
  `ResolutionDecision`, `CandidateScore`, `AuthorityLink`,
  `LocalEntity`, `ImageObservation`, `WeaviateUpdateRecord`,
  `RunInfo`, `PageMetadata`, `DocumentMetadata`, `DocumentResult`.

**Configuration (`semant_ne/config.py`)**
- `Config` model with `BlockConfig`, `UpdateConfig`, `LLMConfig`, `WeaviateConfig`.
- `load_config(path)` – loads from YAML or returns defaults.

**Document loader (`semant_ne/document_loader.py`)**
- Auto-discovers page files from a directory.
- Handles `document.json`, `pages.json`, and a `pages/` subdirectory.
- Sorts pages by natural numeric order of their filename stem.
- Handles `.page.xml`, `.alto.xml`, and **bare `.xml`** files (namespace sniffing detects PAGE XML vs ALTO).
- Handles image files (`.jpg`, `.jpeg`, `.png`, `.tif`, `.tiff`).
- Derives `document_id` from `document.json`, CLI override, or directory name (in that priority).

**PAGE XML parser (`semant_ne/pagexml_parser.py`)**
- Parses `PcGts` PAGE XML (2019-07-15 namespace, with graceful fallback to older namespaces).
- Extracts `TextRegion` → `TextLine` hierarchy with `Coords` polygons, `TextEquiv/Unicode`, and confidence.
- Respects `ReadingOrder` when present; falls back to top-to-bottom ordering.
- Returns `PageXmlPage` dataclass; `pagexml_to_tokens()` produces flat `OcrToken` list.

**ALTO parser (`semant_ne/alto_parser.py`)**
- Parses ALTO 2.x/3.x (namespace-agnostic via tag stripping).
- Extracts `TextBlock` → `TextLine` → `String` hierarchy with HPOS/VPOS/WIDTH/HEIGHT bboxes.
- Normalises confidence from 0–100 to 0–1.
- Returns `AltoPage` dataclass; `alto_to_tokens()` produces flat `OcrToken` list.

**Block preparation (`semant_ne/block_preparation/simple_ocr_blocks.py`)**
- Mode A `ocr_blocks_simple`: one OCR region/block → one `PreparedTextBlock`.
- Splits regions exceeding `max_chars` at sentence boundaries first, then by character window with configurable overlap.
- PAGE XML is preferred over ALTO when both are present (`pagexml` trumps `alto`).
- Assigns `char_start_in_page_text` / `char_end_in_page_text` on each block.
- Public entry point: `prepare_blocks_for_page(doc_root, page_id, page_index, pagexml_path, alto_path, cfg)`.

**Output writer (`semant_ne/output_writer.py`)**
- `write_document_result(result, output_path)` – atomic write via `.tmp.json` rename.
- `load_document_result(path)` – round-trip loader.

**Validation (`semant_ne/validation.py`)**
- `validate_document_result(result)` – cross-reference check (mention ↔ entity IDs, duplicates, empty pages).
- `validate_output_file(path)` – Pydantic schema validation + internal checks on a saved JSON file.

**CLI (`semant_ne/cli.py`)**
- `semant-ne process-document --doc-root DIR --output FILE [--doc-id ID] [--config YAML] [--update-weaviate none|evidence|direct]`
- `semant-ne validate-output --input FILE`
- `semant-ne inspect-document-blocks --input FILE [--page N]`
- `semant-ne version`

**`scripts/prepare_document.py`**
- Standalone script to prepare a flat directory of raw page files into the semant-ne input layout.
- Creates `document.json` and `pages.json` with sorted page order.
- Supports `--copy` (copy files to `pages/`), `--symlink`, or in-place (no file movement).
- Handles bare `.xml` via namespace sniffing.
- `--dry-run` mode for previewing output.

**Tests (71 tests, all passing)**
- `tests/test_pagexml_parser.py` – 15 tests
- `tests/test_alto_parser.py` – 11 tests
- `tests/test_block_preparation.py` – 13 tests
- `tests/test_document_loader.py` – 14 tests
- `tests/test_output_schema.py` – 9 tests
- `tests/test_integration_real_document.py` – 9 integration tests against real `./document/` files

### Problems encountered

- Example files in `./document/` use bare `.xml` extension instead of `.page.xml`. Added namespace-sniffing fallback to detect PAGE XML and ALTO from bare `.xml` files.
- Page 2 (`AIGDTW-1.xml`, landscape 1169×826) produces 158 blocks because the PAGE XML has many small text regions (likely a table/spreadsheet). This is correct behaviour; block merging is a future improvement.

### TODOs / known limitations for Phase 1

- Block merging: adjacent small regions on the same page could optionally be merged up to `target_chars` to reduce block fragmentation.
- The block splitter's line-to-chunk assignment is approximate (character-based overlap) — does not perfectly track which lines fall in each split window.
- No `--pages` range filter in `process-document` (process a subset of pages).

---

## Next: Phase 2 – LLM page/block extraction

TODO:
- `semant_ne/llm/client.py` – LLM client wrapper (OpenAI-compatible)
- `semant_ne/llm/schemas.py` – structured output schemas for entity/mention extraction
- `semant_ne/llm/page_extractor.py` – build JSON input and call LLM per block/page
- `semant_ne/anchoring.py` – fuzzy surface/context mention anchoring
- Entity policy validator

---

## 2026-05-28 – Phase 2: LLM page/block extraction

### What was done

**LLM client (`semant_ne/llm/client.py`)**
- `LLMClient` wraps the OpenAI SDK for any OpenAI-compatible endpoint (vLLM, Ollama, etc.).
- `chat()` / `chat_json()` public methods; JSON is extracted from markdown-fenced replies.
- Tenacity-based retry with exponential back-off on `APIError` and `APITimeoutError`.
- Optional thinking/reasoning mode via `extra_body={"thinking": {...}}`.
- `extract_json_from_reply(text)` handles pure JSON, ` ```json … ``` ` fences, and bare embedded JSON.
- Vision messages via `build_vision_messages()` (base64-encodes local image files as data URLs).

**LLM schemas (`semant_ne/llm/schemas.py`)**
- Permissive Pydantic models (`extra="ignore"`) for LLM I/O:
  `LLMBlockInput`, `LLMPageInput` (prompt side),
  `LLMLocalEntityDecision`, `LLMContainedEntity`, `LLMExtractedMention`,
  `LLMExtractedClaim`, `LLMImageObservation`, `LLMPageExtractionOutput`.
- `LLMPageExtractionOutput.from_dict()` for safe parsing of raw LLM output.

**Prompt builder (`semant_ne/llm/prompts.py`)**
- `build_page_extraction_messages()` constructs the full JSON payload as a user message.
- Includes task description, document metadata, page info, entity memory, allowed entity types, and structured instruction block.
- Full list of 18 canonical entity types passed in every prompt.

**Page extractor (`semant_ne/llm/page_extractor.py`)**
- `LlmPageExtractor.extract()` orchestrates one page extraction call.
- Skips empty pages gracefully.
- Handles vision (passes image as base64 data URL if `vision_model` is set and `image_path` provided).
- Ensures `page_id` is always set in the output.

**Entity policy (`semant_ne/entity_policy.py`)**
- `normalise_entity_type(raw)` → canonical lowercase `EntityType` or `None`.
- Handles: exact canonical, uppercase passthrough, alias map (CONLL-style: `PER`, `ORG`, `GPE`, `DATE`, `NORP`, etc.), prefix matching.
- `is_allowed_entity(raw)` convenience wrapper.

**Fuzzy anchoring (`semant_ne/anchoring.py`)**
- `anchor_mention(block, mention) → TextAnchor` with 4-strategy cascade:
  1. **Exact** – `str.find()`.
  2. **Fuzzy surface + context** – sliding-window `rapidfuzz.fuzz.ratio` with 60-char context weighting (0.6 × surface + 0.4 × context).
  3. **Context-only** – `partial_ratio` on `small_text_context` for very short or heavily OCR-corrupted surfaces.
  4. **Unanchored fallback** – stores context strings without char offsets.
- Minimum fuzzy threshold: 75 (configurable constant).

**Entity ledger (`semant_ne/ledger.py`)**
- `EntityLedger` accumulates `LocalEntity` and `Mention` objects across pages.
- `attach_or_create(mention_data, anchor)` – resolves `use_existing` / `create_new` decisions from LLM.
- Invalid `use_existing` IDs (model hallucinations) gracefully fall back to `create_new`.
- `to_llm_memory()` serialises current entity state for the next page prompt.
- Sequential entity IDs: `le_{N:06d}`; UUID-based mention IDs: `m_{hex12}`.

**Config additions (`semant_ne/config.py`)**
- `LLMConfig` extended with `max_tokens_per_request: int = 4096`,
  `thinking_budget_tokens: int | None = None`, `include_page_image: bool = False`.

**CLI wiring (`semant_ne/cli.py`)**
- `process-document` gains `--extract / --no-extract` flag (default: `--no-extract`).
- When `--extract`: runs LLM extraction per page, anchors mentions, builds entity ledger,
  stores `unique_entities`, `mentions`, `document_summary` in `DocumentResult`.
- Extraction errors per page are caught and stored in `result.warnings` (pipeline continues).
- All fields written to the output JSON.

**Tests (152 tests, all passing; +81 new)**
- `tests/test_entity_policy.py` – 47 tests (canonical, uppercase, aliases, unknown types)
- `tests/test_anchoring.py` – 8 tests (exact, fuzzy, context-only, unanchored, field checks)
- `tests/test_ledger.py` – 10 tests (create_new, use_existing, merge, invalid ID, memory, stats)
- `tests/test_llm_schemas.py` – 14 tests (JSON extraction, permissive parsing, defaults)

### Problems encountered

- `tenacity` retry decorator requires the method to be defined separately from `@retry` to avoid binding issues with `self`; resolved by wrapping `_chat_with_retry` as the retry target.
- Model `google/gemma-4-E2B-it` returns entity types as uppercase (e.g. `PERSON`); normalisation in `entity_policy.py` handles this transparently.
- Page 2 with 158 blocks generates a very large JSON prompt; the model may truncate. A future improvement would be to split pages with many blocks into batches.

### TODOs / known limitations for Phase 2

- Block batching: pages with very many blocks (e.g. 158) should be split into batches to stay within `max_model_len`.
- Vision extraction: `include_page_image` config flag exists but image encoding can be slow for high-res TIFFs; consider downscaling before sending.
- Claim conversion: `LLMExtractedClaim` is parsed but not yet converted to `Claim` domain objects (claims are stored in the ledger for Phase 3).
- `final_consolidation` ledger merge mode (from spec) is not yet implemented.

---

## 2026-05-28 – Phase 3: Document-local entity ledger

### What was done

**`MergingConfig` (`semant_ne/config.py`)**
- New `MergingConfig` Pydantic model with:
  - `mode: Literal["python_conservative","llm_page","llm_suggest_then_python","final_llm_consolidation"]` (default `"llm_page"`)
  - `final_consolidation: bool = False`
  - `python_merge_threshold: float = 0.92`
  - `max_entities_in_consolidation_prompt: int = 150`
- Added `merging: MergingConfig = Field(default_factory=MergingConfig)` to `Config`.

**Entity ledger rewrite (`semant_ne/ledger.py`)**
- Added public attributes `mention_to_entity: dict[str, str]` and `page_summaries: dict[str, str]`.
- `add_claims(claims)` – attaches validated `Claim` objects to owning entities; deduplicates by `claim_id`.
- `merge_entities(keep_id, drop_id) → bool` – merges two entities (type-match guard; reassigns mentions, surface forms, variants, claims).
- `build_entity_summaries()` – populates `document_context_summary` from roles, claims, and page summaries.
- `python_conservative_check(surface_a, surface_b, threshold=0.92)` – rapidfuzz `token_set_ratio`.
- `_process_contained_entities()` – nested `LLMContainedEntity` objects are registered as first-class `LocalEntity` objects.
- `_normalise_for_compare(text)` – NFC + lowercase + whitespace collapse (no diacritics removal per spec).
- `add_page_summary` alias for `record_page_summary` (spec pseudocode compatibility).

**Claim validator (`semant_ne/claim_validator.py`)**
- `_PREDICATE_MAP` maps LLM natural-language predicate variants → canonical `Claim.predicate` values.
- `_normalise_predicate(raw) → str` – maps to canonical or `"note"` fallback.
- `validate_and_build_claims(extracted_claims, entity_ids) → list[Claim]` – drops unknown subjects, clears unknown value IDs, assigns `claim_id = "c_{uuid4_hex12}"`.

**Consolidation (`semant_ne/consolidation.py`)**
- `python_conservative_merge(ledger, threshold=None) → int` – union-find grouping per entity type; merges groups where canonical labels/surfaces pass threshold; representative = entity with most mentions.
- `FinalEntityConsolidator(cfg, merging_cfg).consolidate(ledger) → EntityLedger` – builds entity summaries, sends capped entity list to LLM, applies returned `merges` (type-match guard) and `renames`.

**LLM client update (`semant_ne/llm/client.py`)**
- `_chat_with_retry` now handles `reasoning_content` field (produced by vLLM `--reasoning-parser gemma4`): reads it with `getattr(choice.message, "reasoning_content", None)`, logs at DEBUG, does not fail.

**CLI wiring (`semant_ne/cli.py`)**
- Per-page loop: after `ledger.attach_or_create()`, calls `validate_and_build_claims()` and `ledger.add_claims()`.
- After all pages:
  - If `cfg.merging.mode == "python_conservative"`: runs `python_conservative_merge()`.
  - If `cfg.merging.final_consolidation`: runs `FinalEntityConsolidator.consolidate()`.
  - Always calls `ledger.build_entity_summaries()`.
- Comment updated from "Phase 2" to "Phase 2 + 3".

**Tests (195 tests, all passing; +43 new)**
- `tests/test_claim_validator.py` – 15 tests (predicate normalisation, happy path, unknown subject/value, uniqueness)
- `tests/test_consolidation.py` – 14 tests (python_conservative_merge: exact/similar/cross-type/dissimilar/empty/single; FinalEntityConsolidator: merges, renames, cross-type rejection, empty ledger, LLM error, unknown keep_id, entity cap)
- `tests/test_ledger.py` – +14 tests (add_claims, merge_entities, build_entity_summaries, python_conservative_check)

### Problems encountered

- vLLM `--reasoning-parser gemma4` produces a `reasoning_content` attribute on the response message not present in the OpenAI SDK type stubs; accessed via `getattr()` to avoid `AttributeError`.
- Module-level entity ID counter (`_COUNTER = itertools.count(1)`) persists between tests; tests that check entity IDs use `startswith("le_")` rather than exact values.
- `rapidfuzz.fuzz.token_set_ratio` scores a short string against a superset as 100 (it's a subset match by design); test for threshold behaviour uses dissimilar strings instead.

---

## 2026-05-28 – Verification + block batching fix

### What was done

**End-to-end verification (vLLM `google/gemma-4-E2B-it`, port 26001)**

Ran `semant-ne process-document --extract` against `./document/` (6 pages, Czech historical newspaper).

- Pages 1, 3, 4, 6: extraction succeeded → 13 + 0 + 5 + 6 + 15 = 39 mentions, 32 entities.
- Pages 2 and 5: truncated (dense OCR blocks; known limitation, see below).
- Result: valid JSON at `/tmp/test_out5.json` with 32 entities, 39 mentions.

**Block batching fix (`semant_ne/llm/page_extractor.py`)**

Page 2 has 158 OCR blocks → single LLM call exceeded `max_model_len=24000`.

- Added `max_blocks_per_batch: int = 40` to `LLMConfig`.
- Refactored `LlmPageExtractor.extract()` to split pages with more blocks than the limit:
  - New `_extract_batch(document_meta, prepared_page, blocks, entity_memory, image_path)` – single call for a block subset.
  - New `_merge_outputs(base, addition) → LLMPageExtractionOutput` – set-union merge of mentions, claims, uncertainties, summaries from two batch results.
- With `max_blocks_per_batch=30` and `max_tokens_per_request=4096` the set of pages 1/3/4/6 succeeds.

*Known limitation*: page 2 batch 1 and page 5 still hit the context limit because individual OCR blocks in those pages are extremely long (table rows / dense paragraphs). Accepted; warnings are stored in `DocumentResult.warnings`.

---

## 2026-05-28 – Phase 4: Weaviate entity resolution

### What was done

**`ResolutionConfig` (`semant_ne/config.py`)**
- Added `ResolutionConfig` model: `auto_link_threshold=0.92`, `review_threshold=0.75`, `min_margin_for_auto_link=0.08`, `use_llm_resolver=True`, `max_candidates=5`.
- Added `resolution: ResolutionConfig` field to `Config`.

**`WeaviateUpdateRecord` enriched (`semant_ne/models.py`)**
- Replaced minimal model with full log entry: `update_id`, `update_type`, `db_entity_id`, `local_entity_id`, `collection`, `object_id`, `fields_changed`, `status: Literal["success","skipped","failed"]`, `error`.

**Weaviate package (`semant_ne/weaviate/`)**

| File | Purpose |
|---|---|
| `__init__.py` | Package docstring. |
| `client.py` | `open_weaviate(cfg)` context manager wrapping `weaviate.connect_to_local()`. |
| `resolver.py` | `WeaviateEntityResolver` – Phase 4 entity resolution against the Weaviate `EntityRecord` collection. |

**`resolver.py` details**
- `_sim(a, b) → float` — rapidfuzz `token_set_ratio` helper.
- `_score_candidate(local, candidate) → float` — 8-weight formula from spec §16.2: `0.25*label + 0.15*alias + 0.15*type + 0.15*ctx + 0.10*date + 0.10*claims + 0.05*lang + 0.05*auth`. Unimplemented components default to 0.5.
- `_build_resolve_payload(local, candidates)` — builds `[system, user]` messages for LLM resolver.
- `WeaviateEntityResolver.resolve_all(ledger)` — resolves all entities, skips already-linked.
  - Auto-link if `score ≥ auto_link_threshold` and `margin ≥ min_margin_for_auto_link`.
  - LLM resolver for ambiguous cases (if `use_llm_resolver=True`).
  - `new_entity_candidate` if no candidates found.
- `search_candidates(entity, collection)` — BM25 search on `search_text` + type filter (falls back without filter on error).

**CLI wiring**

Added Phase 4 block to `process-document` (after `ledger.build_entity_summaries()`):
```python
if cfg.updates.update_weaviate != "none":
    resolver = WeaviateEntityResolver(...)
    resolver.resolve_all(ledger)
```
Resolution errors are caught and stored in `warnings`.

---

## 2026-05-28 – Phase 5: Weaviate database writes

### What was done

**`evidence_writer.py` (`semant_ne/weaviate/evidence_writer.py`)**
- `WeaviateEvidenceWriter(weaviate_cfg, update_cfg).write_evidence(document, ledger, run_id, mentions)`.
- Creates or updates one `EntityDocumentEvidence` object per linked entity.
- Evidence ID: `ev_{document_id}_{local_entity_id}_{db_entity_id}` (idempotent).
- Preserves `created_at` on updates; sets both `created_at` and `updated_at` on create.
- Returns `list[WeaviateUpdateRecord]` (one per write attempt).

**`record_updater.py` (`semant_ne/weaviate/record_updater.py`)**
- `WeaviateEntityRecordUpdater(weaviate_cfg).direct_update_records(document, ledger, update_cfg, mentions, claims)`.
- Fetches `EntityRecord` by `db_entity_id` filter.
- Applies allowed direct updates per spec §9.1:
  - `add_aliases`: set-union of existing aliases + entity surface forms + variants.
  - `fill_empty_short_description`: fill if empty and entity has a context summary.
  - `overwrite_short_description`: overwrite unconditionally if configured.
  - `append_markdown_evidence`: appends a `### Evidence from {document_id}` section (idempotent).
  - `evidence_document_ids`: adds current document.
  - `evidence_refs`: appends evidence reference if not already present.
  - `search_text`: recomputed from canonical label + aliases + description + labels.
  - `semant_revision`: incremented by 1 if field present.
  - `updated_at`: always set.
- Returns `WeaviateUpdateRecord` with `status="skipped"` if nothing changed.

**`init_collections.py` (`semant_ne/weaviate/init_collections.py`)**
- `init_weaviate(url, api_key, entity_record_collection, evidence_collection, force)`.
- Creates `EntityRecord` and `EntityDocumentEvidence` with correct property types.
- BM25-indexed text properties: `search_text`, `canonical_label`, `aliases`, `short_description`, `markdown_text` (EntityRecord); `context_summary`, `canonical_label_in_document`, `surface_forms` (Evidence).
- Idempotent: skips existing collections; use `force=True` to drop and recreate.

**`scripts/init_weaviate.py`**
- Thin CLI wrapper calling `semant_ne.weaviate.init_collections.init_weaviate`.
- Args: `--url`, `--api-key`, `--entity-record-collection`, `--evidence-collection`, `--force`.

**CLI additions (`semant_ne/cli.py`)**

Phase 5 blocks in `process-document`:
```python
if cfg.updates.update_weaviate in ("evidence", "direct"):
    WeaviateEvidenceWriter(cfg.weaviate, cfg.updates).write_evidence(...)

if cfg.updates.update_weaviate == "direct":
    WeaviateEntityRecordUpdater(cfg.weaviate).direct_update_records(...)
```

New commands:
- `semant-ne init-weaviate [--url] [--api-key] [--entity-record-collection] [--evidence-collection] [--force]`
- `semant-ne reapply-weaviate-updates --input <json> [--config <yaml>] [--evidence-only]`

**Tests (219 tests, all passing; +24 new)**
- `tests/test_weaviate_resolver.py` – 10 tests (`_sim`, `_score_candidate`, `resolve_all` auto-link/no-candidate/already-resolved paths, all with mocked Weaviate)
- `tests/test_evidence_writer.py` – 6 tests (create/update/disabled/no-linked/error)
- `tests/test_record_updater.py` – 8 tests (aliases, description, markdown, semant_revision, disabled, not-found)

### Known limitations

- Pages with extremely dense OCR blocks (> individual block + entity memory > ~20 000 tokens) still overflow even after batching. These pages produce a warning and are skipped.
- Weaviate BM25 search returns at most `max_candidates=5` results; entities unusual enough to not appear in BM25 results will end up as `new_entity_candidate`.
- LLM resolver for ambiguous cases requires a running LLM endpoint; if unavailable, falls back gracefully to `ambiguous` status.
- `evidence_refs` field in `EntityRecord` is stored as a JSON-encoded string (Weaviate does not have a native nested-object type without vectors); read back via `json.loads` is needed.
