"""Company Research Agent orchestrator, LLM synthesizer, and citation verifier."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from app.agent.search import RawSearchHit, extract_domain, gather_company_research
from app.config import RuntimeConfig
from app.models import (
    CitedFact,
    CompanyBrief,
    ContactDetail,
    DecisionMaker,
    NewsItem,
    SourceItem,
    TalkingPoint,
)

SYSTEM_PROMPT = """You are a rigorous Company Research Agent preparing a concise, accurate one-page executive brief for a first business meeting.

STRICT GROUNDING RULES:
1. Use ONLY the numbered evidence sources provided below ([1], [2], ...). Never invent facts, employee counts, locations, news, executives, emails, phone numbers, or URLs.
2. Every factual field MUST cite valid integer `source_ids` from the provided evidence list.
3. If a detail (e.g., exact headcount, phone number, email, or recent news) is not present in the evidence, explicitly state "Not publicly listed in retrieved sources" rather than guessing.
4. For `decision_makers`, include only publicly listed founders, executives, or leadership team members found in the sources.
5. For `talking_points`, write exactly 3 practical, specific first-meeting talking points grounded in the company's actual business, scale, locations, and recent news (and tailored to `meeting_context` if provided).
6. Return ONLY a valid JSON object matching the exact schema below—no markdown fences or extra commentary.

JSON SCHEMA:
{
  "overview": {
    "text": "2-4 sentence summary of what the company does, products/services, and business model.",
    "source_ids": [1, 2]
  },
  "size": {
    "text": "Company size, employee range, funding/revenue scale, or founding year if found.",
    "source_ids": [1]
  },
  "locations": [
    {
      "text": "Headquarters or office location detail.",
      "source_ids": [1]
    }
  ],
  "recent_news": [
    {
      "title": "Headline",
      "date": "Date string or null",
      "summary": "1-2 sentence factual summary.",
      "source_id": 4
    }
  ],
  "decision_makers": [
    {
      "name": "Full Name",
      "role": "Title / Role",
      "notes": "Brief context or null",
      "source_id": 2
    }
  ],
  "contact_details": [
    {
      "label": "Website | Email | Phone | Headquarters | LinkedIn",
      "value": "Exact public value",
      "source_id": 3
    }
  ],
  "talking_points": [
    {
      "title": "Short headline for talking point",
      "rationale": "2-3 sentence talking point connecting a researched fact/news item to a first-meeting conversation.",
      "source_ids": [1, 4]
    }
  ]
}
"""


def _build_source_index(hits: list[RawSearchHit], max_sources: int = 16) -> tuple[list[SourceItem], str]:
    """Convert raw search hits into numbered SourceItem records and an LLM evidence prompt."""
    selected = hits[:max_sources]
    sources: list[SourceItem] = []
    evidence_blocks: list[str] = []

    for idx, hit in enumerate(selected, start=1):
        sources.append(
            SourceItem(
                id=idx,
                title=hit.title,
                url=hit.url,
                snippet=hit.snippet,
                domain=extract_domain(hit.url),
                source_type=hit.source_type,
            )
        )
        lines = [
            f"[{idx}] Title: {hit.title}",
            f"URL: {hit.url}",
            f"Type: {hit.source_type}" + (f" | Date: {hit.date}" if hit.date else ""),
        ]
        if hit.snippet:
            lines.append(f"Snippet: {hit.snippet}")
        if hit.extracted_contacts:
            lines.append(f"Extracted Contact Links: {', '.join(hit.extracted_contacts)}")
        if hit.page_excerpt:
            lines.append(f"Page Excerpt: {hit.page_excerpt[:1400]}")
        evidence_blocks.append("\n".join(lines))

    return sources, "\n\n---\n\n".join(evidence_blocks)


def _extract_json_object(raw_text: str | None) -> dict[str, Any]:
    """Parse JSON from an LLM response, stripping markdown code fences if present."""
    if not raw_text or not isinstance(raw_text, str) or not raw_text.strip():
        raise ValueError("LLM returned empty content.")
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
        if not match:
            raise ValueError("LLM did not return valid JSON.")
        return json.loads(match.group(0))


async def _call_llm(
    config: RuntimeConfig,
    company_name: str,
    meeting_context: str | None,
    evidence_text: str,
) -> dict[str, Any]:
    """Call OpenRouter / OpenAI-compatible chat completions endpoint with retry on empty output."""
    user_prompt = (
        f"Target Company: {company_name}\n"
        f"First-Meeting Context: {meeting_context or 'General B2B discovery / partnership introduction'}\n\n"
        f"VERIFIED WEB EVIDENCE:\n{evidence_text}"
    )

    headers = {
        "Authorization": f"Bearer {config.llm_api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://fuelon-assignment.va7.dev",
        "X-Title": "Company Research Agent",
    }
    base_payload: dict[str, Any] = {
        "model": config.llm_model,
        "temperature": 0.15,
        "max_tokens": 4000,
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "response_format": {"type": "json_object"},
    }

    endpoint = f"{config.llm_base_url}/chat/completions"
    last_error: Exception | None = None

    async with httpx.AsyncClient() as client:
        for attempt in range(3):
            payload = dict(base_payload)
            if attempt >= 1:
                payload.pop("response_format", None)

            try:
                resp = await asyncio.wait_for(
                    client.post(endpoint, headers=headers, json=payload, timeout=55.0),
                    timeout=55.0,
                )
                if resp.status_code == 400 and "response_format" in resp.text.lower():
                    payload.pop("response_format", None)
                    base_payload.pop("response_format", None)
                    resp = await asyncio.wait_for(
                        client.post(endpoint, headers=headers, json=payload, timeout=55.0),
                        timeout=55.0,
                    )
            except (httpx.TimeoutException, asyncio.TimeoutError) as exc:
                last_error = ValueError(f"LLM request timed out: {exc}")
                continue

            if resp.status_code in (401, 403):
                raise ValueError("LLM API authentication failed. Check OPENROUTER_API_KEY / LLM API key.")
            if resp.status_code >= 400:
                last_error = ValueError(f"LLM API error ({resp.status_code}): {resp.text[:300]}")
                continue

            body = resp.json()
            if "error" in body:
                err_msg = body["error"].get("message") if isinstance(body["error"], dict) else str(body["error"])
                last_error = ValueError(f"LLM provider error: {err_msg}")
                continue

            choices = body.get("choices") or []
            if not choices:
                last_error = ValueError("LLM returned no choices.")
                continue

            message = choices[0].get("message") or {}
            content = message.get("content")
            try:
                return _extract_json_object(content)
            except ValueError as exc:
                last_error = exc
                continue

    raise last_error or ValueError("LLM failed to return a valid JSON brief.")


def _filter_source_ids(
    raw_ids: Any,
    source_map: dict[int, SourceItem],
    dropped_log: list[str],
) -> list[int]:
    """Keep only integer source IDs that exist in the verified source map."""
    if not isinstance(raw_ids, list):
        raw_ids = [raw_ids] if raw_ids is not None else []
    valid: list[int] = []
    for item in raw_ids:
        try:
            sid = int(item)
        except (TypeError, ValueError):
            dropped_log.append(f"non-integer-id:{item}")
            continue
        if sid in source_map and sid not in valid:
            valid.append(sid)
        elif sid not in source_map:
            dropped_log.append(f"invalid-source-id:{sid}")
    return valid


def _resolve_single_source(
    raw_id: Any,
    raw_url: Any,
    source_map: dict[int, SourceItem],
    dropped_log: list[str],
) -> tuple[int | None, str]:
    """Resolve a single source_id against verified sources; never trust unverified LLM URLs."""
    if raw_id is not None:
        try:
            sid = int(raw_id)
            if sid in source_map:
                return sid, source_map[sid].url
            dropped_log.append(f"invalid-source-id:{sid}")
        except (TypeError, ValueError):
            dropped_log.append(f"non-integer-id:{raw_id}")

    if isinstance(raw_url, str) and raw_url.strip():
        for sid, src in source_map.items():
            if src.url.rstrip("/") == raw_url.strip().rstrip("/"):
                return sid, src.url
        dropped_log.append(f"unverified-url:{raw_url.strip()}")

    return None, ""


def verify_and_build_brief(
    company_name: str,
    meeting_context: str | None,
    raw_json: dict[str, Any],
    sources: list[SourceItem],
    queries_run: list[str],
    pages_fetched: int,
    model_used: str,
) -> CompanyBrief:
    """Validate LLM JSON against Pydantic schemas and enforce source URL grounding."""
    source_map = {src.id: src for src in sources}
    dropped_log: list[str] = []

    ov = raw_json.get("overview") or {}
    overview = CitedFact(
        text=str(ov.get("text") or "Not publicly listed in retrieved sources."),
        source_ids=_filter_source_ids(ov.get("source_ids"), source_map, dropped_log),
    )

    sz = raw_json.get("size") or {}
    size = CitedFact(
        text=str(sz.get("text") or "Not publicly listed in retrieved sources."),
        source_ids=_filter_source_ids(sz.get("source_ids"), source_map, dropped_log),
    )

    locations: list[CitedFact] = []
    for loc in raw_json.get("locations") or []:
        if isinstance(loc, dict) and loc.get("text"):
            locations.append(
                CitedFact(
                    text=str(loc["text"]),
                    source_ids=_filter_source_ids(loc.get("source_ids"), source_map, dropped_log),
                )
            )
    if not locations:
        locations = [CitedFact(text="Not publicly listed in retrieved sources.", source_ids=[])]

    recent_news: list[NewsItem] = []
    for item in raw_json.get("recent_news") or []:
        if not isinstance(item, dict) or not item.get("title"):
            continue
        sid, url = _resolve_single_source(
            item.get("source_id"), item.get("url"), source_map, dropped_log
        )
        recent_news.append(
            NewsItem(
                title=str(item["title"]),
                date=str(item["date"]) if item.get("date") else None,
                summary=str(item.get("summary") or ""),
                source_id=sid,
                url=url,
            )
        )

    decision_makers: list[DecisionMaker] = []
    for person in raw_json.get("decision_makers") or []:
        if not isinstance(person, dict) or not person.get("name"):
            continue
        sid, url = _resolve_single_source(
            person.get("source_id"), person.get("url"), source_map, dropped_log
        )
        decision_makers.append(
            DecisionMaker(
                name=str(person["name"]),
                role=str(person.get("role") or "Leadership"),
                notes=str(person["notes"]) if person.get("notes") else None,
                source_id=sid,
                url=url or None,
            )
        )

    contact_details: list[ContactDetail] = []
    for contact in raw_json.get("contact_details") or []:
        if not isinstance(contact, dict) or not contact.get("value"):
            continue
        sid, url = _resolve_single_source(
            contact.get("source_id"), contact.get("url"), source_map, dropped_log
        )
        contact_details.append(
            ContactDetail(
                label=str(contact.get("label") or "Contact"),
                value=str(contact["value"]),
                source_id=sid,
                url=url or None,
            )
        )

    talking_points: list[TalkingPoint] = []
    for tp in (raw_json.get("talking_points") or [])[:3]:
        if not isinstance(tp, dict) or not tp.get("title"):
            continue
        talking_points.append(
            TalkingPoint(
                title=str(tp["title"]),
                rationale=str(tp.get("rationale") or ""),
                source_ids=_filter_source_ids(tp.get("source_ids"), source_map, dropped_log),
            )
        )

    referenced_ids: set[int] = set(overview.source_ids + size.source_ids)
    for loc in locations:
        referenced_ids.update(loc.source_ids)
    for n in recent_news:
        if n.source_id:
            referenced_ids.add(n.source_id)
    for d in decision_makers:
        if d.source_id:
            referenced_ids.add(d.source_id)
    for c in contact_details:
        if c.source_id:
            referenced_ids.add(c.source_id)
    for tp in talking_points:
        referenced_ids.update(tp.source_ids)

    return CompanyBrief(
        company_name=company_name.strip(),
        generated_at=datetime.now(timezone.utc).isoformat(),
        meeting_context=meeting_context.strip() if meeting_context else None,
        overview=overview,
        size=size,
        locations=locations,
        recent_news=recent_news,
        decision_makers=decision_makers,
        contact_details=contact_details,
        talking_points=talking_points,
        sources=sources,
        metadata={
            "queries_run": queries_run,
            "sources_collected": len(sources),
            "pages_fetched": pages_fetched,
            "model_used": model_used,
            "verified_citations_count": len(referenced_ids),
            "dropped_unverified_urls": dropped_log,
        },
    )


async def run_company_research(
    company_name: str,
    config: RuntimeConfig,
    meeting_context: str | None = None,
    on_progress=None,
) -> CompanyBrief:
    """Execute the end-to-end Company Research Agent workflow."""
    if not config.serper_api_key:
        raise ValueError("Missing SERPER_API_KEY. Set it in .env or Settings.")
    if not config.llm_api_key:
        raise ValueError("Missing LLM API key (OPENROUTER_API_KEY / OPENAI_API_KEY). Set it in .env or Settings.")

    hits, queries = await gather_company_research(
        company_name=company_name,
        serper_api_key=config.serper_api_key,
        meeting_context=meeting_context,
        on_progress=on_progress,
    )

    pages_fetched = sum(1 for h in hits if h.page_excerpt)
    sources, evidence_text = _build_source_index(hits)

    if on_progress:
        await on_progress(
            "synthesizing",
            f"Synthesizing grounded one-page brief with {config.llm_model}...",
        )

    raw_json = await _call_llm(
        config=config,
        company_name=company_name,
        meeting_context=meeting_context,
        evidence_text=evidence_text,
    )

    if on_progress:
        await on_progress("verifying", "Verifying every fact citation against retrieved URLs...")

    return verify_and_build_brief(
        company_name=company_name,
        meeting_context=meeting_context,
        raw_json=raw_json,
        sources=sources,
        queries_run=queries,
        pages_fetched=pages_fetched,
        model_used=config.llm_model,
    )
