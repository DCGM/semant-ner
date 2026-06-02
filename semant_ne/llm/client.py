"""LLM client wrapper for semant-ne.

Wraps an OpenAI-compatible endpoint (e.g. vLLM, Ollama).

Features
--------
- Automatic retries with exponential back-off via ``tenacity``.
- Optional thinking / reasoning mode (passed as ``extra_body``).
- Extracts JSON from model replies that wrap it in Markdown fences.
- Both text-only and vision (multimodal) calls.
- Strict timeout enforcement per request.
"""

from __future__ import annotations

import json
import logging
import re
from base64 import b64encode
from pathlib import Path
from typing import Any

import httpx
from mypy import messages
from openai import OpenAI, APIError, APITimeoutError
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
    before_sleep_log,
)

from semant_ne.config import LLMConfig

logger = logging.getLogger(__name__)

# Regex to extract the first JSON object/array from a markdown-fenced reply.
_JSON_FENCE_RE = re.compile(
    r"```(?:json)?\s*([\[{].*?)```",
    re.DOTALL | re.IGNORECASE,
)
# Fallback: first JSON object/array anywhere in the text.
_JSON_BARE_RE = re.compile(r"([\[{].*)", re.DOTALL)


def extract_json_from_reply(text: str) -> Any:
    """Extract the first JSON value from *text*.

    Handles:
    - Pure JSON responses.
    - Markdown-fenced ```json … ``` blocks.
    - JSON embedded anywhere in the text.

    Returns the parsed Python object.

    Raises
    ------
    ValueError
        When no valid JSON can be found.
    """
    text = text.strip()

    # 1. Try direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # 2. Try markdown fence
    m = _JSON_FENCE_RE.search(text)
    if m:
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            pass

    # 3. Try greedy extraction from first { or [
    m2 = _JSON_BARE_RE.search(text)
    if m2:
        candidate = m2.group(1)
        # Walk backwards, trying progressively shorter slices until valid
        for end in range(len(candidate), 0, -1):
            try:
                return json.loads(candidate[:end])
            except json.JSONDecodeError:
                continue

    raise ValueError(f"No JSON found in LLM reply: {text[:200]!r}")


def _image_to_data_url(image_path: Path) -> str:
    """Encode a local image file as a data URL suitable for the vision API."""
    ext = image_path.suffix.lower().lstrip(".")
    mime = {
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "png": "image/png",
        "tif": "image/tiff",
        "tiff": "image/tiff",
    }.get(ext, "image/jpeg")
    data = b64encode(image_path.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{data}"


class LLMClient:
    """Thread-safe, retry-capable client for an OpenAI-compatible LLM endpoint.

    Parameters
    ----------
    cfg:
        LLM configuration block; taken from the root ``Config``.
    """

    def __init__(self, cfg: LLMConfig) -> None:
        self._cfg = cfg
        self._client = OpenAI(
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            timeout=httpx.Timeout(cfg.timeout, connect=10.0),
            max_retries=0,  # Retries handled by tenacity below
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def chat(
        self,
        messages: list[dict],
        *,
        max_tokens: int = 4096,
        temperature: float = 0.0,
        thinking_budget: int | None = None,
    ) -> str:
        """Send *messages* to the LLM and return the text reply.

        Parameters
        ----------
        messages:
            OpenAI-format message list.
        max_tokens:
            Maximum completion tokens.
        temperature:
            Sampling temperature (0.0 = greedy / most deterministic).
        thinking_budget:
            If set and > 0, enable thinking/reasoning mode with this token budget.

        Returns
        -------
        str
            The raw text content of the assistant response.
        """
        return self._chat_with_retry(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            thinking_budget=thinking_budget,
        )

    def chat_json(
        self,
        messages: list[dict],
        *,
        max_tokens: int = 4096,
        temperature: float = 0.0,
        thinking_budget: int | None = None,
    ) -> Any:
        """Like :meth:`chat`, but parse and return the JSON from the reply."""
        raw = self.chat(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
            thinking_budget=thinking_budget,
        )
        return extract_json_from_reply(raw)

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    @retry(
        retry=retry_if_exception_type((APIError, APITimeoutError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
        before_sleep=before_sleep_log(logger, logging.WARNING),
        reraise=True,
    )
    def _chat_with_retry(
        self,
        messages: list[dict],
        max_tokens: int,
        temperature: float,
        thinking_budget: int | None,
    ) -> str:
        extra_body: dict = {}
        if thinking_budget and thinking_budget > 0:
            extra_body["thinking"] = {
                "type": "enabled",
                "budget_tokens": thinking_budget,
            }

        logger.debug(
            "LLM call: model=%s  messages=%d  max_tokens=%d  thinking=%s",
            self._cfg.text_model,
            len(messages),
            max_tokens,
            thinking_budget,
        )

        print(f"LLM call: model={self._cfg.text_model}  messages={len(messages)}  max_tokens={max_tokens}  thinking={thinking_budget}")
        for i, msg in enumerate(messages):
            content_desc = (
                f"{len(msg['content'])} chars"
                if isinstance(msg["content"], str)
                else f"{len(msg['content'])} parts"
            )
            print(f"  Message {i}: role={msg['role']}  content={content_desc}")
            print(msg['content'])

            
        # print the whole message content for debugging (caution: can be very verbose!)
        

        response = self._client.chat.completions.create(
            model=self._cfg.text_model,
            messages=messages,  # type: ignore[arg-type]
            max_tokens=max_tokens,
            temperature=temperature,
            **({"extra_body": extra_body} if extra_body else {}),
            timeout=240,  # Enforce a hard timeout per request (overrides client default if set)
        )

        print(f"LLM response received: {response}")
        print(f"Full response object: {response.json()}")
        print(f"Response choices: {response.choices}")


        choice = response.choices[0]
        # vLLM with --reasoning-parser separates thinking into `reasoning_content`;
        # the actual JSON answer is in `content`.  Fall back gracefully when the
        # field is missing (older vLLM versions / non-reasoning models).
        content = choice.message.content or ""
        reasoning = getattr(choice.message, "reasoning_content", None)
        if reasoning:
            logger.debug("LLM thinking/reasoning block present (%d chars).", len(reasoning))

        if choice.finish_reason == "length":
            logger.warning(
                "LLM reply was truncated (finish_reason=length). Consider increasing max_tokens."
            )

        return content

    def build_vision_messages(
        self,
        system_prompt: str,
        user_text: str,
        image_path: Path | None,
    ) -> list[dict]:
        """Build a message list suitable for a vision-capable model.

        If *image_path* is None or vision is not configured, falls back to
        a text-only message.
        """
        if image_path is None or not self._cfg.vision_model:
            return [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text},
            ]

        image_url = _image_to_data_url(image_path)
        return [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    {"type": "image_url", "image_url": {"url": image_url}},
                ],
            },
        ]
