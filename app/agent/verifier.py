"""Drops citations that do not point to a retrieved source.

Walks the brief and removes any source id or URL that was not collected during
research. New fields are handled automatically.
"""

from __future__ import annotations

from typing import Any

from app.models import RawBrief, SourceItem


def sanitize(raw: RawBrief, sources: list[SourceItem], dropped: list[str]) -> RawBrief:
    """Return a copy of ``raw`` with every invalid source_id/url removed.

    ``dropped`` is filled with a human-readable log, e.g. ``unknown-id:99`` or
    ``unverified-url:https://fake.example``, so the UI can show what was caught.
    """
    by_id = {source.id: source for source in sources}
    url_to_id = {source.url.rstrip("/"): source.id for source in sources}
    data = raw.model_dump()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            if "source_ids" in node:
                node["source_ids"] = _clean_ids(node["source_ids"], by_id, dropped)
            if "source_id" in node:
                node["source_id"], url = _clean_single(
                    node.get("source_id"), node.get("url"), by_id, url_to_id, dropped
                )
                if "url" in node:
                    node["url"] = url
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return RawBrief.model_validate(data)


def _clean_ids(raw_ids: Any, by_id: dict[int, SourceItem], dropped: list[str]) -> list[int]:
    """Keep only integer IDs that exist in the retrieved sources."""
    if not isinstance(raw_ids, list):
        raw_ids = [raw_ids] if raw_ids is not None else []

    kept: list[int] = []
    for item in raw_ids:
        try:
            source_id = int(item)
        except (TypeError, ValueError):
            dropped.append(f"bad-id:{item}")
            continue
        if source_id in by_id:
            if source_id not in kept:
                kept.append(source_id)
        else:
            dropped.append(f"unknown-id:{source_id}")
    return kept


def _clean_single(
    raw_id: Any,
    raw_url: Any,
    by_id: dict[int, SourceItem],
    url_to_id: dict[str, int],
    dropped: list[str],
) -> tuple[int | None, str]:
    """Resolve one source_id/url pair. Never trust a URL the model typed."""
    try:
        source_id = int(raw_id) if raw_id is not None else None
    except (TypeError, ValueError):
        source_id = None

    if source_id is not None:
        if source_id in by_id:
            return source_id, by_id[source_id].url
        dropped.append(f"unknown-id:{source_id}")

    if isinstance(raw_url, str) and raw_url.strip():
        match = url_to_id.get(raw_url.strip().rstrip("/"))
        if match is not None:
            return match, by_id[match].url
        dropped.append(f"unverified-url:{raw_url.strip()[:120]}")

    return None, ""


def referenced_source_ids(brief: RawBrief) -> int:
    """Count how many distinct sources are actually cited in the brief."""
    found: set[int] = set()

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for value in node.get("source_ids") or []:
                found.add(value)
            if node.get("source_id"):
                found.add(node["source_id"])
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(brief.model_dump())
    return len(found)
