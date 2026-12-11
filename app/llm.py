"""LLM client and the structured-output call.

Uses the OpenAI SDK with a configurable base_url, so OpenAI and OpenRouter
work with the same code.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re

from openai import APIError, APITimeoutError, AsyncOpenAI, BadRequestError
from pydantic import ValidationError

from app.config import RuntimeConfig
from app.models import RawBrief

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a rigorous company research analyst preparing a one-page brief for a first business meeting.

RULES:
1. Use ONLY the numbered evidence sources provided below. Never invent facts, numbers, people, emails, phone numbers, news, or URLs.
2. Every factual field must cite valid `source_ids` from the provided evidence list.
3. If a detail is missing, write "Not publicly listed in retrieved sources." instead of guessing.
4. `decision_makers` must only contain people explicitly listed in the sources.
5. `talking_points` must be exactly 3, specific to this company and the meeting context.
6. Return ONLY a JSON object that matches the schema below. No markdown, no commentary."""


def get_client(config: RuntimeConfig) -> AsyncOpenAI:
    """Create a client for any OpenAI-compatible API (OpenRouter by default)."""
    return AsyncOpenAI(
        api_key=config.llm_api_key,
        base_url=config.llm_base_url,
        timeout=55.0,
        max_retries=0,  # we run our own retry loop below
        default_headers={
            "HTTP-Referer": "https://fuelon-assignment.va7.dev",
            "X-Title": "Company Research Agent",
        },
    )


def _clean_json(text: str) -> str:
    """Strip markdown fences or stray text so Pydantic can parse the JSON."""
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    if text.startswith("{"):
        return text
    match = re.search(r"\{.*\}", text, flags=re.DOTALL)
    if not match:
        raise ValueError("LLM did not return a JSON object.")
    return match.group(0)


async def ask_llm(
    config: RuntimeConfig,
    company_name: str,
    meeting_context: str | None,
    evidence_text: str,
) -> RawBrief:
    """Send the evidence to the model and return a validated ``RawBrief``.

    Three attempts, from strictest to most permissive, because providers do not
    all support the same ``response_format``:
        1. json_schema  -> the provider enforces our Pydantic schema
        2. json_object  -> widely supported
        3. no format    -> the schema is already in the prompt
    If the JSON fails validation, the error is sent back for a correction.
    """
    client = get_client(config)
    schema = RawBrief.model_json_schema()
    messages = [
        {
            "role": "system",
            "content": f"{SYSTEM_PROMPT}\n\nJSON SCHEMA:\n{json.dumps(schema, indent=2)}",
        },
        {
            "role": "user",
            "content": (
                f"Target Company: {company_name}\n"
                f"First-Meeting Context: {meeting_context or 'General B2B discovery / partnership introduction'}\n\n"
                f"VERIFIED WEB EVIDENCE:\n{evidence_text}"
            ),
        },
    ]

    last_error: Exception | None = None

    for attempt in range(3):
        kwargs: dict = {
            "model": config.llm_model,
            "messages": messages,
            "temperature": 0.15,
            "max_tokens": 6000,
        }
        if attempt == 0:
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "CompanyBrief", "schema": schema, "strict": False},
            }
        elif attempt == 1:
            kwargs["response_format"] = {"type": "json_object"}

        content = ""
        try:
            completion = await client.chat.completions.create(**kwargs)
            content = completion.choices[0].message.content or ""
            return RawBrief.model_validate_json(_clean_json(content))
        except (ValidationError, ValueError) as exc:
            # The model answered, but the JSON was invalid. Show it its mistake.
            last_error = exc
            logger.warning("LLM attempt %d: invalid JSON (%s)", attempt + 1, exc)
            messages = messages + [
                {"role": "assistant", "content": content},
                {"role": "user", "content": f"That JSON was invalid: {exc}. Return corrected JSON only."},
            ]
        except BadRequestError as exc:
            # Usually "this provider does not support that response_format".
            last_error = exc
            logger.warning("LLM attempt %d: request rejected (%s)", attempt + 1, exc)
        except (APITimeoutError, APIError) as exc:
            last_error = exc
            logger.warning("LLM attempt %d failed: %s", attempt + 1, exc)
            await asyncio.sleep(1.0)

    raise ValueError(f"LLM failed after 3 attempts: {last_error}")
