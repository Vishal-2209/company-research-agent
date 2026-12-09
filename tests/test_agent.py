"""Automated unit and API tests for the Company Research Agent."""

from __future__ import annotations

import io
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.agent.exporter import generate_brief_pdf, generate_sheet_csv, generate_sheet_xlsx
from app.agent.researcher import verify_and_build_brief
from app.agent.search import RawSearchHit, _extract_clean_text_and_contacts, is_safe_public_url
from app.main import app
from app.models import SourceItem


def _sample_sources() -> list[SourceItem]:
    return [
        SourceItem(
            id=1,
            title="FuelON Bharat Official Site",
            url="https://fuelonbharat.com",
            snippet="B2B digital fuel credit platform in Ahmedabad.",
            domain="fuelonbharat.com",
            source_type="page",
        ),
        SourceItem(
            id=2,
            title="FuelON Bharat News Announcement",
            url="https://news.example.com/fuelon-series",
            snippet="FuelON expands fleet credit across Gujarat.",
            domain="news.example.com",
            source_type="news",
        ),
    ]


def _sample_llm_json() -> dict:
    return {
        "overview": {
            "text": "FuelON Bharat runs a B2B digital fuel credit platform for fleet operators — built in India.",
            "source_ids": [1, 99],  # 99 is invalid and must be filtered out
        },
        "size": {
            "text": "DPIIT-recognised fintech startup (exact headcount not publicly listed).",
            "source_ids": [1],
        },
        "locations": [
            {"text": "Satellite, Ahmedabad, Gujarat, India", "source_ids": [1]}
        ],
        "recent_news": [
            {
                "title": "FuelON expands fleet credit across Gujarat",
                "date": "2026-10-01",
                "summary": "Expanded digital credit coverage to regional logistics partners.",
                "source_id": 2,
            },
            {
                "title": "Hallucinated article",
                "date": "2026-11-01",
                "summary": "Should drop unverified URL.",
                "url": "https://fake-hallucinated.example/post",
            },
        ],
        "decision_makers": [
            {
                "name": "Abhinav Gandhi",
                "role": "Founder & Director",
                "notes": "Listed on company communication",
                "source_id": 1,
            }
        ],
        "contact_details": [
            {"label": "Email", "value": "abhinav@fuelonbharat.com", "source_id": 1}
        ],
        "talking_points": [
            {
                "title": "Fleet Credit Automation",
                "rationale": "Explore how automated document and web research can accelerate merchant onboarding.",
                "source_ids": [1],
            },
            {
                "title": "Gujarat Expansion",
                "rationale": "Reference recent Gujarat expansion to discuss territory lead scoring.",
                "source_ids": [2],
            },
            {
                "title": "Credit Risk Signals",
                "rationale": "Discuss surfacing public news and leadership signals before onboarding fleet clients.",
                "source_ids": [1, 2],
            },
        ],
    }


def test_ssrf_url_validation() -> None:
    assert is_safe_public_url("https://fuelonbharat.com/about")
    assert not is_safe_public_url("http://127.0.0.1:8000/secret")
    assert not is_safe_public_url("http://localhost/admin")
    assert not is_safe_public_url("http://192.168.1.10/")
    assert not is_safe_public_url("file:///etc/passwd")


def test_html_text_and_contact_extraction() -> None:
    html = """
    <html>
      <head><style>.x{color:red}</style><script>alert(1)</script></head>
      <body>
        <h1>FuelON Bharat</h1>
        <p>Digital fuel credit platform.</p>
        <a href="mailto:hello@fuelonbharat.com?subject=Hi">Email</a>
        <a href="tel:+919876543210">Call</a>
        <a href="https://www.linkedin.com/company/fuelon-bharat/?trk=1">LinkedIn</a>
      </body>
    </html>
    """
    text, contacts = _extract_clean_text_and_contacts(html)
    assert "alert(1)" not in text
    assert "FuelON Bharat" in text
    assert "mailto:hello@fuelonbharat.com" in contacts
    assert "tel:+919876543210" in contacts
    assert "https://www.linkedin.com/company/fuelon-bharat/" in contacts


def test_citation_verification_filters_invalid_ids_and_urls() -> None:
    brief = verify_and_build_brief(
        company_name="FuelON Bharat",
        meeting_context="B2B partnership",
        raw_json=_sample_llm_json(),
        sources=_sample_sources(),
        queries_run=["FuelON Bharat"],
        pages_fetched=1,
        model_used="test-model",
    )
    assert brief.overview.source_ids == [1]
    assert brief.recent_news[0].url == "https://news.example.com/fuelon-series"
    assert brief.recent_news[1].url == ""
    assert "invalid-source-id:99" in brief.metadata["dropped_unverified_urls"]
    assert "unverified-url:https://fake-hallucinated.example/post" in brief.metadata["dropped_unverified_urls"]


def test_pdf_csv_xlsx_exports_with_unicode() -> None:
    raw = _sample_llm_json()
    raw["size"]["text"] = "Stipend benchmark ₹8,000 — “early stage” startup"
    brief = verify_and_build_brief(
        company_name="FuelON Bharat",
        meeting_context="Interview Demo",
        raw_json=raw,
        sources=_sample_sources(),
        queries_run=["q1"],
        pages_fetched=1,
        model_used="test-model",
    )

    pdf_bytes = generate_brief_pdf(brief)
    assert pdf_bytes.startswith(b"%PDF")
    assert len(pdf_bytes) > 800

    csv_bytes = generate_sheet_csv([brief])
    csv_text = csv_bytes.decode("utf-8-sig")
    assert "FuelON Bharat" in csv_text
    assert "Abhinav Gandhi" in csv_text

    xlsx_bytes = generate_sheet_xlsx([brief])
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    assert "Company Briefs" in wb.sheetnames
    assert "Verified Sources" in wb.sheetnames
    assert wb["Company Briefs"]["A2"].value == "FuelON Bharat"


def test_fastapi_endpoints_end_to_end() -> None:
    client = TestClient(app)

    home = client.get("/")
    assert home.status_code == 200
    assert "Company Research Agent" in home.text

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    mock_hits = [
        RawSearchHit(
            title="FuelON Bharat Official Site",
            url="https://fuelonbharat.com",
            snippet="B2B digital fuel credit platform.",
            source_type="page",
            page_excerpt="FuelON Bharat is based in Satellite, Ahmedabad.",
        ),
        RawSearchHit(
            title="FuelON News",
            url="https://news.example.com/fuelon-series",
            snippet="FuelON expands fleet credit.",
            source_type="news",
            date="2026-10-01",
        ),
    ]

    with patch(
        "app.agent.researcher.gather_company_research",
        new=AsyncMock(return_value=(mock_hits, ["FuelON Bharat"])),
    ), patch(
        "app.agent.researcher._call_llm",
        new=AsyncMock(return_value=_sample_llm_json()),
    ):
        res = client.post(
            "/api/research",
            json={
                "company_name": "FuelON Bharat",
                "serper_api_key": "dummy-serper",
                "llm_api_key": "dummy-llm",
            },
        )
    assert res.status_code == 200
    brief_json = res.json()
    assert brief_json["company_name"] == "FuelON Bharat"
    assert len(brief_json["talking_points"]) == 3

    pdf_res = client.post("/api/export/pdf", json=brief_json)
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"] == "application/pdf"

    xlsx_res = client.post("/api/export/xlsx", json={"briefs": [brief_json]})
    assert xlsx_res.status_code == 200

    csv_res = client.post("/api/export/csv", json={"briefs": [brief_json]})
    assert csv_res.status_code == 200

    bad_hook = client.post(
        "/api/sheets/webhook",
        json={"brief": brief_json, "webhook_url": "http://127.0.0.1:9999/hook"},
    )
    assert bad_hook.status_code == 400


def test_sse_streaming_endpoint() -> None:
    client = TestClient(app)
    mock_hits = [
        RawSearchHit(
            title="FuelON Bharat Official Site",
            url="https://fuelonbharat.com",
            snippet="B2B digital fuel credit platform.",
            source_type="page",
        )
    ]

    with patch(
        "app.agent.researcher.gather_company_research",
        new=AsyncMock(return_value=(mock_hits, ["FuelON Bharat"])),
    ), patch(
        "app.agent.researcher._call_llm",
        new=AsyncMock(return_value=_sample_llm_json()),
    ):
        with client.stream(
            "POST",
            "/api/research/stream",
            json={
                "company_name": "FuelON Bharat",
                "serper_api_key": "dummy-serper",
                "llm_api_key": "dummy-llm",
            },
        ) as resp:
            assert resp.status_code == 200
            body = resp.read().decode("utf-8")

    assert "event: progress" in body
    assert "event: result" in body
    assert "FuelON Bharat" in body


def test_extract_json_object_handles_none_and_fences() -> None:
    import pytest
    from app.agent.researcher import _extract_json_object

    with pytest.raises(ValueError, match="empty content"):
        _extract_json_object(None)

    parsed = _extract_json_object('```json\n{"overview": {"text": "ok", "source_ids": [1]}}\n```')
    assert parsed["overview"]["text"] == "ok"
