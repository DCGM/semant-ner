# Revised specification: `semant-ne`

## Consistency changes applied

The previous proposal had one major mismatch with your intended simplicity: it treated database changes as proposal objects. This version removes `EntityUpdateProposal` completely. The tool now either writes only the document JSON or performs direct Weaviate updates.

Other changes applied:

| Area                   | Revision                                                                                                                                                                                            |
| ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Project naming         | Replaced `kramerius_ne_tool` with `semant-ne` / `semant_ne`.                                                                                                                                        |
| Input metadata         | Document title, date, language, authors, etc. are optional.                                                                                                                                         |
| NE policy              | Only unique/specific named entities are extracted. Generic descriptions, relative dates, measurements, currencies, percentages, common substances, and ordinary numerical expressions are excluded. |
| LLM input              | Uses JSON page/block input, not line-ID text prompts.                                                                                                                                               |
| Text blocks            | The tool stores prepared page text blocks in the output JSON for later reproducibility.                                                                                                             |
| OCR correction         | Two modes: simple OCR block preparation or visual LLM correction using page image plus OCR.                                                                                                         |
| Normalization          | Minimal deterministic normalization only. The LLM proposes canonical labels and variants.                                                                                                           |
| Document-local merging | The LLM may optionally assign mentions directly to existing document-local entities.                                                                                                                |
| Mention anchoring      | Exact string match is not required. The tool uses fuzzy matching with context.                                                                                                                      |
| Nested entities        | Mentions can contain references to other unique entities.                                                                                                                                           |
| Images                 | Page images may be passed to the LLM/VLM during extraction.                                                                                                                                         |
| Multilinguality        | Labels, aliases, context, and matching are explicitly multilingual.                                                                                                                                 |
| Entity records         | `EntityRecord` now has `short_description` and detailed `markdown_text`.                                                                                                                            |

---

# 1. Goal

Build a Python tool named **`semant-ne`**.

The tool processes **one digitized document** from a local directory and produces:

1. unique named entities found in the document;
2. all detected mentions of those entities;
3. page/block/position information for every mention;
4. optional crops of mention locations or image regions;
5. document-local summaries of each entity;
6. mapping to your existing Weaviate entity records;
7. optional authority lookups;
8. direct updates to Weaviate `EntityRecord` objects;
9. one durable JSON output for the processed document.

The tool is document-parallel: many documents can be processed at the same time. Cross-document consistency is handled by Weaviate and by the final per-document JSON outputs, not by shared process memory.

---

# 2. High-level architecture

```text
local document folder
        ↓
semant document loader
        ↓
ALTO / PAGE XML parser
        ↓
page text block builder
        ↓
optional visual OCR correction
        ↓
LLM page/block extraction
        ↓
document-local entity ledger
        ↓
entity consolidation
        ↓
Weaviate candidate search
        ↓
LLM-assisted entity resolution
        ↓
optional authority lookup
        ↓
direct Weaviate update
        ↓
document-level JSON output
```

The LLM is responsible for reading and interpretation.

Python is responsible for:

* parsing OCR;
* preparing stable input blocks;
* validating output;
* fuzzy-aligning mentions to OCR elements;
* maintaining the document-local entity ledger;
* searching Weaviate;
* applying update rules;
* writing deterministic JSON.

---

# 3. CLI

## 3.1 Main command

```bash
semant-ne process-document \
  --doc-root /data/semant/documents/doc-123 \
  --doc-id doc-123 \
  --config config.yaml \
  --output /data/semant/entity-runs/doc-123.entities.json \
  --update-weaviate direct
```

`--doc-id` should be optional. If omitted, the tool derives it from metadata or directory name.

## 3.2 Update modes

```text
--update-weaviate none
```

Writes only the output JSON.

```text
--update-weaviate evidence
```

Writes per-document evidence objects to Weaviate, but does not modify canonical `EntityRecord` objects.

```text
--update-weaviate direct
```

Writes evidence objects and directly updates matched `EntityRecord` objects.

There is no `EntityUpdateProposal` layer.

## 3.3 Supporting commands

```bash
semant-ne validate-output \
  --input doc-123.entities.json
```

```bash
semant-ne reapply-weaviate-updates \
  --input doc-123.entities.json \
  --config config.yaml \
  --mode direct
```

```bash
semant-ne inspect-document-blocks \
  --input doc-123.entities.json
```

The `reapply-weaviate-updates` command is useful because the JSON output is the durable source for document-specific extraction. If a Weaviate write fails, the result can be reapplied.

---

# 4. Input contract

The tool receives a local document directory.

Example:

```text
/data/semant/documents/doc-123/
  document.json              # optional
  pages.json                 # optional, but recommended

  pages/
    page_000001.json         # optional
    page_000001.alto.xml     # optional if PAGE XML exists
    page_000001.page.xml     # optional if ALTO exists
    page_000001.jpg          # optional but recommended

    page_000002.alto.xml
    page_000002.page.xml
    page_000002.jpg
```

At least one OCR source must be available for each processed page:

```text
ALTO XML
PAGE XML
plain text extracted elsewhere
```

Page images are optional, but recommended. They enable:

* visual OCR correction;
* VLM-based page/block extraction;
* crops for entity mentions;
* detection of captions and image regions.

## 4.1 Optional document metadata

Metadata is useful but not required.

```json
{
  "document_id": "doc-123",
  "title": "Optional document title",
  "date": "1898",
  "language": ["cs", "de"],
  "authors": [],
  "source_system": "local",
  "source_record_id": null,
  "pages": [
    {
      "page_id": "page-000001",
      "page_index": 1,
      "alto_path": "pages/page_000001.alto.xml",
      "pagexml_path": "pages/page_000001.page.xml",
      "image_path": "pages/page_000001.jpg",
      "width": 2480,
      "height": 3508
    }
  ]
}
```

All fields except page paths can be null or missing.

If metadata is missing, the tool should produce:

```json
{
  "document_id": "doc-123",
  "title": null,
  "date": null,
  "language": [],
  "authors": [],
  "pages": [...]
}
```

---

# 5. Output contract

Primary output:

```text
doc-123.entities.json
```

Optional generated files:

```text
doc-123.run.log.jsonl

crops/
  doc-123_m_000001.jpg
  doc-123_img_000001.jpg

cache/
  authority_cache.sqlite
```

Top-level JSON shape:

```json
{
  "schema_version": "semant-ne-document-v2",
  "document_id": "doc-123",
  "run": {
    "run_id": "2026-05-27T12:34:56Z_doc-123_abcd1234",
    "started_at": "2026-05-27T12:34:56Z",
    "finished_at": "2026-05-27T12:39:01Z",
    "tool_version": "0.2.0",
    "text_llm_model": "Qwen3-14B-Instruct",
    "vision_llm_model": null,
    "block_preparation_mode": "ocr_blocks_simple",
    "weaviate_update_mode": "direct"
  },
  "document_metadata": {},
  "prepared_pages": [],
  "document_summary": null,
  "unique_entities": [],
  "mentions": [],
  "image_observations": [],
  "weaviate_updates": [],
  "authority_queries": [],
  "warnings": [],
  "errors": []
}
```

The important addition is `prepared_pages`. It stores the exact JSON text blocks that were given to the LLM, or their deterministic equivalent, so later review can understand what the model saw.

---

# 6. Named entity policy

## 6.1 Definition

A recordable named entity is a **specific, unique, identifiable entity or uniquely identifiable expression**.

The entity must refer to something that can plausibly have a stable identity, database record, authority link, or document-specific record.

## 6.2 Included entity types

Use this controlled type set.

```python
EntityType = Literal[
    "person",
    "organization",
    "geopolitical_entity",
    "location",
    "facility",
    "event",
    "absolute_date",
    "work_of_art_or_cultural_artifact",
    "product",
    "law_norm_or_standard",
    "nationality_religion_or_political_group",
    "specific_substance",
    "disease",
    "drug",
    "therapy",
    "academic_named_concept",
    "language",
    "other_unique_named_entity"
]
```

## 6.3 Type definitions

| Type                                      | Include                                                                                                                         | Exclude                                                                                                                                 |
| ----------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| `person`                                  | Named people, initials with enough identity context, saints, historical persons, fictional persons if treated as named figures. | Generic roles: “some president”, “a professor”, “the author” unless resolved to a unique named person.                                  |
| `organization`                            | Institutions, companies, associations, offices, parties, publishers, universities, monasteries.                                 | Generic “the committee”, “the school” unless named or uniquely identified.                                                              |
| `geopolitical_entity`                     | Countries, kingdoms, municipalities, administrative regions, historical states.                                                 | Generic “the country”, “the region”.                                                                                                    |
| `location`                                | Mountains, rivers, streets, squares, landmarks, natural places, regions not treated as GPEs.                                    | Generic “near the river”, “in the city”.                                                                                                |
| `facility`                                | Named buildings, stations, churches, hospitals, bridges, factories, libraries, museums as physical places.                      | Generic “a bridge”, “the factory”.                                                                                                      |
| `event`                                   | Named wars, congresses, exhibitions, festivals, battles, elections, historical events.                                          | Generic “meeting”, “lecture”, “celebration” unless specifically named.                                                                  |
| `absolute_date`                           | `24.5.2015`, `25 BC`, `1918`, `May 1848`, named calendar dates if absolute.                                                     | `tomorrow`, `yesterday`, `next year`, `in the morning`, time of day alone.                                                              |
| `work_of_art_or_cultural_artifact`        | Books, periodicals, paintings, songs, films, manuscripts, named collections, named artifacts.                                   | Generic “book”, “article”, “painting”.                                                                                                  |
| `product`                                 | Named commercial products, product lines, machines, software products, named manufactured objects.                              | Generic “car”, “camera”, “computer”.                                                                                                    |
| `law_norm_or_standard`                    | Specific laws, decrees, treaties, norms, standards, regulations, named legal acts.                                              | Generic “a law”, “the regulation”.                                                                                                      |
| `nationality_religion_or_political_group` | Czechs, Germans, Catholics, Hussites, Social Democrats, Communists, named political/religious/national groups.                  | Generic “people”, “believers”, “voters”.                                                                                                |
| `specific_substance`                      | Named specific materials/substances of document relevance, named mixtures, branded substances.                                  | Common substances such as water, H2O, carbon, iron, diesel/nafta unless specifically named as a product or historical substance record. |
| `disease`                                 | Named diseases, syndromes, diagnoses.                                                                                           | Generic “illness”, “fever” unless specific disease name.                                                                                |
| `drug`                                    | Named drugs, medicines, vaccines, commercial drug names.                                                                        | Generic “medicine”, “tablet”.                                                                                                           |
| `therapy`                                 | Named therapies, medical procedures, treatment protocols.                                                                       | Generic “treatment”.                                                                                                                    |
| `academic_named_concept`                  | Named theories, algorithms, models, methods, laws of science, named equations, named datasets.                                  | Generic “method”, “model”, “algorithm”.                                                                                                 |
| `language`                                | Czech, German, Latin, Church Slavonic, etc., when used as named language entities.                                              | Generic “language”.                                                                                                                     |
| `other_unique_named_entity`               | Anything unique and named that does not fit above.                                                                              | Generic categories.                                                                                                                     |

## 6.4 Explicit exclusions

Do not extract:

```text
measurements: 5 mm, 20 km, 3 A
currencies and money amounts: 20 Kč, 5 zlatých
percentages: 15 %
time of day: 14:30, noon
ordinary numerical expressions: first, second, 100 pieces
rankings: 1st place, third class
common substances: water, H2O, carbon, iron, nafta
relative dates: tomorrow, yesterday, next week
generic descriptions: some president of ČR, a professor, the mayor
```

Exception: if a generic-looking reference is explicitly resolved in the same context to a named unique entity, store the named entity, not the generic phrase.

Example:

```text
“President T. G. Masaryk visited...”
```

Extract:

```text
T. G. Masaryk → person
```

Do not separately extract:

```text
President → person
```

---

# 7. Internal data model

Use Pydantic models throughout.

## 7.1 Bounding boxes

```python
class BoundingBox(BaseModel):
    x: int
    y: int
    w: int
    h: int
    coordinate_system: Literal["pixel", "alto", "pagexml"]
    image_width: int | None = None
    image_height: int | None = None
```

## 7.2 OCR token

```python
class OcrToken(BaseModel):
    token_id: str
    source: Literal["ALTO", "PAGE", "TEXT"]
    element_id: str | None = None
    text: str
    page_id: str
    char_start: int
    char_end: int
    bbox: BoundingBox | None = None
    confidence: float | None = None
```

## 7.3 Prepared text block

This is the unit given to the LLM.

```python
class PreparedTextBlock(BaseModel):
    block_id: str
    page_id: str
    page_index: int
    block_index: int

    source: Literal[
        "alto",
        "pagexml",
        "plain_text",
        "visual_llm_corrected"
    ]

    preparation_mode: Literal[
        "ocr_blocks_simple",
        "visual_correction"
    ]

    text: str
    text_lines: list[str]

    original_ocr_text: str | None = None
    corrected_text: str | None = None
    correction_notes: list[str] = []

    language_hints: list[str] = []

    source_alto_element_ids: list[str] = []
    source_pagexml_element_ids: list[str] = []
    source_token_ids: list[str] = []

    bbox: BoundingBox | None = None

    char_start_in_page_text: int | None = None
    char_end_in_page_text: int | None = None

    confidence: float | None = None
```

Store these blocks in final output under:

```json
"prepared_pages": [
  {
    "page_id": "page-000001",
    "page_index": 1,
    "image_path": "pages/page_000001.jpg",
    "width": 2480,
    "height": 3508,
    "blocks": []
  }
]
```

## 7.4 Mention anchor

Exact match is not mandatory. Anchoring is contextual and fuzzy.

```python
class TextAnchor(BaseModel):
    page_id: str
    page_index: int
    block_id: str | None = None

    surface_text: str
    context_before: str
    context_after: str
    context_full: str

    char_start: int | None = None
    char_end: int | None = None

    alignment_method: Literal[
        "exact",
        "fuzzy_surface_and_context",
        "fuzzy_context_only",
        "llm_visual",
        "unanchored"
    ]

    alignment_confidence: float

    alto_element_ids: list[str] = []
    pagexml_element_ids: list[str] = []
    token_ids: list[str] = []

    bbox: BoundingBox | None = None
    crop_path: str | None = None
```

## 7.5 Mention

A mention may contain nested unique entities.

Example:

```text
Ministerstvo kultury České republiky
```

Outer entity:

```text
Ministerstvo kultury České republiky → organization
```

Nested entity:

```text
Česká republika → geopolitical_entity
```

Model:

```python
class ContainedEntityRef(BaseModel):
    surface_text: str
    entity_type: EntityType
    local_entity_id: str | None = None
    mention_id: str | None = None
    relationship: Literal[
        "contains",
        "located_in",
        "affiliated_with",
        "jurisdiction_of",
        "part_of_name",
        "other"
    ] = "contains"
    confidence: float
```

```python
class Mention(BaseModel):
    mention_id: str
    local_entity_id: str | None = None

    surface_text: str
    entity_type: EntityType

    proposed_canonical_label: str | None = None
    variants_from_context: list[str] = []

    small_text_context: str

    role_in_context: str | None = None

    anchor: TextAnchor

    contained_entities: list[ContainedEntityRef] = []

    extraction_confidence: float
    extraction_method: Literal[
        "llm_text",
        "llm_vision",
        "rule",
        "manual"
    ]
```

## 7.6 Document-local entity

```python
class LocalEntity(BaseModel):
    local_entity_id: str
    entity_type: EntityType

    canonical_label: str
    labels_by_language: dict[str, list[str]] = {}

    surface_forms: list[str]
    variants: list[str] = []

    mentions: list[str]

    document_context_summary: str | None = None
    multilingual_notes: list[str] = []

    extracted_claims: list["Claim"] = []
    image_observations: list[str] = []

    resolution: "ResolutionDecision | None" = None
```

## 7.7 Claim

```python
class Claim(BaseModel):
    claim_id: str
    subject_local_entity_id: str

    predicate: Literal[
        "alias",
        "role",
        "occupation",
        "birth_date",
        "death_date",
        "birth_place",
        "death_place",
        "affiliation",
        "related_person",
        "related_organization",
        "related_place",
        "created_work",
        "participated_in_event",
        "external_identifier",
        "description",
        "note"
    ]

    value_text: str
    value_normalized: str | None = None
    value_local_entity_id: str | None = None
    value_db_entity_id: str | None = None

    evidence_mention_ids: list[str]
    evidence_block_ids: list[str]

    confidence: float

    source: Literal[
        "document_text",
        "document_image",
        "authority",
        "llm_inference"
    ]

    update_eligibility: Literal[
        "safe_direct",
        "direct_with_caution",
        "do_not_write"
    ] = "direct_with_caution"
```

## 7.8 Resolution decision

```python
class ResolutionDecision(BaseModel):
    status: Literal[
        "linked",
        "ambiguous",
        "new_entity_candidate",
        "unresolved"
    ]

    db_entity_id: str | None = None
    confidence: float

    candidate_scores: list["CandidateScore"] = []
    authority_links: list["AuthorityLink"] = []

    explanation: str
```

---

# 8. Weaviate collections

## 8.1 `EntityRecord`

One object per canonical named entity in your database.

```json
{
  "db_entity_id": "person-000123",
  "entity_type": "person",

  "canonical_label": "Tomáš Garrigue Masaryk",

  "labels_by_language": {
    "cs": ["Tomáš Garrigue Masaryk", "T. G. Masaryk"],
    "en": ["Thomas Garrigue Masaryk"],
    "de": []
  },

  "aliases": [
    "TGM",
    "prof. Masaryk",
    "President Masaryk"
  ],

  "short_description": "Czech politician, philosopher, and president.",

  "markdown_text": "## Summary\nTomáš Garrigue Masaryk was ...\n\n## Evidence from processed documents\n- Mentioned in document doc-123 as ...\n",

  "facts": {
    "birth_date": "1850-03-07",
    "death_date": "1937-09-14",
    "occupations": ["politician", "philosopher"],
    "affiliations": []
  },

  "external_ids": {
    "wikidata": "Q12029",
    "viaf": "...",
    "aut": "..."
  },

  "evidence_document_ids": [
    "doc-123"
  ],

  "evidence_refs": [
    {
      "document_id": "doc-123",
      "local_entity_id": "le_000001",
      "evidence_id": "ev_doc-123_le-000001_person-000123",
      "last_seen_run_id": "..."
    }
  ],

  "search_text": "Tomáš Garrigue Masaryk T. G. Masaryk TGM Czech politician philosopher president ...",

  "review_status": "approved",
  "updated_at": "2026-05-27T12:39:01Z",
  "semant_revision": 12
}
```

### Required fields

```text
db_entity_id
entity_type
canonical_label
short_description
markdown_text
aliases
search_text
```

### Multilingual fields

Use language-keyed label storage:

```json
"labels_by_language": {
  "cs": ["Národní muzeum"],
  "de": ["Nationalmuseum"],
  "en": ["National Museum"]
}
```

The same entity can therefore be matched across Czech, German, Latin, English, or mixed-language OCR.

## 8.2 `EntityDocumentEvidence`

This is not a proposal object. It is append-only or upserted evidence that a document contains a mapped entity.

```json
{
  "evidence_id": "ev_doc-123_le-000001_person-000123",

  "document_id": "doc-123",
  "local_entity_id": "le_000001",
  "db_entity_id": "person-000123",

  "entity_type": "person",
  "canonical_label_in_document": "T. G. Masaryk",

  "surface_forms": [
    "T. G. Masaryk",
    "Masaryk"
  ],

  "mention_count": 14,
  "page_ids": ["page-000001", "page-000007"],

  "context_summary": "Mentioned as a political figure in the article.",
  "mention_ids": ["m_000001", "m_000002"],

  "claim_ids": ["c_000001"],

  "confidence": 0.94,
  "run_id": "2026-05-27T12:34:56Z_doc-123_abcd1234",

  "created_at": "2026-05-27T12:39:01Z",
  "updated_at": "2026-05-27T12:39:01Z"
}
```

## 8.3 Optional `DocumentEntityResult`

If you want the full JSON searchable in Weaviate, add one object per processed document.

```json
{
  "document_id": "doc-123",
  "run_id": "...",
  "document_summary": "...",
  "entity_count": 42,
  "linked_entity_count": 31,
  "json_path": "/data/semant/entity-runs/doc-123.entities.json",
  "entity_labels": ["T. G. Masaryk", "Praha", "Národní muzeum"],
  "updated_at": "..."
}
```

This is optional. The filesystem JSON can remain the primary result.

---

# 9. Direct Weaviate update policy

No `EntityUpdateProposal` objects are created.

When `--update-weaviate direct` is enabled, the tool may directly update `EntityRecord`.

## 9.1 Allowed direct updates

| Field                   | Direct update rule                                                                           |
| ----------------------- | -------------------------------------------------------------------------------------------- |
| `aliases`               | Add surface forms and LLM-proposed variants if they are explicitly attested in the document. |
| `labels_by_language`    | Add language-specific labels if the language is known or confidently inferred.               |
| `short_description`     | Fill if empty. Optionally update if configured.                                              |
| `markdown_text`         | Append or regenerate a section based on new evidence.                                        |
| `facts`                 | Add low-risk facts only if configured. Otherwise keep facts in evidence.                     |
| `external_ids`          | Add if strongly confirmed by authority lookup and config allows.                             |
| `evidence_document_ids` | Add the document ID.                                                                         |
| `evidence_refs`         | Add/update evidence reference for this document-local entity.                                |
| `search_text`           | Recompute from canonical label, aliases, descriptions, facts, and external IDs.              |
| `updated_at`            | Always update on write.                                                                      |
| `semant_revision`       | Increment if available.                                                                      |

## 9.2 Default direct update settings

Recommended defaults:

```yaml
updates:
  update_weaviate: "direct"

  direct_update_entity_record: true
  write_entity_document_evidence: true

  add_aliases: true
  add_language_labels: true
  add_external_ids: false
  add_facts: false

  fill_empty_short_description: true
  overwrite_short_description: false

  append_markdown_evidence: true
  regenerate_markdown_text: false

  tolerate_parallel_update_loss: true
```

This keeps direct updates simple while avoiding the most dangerous automatic changes.

## 9.3 Parallel update behavior

The implementation may use:

```text
read EntityRecord
modify local object
write EntityRecord back
```

No complex transaction system is required.

Minor last-write-wins conflicts are acceptable by design. The durable document JSON and `EntityDocumentEvidence` object preserve enough information to repair or reapply later.

Use best-effort idempotency:

```python
evidence_id = f"ev_{document_id}_{local_entity_id}_{db_entity_id}"
```

Before adding aliases or evidence refs, perform simple set-union in Python.

---

# 10. Page text block preparation

The old “line ID” approach is replaced by JSON text blocks.

There are two block preparation modes.

---

## 10.1 Mode A: `ocr_blocks_simple`

This mode uses ALTO/PAGE text only.

Algorithm:

1. Parse ALTO/PAGE XML.
2. Extract text regions, lines, words/tokens, and coordinates.
3. Preserve reading order if available.
4. Create medium-size blocks roughly equivalent to paragraphs or coherent page regions.
5. If a block is too large, split it by:

   * paragraph breaks;
   * large vertical gaps;
   * punctuation boundaries;
   * maximum character count.
6. Store:

   * block text;
   * original text lines;
   * source ALTO/PAGE element IDs;
   * token IDs;
   * bbox;
   * page location.

Recommended limits:

```yaml
blocks:
  target_chars: 1200
  max_chars: 2500
  overlap_chars: 150
```

The overlap helps avoid missing entities split across block boundaries.

---

## 10.2 Mode B: `visual_correction`

This mode uses a visual LLM/VLM.

Input to the visual model:

```json
{
  "task": "correct_ocr_and_segment_page",
  "page": {
    "page_id": "page-000001",
    "page_index": 1,
    "image": {
      "path": "pages/page_000001.jpg"
    },
    "ocr": {
      "source": "ALTO",
      "text_blocks": [
        {
          "block_id": "raw_b_000001",
          "bbox": {"x": 101, "y": 220, "w": 1800, "h": 450},
          "text_lines": [
            "Přednášku zahájil prof. Jan Novák",
            "z Národního musea v Praze."
          ]
        }
      ]
    }
  },
  "instructions": {
    "correct_ocr": true,
    "preserve_original_meaning": true,
    "segment_into_blocks": true,
    "do_not_add_unseen_text": true,
    "return_json_only": true
  }
}
```

Expected output:

```json
{
  "page_id": "page-000001",
  "corrected_blocks": [
    {
      "block_id": "vc_b_000001",
      "source_raw_block_ids": ["raw_b_000001"],
      "bbox": {"x": 101, "y": 220, "w": 1800, "h": 450},
      "text": "Přednášku zahájil prof. Jan Novák z Národního musea v Praze.",
      "text_lines": [
        "Přednášku zahájil prof. Jan Novák",
        "z Národního musea v Praze."
      ],
      "correction_notes": [
        "Merged two OCR lines into one sentence."
      ],
      "confidence": 0.91
    }
  ]
}
```

The visual correction output is stored in `prepared_pages`.

The original OCR text is not discarded.

---

# 11. Example LLM page extraction input

The LLM should receive JSON, not a hand-formatted text prompt.

Example:

```json
{
  "task": "extract_named_entities_from_document_page",
  "schema_version": "semant-ne-llm-page-input-v1",

  "document": {
    "document_id": "doc-123",
    "title": null,
    "date": "1898",
    "language_hints": ["cs", "de"],
    "metadata_available": {
      "title": false,
      "date": true,
      "language": true,
      "authors": false
    }
  },

  "page": {
    "page_id": "page-000003",
    "page_index": 3,
    "image": {
      "available": true,
      "path": "pages/page_000003.jpg",
      "include_in_model_input": true
    }
  },

  "current_document_entity_memory": [
    {
      "local_entity_id": "le_000001",
      "entity_type": "person",
      "canonical_label": "Jan Novák",
      "surface_forms": ["prof. Jan Novák", "J. Novák", "Novák"],
      "labels_by_language": {
        "cs": ["Jan Novák"]
      },
      "known_information_from_document": [
        "Associated with Národní museum.",
        "Mentioned as speaker on earlier pages."
      ],
      "db_entity_id": null,
      "confidence": 0.83
    },
    {
      "local_entity_id": "le_000002",
      "entity_type": "organization",
      "canonical_label": "Národní museum",
      "surface_forms": ["Národní museum", "Národní muzeum"],
      "labels_by_language": {
        "cs": ["Národní museum", "Národní muzeum"]
      },
      "known_information_from_document": [],
      "db_entity_id": "org-000456",
      "confidence": 0.91
    }
  ],

  "prepared_blocks": [
    {
      "block_id": "b_000031",
      "page_id": "page-000003",
      "page_index": 3,
      "block_index": 1,
      "source": "visual_llm_corrected",
      "preparation_mode": "visual_correction",
      "bbox": {"x": 120, "y": 840, "w": 1850, "h": 430},
      "text": "Přednášku zahájil prof. Jan Novák z Národního musea v Praze. Přítomni byli zástupci České akademie.",
      "text_lines": [
        "Přednášku zahájil prof. Jan Novák",
        "z Národního musea v Praze.",
        "Přítomni byli zástupci České akademie."
      ],
      "language_hints": ["cs"],
      "source_alto_element_ids": ["alto_s_00312", "alto_s_00313"],
      "source_pagexml_element_ids": ["page_word_0112", "page_word_0113"]
    }
  ],

  "instructions": {
    "extract_only_unique_named_entities": true,
    "exclude_generic_entities": true,
    "allow_nested_entities": true,
    "allow_multilingual_variants": true,

    "document_local_merging_mode": "llm_can_assign_existing_or_create_new",

    "return_small_context_for_each_mention": true,
    "exact_match_not_required": true,

    "return_claims": true,
    "return_image_observations_if_text_or_image_supports_them": true,

    "return_json_only": true
  },

  "allowed_entity_types": [
    "person",
    "organization",
    "geopolitical_entity",
    "location",
    "facility",
    "event",
    "absolute_date",
    "work_of_art_or_cultural_artifact",
    "product",
    "law_norm_or_standard",
    "nationality_religion_or_political_group",
    "specific_substance",
    "disease",
    "drug",
    "therapy",
    "academic_named_concept",
    "language",
    "other_unique_named_entity"
  ]
}
```

---

# 12. Expected LLM page extraction output

```json
{
  "page_id": "page-000003",

  "mentions": [
    {
      "surface_text": "prof. Jan Novák",
      "entity_type": "person",
      "proposed_canonical_label": "Jan Novák",

      "block_id": "b_000031",

      "small_text_context": "Přednášku zahájil prof. Jan Novák z Národního musea v Praze.",

      "context_before": "Přednášku zahájil ",
      "context_after": " z Národního musea v Praze.",

      "document_local_entity_decision": {
        "decision": "use_existing",
        "local_entity_id": "le_000001",
        "confidence": 0.88,
        "reason": "Same name and same museum context as previous mentions."
      },

      "variants_from_context": ["prof. Jan Novák", "Jan Novák"],

      "role_in_context": "speaker",

      "contained_entities": [],

      "confidence": 0.96
    },

    {
      "surface_text": "Národního musea v Praze",
      "entity_type": "organization",
      "proposed_canonical_label": "Národní museum",

      "block_id": "b_000031",

      "small_text_context": "prof. Jan Novák z Národního musea v Praze",

      "context_before": "prof. Jan Novák z ",
      "context_after": "",

      "document_local_entity_decision": {
        "decision": "use_existing",
        "local_entity_id": "le_000002",
        "confidence": 0.91,
        "reason": "Variant spelling and grammatical form of the existing organization."
      },

      "variants_from_context": [
        "Národního musea",
        "Národní museum"
      ],

      "role_in_context": "affiliation",

      "contained_entities": [
        {
          "surface_text": "Praze",
          "entity_type": "geopolitical_entity",
          "relationship": "located_in",
          "proposed_canonical_label": "Praha",
          "local_entity_id": null,
          "confidence": 0.84
        }
      ],

      "confidence": 0.93
    },

    {
      "surface_text": "České akademie",
      "entity_type": "organization",
      "proposed_canonical_label": "Česká akademie",

      "block_id": "b_000031",

      "small_text_context": "Přítomni byli zástupci České akademie.",

      "context_before": "Přítomni byli zástupci ",
      "context_after": ".",

      "document_local_entity_decision": {
        "decision": "create_new",
        "local_entity_id": null,
        "confidence": 0.89,
        "reason": "No current document-local entity matches this organization."
      },

      "variants_from_context": [
        "České akademie",
        "Česká akademie"
      ],

      "role_in_context": "represented organization",

      "contained_entities": [],

      "confidence": 0.92
    }
  ],

  "claims": [
    {
      "subject_surface_text": "prof. Jan Novák",
      "subject_local_entity_id": "le_000001",
      "predicate": "affiliation",
      "value_text": "Národní museum",
      "value_local_entity_id": "le_000002",
      "evidence_surface_text": "prof. Jan Novák z Národního musea v Praze",
      "evidence_block_ids": ["b_000031"],
      "confidence": 0.86
    }
  ],

  "image_observations": [],

  "page_summary": "The page mentions Jan Novák as opening a lecture and connects him with Národní museum in Prague.",

  "uncertainties": []
}
```

---

# 13. Fuzzy anchoring

The LLM returns:

```text
surface_text
block_id
context_before
context_after
small_text_context
```

Python anchors the mention using:

1. exact match inside the block;
2. surface text + context fuzzy match;
3. context-only fuzzy match;
4. visual LLM location if image input was used;
5. unanchored fallback.

Pseudo-code:

```python
def anchor_mention(block: PreparedTextBlock, extracted: ExtractedMention) -> TextAnchor:
    candidates = []

    candidates += exact_surface_matches(block.text, extracted.surface_text)

    candidates += fuzzy_surface_matches(
        text=block.text,
        surface=extracted.surface_text,
        context_before=extracted.context_before,
        context_after=extracted.context_after
    )

    candidates += fuzzy_context_matches(
        text=block.text,
        small_context=extracted.small_text_context
    )

    best = choose_best_alignment(candidates)

    if best:
        token_ids = map_chars_to_tokens(block, best.char_start, best.char_end)
        bbox = union_token_bboxes(token_ids)
        return TextAnchor(
            page_id=block.page_id,
            page_index=block.page_index,
            block_id=block.block_id,
            surface_text=extracted.surface_text,
            context_before=extracted.context_before,
            context_after=extracted.context_after,
            context_full=extracted.small_text_context,
            char_start=best.char_start,
            char_end=best.char_end,
            alignment_method=best.method,
            alignment_confidence=best.score,
            token_ids=token_ids,
            bbox=bbox
        )

    return TextAnchor(
        page_id=block.page_id,
        page_index=block.page_index,
        block_id=block.block_id,
        surface_text=extracted.surface_text,
        context_before=extracted.context_before,
        context_after=extracted.context_after,
        context_full=extracted.small_text_context,
        alignment_method="unanchored",
        alignment_confidence=0.0
    )
```

Do not reject a mention only because exact matching fails. Mark the anchor confidence instead.

---

# 14. Minimal normalization policy

Avoid aggressive rule-based normalization.

## 14.1 Allowed deterministic cleanup

Use only low-risk transformations for internal matching:

```text
Unicode normalization: NFC
trim leading/trailing whitespace
collapse repeated whitespace
remove zero-width characters
standardize obvious OCR control characters
```

Do not automatically remove titles, inflect Czech names, remove diacritics, lowercase stored labels, or rewrite historical spelling as canonical truth.

## 14.2 LLM-proposed canonical labels

The LLM proposes:

```text
proposed_canonical_label
variants_from_context
labels_by_language
```

These are used for:

* document-local merging;
* Weaviate search;
* display in output;
* possible direct alias updates.

They are not blindly treated as final canonical database names.

## 14.3 Search-only normalization

For scoring only, the resolver may compute internal comparison keys:

```text
casefolded string
diacritics-stripped string
punctuation-light string
OCR-confusable variants
```

These keys must not overwrite stored labels.

---

# 15. Document-local entity ledger

The ledger is the tool’s explicit memory.

```python
class EntityLedger(BaseModel):
    entities: dict[str, LocalEntity]
    mention_to_entity: dict[str, str]
    page_summaries: dict[str, str]
```

## 15.1 Merge modes

Config option:

```yaml
document_local_merging:
  mode: "llm_page"
```

Allowed modes:

```text
python_conservative
llm_page
llm_suggest_then_python
final_llm_consolidation
```

### `python_conservative`

Python only merges exact or very obvious cases.

### `llm_page`

The page extraction LLM may directly say:

```json
{
  "decision": "use_existing",
  "local_entity_id": "le_000001"
}
```

Python accepts unless there is a hard contradiction, such as entity type mismatch.

### `llm_suggest_then_python`

The LLM suggests a merge, but Python decides.

### `final_llm_consolidation`

After all pages, the LLM receives the complete entity ledger and proposes merges/splits.

Recommended default:

```yaml
document_local_merging:
  mode: "llm_page"
  final_consolidation: true
```

This fits your goal: let the smaller LLM read the document and keep the system simple.

---

# 16. Entity resolution against Weaviate

Resolution happens after the document is read and local entities are consolidated.

## 16.1 Candidate query construction

For each local entity, build a search packet.

```json
{
  "local_entity_id": "le_000001",
  "entity_type": "person",
  "canonical_label": "Jan Novák",
  "surface_forms": ["prof. Jan Novák", "J. Novák", "Novák"],
  "labels_by_language": {
    "cs": ["Jan Novák"]
  },
  "document_context_summary": "Mentioned as a professor associated with Národní museum.",
  "claims": [
    {
      "predicate": "affiliation",
      "value_text": "Národní museum"
    }
  ],
  "document_metadata": {
    "title": null,
    "date": "1898",
    "language": ["cs"]
  }
}
```

Search Weaviate using:

```text
canonical_label
surface_forms
variants
short document context
claims
language variants
```

Use entity type as a hard filter when possible.

## 16.2 Candidate score components

```python
score =
    0.25 * label_similarity
  + 0.15 * alias_similarity
  + 0.15 * entity_type_match
  + 0.15 * context_similarity
  + 0.10 * date_compatibility
  + 0.10 * claim_compatibility
  + 0.05 * language_variant_match
  + 0.05 * authority_id_match
```

These weights are defaults, not fixed constants.

## 16.3 LLM resolver

The resolver receives JSON.

```json
{
  "task": "resolve_document_local_entity_to_database_record",

  "local_entity": {
    "local_entity_id": "le_000001",
    "entity_type": "person",
    "canonical_label": "Jan Novák",
    "surface_forms": ["prof. Jan Novák", "Novák"],
    "document_context_summary": "Mentioned as a professor associated with Národní museum.",
    "claims": [
      {
        "predicate": "affiliation",
        "value_text": "Národní museum",
        "evidence": "prof. Jan Novák z Národního musea v Praze"
      }
    ]
  },

  "database_candidates": [
    {
      "db_entity_id": "person-000123",
      "entity_type": "person",
      "canonical_label": "Jan Novák",
      "aliases": ["J. Novák"],
      "short_description": "Czech museum employee and lecturer.",
      "markdown_text_excerpt": "Associated with Národní museum in Prague...",
      "external_ids": {
        "wikidata": null,
        "viaf": null,
        "aut": null
      },
      "candidate_score": 0.87
    }
  ],

  "instructions": {
    "use_only_given_evidence": true,
    "return_ambiguous_if_not_clear": true,
    "do_not_invent_external_information": true,
    "return_json_only": true
  }
}
```

Output:

```json
{
  "decision": "candidate",
  "selected_db_entity_id": "person-000123",
  "confidence": 0.91,
  "evidence_for": [
    "Same full name.",
    "Same museum affiliation."
  ],
  "evidence_against": [],
  "explanation": "The document-local person matches the database candidate by name and institutional context."
}
```

## 16.4 Resolution thresholds

```yaml
resolution:
  auto_link_threshold: 0.92
  review_threshold: 0.75
  min_margin_for_auto_link: 0.08
  use_llm_resolver: true
```

Decision rules:

| Condition                                      | Result                                 |
| ---------------------------------------------- | -------------------------------------- |
| High score, high margin, no contradiction      | `linked`                               |
| LLM resolver confidently selects one candidate | `linked`                               |
| Multiple plausible candidates                  | `ambiguous`                            |
| No plausible candidate                         | `new_entity_candidate` or `unresolved` |
| Entity is generic or excluded                  | discard before resolution              |

---

# 17. Authority lookup

Authority lookup is optional.

Use it when:

1. no Weaviate record matches;
2. a Weaviate record is linked but lacks authority IDs;
3. candidate records are ambiguous;
4. the local entity looks important enough to enrich.

Authority result model:

```python
class AuthorityLink(BaseModel):
    source: Literal[
        "wikidata",
        "viaf",
        "aut",
        "other"
    ]

    authority_id: str
    url: str | None = None

    label: str
    aliases: list[str] = []

    external_ids: dict[str, str] = {}

    confidence: float
    evidence: str | None = None
```

Authority lookups should be cached in SQLite.

```yaml
authority:
  enabled: true
  cache_path: "cache/authority_cache.sqlite"
  max_queries_per_document: 50

  wikidata_enabled: true
  viaf_enabled: true
  aut_enabled: true

  allow_direct_external_id_update: false
```

Default: authority links are stored in the document JSON and `EntityDocumentEvidence`. Directly adding external IDs to `EntityRecord` should be disabled unless configured.

---

# 18. Image handling

There are three image-related tasks.

## 18.1 Mention crops

If a mention is anchored to tokens or a block bbox, crop the page image around the mention.

```json
{
  "mention_id": "m_000001",
  "crop_path": "crops/doc-123_m_000001.jpg"
}
```

## 18.2 Image/photo regions

Use PAGE/ALTO regions when available.

```python
class ImageObservation(BaseModel):
    image_observation_id: str

    page_id: str
    page_index: int

    region_source: Literal[
        "PAGE",
        "ALTO",
        "visual_llm",
        "fallback"
    ]

    region_id: str | None = None
    bbox: BoundingBox | None = None

    crop_path: str | None = None

    nearby_block_ids: list[str] = []
    caption_text: str | None = None

    contains_person: bool | None = None

    named_entities_stated_in_caption: list[str] = []
    linked_local_entity_ids: list[str] = []

    confidence: float | None = None
```

## 18.3 Linking people in images

Do not use face recognition as the default.

Allowed evidence:

```text
caption states that a person is depicted
nearby text states that a person is depicted
visual LLM says the image contains a person, but identity comes from text
```

Example:

```json
{
  "image_observation_id": "img_000003",
  "page_id": "page-000004",
  "caption_text": "T. G. Masaryk při návštěvě školy.",
  "contains_person": true,
  "named_entities_stated_in_caption": ["T. G. Masaryk"],
  "linked_local_entity_ids": ["le_000001"],
  "confidence": 0.88
}
```

---

# 19. Direct Weaviate update format

When `--update-weaviate direct` is enabled, record what was changed.

```python
class WeaviateDirectUpdateLog(BaseModel):
    update_id: str
    update_type: Literal[
        "create_entity_document_evidence",
        "update_entity_record",
        "create_new_entity_record"
    ]

    db_entity_id: str | None
    local_entity_id: str

    changed_fields: list[str]

    before_hash: str | None = None
    after_hash: str | None = None

    status: Literal[
        "applied",
        "skipped",
        "failed"
    ]

    message: str | None = None
```

This is not a proposal. It is a log of direct update attempts.

Store these in final JSON:

```json
"weaviate_updates": [
  {
    "update_id": "upd_doc-123_le-000001_person-000123",
    "update_type": "update_entity_record",
    "db_entity_id": "person-000123",
    "local_entity_id": "le_000001",
    "changed_fields": [
      "aliases",
      "evidence_document_ids",
      "evidence_refs",
      "markdown_text",
      "search_text",
      "updated_at"
    ],
    "status": "applied",
    "message": "EntityRecord updated directly."
  }
]
```

---

# 20. Final document JSON example

```json
{
  "schema_version": "semant-ne-document-v2",

  "document_id": "doc-123",

  "run": {
    "run_id": "2026-05-27T12:34:56Z_doc-123_abcd1234",
    "started_at": "2026-05-27T12:34:56Z",
    "finished_at": "2026-05-27T12:39:01Z",
    "tool_version": "0.2.0",
    "text_llm_model": "Qwen3-14B-Instruct",
    "vision_llm_model": "Qwen2.5-VL-7B-Instruct",
    "block_preparation_mode": "visual_correction",
    "weaviate_update_mode": "direct"
  },

  "document_metadata": {
    "title": null,
    "date": "1898",
    "language": ["cs"],
    "authors": []
  },

  "prepared_pages": [
    {
      "page_id": "page-000003",
      "page_index": 3,
      "image_path": "pages/page_000003.jpg",
      "width": 2480,
      "height": 3508,
      "blocks": [
        {
          "block_id": "b_000031",
          "page_id": "page-000003",
          "page_index": 3,
          "block_index": 1,
          "source": "visual_llm_corrected",
          "preparation_mode": "visual_correction",
          "text": "Přednášku zahájil prof. Jan Novák z Národního musea v Praze.",
          "text_lines": [
            "Přednášku zahájil prof. Jan Novák",
            "z Národního musea v Praze."
          ],
          "original_ocr_text": "Přednášku zahájil prof. Jan Novák z Národního musea v Praze.",
          "corrected_text": "Přednášku zahájil prof. Jan Novák z Národního musea v Praze.",
          "correction_notes": [],
          "language_hints": ["cs"],
          "source_alto_element_ids": ["alto_s_00312", "alto_s_00313"],
          "source_pagexml_element_ids": ["page_word_0112", "page_word_0113"],
          "bbox": {
            "x": 120,
            "y": 840,
            "w": 1850,
            "h": 430,
            "coordinate_system": "pixel",
            "image_width": 2480,
            "image_height": 3508
          },
          "confidence": 0.91
        }
      ]
    }
  ],

  "document_summary": "The document describes a lecture in Prague and mentions Jan Novák, Národní museum, Praha, and Česká akademie.",

  "unique_entities": [
    {
      "local_entity_id": "le_000001",
      "entity_type": "person",
      "canonical_label": "Jan Novák",
      "labels_by_language": {
        "cs": ["Jan Novák"]
      },
      "surface_forms": [
        "prof. Jan Novák",
        "Jan Novák",
        "Novák"
      ],
      "variants": [
        "J. Novák"
      ],
      "mentions": ["m_000001", "m_000014"],
      "document_context_summary": "Mentioned as a professor associated with Národní museum and as a speaker.",
      "multilingual_notes": [],
      "extracted_claims": ["c_000001"],
      "image_observations": [],
      "resolution": {
        "status": "linked",
        "db_entity_id": "person-000123",
        "confidence": 0.94,
        "candidate_scores": [
          {
            "db_entity_id": "person-000123",
            "score": 0.94,
            "reason": "Name, role, and affiliation match."
          }
        ],
        "authority_links": [],
        "explanation": "Linked to the existing database person by full name and museum affiliation."
      }
    },

    {
      "local_entity_id": "le_000002",
      "entity_type": "organization",
      "canonical_label": "Národní museum",
      "labels_by_language": {
        "cs": ["Národní museum", "Národní muzeum"]
      },
      "surface_forms": [
        "Národního musea",
        "Národní museum"
      ],
      "variants": [
        "Národní muzeum"
      ],
      "mentions": ["m_000002"],
      "document_context_summary": "Mentioned as the institution associated with Jan Novák.",
      "resolution": {
        "status": "linked",
        "db_entity_id": "org-000456",
        "confidence": 0.91,
        "candidate_scores": [],
        "authority_links": [],
        "explanation": "Linked by Czech name variant and context."
      }
    }
  ],

  "mentions": [
    {
      "mention_id": "m_000001",
      "local_entity_id": "le_000001",
      "surface_text": "prof. Jan Novák",
      "entity_type": "person",
      "proposed_canonical_label": "Jan Novák",
      "variants_from_context": ["prof. Jan Novák", "Jan Novák"],
      "small_text_context": "Přednášku zahájil prof. Jan Novák z Národního musea v Praze.",
      "role_in_context": "speaker",
      "anchor": {
        "page_id": "page-000003",
        "page_index": 3,
        "block_id": "b_000031",
        "surface_text": "prof. Jan Novák",
        "context_before": "Přednášku zahájil ",
        "context_after": " z Národního musea v Praze.",
        "context_full": "Přednášku zahájil prof. Jan Novák z Národního musea v Praze.",
        "char_start": 18,
        "char_end": 33,
        "alignment_method": "fuzzy_surface_and_context",
        "alignment_confidence": 0.96,
        "alto_element_ids": ["alto_s_00312"],
        "pagexml_element_ids": ["page_word_0112", "page_word_0113", "page_word_0114"],
        "token_ids": ["t_000812", "t_000813", "t_000814"],
        "bbox": {
          "x": 412,
          "y": 1250,
          "w": 312,
          "h": 42,
          "coordinate_system": "pixel",
          "image_width": 2480,
          "image_height": 3508
        },
        "crop_path": "crops/doc-123_m_000001.jpg"
      },
      "contained_entities": [],
      "extraction_confidence": 0.96,
      "extraction_method": "llm_text"
    },

    {
      "mention_id": "m_000002",
      "local_entity_id": "le_000002",
      "surface_text": "Národního musea v Praze",
      "entity_type": "organization",
      "proposed_canonical_label": "Národní museum",
      "variants_from_context": [
        "Národního musea",
        "Národní museum"
      ],
      "small_text_context": "prof. Jan Novák z Národního musea v Praze.",
      "role_in_context": "affiliation",
      "anchor": {
        "page_id": "page-000003",
        "page_index": 3,
        "block_id": "b_000031",
        "surface_text": "Národního musea v Praze",
        "context_before": "prof. Jan Novák z ",
        "context_after": ".",
        "context_full": "prof. Jan Novák z Národního musea v Praze.",
        "char_start": 36,
        "char_end": 62,
        "alignment_method": "fuzzy_surface_and_context",
        "alignment_confidence": 0.94,
        "alto_element_ids": ["alto_s_00313"],
        "pagexml_element_ids": ["page_word_0115", "page_word_0116", "page_word_0117"],
        "token_ids": ["t_000815", "t_000816", "t_000817"],
        "bbox": {
          "x": 730,
          "y": 1250,
          "w": 420,
          "h": 42,
          "coordinate_system": "pixel",
          "image_width": 2480,
          "image_height": 3508
        },
        "crop_path": "crops/doc-123_m_000002.jpg"
      },
      "contained_entities": [
        {
          "surface_text": "Praze",
          "entity_type": "geopolitical_entity",
          "local_entity_id": "le_000003",
          "mention_id": "m_000003",
          "relationship": "located_in",
          "confidence": 0.84
        }
      ],
      "extraction_confidence": 0.93,
      "extraction_method": "llm_text"
    }
  ],

  "image_observations": [],

  "weaviate_updates": [
    {
      "update_id": "upd_doc-123_le-000001_person-000123",
      "update_type": "create_entity_document_evidence",
      "db_entity_id": "person-000123",
      "local_entity_id": "le_000001",
      "changed_fields": [],
      "status": "applied",
      "message": "EntityDocumentEvidence upserted."
    },
    {
      "update_id": "upd_doc-123_le-000001_person-000123_record",
      "update_type": "update_entity_record",
      "db_entity_id": "person-000123",
      "local_entity_id": "le_000001",
      "changed_fields": [
        "aliases",
        "evidence_document_ids",
        "evidence_refs",
        "markdown_text",
        "search_text",
        "updated_at"
      ],
      "status": "applied",
      "message": "EntityRecord updated directly."
    }
  ],

  "authority_queries": [],

  "warnings": [],

  "errors": []
}
```

---

# 21. Processing algorithm

```python
def process_document(
    doc_root: Path,
    doc_id: str | None,
    config: Config,
    update_weaviate: Literal["none", "evidence", "direct"]
) -> SemantDocumentEntityOutput:
    run = RunContext.create(doc_id=doc_id, config=config)

    document = DocumentLoader(config).load(doc_root=doc_root, doc_id=doc_id)

    pages = OcrPageLoader(config).load_pages(document)

    prepared_pages = []

    for page in pages:
        if config.blocks.mode == "visual_correction":
            prepared_page = VisualBlockPreparer(config).prepare(page)
        else:
            prepared_page = SimpleOcrBlockPreparer(config).prepare(page)

        prepared_pages.append(prepared_page)

    ledger = EntityLedger()
    mentions = []
    claims = []
    image_observations = []

    extractor = LlmPageExtractor(config.llm)

    for prepared_page in prepared_pages:
        llm_input = build_page_extraction_input(
            document=document,
            prepared_page=prepared_page,
            entity_memory=ledger.to_llm_memory(),
            include_page_image=config.llm.include_page_image
        )

        extraction = extractor.extract(llm_input)

        validated_mentions = []

        for extracted_mention in extraction.mentions:
            if not is_allowed_unique_entity(extracted_mention):
                continue

            anchor = FuzzyAnchorer(config).anchor(
                prepared_page=prepared_page,
                extracted_mention=extracted_mention
            )

            mention = MentionBuilder(config).build(
                extracted_mention=extracted_mention,
                anchor=anchor
            )

            local_entity_id = ledger.attach_or_create(
                mention=mention,
                llm_decision=extracted_mention.document_local_entity_decision
            )

            mention.local_entity_id = local_entity_id

            mentions.append(mention)
            validated_mentions.append(mention)

        validated_claims = ClaimValidator(config).validate(
            extracted_claims=extraction.claims,
            ledger=ledger,
            mentions=validated_mentions
        )

        ledger.add_claims(validated_claims)
        claims.extend(validated_claims)

        page_image_observations = ImageObservationBuilder(config).build(
            extraction=extraction,
            prepared_page=prepared_page,
            ledger=ledger
        )

        image_observations.extend(page_image_observations)

        ledger.add_page_summary(
            page_id=prepared_page.page_id,
            summary=extraction.page_summary
        )

    if config.document_local_merging.final_consolidation:
        ledger = FinalEntityConsolidator(config.llm).consolidate(
            ledger=ledger,
            mentions=mentions,
            claims=claims
        )

    resolver = WeaviateEntityResolver(config.weaviate, config.resolution)

    for local_entity in ledger.entities.values():
        candidates = resolver.search_candidates(local_entity)
        decision = resolver.resolve(local_entity, candidates)

        if should_try_authority_lookup(local_entity, decision, config):
            authority_links = AuthorityResolver(config.authority).lookup(local_entity)
            decision = resolver.reconsider_with_authorities(
                local_entity=local_entity,
                candidates=candidates,
                authority_links=authority_links
            )

        local_entity.resolution = decision

    weaviate_updates = []

    if update_weaviate in ["evidence", "direct"]:
        weaviate_updates += WeaviateEvidenceWriter(config.weaviate).write_evidence(
            document=document,
            ledger=ledger,
            mentions=mentions,
            claims=claims
        )

    if update_weaviate == "direct":
        weaviate_updates += WeaviateEntityRecordUpdater(config.weaviate).direct_update_records(
            document=document,
            ledger=ledger,
            mentions=mentions,
            claims=claims
        )

    output = SemantOutputBuilder(config).build(
        run=run,
        document=document,
        prepared_pages=prepared_pages,
        ledger=ledger,
        mentions=mentions,
        claims=claims,
        image_observations=image_observations,
        weaviate_updates=weaviate_updates
    )

    SemantOutputWriter(config).write(output)

    return output
```

---

# 22. Configuration file

```yaml
project:
  name: "semant"

document:
  require_metadata: false
  prefer_ocr_tokens: "ALTO"
  prefer_regions: "PAGE"
  max_pages: null
  page_order: "metadata_or_filename"

blocks:
  mode: "ocr_blocks_simple"  # ocr_blocks_simple | visual_correction
  target_chars: 1200
  max_chars: 2500
  overlap_chars: 150
  split_on_large_vertical_gaps: true
  split_on_paragraph_breaks: true
  store_prepared_blocks_in_output: true

llm:
  provider: "openai-compatible"
  base_url: "http://localhost:8000/v1"
  api_key_env: "LLM_API_KEY"
  model: "Qwen3-14B-Instruct"
  temperature: 0.0
  max_output_tokens: 4096
  structured_outputs: true
  retry_invalid_json: 2

  include_page_image: false

vision_llm:
  enabled: false
  base_url: "http://localhost:8001/v1"
  api_key_env: "VISION_LLM_API_KEY"
  model: "Qwen2.5-VL-7B-Instruct"
  use_for_block_correction: false
  use_for_page_extraction: false
  max_image_regions_per_page: 5

entity_policy:
  extract_only_unique_entities: true
  include_absolute_dates: true
  include_nested_entities: true
  exclude_generic_descriptions: true
  exclude_relative_dates: true
  exclude_measurements: true
  exclude_currencies: true
  exclude_percentages: true
  exclude_common_substances: true

document_local_merging:
  mode: "llm_page"  # python_conservative | llm_page | llm_suggest_then_python
  final_consolidation: true
  allow_llm_to_create_new_local_entities: true
  allow_llm_to_assign_existing_local_entities: true

normalization:
  unicode_nfc: true
  trim_whitespace: true
  collapse_whitespace: true
  remove_zero_width_chars: true
  aggressive_rule_normalization: false

anchoring:
  require_exact_match: false
  min_fuzzy_alignment_confidence: 0.70
  allow_unanchored_mentions: true
  create_mention_crops: true
  crop_padding_px: 20

weaviate:
  url: "http://localhost:8080"
  api_key_env: "WEAVIATE_API_KEY"

  entity_collection: "EntityRecord"
  evidence_collection: "EntityDocumentEvidence"
  document_result_collection: "DocumentEntityResult"

  hybrid_alpha: 0.35
  candidate_limit: 10

resolution:
  auto_link_threshold: 0.92
  review_threshold: 0.75
  min_margin_for_auto_link: 0.08
  use_llm_resolver: true
  max_candidates_for_llm: 5

authority:
  enabled: true
  cache_path: "cache/authority_cache.sqlite"
  max_queries_per_document: 50

  wikidata_enabled: true
  viaf_enabled: true
  aut_enabled: true

  allow_direct_external_id_update: false

updates:
  update_weaviate: "direct"  # none | evidence | direct

  direct_update_entity_record: true
  write_entity_document_evidence: true

  add_aliases: true
  add_language_labels: true
  add_external_ids: false
  add_facts: false

  fill_empty_short_description: true
  overwrite_short_description: false

  append_markdown_evidence: true
  regenerate_markdown_text: false

  tolerate_parallel_update_loss: true

output:
  include_raw_llm_outputs: false
  include_candidate_details: true
  include_prepared_blocks: true
  include_weaviate_update_log: true
  write_crops: true
```

---

# 23. Validation rules

## 23.1 Entity policy validation

Reject extracted mentions if:

```text
entity type is not allowed
entity is generic
entity is a measurement
entity is a currency amount
entity is a percentage
entity is time of day only
entity is a relative date
entity is a common substance
entity is an ordinary number/ranking
```

Keep if:

```text
entity is a unique person
entity is a named organization
entity is a GPE/location/facility
entity is an absolute date
entity is a named event
entity is a specific law/norm/standard
entity is a named work/product/artifact
entity is a named disease/drug/therapy
entity is a named theory/algorithm/model
entity is a named nationality/religious/political group
```

## 23.2 Mention anchoring validation

Do not require exact match.

Flag mention if:

```text
alignment_confidence < configured threshold
anchor is unanchored
bbox cannot be computed
block_id is missing
```

Reject only if:

```text
surface_text is empty
small_text_context is empty
entity_type invalid
LLM output is structurally invalid
```

## 23.3 Nested entity validation

If a mention contains nested entities:

```text
contained entity must also be unique
contained entity must receive or reference a local_entity_id
nested mention may share the same block and context
relationship should be specified if known
```

## 23.4 Local merge validation

Reject LLM merge if:

```text
entity types conflict
existing local entity has incompatible identity evidence
LLM references a non-existent local_entity_id
```

Allow LLM merge if:

```text
same entity type
compatible labels/variants
context supports identity
```

## 23.5 Weaviate update validation

Before direct update:

```text
linked db_entity_id must exist
local entity must be linked with sufficient confidence
field must be allowed by config
surface aliases must be attested in mentions
external IDs require authority confidence and config permission
```

---

# 24. Implementation plan

## Phase 1: Core document processor

Implement:

```text
semant_ne.cli
document_loader
alto_parser
pagexml_parser
prepared_block_builder
output_writer
json_schema validation
```

Acceptance criteria:

```text
- loads a local document directory
- handles missing document metadata
- parses ALTO and/or PAGE XML
- creates prepared JSON text blocks
- stores prepared blocks in output JSON
```

---

## Phase 2: LLM page/block extraction

Implement:

```text
llm_client
structured output schemas
page extraction prompt/input builder
unique entity policy validator
fuzzy anchorer
mention builder
claim builder
```

Acceptance criteria:

```text
- sends JSON input to LLM
- optionally includes page image
- extracts only allowed unique entities
- returns mentions with small text context
- anchors mentions by fuzzy surface/context matching
- stores mentions and claims in output JSON
```

---

## Phase 3: Document-local entity ledger

Implement:

```text
EntityLedger
LLM-driven document-local merge mode
contained entity handling
final LLM consolidation
document summaries
```

Acceptance criteria:

```text
- repeated mentions are grouped into unique local entities
- LLM may assign mention to existing local entity
- nested entities receive their own local IDs
- final output contains unique_entities and mentions
```

---

## Phase 4: Weaviate resolution

Implement:

```text
EntityRecord search
candidate scoring
LLM resolver
ResolutionDecision
multilingual label/alias matching
```

Acceptance criteria:

```text
- local entities are searched against Weaviate
- candidates are scored
- LLM resolver can choose candidate/ambiguous/none
- linked entities receive db_entity_id
- ambiguous and unresolved entities are preserved in JSON
```

---

## Phase 5: Direct Weaviate updates

Implement:

```text
EntityDocumentEvidence writer
EntityRecord direct updater
search_text recomputation
markdown_text append/update
update log
reapply-weaviate-updates command
```

Acceptance criteria:

```text
- no EntityUpdateProposal objects exist
- evidence is written or upserted
- EntityRecord is directly updated in direct mode
- aliases and evidence refs are added
- update log is written into document JSON
- repeated runs do not create excessive duplicate aliases/evidence refs
```

---

## Phase 6: Authority lookup

Implement:

```text
authority cache
Wikidata client
VIAF client
AUT client or local AUT cache
authority-assisted resolution
optional external ID direct update
```

Acceptance criteria:

```text
- authority lookup is conditional
- authority candidates are stored in output
- external IDs are added to EntityRecord only if config permits
```

---

## Phase 7: Visual correction and image observations

Implement:

```text
visual_correction block preparation mode
optional page image in extraction
image region extraction from PAGE/ALTO
mention crops
image observation linking
```

Acceptance criteria:

```text
- prepared blocks can come from visual OCR correction
- original OCR and corrected text are both stored
- image regions and captions are represented
- person-in-image links require textual/caption evidence unless configured otherwise
```

---

# 25. Minimal package layout

```text
semant_ne/
  pyproject.toml
  README.md
  config.example.yaml

  semant_ne/
    __init__.py
    cli.py

    config.py
    models.py

    document_loader.py
    alto_parser.py
    pagexml_parser.py

    block_preparation/
      __init__.py
      simple_ocr_blocks.py
      visual_correction.py

    llm/
      __init__.py
      client.py
      prompts.py
      schemas.py
      page_extractor.py
      resolver.py
      consolidation.py

    entity_policy.py
    anchoring.py
    ledger.py
    resolution.py

    weaviate_store.py
    direct_updates.py

    authority/
      __init__.py
      cache.py
      wikidata.py
      viaf.py
      aut.py

    images.py
    output_writer.py
    validation.py
    logging_utils.py

  tests/
    fixtures/
    test_alto_parser.py
    test_pagexml_parser.py
    test_block_preparation.py
    test_entity_policy.py
    test_fuzzy_anchoring.py
    test_ledger.py
    test_output_schema.py
    test_direct_updates.py
```

---

# 26. Minimal dependencies

```toml
[project]
requires-python = ">=3.11"
dependencies = [
  "pydantic>=2",
  "typer",
  "rich",
  "lxml",
  "pillow",
  "httpx",
  "tenacity",
  "openai",
  "weaviate-client",
  "rapidfuzz",
  "python-dateutil",
  "sqlite-utils"
]
```

Optional:

```toml
[project.optional-dependencies]
authority = [
  "pymarc"
]

vision = [
  "opencv-python"
]

dev = [
  "pytest",
  "ruff",
  "mypy"
]
```

---

# 27. Main implementation invariant

The tool should keep the simple LLM-centered workflow, but with durable evidence:

```text
LLM reads blocks/pages.
LLM proposes entities, local merging, canonical labels, claims, and summaries.
Python validates, anchors, resolves, writes JSON, and performs direct Weaviate updates.
```

The durable per-document JSON remains the main audit artifact. Weaviate is updated directly for simplicity, but each update should be reconstructable from the JSON output.
