"""All data shapes for the app.

The JSON schema sent to the LLM is generated from ``RawBrief``, so adding a
field here is the only change needed to request and validate it.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class SourceItem(BaseModel):
    """One retrieved web/news source. The ``id`` is what citations point to."""

    id: int
    title: str
    url: str
    snippet: str = ""
    domain: str = ""
    source_type: str = "web"  # "web" | "news" | "page"


class CitedFact(BaseModel):
    """A factual claim plus the IDs of the sources that support it."""

    text: str = Field(description="The factual claim, written as one short sentence.")
    source_ids: list[int] = Field(
        default_factory=list,
        description="IDs from the numbered evidence list that support this fact, e.g. [1, 3].",
    )


class NewsItem(BaseModel):
    """A recent news item about the company."""

    title: str = Field(description="Headline of the news item.")
    date: str | None = Field(default=None, description="Date string if known, else null.")
    summary: str = Field(default="", description="1-2 sentence factual summary.")
    source_id: int | None = Field(default=None, description="Source ID supporting this news item.")
    url: str = ""


class DecisionMaker(BaseModel):
    """A publicly listed executive or decision-maker."""

    name: str = Field(description="Full name of the person.")
    role: str = Field(default="Leadership", description="Job title or role.")
    notes: str | None = Field(default=None, description="Short context, or null.")
    source_id: int | None = Field(default=None, description="Source ID supporting this person.")
    url: str | None = None


class ContactDetail(BaseModel):
    """A public contact channel."""

    label: str = Field(description="Website | Email | Phone | Headquarters | LinkedIn")
    value: str = Field(description="The exact public value, e.g. an email or phone number.")
    source_id: int | None = Field(default=None, description="Source ID supporting this contact.")
    url: str | None = None


class TalkingPoint(BaseModel):
    """A suggested first-meeting talking point, grounded in research."""

    title: str = Field(description="Short headline for the talking point.")
    rationale: str = Field(
        default="",
        description="2-3 sentences connecting a researched fact or news item to the meeting.",
    )
    source_ids: list[int] = Field(default_factory=list, description="Source IDs supporting this point.")


class RawBrief(BaseModel):
    """The fields the LLM must return.

    The JSON schema comes from this model, so adding a field here also adds it
    to the prompt, validation, API response, and exporters.
    """

    overview: CitedFact = Field(
        description="2-4 sentences: what the company does, its products, and its business model."
    )
    size: CitedFact = Field(
        description="Headcount range, funding/revenue scale, or founding year if found."
    )
    locations: list[CitedFact] = Field(
        default_factory=list, description="Headquarters and office locations."
    )
    recent_news: list[NewsItem] = Field(default_factory=list, description="Recent news items.")
    decision_makers: list[DecisionMaker] = Field(
        default_factory=list, description="Publicly listed leadership only."
    )
    contact_details: list[ContactDetail] = Field(
        default_factory=list, description="Public contact channels."
    )
    talking_points: list[TalkingPoint] = Field(
        default_factory=list, description="Exactly 3 first-meeting talking points."
    )


class CompanyBrief(RawBrief):
    """The final object returned by the API and used by the exporters.

    Content fields are inherited from ``RawBrief``, so they stay in sync.
    """

    company_name: str
    generated_at: str
    meeting_context: str | None = None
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
