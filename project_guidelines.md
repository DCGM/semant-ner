# Project guidelines

Coding conventions and architectural choices for `semant-ne`.
Update this file whenever a significant decision is made so future work stays consistent.

---

## Language and tooling

- **Python ≥ 3.11**.  Use modern syntax: `X | None`, `match`, `list[str]`, etc.
- **Formatter / linter**: `ruff` (line length 100).  Run `ruff check .` and `ruff format .` before committing.
- **Type checking**: `mypy --strict`.  All new public functions must have full type annotations.
- **Tests**: `pytest`.  Tests live in `tests/`.  Test files are named `test_<module>.py`.
- **Build backend**: `hatchling`.

---

## Data models

- All domain objects are **Pydantic v2 BaseModel** subclasses defined in `semant_ne/models.py`.
- Use `Field(default_factory=list)` for mutable defaults, never bare `[]`.
- Nullable fields use `X | None = None`.
- All `Literal` type constraints are defined at the top of `models.py` and reused (e.g. `EntityType`).
- Internal pipeline dataclasses (e.g. `PageXmlPage`, `AltoPage`) may use `@dataclass` for performance; they are not serialised to JSON.

---

## Configuration

- All tunable parameters go through `semant_ne/config.py` (`Config` / sub-models).
- Config is loaded from a YAML file via `load_config(path)`.  `path=None` returns defaults.
- Never hard-code magic numbers in processing code; reference `cfg.blocks.max_chars` etc.
- CLI `--config` is optional; defaults must produce sensible output without a config file.

---

## OCR parsing

- PAGE XML is preferred over ALTO when both are present for the same page.
- Both parsers are namespace-tolerant: PAGE XML supports multiple namespace versions; ALTO strips the namespace prefix entirely.
- Bare `.xml` files are handled by namespace sniffing (first 2 KiB); detected as PAGE XML or ALTO or ignored.
- OCR confidence is always stored as a `float` in the range `[0, 1]`.  ALTO WC attributes > 1.0 are divided by 100.
- Bounding boxes use `coordinate_system` to distinguish `"pagexml"` (polygon-derived) / `"alto"` (HPOS/VPOS) / `"pixel"`.

---

## Block preparation

- The primary block preparation mode is `ocr_blocks_simple` (Phase 1).
- One OCR region/block → one `PreparedTextBlock` unless the text exceeds `max_chars`.
- Splitting preference: sentence boundary `> target_chars` window > hard split.
- `char_start_in_page_text` / `char_end_in_page_text` are always set on every block (blocks separated by `\n\n` in the virtual page text).
- Block IDs follow `{page_id}_b{block_index:04d}`.
- Language hints are forwarded from `Config.language_hints` and stored on every block.

---

## Output / JSON

- Output is written atomically: write to `.tmp.json`, then `Path.replace()` to the target.
- `DocumentResult.model_dump(mode="json")` is used for serialisation (handles `datetime`, `Enum`, etc.).
- The `schema_version` field must always equal `"semant-ne-document-v2"`.
- All list fields default to `[]` not `null`; all optional scalar fields default to `None`.

---

## CLI

- CLI is built with `typer`.  One `app = typer.Typer(...)` in `semant_ne/cli.py`.
- Each command is a separate function decorated with `@app.command("command-name")`.
- Exit codes: `0` = success, `1` = user error or validation failure.
- Logging goes to **stderr**; user-facing output (rich) goes to **stdout**.
- `--verbose` / `-v` sets logging level to DEBUG.

---

## Testing

- Unit tests use synthetic fixture XML files in `tests/fixtures/`.
- Integration tests against real data live in `tests/test_integration_real_document.py` and are skipped if `./document/` is not found.
- Tests must not perform network I/O.  Mock any external calls.
- Each test module corresponds to one source module.
- Test function names follow `test_<what_is_tested>`.

---

## Document directory conventions

- Canonical page file naming: `page_{index:06d}.page.xml`, `page_{index:06d}.jpg`, etc.
- `document.json` holds document-level metadata; `pages.json` holds the ordered page list.
- Bare `.xml` files from external systems are supported via sniffing; prefer canonical naming for new documents.
- Page indices are **1-based**.

---

## Logging

- Use `logging.getLogger(__name__)` at module level.
- Log at `DEBUG` for per-element details, `INFO` for per-page/per-document milestones, `WARNING` for recoverable issues, `ERROR` for failures that produce partial output.
- Never call `print()` in library code; use `logger.*`.  Only `cli.py` uses `rich.console.Console`.

---

## LLM integration

- All LLM calls go through `semant_ne.llm.client.LLMClient`, never raw `openai.OpenAI`.
- The client is constructed from `LLMConfig`; endpoint and model come from config, not hard-coded.
- Default model for tests/examples: `google/gemma-4-E2B-it` on `http://localhost:26001/v1`.
- Responses are parsed by `extract_json_from_reply()` which handles plain JSON and markdown-fenced blocks.
- LLM schemas (`semant_ne/llm/schemas.py`) use `ConfigDict(extra="ignore")` so new model output fields do not break parsing.
- Entity types returned by LLMs are **always normalised** to canonical `EntityType` via `entity_policy.normalise_entity_type()` before being stored in domain models.
- Unknown entity types (which cannot be normalised) are silently skipped with a `WARNING` log entry.
- One `LlmPageExtractor` instance per run; it is not thread-safe (shares the underlying `LLMClient`).
- Retry is handled inside `LLMClient` via tenacity; callers should not add their own retry loops.
- Extraction errors at the page level are caught in the CLI and stored as warnings so the pipeline can continue.

---

## Entity anchoring

- `anchor_mention(block, mention) → TextAnchor` is the single entry point; do not inline anchoring logic.
- Strategy cascade: exact → fuzzy surface+context → context-only → unanchored.
- The fuzzy threshold constant `_FUZZY_THRESHOLD = 75` is in `anchoring.py`; adjust there if needed.
- `alignment_method` field on `TextAnchor` must always reflect the actual strategy used.
- Unanchored mentions are valid and must be stored (not discarded); they still link to an entity.

---

## Entity ledger

- One `EntityLedger` instance per document run; create it fresh at the start of `process-document`.
- Entity IDs use the format `le_{N:06d}` (sequential counter).  Mention IDs use `m_{uuid_hex12}`.
- Always call `ledger.attach_or_create()` even when the LLM says `use_existing`; do not trust LLM-provided IDs without validation.
- `to_llm_memory()` returns a condensed list (capped at 10 surface forms per entity); do not pass the full `LocalEntity` model to the LLM.
- The ledger counter is module-level; reset it (or create a new module import) between document runs in long-running services.

---

## Prompt design

- The system prompt and instruction block are defined as module-level constants in `semant_ne/llm/prompts.py`; do not embed them in functions.
- The full `allowed_entity_types` list is passed in every prompt so the model has a reference even if the context was truncated.
- `build_page_extraction_messages()` always produces a `[system, user]` pair; vision calls replace this via `LLMClient.build_vision_messages()`.

---

## Phase 3: Claim validation and consolidation

- Raw `LLMExtractedClaim` objects must always be validated through `validate_and_build_claims()` before being added to the ledger; never call `ledger.add_claims()` with unvalidated data.
- Claims whose `subject_local_entity_id` is not in the current ledger are silently dropped with a DEBUG log entry; this is intentional (LLM may hallucinate IDs).
- `claim_id` values are assigned by `validate_and_build_claims()` using `uuid4`; never reuse or hard-code IDs.
- `_normalise_predicate()` maps LLM natural-language variants to canonical `Claim.predicate` literals; unknown predicates fall back to `"note"` (never raise).

### Consolidation

- `python_conservative_merge` uses `rapidfuzz.fuzz.token_set_ratio` because it handles partial name overlaps well.  Default threshold 0.92 is intentionally  tight; do not lower it without analysis.
- `FinalEntityConsolidator.consolidate()` calls `ledger.build_entity_summaries()` internally; do not call it a second time immediately after.
- The type-match guard in both `ledger.merge_entities()` and `FinalEntityConsolidator._apply_merges()` is a hard constraint from the spec; never bypass it.
- LLM consolidation failures are caught and logged; the ledger is returned unchanged rather than raising.

### vLLM reasoning parser

- vLLM `--reasoning-parser gemma4` splits the model's output into `content` (the answer) and `reasoning_content` (the thinking trace).
- `LLMClient._chat_with_retry` reads `reasoning_content` via `getattr(choice.message, "reasoning_content", None)` to avoid `AttributeError` on SDK versions that don't expose this field.
- `reasoning_content` is logged at DEBUG only; it must not be included in the JSON response returned to callers.
---

## Phase 4+5: Weaviate entity resolution and database writes

### General conventions

- All Weaviate I/O lives in `semant_ne/weaviate/`.  Never import `weaviate` outside this subpackage.
- Use the `open_weaviate(cfg)` context manager from `semant_ne/weaviate/client.py`; never call `weaviate.connect_to_local()` directly in callers.
- Any `weaviate` import failures or connection errors are caught and logged as `WARNING`; the pipeline continues and records `status="failed"` in `WeaviateUpdateRecord`.

### Entity resolution (`resolver.py`)

- The scoring formula has 8 weighted components (spec §16.2); unimplemented components (`date`, `claims`, `lang`, `auth`) return `0.5` (neutral midpoint), not `0.0`.  Do not replace with `0.0` without adding the actual logic.
- BM25 search is performed with a type filter; if the typed query fails (e.g. type not indexed) it falls back to a type-less query automatically.
- `CandidateScore` objects stored on `ResolutionDecision.candidate_scores` require `canonical_label` and `entity_type` fields — always copy them from the raw candidate dict when constructing.
- Resolution is **in-place** on `LocalEntity.resolution`; callers read the result from the ledger, not from a return value.
- Entities already in `status="linked"` are skipped silently; do not re-resolve them.

### Evidence writes (`evidence_writer.py`)

- `evidence_id = f"ev_{document_id}_{local_entity_id}_{db_entity_id}"` — this is the idempotency key; always use this formula.
- Check for an existing object via `collection.query.fetch_objects(filters=Filter.by_property("evidence_id").equal(...))` before writing.
- Preserve `created_at` from an existing object; do not overwrite it on update.  Always update `updated_at`.
- Only write for entities with `resolution.status == "linked"` and a non-null `db_entity_id`.

### EntityRecord updates (`record_updater.py`)

- Updates are guarded by `Update Config` flags (`add_aliases`, `fill_empty_short_description`, etc.).  Never bypass these flags.
- All list-valued fields (`aliases`, `evidence_document_ids`, `evidence_refs`) are updated using **set-union** semantics; never replace the existing list wholesale.
- `search_text` is **always recomputed** from current field values (`canonical_label` + `aliases` + `short_description` + `labels_by_language`) whenever any field changes; do not let them drift out of sync.
- If no fields actually changed (after computing all updates), return `status="skipped"` without calling `collection.data.update()`.
- `semant_revision` is incremented by 1 using the existing value; treat `None` as `0`.

### Database initialisation (`init_collections.py`)

- Collection creation is idempotent: check with `client.collections.get(name)` before creating.
- The `--force` flag drops and recreates; by default never drop.
- Only text properties in the designated BM25 list are indexed for search (`index_searchable=True`); all others get `index_filterable=True` only.
- No vectoriser is configured (`Configure.Vectorizer.none()`); this project uses BM25 keyword search, not vector search.

### `WeaviateUpdateRecord` conventions

- `update_id` follows the pattern `upd_{document_id}_{local_entity_id}_{db_entity_id}`.
- `update_type` must be one of the defined literals (`"update_entity_record"`, `"upsert_evidence"`, `"create_evidence"`); do not invent new values.
- `status="failed"` with `error=str(exc)` is the correct pattern for write errors; never re-raise inside Weaviate write methods.
- All `WeaviateUpdateRecord` objects are collected in the CLI and stored in `DocumentResult.weaviate_updates`.

### Testing Weaviate code

- All Weaviate I/O must be mocked in tests using `unittest.mock.patch("semant_ne.weaviate.<module>.open_weaviate")`.
- Set `mock_open_weaviate.return_value.__enter__` and `__exit__` explicitly so the context manager works.
- Use `MagicMock()` for Weaviate objects; set `.properties` directly, `.uuid` can be any string.
- Never write integration tests that require a live Weaviate instance; keep those manual.