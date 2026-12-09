"""Serper web/news search client and safe official-page text extractor."""

from __future__ import annotations

import asyncio
import ipaddress
import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

SERPER_SEARCH_URL = "https://google.serper.dev/search"
SERPER_NEWS_URL = "https://google.serper.dev/news"

BLOCKED_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
SKIP_FETCH_DOMAINS = {
    "linkedin.com",
    "facebook.com",
    "instagram.com",
    "twitter.com",
    "x.com",
    "youtube.com",
    "glassdoor.com",
    "glassdoor.co.in",
    "ambitionbox.com",
    "crunchbase.com",
    "zoominfo.com",
    "rocketreach.co",
}


@dataclass
class RawSearchHit:
    """Single retrieved search result or scraped page excerpt."""

    title: str
    url: str
    snippet: str
    source_type: str = "web"  # "web" | "news" | "page"
    date: str | None = None
    page_excerpt: str = ""
    extracted_contacts: list[str] = field(default_factory=list)


def extract_domain(url: str) -> str:
    """Return normalized hostname without leading 'www.'."""
    try:
        host = urlparse(url).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    except Exception:
        return ""


def is_safe_public_url(url: str) -> bool:
    """Reject non-HTTP(S) URLs and private/loopback IP addresses to avoid SSRF."""
    try:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return False
        host = (parsed.hostname or "").lower()
        if not host or host in BLOCKED_HOSTS or host.endswith(".local"):
            return False
        try:
            ip = ipaddress.ip_address(host)
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                return False
        except ValueError:
            pass
        return True
    except Exception:
        return False


async def serper_search(
    client: httpx.AsyncClient,
    api_key: str,
    query: str,
    *,
    num: int = 6,
    is_news: bool = False,
) -> list[RawSearchHit]:
    """Run a single Serper web or news search and normalize results."""
    endpoint = SERPER_NEWS_URL if is_news else SERPER_SEARCH_URL
    headers = {"X-API-KEY": api_key, "Content-Type": "application/json"}
    payload = {"q": query, "num": num}

    response = await client.post(endpoint, headers=headers, json=payload, timeout=15.0)
    if response.status_code in (401, 403):
        raise ValueError("Serper API authentication failed. Check SERPER_API_KEY.")
    response.raise_for_status()
    data = response.json()

    hits: list[RawSearchHit] = []

    if not is_news:
        kg = data.get("knowledgeGraph") or {}
        kg_url = kg.get("descriptionLink") or kg.get("website")
        if kg and kg_url and is_safe_public_url(kg_url):
            attrs = kg.get("attributes") or {}
            attr_text = "; ".join(f"{k}: {v}" for k, v in attrs.items() if v)
            desc = kg.get("description") or ""
            combined = " | ".join(part for part in [desc, attr_text] if part)
            if combined:
                hits.append(
                    RawSearchHit(
                        title=f"{kg.get('title', 'Company')} — Knowledge Panel",
                        url=kg_url,
                        snippet=combined,
                        source_type="web",
                    )
                )

        for item in data.get("organic", []):
            link = item.get("link", "").strip()
            if not link or not is_safe_public_url(link):
                continue
            hits.append(
                RawSearchHit(
                    title=(item.get("title") or link).strip(),
                    url=link,
                    snippet=(item.get("snippet") or "").strip(),
                    source_type="web",
                    date=item.get("date"),
                )
            )
    else:
        for item in data.get("news", []):
            link = item.get("link", "").strip()
            if not link or not is_safe_public_url(link):
                continue
            hits.append(
                RawSearchHit(
                    title=(item.get("title") or link).strip(),
                    url=link,
                    snippet=(item.get("snippet") or "").strip(),
                    source_type="news",
                    date=item.get("date"),
                )
            )

    return hits


def _extract_clean_text_and_contacts(html: str) -> tuple[str, list[str]]:
    """Extract readable body text plus public mailto/tel/LinkedIn links from HTML."""
    soup = BeautifulSoup(html, "html.parser")

    contacts: list[str] = []
    seen_contacts: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        href = str(anchor["href"]).strip()
        lower = href.lower()
        if lower.startswith("mailto:") or lower.startswith("tel:"):
            cleaned = href.split("?")[0]
            if cleaned not in seen_contacts:
                seen_contacts.add(cleaned)
                contacts.append(cleaned)
        elif "linkedin.com/company/" in lower or "linkedin.com/in/" in lower:
            cleaned = href.split("?")[0]
            if cleaned not in seen_contacts:
                seen_contacts.add(cleaned)
                contacts.append(cleaned)

    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()

    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    return text[:2500], contacts[:12]


async def fetch_page_details(
    client: httpx.AsyncClient,
    hit: RawSearchHit,
) -> RawSearchHit:
    """Fetch a public webpage and attach a short excerpt and discovered contact links."""
    domain = extract_domain(hit.url)
    if not is_safe_public_url(hit.url) or any(
        domain == d or domain.endswith("." + d) for d in SKIP_FETCH_DOMAINS
    ):
        return hit

    try:
        resp = await client.get(
            hit.url,
            timeout=6.5,
            follow_redirects=True,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                )
            },
        )
        content_type = resp.headers.get("content-type", "").lower()
        if resp.status_code == 200 and "text/html" in content_type:
            excerpt, contacts = _extract_clean_text_and_contacts(resp.text)
            if excerpt:
                hit.page_excerpt = excerpt
                hit.extracted_contacts = contacts
                hit.source_type = "page" if hit.source_type == "web" else hit.source_type
    except Exception:
        # Page scraping is best-effort enrichment; search snippets remain intact.
        return hit

    return hit


def pick_pages_to_fetch(hits: list[RawSearchHit], max_pages: int = 4) -> list[RawSearchHit]:
    """Select the highest-value non-social URLs (official site / about / contact / leadership)."""
    candidates: list[tuple[int, RawSearchHit]] = []
    seen_urls: set[str] = set()

    for hit in hits:
        if hit.url in seen_urls or hit.source_type == "news":
            continue
        domain = extract_domain(hit.url)
        if any(domain == d or domain.endswith("." + d) for d in SKIP_FETCH_DOMAINS):
            continue
        seen_urls.add(hit.url)

        score = 0
        url_lower = hit.url.lower()
        title_lower = hit.title.lower()
        if any(k in url_lower for k in ("contact", "about", "team", "leadership", "company")):
            score += 3
        if any(k in title_lower for k in ("about", "contact", "leadership", "official", "team")):
            score += 2
        if urlparse(hit.url).path in ("", "/"):
            score += 2
        candidates.append((score, hit))

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [hit for _, hit in candidates[:max_pages]]


async def gather_company_research(
    company_name: str,
    serper_api_key: str,
    meeting_context: str | None = None,
    on_progress=None,
) -> tuple[list[RawSearchHit], list[str]]:
    """Execute targeted Serper searches and enrich top official pages."""
    queries = [
        f'"{company_name}" company overview size employees headquarters locations',
        f'"{company_name}" founders CEO leadership executives decision makers',
        f'"{company_name}" official website contact email phone address',
        f'"{company_name}" news',
    ]
    if meeting_context:
        queries.append(f'"{company_name}" {meeting_context[:80]}')

    if on_progress:
        await on_progress("planning", f"Planned {len(queries)} targeted search queries for {company_name}.")

    async with httpx.AsyncClient() as client:
        if on_progress:
            await on_progress("searching", "Searching web & recent news via Serper...")

        tasks = [
            serper_search(client, serper_api_key, queries[0], num=6, is_news=False),
            serper_search(client, serper_api_key, queries[1], num=6, is_news=False),
            serper_search(client, serper_api_key, queries[2], num=5, is_news=False),
            serper_search(client, serper_api_key, queries[3], num=6, is_news=True),
        ]
        if len(queries) > 4:
            tasks.append(serper_search(client, serper_api_key, queries[4], num=4, is_news=False))

        results_lists = await asyncio.gather(*tasks, return_exceptions=True)

        merged: list[RawSearchHit] = []
        seen_urls: set[str] = set()
        for res in results_lists:
            if isinstance(res, ValueError):
                raise res
            if isinstance(res, Exception):
                continue
            for hit in res:
                normalized = hit.url.rstrip("/")
                if normalized not in seen_urls:
                    seen_urls.add(normalized)
                    merged.append(hit)

        if not merged:
            raise ValueError(f"No public web results found for '{company_name}'.")

        to_fetch = pick_pages_to_fetch(merged, max_pages=4)
        if on_progress:
            await on_progress(
                "reading",
                f"Collected {len(merged)} unique sources. Reading {len(to_fetch)} official pages for verified details...",
            )

        if to_fetch:
            await asyncio.gather(*(fetch_page_details(client, hit) for hit in to_fetch))

    return merged, queries
