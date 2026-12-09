"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class RuntimeConfig:
    """Resolved API configuration for a single research request."""

    serper_api_key: str
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    google_sheets_webhook_url: str


def get_runtime_config(
    serper_api_key: str | None = None,
    llm_api_key: str | None = None,
    llm_base_url: str | None = None,
    llm_model: str | None = None,
    google_sheets_webhook_url: str | None = None,
) -> RuntimeConfig:
    """Resolve runtime credentials from request overrides first, then environment variables."""
    resolved_serper = (serper_api_key or os.getenv("SERPER_API_KEY", "")).strip()
    resolved_llm_key = (
        llm_api_key
        or os.getenv("OPENROUTER_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or ""
    ).strip()
    resolved_base_url = (
        llm_base_url
        or os.getenv("OPENAI_BASE_URL")
        or "https://openrouter.ai/api/v1"
    ).strip().rstrip("/")
    resolved_model = (
        llm_model
        or os.getenv("LLM_MODEL")
        or "google/gemini-2.5-flash"
    ).strip()
    resolved_webhook = (
        google_sheets_webhook_url
        or os.getenv("GOOGLE_SHEETS_WEBHOOK_URL", "")
    ).strip()

    return RuntimeConfig(
        serper_api_key=resolved_serper,
        llm_api_key=resolved_llm_key,
        llm_base_url=resolved_base_url,
        llm_model=resolved_model,
        google_sheets_webhook_url=resolved_webhook,
    )
