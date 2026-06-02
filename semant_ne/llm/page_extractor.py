"""LLM page extractor – orchestrates a single page extraction call.

For pages whose block count exceeds ``LLMConfig.max_blocks_per_batch`` the
page is split into consecutive batches.  Each batch is extracted
independently and the results are merged before returning.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from semant_ne.config import LLMConfig
from semant_ne.models import DocumentMetadata, PreparedPage, PreparedTextBlock
from semant_ne.llm.client import LLMClient
from semant_ne.llm.prompts import build_page_extraction_messages
from semant_ne.llm.schemas import LLMPageExtractionOutput

logger = logging.getLogger(__name__)


class LlmPageExtractor:
    """Extracts named entity mentions from a single document page via LLM.

    Parameters
    ----------
    cfg:
        LLM configuration (model name, endpoint, limits, etc.).
    """

    def __init__(self, cfg: LLMConfig) -> None:
        self._cfg = cfg
        self._client = LLMClient(cfg)

    def extract(
        self,
        document_meta: DocumentMetadata,
        prepared_page: PreparedPage,
        entity_memory: list[dict[str, Any]] | None = None,
        image_path: Path | None = None,
    ) -> LLMPageExtractionOutput:
        """Run LLM extraction for *prepared_page*.

        If the page has more blocks than ``LLMConfig.max_blocks_per_batch``,
        it is automatically split into consecutive batches and the results
        are merged.

        Parameters
        ----------
        document_meta:
            Document-level metadata for context.
        prepared_page:
            The page whose blocks should be processed.
        entity_memory:
            Serialised entity ledger state passed to the prompt.
        image_path:
            Optional page image for vision-capable models.

        Returns
        -------
        LLMPageExtractionOutput
            Parsed and validated extraction output.
        """
        if not prepared_page.blocks:
            logger.info(
                "Page %s has no blocks – skipping LLM extraction.",
                prepared_page.page_id,
            )
            return LLMPageExtractionOutput(page_id=prepared_page.page_id)

        batch_size = getattr(self._cfg, "max_blocks_per_batch", 40)
        blocks = prepared_page.blocks

        if len(blocks) <= batch_size:
            return self._extract_batch(
                document_meta, prepared_page, blocks, entity_memory or [], image_path
            )

        # Split into batches and merge
        logger.info(
            "Page %s: %d blocks exceeds batch size %d – splitting into batches.",
            prepared_page.page_id,
            len(blocks),
            batch_size,
        )
        merged = LLMPageExtractionOutput(page_id=prepared_page.page_id)
        for batch_start in range(0, len(blocks), batch_size):
            batch_blocks = blocks[batch_start : batch_start + batch_size]
            batch_page = prepared_page.model_copy(update={"blocks": batch_blocks})
            batch_result = self._extract_batch(
                document_meta, batch_page, batch_blocks, entity_memory or [], image_path
            )
            merged = self._merge_outputs(merged, batch_result)

        logger.info(
            "Page %s (batched): %d mentions, %d claims total.",
            prepared_page.page_id,
            len(merged.mentions),
            len(merged.claims),
        )
        return merged

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _extract_batch(
        self,
        document_meta: DocumentMetadata,
        prepared_page: PreparedPage,
        blocks: list[PreparedTextBlock],
        entity_memory: list[dict[str, Any]],
        image_path: Path | None,
    ) -> LLMPageExtractionOutput:
        page_for_batch = prepared_page.model_copy(update={"blocks": blocks})
        messages = build_page_extraction_messages(
            document_meta=document_meta,
            prepared_page=page_for_batch,
            entity_memory=entity_memory,
        )

        # Add image if requested and available
        if image_path and self._cfg.vision_model:
            messages = self._client.build_vision_messages(
                system_prompt=messages[0]["content"],
                user_text=messages[1]["content"],
                image_path=image_path,
            )

        logger.info(
            "Extracting entities from page %s (%d blocks).",
            prepared_page.page_id,
            len(blocks),
        )

        thinking = getattr(self._cfg, "thinking_budget_tokens", None)
        max_tokens = getattr(self._cfg, "max_tokens_per_request", 4096)

        raw: dict = self._client.chat_json(
            messages=messages,
            max_tokens=max_tokens,
            temperature=0.0,
            thinking_budget=thinking,
        )

        result = LLMPageExtractionOutput.from_dict(raw)

        # Ensure page_id is set even if the model omitted it
        if not result.page_id:
            result = result.model_copy(update={"page_id": prepared_page.page_id})

        logger.info(
            "Page %s: %d mentions, %d claims extracted.",
            result.page_id,
            len(result.mentions),
            len(result.claims),
        )

        return result

    @staticmethod
    def _merge_outputs(
        base: LLMPageExtractionOutput,
        addition: LLMPageExtractionOutput,
    ) -> LLMPageExtractionOutput:
        """Merge *addition* into *base* in-place (returns new object)."""
        summaries = [s for s in [base.page_summary, addition.page_summary] if s]
        merged_summary = " ".join(summaries) if summaries else None

        return LLMPageExtractionOutput(
            page_id=base.page_id or addition.page_id,
            mentions=list(base.mentions) + list(addition.mentions),
            claims=list(base.claims) + list(addition.claims),
            page_summary=merged_summary,
            uncertainties=list(base.uncertainties) + list(addition.uncertainties),
        )
