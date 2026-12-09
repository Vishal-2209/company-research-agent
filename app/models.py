"""Pydantic schemas for the Company Research Agent."""

from __future__ import annotations

from typing import Any
from pydantic import BaseModel, Field


class SourceItem(BaseModel):
    """A verified web or news source retrieved during research."""

    id: int
    title: str
    url: str
    snippet: str = ""
    domain: str = ""
    source_type: str = "web"  # "web" | "news" | "page"


class CitedFact(BaseModel):
    """A factual claim paired with verified source IDs."""

    text: str
    source_ids: list[int] = Field(default_factory=list)


class NewsItem(BaseModel):
    """A recent news item about the company."""

    title: str
    date: str | None = None
    summary: str
    source_id: int | None = None
    url: str = ""


class DecisionMaker(BaseModel):
    """A publicly listed executive or decision-maker."""

    name: str
    role: str
    notes: str | None = None
    source_id: int | None = None
    url: str | None = None


class ContactDetail(BaseModel):
    """A publicly listed contact channel (website, email, phone, HQ, LinkedIn)."""

    label: str
    value: str
    source_id: int | None = None
    url: str | None = None


class TalkingPoint(BaseModel):
    """A suggested first-meeting talking point grounded in research."""

    title: str
    rationale: str
    source_ids: list[int] = Field(default_factory=list)


class CompanyBrief(BaseModel):
    """Structured one-page research brief for a company."""

    company_name: str
    generated_at: str
    meeting_context: str | None = None
    overview: CitedFact
    size: CitedFact
    locations: list[CitedFact] = Field(default_factory=list)
    recent_news: list[NewsItem] = Field(default_factory=list)
    decision_makers: list[DecisionMaker] = Field(default_factory=list)
    contact_details: list[ContactDetail] = Field(default_factory=list)
    talking_points: list[TalkingPoint] = Field(default_factory=list)
    sources: list[SourceItem] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ResearchRequest(BaseModel):
    """API request payload for researching a company."""

    company_name: str = Field(..., min_length=1, max_length=200)
    meeting_context: str | None = Field(default=None, max_length=500)
    serper_api_key: str | None = None
    llm_api_key: str | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None


class SheetExportRequest(BaseModel):
    """Request payload for exporting one or more briefs to CSV/Excel."""

    briefs: list[CompanyBrief] = Field(..., min_length=1)


class SheetsWebhookRequest(BaseModel):
    """Request payload for pushing a brief to a Google Sheets Apps Script webhook."""

    brief: CompanyBrief
    webhook_url: str | None = None
