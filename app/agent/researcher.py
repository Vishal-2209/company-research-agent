"""The research pipeline.

    search -> read pages -> number sources -> ask the LLM -> verify -> brief

The LLM call is in ``app/llm.py`` and the citation check is in
``app/agent/verifier.py``.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.agent.search import RawSearchHit, extract_domain, gather_company_research
from app.agent.verifier import referenced_source_ids, sanitize
from app.config import RuntimeConfig
from app.llm import ask_llm
from app.models import CompanyBrief, SourceItem


def build_source_index(
    hits: list[RawSearchHit], max_sources: int = 16
) -> tuple[list[SourceItem], str]:
    """Number the search hits [1], [2], ... and build the evidence text for the LLM."""
    sources: list[SourceItem] = []
    blocks: list[str] = []

    for index, hit in enumerate(hits[:max_sources], start=1):
        sources.append(
            SourceItem(
                id=index,
                title=hit.title,
                url=hit.url,
                snippet=hit.snippet,
                domain=extract_domain(hit.url),
                source_type=hit.source_type,
            )
        )
        lines = [
            f"[{index}] Title: {hit.title}",
            f"URL: {hit.url}",
            f"Type: {hit.source_type}" + (f" | Date: {hit.date}" if hit.date else ""),
        ]
        if hit.snippet:
            lines.append(f"Snippet: {hit.snippet}")
        if hit.extracted_contacts:
            lines.append(f"Contact links: {', '.join(hit.extracted_contacts)}")
        if hit.page_excerpt:
            lines.append(f"Page excerpt: {hit.page_excerpt[:1400]}")
        blocks.append("\n".join(lines))

    return sources, "\n\n---\n\n".join(blocks)


async def run_company_research(
    company_name: str,
    config: RuntimeConfig,
    meeting_context: str | None = None,
    on_progress=None,
) -> CompanyBrief:
    """Run the full pipeline and return a verified ``CompanyBrief``."""
    if not config.serper_api_key:
        raise ValueError("Missing SERPER_API_KEY. Set it in .env or Settings.")
    if not config.llm_api_key:
        raise ValueError("Missing LLM API key (OPENROUTER_API_KEY / OPENAI_API_KEY).")

    # 1. Search + read official pages.
    hits, queries = await gather_company_research(
        company_name=company_name,
        serper_api_key=config.serper_api_key,
        meeting_context=meeting_context,
        on_progress=on_progress,
    )

    # 2. Number the evidence so the model can cite it.
    sources, evidence_text = build_source_index(hits)

    # 3. Ask the LLM for a structured brief (Pydantic-validated).
    if on_progress:
        await on_progress(
            "synthesizing", f"Synthesizing grounded brief with {config.llm_model}..."
        )
    raw = await ask_llm(config, company_name, meeting_context, evidence_text)

    # 4. Drop any citation that does not map to a real retrieved source.
    if on_progress:
        await on_progress("verifying", "Verifying citations against retrieved sources...")
    dropped: list[str] = []
    clean = sanitize(raw, sources, dropped)

    # 5. Build the final object; content fields come straight from RawBrief.
    return CompanyBrief(
        **clean.model_dump(),
        company_name=company_name.strip(),
        generated_at=datetime.now(timezone.utc).isoformat(),
        meeting_context=meeting_context.strip() if meeting_context else None,
        sources=sources,
        metadata={
            "queries_run": queries,
            "sources_collected": len(sources),
            "pages_fetched": sum(1 for hit in hits if hit.page_excerpt),
            "model_used": config.llm_model,
            "verified_citations_count": referenced_source_ids(clean),
            "dropped_unverified_urls": dropped,
        },
    )
