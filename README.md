# Company Research Agent

An AI-powered **Company Research Agent** built with **FastAPI**, **Serper Web & News Search**, and the **OpenAI Python SDK** (pointed at OpenRouter or any OpenAI-compatible endpoint). Enter any company name (and optional first-meeting context) to generate a source-grounded one-page executive brief with PDF, Excel (`.xlsx`), CSV, and optional Google Sheets export.

## Features

- **Multi-Query Web & News Search (Serper API):** Runs parallel web, leadership, contact, and news queries plus Knowledge Graph extraction.
- **Official Page Inspection:** Safely fetches top official company pages (`/about`, `/contact`, `/leadership`) with SSRF protection to extract verified public emails, phone numbers, and LinkedIn links.
- **Grounded Synthesis & Citation Verification Gate:** Every fact, news item, decision-maker, contact channel, and talking point is linked to numbered source IDs (`[1]`, `[2]`, ...). A post-LLM verification gate drops any unverified URLs or invalid citation IDs so hallucinated links cannot appear.
- **Live Streaming Progress (SSE):** Streams real-time agent stages (`planning` → `searching` → `reading` → `synthesizing` → `verifying`) to the UI.
- **One-Page Brief + Bonus Exports:**
  - Download formatted **PDF** (`/api/export/pdf`) with clickable source URLs.
  - Save researched companies in the built-in **Saved Sheet** and export single or multi-company sheets as **Excel (`.xlsx`)** or **CSV**.
  - Optional **Google Sheets** append via Google Apps Script webhook (`/api/sheets/webhook`).

## Project Structure

```text
app/
  __init__.py
  config.py            # Environment & per-request credential resolution
  models.py            # Pydantic schemas; RawBrief generates the LLM JSON schema
  llm.py               # OpenAI SDK client + structured-output call (any provider)
  main.py              # FastAPI app, SSE stream, PDF/XLSX/CSV/webhook routes
  agent/
    search.py          # Serper web/news client + SSRF-safe HTML extractor
    researcher.py      # Orchestrator: search -> synthesize -> verify -> brief
    verifier.py        # Generic citation gate (drops unverified IDs/URLs)
    exporter.py        # PDF (fpdf2), Excel (.xlsx), and CSV generators
static/
  index.html           # Single-page Tailwind CSS web interface
requirements.txt
.env.example
```

## Local Setup

1. Create and activate a virtual environment, then install dependencies:
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. Create `.env` from `.env.example` and add your API keys:
   ```bash
   cp .env.example .env
   ```
   Required keys:
   - `SERPER_API_KEY` (from [serper.dev](https://serper.dev))
   - `OPENROUTER_API_KEY` (from [openrouter.ai](https://openrouter.ai), or set `OPENAI_API_KEY` + `OPENAI_BASE_URL`)

3. Run the server locally:
   ```bash
   uvicorn app.main:app --reload
   ```
   Open [http://127.0.0.1:8000](http://127.0.0.1:8000).

## Deploying to Vercel

Vercel natively detects `app/main.py` (`app = FastAPI()`) and `requirements.txt` with zero configuration:

1. Push this repository to GitHub.
2. Import the repository in [Vercel](https://vercel.com/new).
3. Add environment variables in Vercel Project Settings:
   - `SERPER_API_KEY`
   - `OPENROUTER_API_KEY`
   - `OPENAI_BASE_URL` = `https://openrouter.ai/api/v1`
   - `LLM_MODEL` = `google/gemini-2.5-flash` (or any OpenRouter model)
4. Deploy — Vercel serves both the UI (`/`) and all `/api/*` endpoints from the FastAPI application.

## Optional: Live Google Sheets Webhook

To use the **Push to Google Sheet** button directly with a Google Sheet:
1. Open a Google Sheet → **Extensions → Apps Script**.
2. Paste:
   ```javascript
   function doPost(e) {
     const sheet = SpreadsheetApp.getActiveSpreadsheet().getActiveSheet();
     const payload = JSON.parse(e.postData.contents);
     if (sheet.getLastRow() === 0 && payload.headers) {
       sheet.appendRow(payload.headers);
     }
     sheet.appendRow(payload.row);
     return ContentService.createTextOutput(JSON.stringify({ status: "ok" }))
       .setMimeType(ContentService.MimeType.JSON);
   }
   ```
3. Deploy as a **Web app** (Execute as: *Me*, Who has access: *Anyone*) and paste the `/exec` URL into `GOOGLE_SHEETS_WEBHOOK_URL` or the UI **API Settings** modal.
