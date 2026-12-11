"""FastAPI entrypoint for the Company Research Agent."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from openai import APIError as LLMError

from app.agent.exporter import (
    SHEET_HEADERS,
    _brief_to_flat_row,
    generate_brief_pdf,
    generate_sheet_csv,
    generate_sheet_xlsx,
)
from app.agent.researcher import run_company_research
from app.agent.search import is_safe_public_url
from app.config import get_runtime_config
from app.models import (
    CompanyBrief,
    ResearchRequest,
    SheetExportRequest,
    SheetsWebhookRequest,
)

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(
    title="Company Research Agent",
    description="Web-grounded AI Company Research Agent with citation verification and PDF/Sheet export.",
    version="1.0.0",
)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or "company"


@app.get("/")
async def index() -> FileResponse:
    """Serve the single-page web UI."""
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
async def health() -> dict:
    """Report server readiness without exposing secret values."""
    cfg = get_runtime_config()
    return {
        "status": "ok",
        "serper_configured": bool(cfg.serper_api_key),
        "llm_configured": bool(cfg.llm_api_key),
        "default_model": cfg.llm_model,
        "default_base_url": cfg.llm_base_url,
        "sheets_webhook_configured": bool(cfg.google_sheets_webhook_url),
    }


@app.post("/api/research", response_model=CompanyBrief)
async def research_company(payload: ResearchRequest) -> CompanyBrief:
    """Run the full Company Research Agent and return a structured brief."""
    cfg = get_runtime_config(
        serper_api_key=payload.serper_api_key,
        llm_api_key=payload.llm_api_key,
        llm_base_url=payload.llm_base_url,
        llm_model=payload.llm_model,
    )
    try:
        return await run_company_research(
            company_name=payload.company_name,
            meeting_context=payload.meeting_context,
            config=cfg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Upstream network error: {exc}") from exc
    except LLMError as exc:
        raise HTTPException(status_code=502, detail=f"LLM provider error: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc


@app.post("/api/research/stream")
async def research_company_stream(payload: ResearchRequest) -> StreamingResponse:
    """Stream live agent progress events followed by the final CompanyBrief via SSE."""
    cfg = get_runtime_config(
        serper_api_key=payload.serper_api_key,
        llm_api_key=payload.llm_api_key,
        llm_base_url=payload.llm_base_url,
        llm_model=payload.llm_model,
    )

    queue: asyncio.Queue[dict | None] = asyncio.Queue()

    async def on_progress(stage: str, message: str) -> None:
        await queue.put({"event": "progress", "data": {"stage": stage, "message": message}})

    async def worker() -> None:
        try:
            brief = await run_company_research(
                company_name=payload.company_name,
                meeting_context=payload.meeting_context,
                config=cfg,
                on_progress=on_progress,
            )
            await queue.put({"event": "result", "data": brief.model_dump()})
        except Exception as exc:
            await queue.put({"event": "error", "data": {"detail": str(exc)}})
        finally:
            await queue.put(None)

    async def event_generator():
        task = asyncio.create_task(worker())
        try:
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=5.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue
                if item is None:
                    break
                yield f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n"
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/api/export/pdf")
async def export_pdf(brief: CompanyBrief) -> Response:
    """Generate and return a downloadable PDF for a CompanyBrief."""
    pdf_bytes = generate_brief_pdf(brief)
    filename = f"{_slugify(brief.company_name)}-brief.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/export/csv")
async def export_csv(payload: SheetExportRequest) -> Response:
    """Export one or more briefs into a CSV spreadsheet."""
    csv_bytes = generate_sheet_csv(payload.briefs)
    filename = (
        f"{_slugify(payload.briefs[0].company_name)}-sheet.csv"
        if len(payload.briefs) == 1
        else "company-research-sheet.csv"
    )
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/export/xlsx")
async def export_xlsx(payload: SheetExportRequest) -> Response:
    """Export one or more briefs into a formatted Excel (.xlsx) workbook."""
    xlsx_bytes = generate_sheet_xlsx(payload.briefs)
    filename = (
        f"{_slugify(payload.briefs[0].company_name)}-sheet.xlsx"
        if len(payload.briefs) == 1
        else "company-research-sheet.xlsx"
    )
    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/sheets/webhook")
async def push_to_google_sheets(payload: SheetsWebhookRequest) -> dict:
    """Forward a flattened CompanyBrief row to a Google Apps Script Web App URL."""
    cfg = get_runtime_config(google_sheets_webhook_url=payload.webhook_url)
    target_url = cfg.google_sheets_webhook_url
    if not target_url:
        raise HTTPException(status_code=400, detail="No Google Sheets webhook URL configured.")
    if not is_safe_public_url(target_url):
        raise HTTPException(status_code=400, detail="Invalid or unsafe webhook URL.")

    row_values = _brief_to_flat_row(payload.brief)
    body = {"headers": SHEET_HEADERS, "row": row_values, "company_name": payload.brief.company_name}

    async with httpx.AsyncClient() as client:
        resp = await client.post(target_url, json=body, timeout=15.0, follow_redirects=True)
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=502,
                detail=f"Google Sheets webhook returned {resp.status_code}: {resp.text[:200]}",
            )
    return {"status": "saved", "company_name": payload.brief.company_name}
