"""Export company research briefs as PDF, Excel (.xlsx), or CSV."""

from __future__ import annotations

import csv
import io
from fpdf import FPDF
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.models import CompanyBrief


def _latin1_safe(text: str | None) -> str:
    """Normalize punctuation and strip unsupported glyphs for core PDF fonts."""
    if not text:
        return ""
    replacements = {
        "\u2014": "-",
        "\u2013": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2022": "*",
        "\u2026": "...",
        "\u20b9": "INR ",
        "\u20ac": "EUR ",
        "\u00a0": " ",
    }
    normalized = text
    for src, dst in replacements.items():
        normalized = normalized.replace(src, dst)
    return normalized.encode("latin-1", errors="replace").decode("latin-1")


def _fmt_ids(ids: list[int]) -> str:
    """Format citation IDs as [1, 2]."""
    return f" [{', '.join(str(i) for i in ids)}]" if ids else ""


def generate_brief_pdf(brief: CompanyBrief) -> bytes:
    """Render a clean executive brief PDF with clickable source links."""
    pdf = FPDF(format="A4", unit="mm")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    # Header banner
    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 210, 28, style="F")
    pdf.set_xy(14, 7)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 8, _latin1_safe(f"Company Research Brief: {brief.company_name}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_x(14)
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(203, 213, 225)
    subtitle = f"Generated: {brief.generated_at[:19].replace('T', ' ')} UTC"
    if brief.meeting_context:
        subtitle += f"  |  Context: {brief.meeting_context}"
    pdf.cell(0, 5, _latin1_safe(subtitle), new_x="LMARGIN", new_y="NEXT")

    pdf.set_y(33)
    pdf.set_text_color(15, 23, 42)

    def section_heading(title: str) -> None:
        pdf.ln(2)
        pdf.set_font("Helvetica", "B", 11)
        pdf.set_text_color(30, 64, 175)
        pdf.cell(0, 6, _latin1_safe(title), new_x="LMARGIN", new_y="NEXT")
        pdf.set_draw_color(203, 213, 225)
        pdf.line(14, pdf.get_y(), 196, pdf.get_y())
        pdf.ln(2)
        pdf.set_text_color(15, 23, 42)

    def body_line(text: str, bold_prefix: str = "") -> None:
        pdf.set_font("Helvetica", "", 9.5)
        if bold_prefix:
            pdf.set_font("Helvetica", "B", 9.5)
            pdf.write(5, _latin1_safe(bold_prefix))
            pdf.set_font("Helvetica", "", 9.5)
        pdf.multi_cell(0, 4.8, _latin1_safe(text), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)

    section_heading("1. Company Overview, Size, Locations & Recent News")
    body_line(f"{brief.overview.text}{_fmt_ids(brief.overview.source_ids)}", "Overview: ")
    body_line(f"{brief.size.text}{_fmt_ids(brief.size.source_ids)}", "Size & Scale: ")
    loc_text = "; ".join(f"{loc.text}{_fmt_ids(loc.source_ids)}" for loc in brief.locations)
    body_line(loc_text, "Locations: ")

    if brief.recent_news:
        pdf.set_font("Helvetica", "B", 9.5)
        pdf.cell(0, 5, "Recent News:", new_x="LMARGIN", new_y="NEXT")
        for item in brief.recent_news[:5]:
            date_tag = f" ({item.date})" if item.date else ""
            sid_tag = f" [{item.source_id}]" if item.source_id else ""
            body_line(f"- {item.title}{date_tag}: {item.summary}{sid_tag}")

    section_heading("2. Key Decision-Makers & Public Contact Details")
    if brief.decision_makers:
        for dm in brief.decision_makers:
            sid_tag = f" [{dm.source_id}]" if dm.source_id else ""
            notes = f" - {dm.notes}" if dm.notes else ""
            body_line(f"- {dm.name} ({dm.role}){notes}{sid_tag}")
    else:
        body_line("No decision-makers publicly listed in retrieved sources.")

    if brief.contact_details:
        for cd in brief.contact_details:
            sid_tag = f" [{cd.source_id}]" if cd.source_id else ""
            body_line(f"- {cd.label}: {cd.value}{sid_tag}")
    else:
        body_line("No public contact details found in retrieved sources.")

    section_heading("3. Three Suggested Talking Points for First Meeting")
    for idx, tp in enumerate(brief.talking_points[:3], start=1):
        body_line(f"{tp.title} - {tp.rationale}{_fmt_ids(tp.source_ids)}", f"{idx}. ")

    section_heading("4. Verified Sources")
    for src in brief.sources:
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.set_text_color(15, 23, 42)
        pdf.write(4.3, _latin1_safe(f"[{src.id}] {src.title} ({src.domain}) - "))
        pdf.set_font("Helvetica", "U", 8.5)
        pdf.set_text_color(37, 99, 235)
        pdf.write(4.3, _latin1_safe(src.url), link=src.url)
        pdf.ln(4.8)

    return bytes(pdf.output())


def _brief_to_flat_row(brief: CompanyBrief) -> list[str]:
    """Flatten a CompanyBrief into a single spreadsheet row."""
    locations = " | ".join(f"{l.text}{_fmt_ids(l.source_ids)}" for l in brief.locations)
    news = " | ".join(
        f"{n.title}" + (f" ({n.date})" if n.date else "") + (f" [{n.source_id}]" if n.source_id else "")
        for n in brief.recent_news
    )
    decision_makers = " | ".join(
        f"{d.name} ({d.role})" + (f" [{d.source_id}]" if d.source_id else "")
        for d in brief.decision_makers
    )
    contacts = " | ".join(
        f"{c.label}: {c.value}" + (f" [{c.source_id}]" if c.source_id else "")
        for c in brief.contact_details
    )
    tps = [
        f"{tp.title}: {tp.rationale}{_fmt_ids(tp.source_ids)}"
        for tp in brief.talking_points[:3]
    ]
    while len(tps) < 3:
        tps.append("")
    sources = " | ".join(f"[{s.id}] {s.url}" for s in brief.sources)

    return [
        brief.company_name,
        brief.generated_at,
        brief.meeting_context or "",
        f"{brief.overview.text}{_fmt_ids(brief.overview.source_ids)}",
        f"{brief.size.text}{_fmt_ids(brief.size.source_ids)}",
        locations,
        news,
        decision_makers,
        contacts,
        tps[0],
        tps[1],
        tps[2],
        sources,
    ]


SHEET_HEADERS = [
    "Company Name",
    "Generated At (UTC)",
    "Meeting Context",
    "What the Company Does",
    "Size & Scale",
    "Locations",
    "Recent News",
    "Key Decision-Makers",
    "Public Contact Details",
    "Talking Point 1",
    "Talking Point 2",
    "Talking Point 3",
    "Verified Sources",
]


def generate_sheet_csv(briefs: list[CompanyBrief]) -> bytes:
    """Export one or more company briefs as a UTF-8 BOM CSV spreadsheet."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(SHEET_HEADERS)
    for brief in briefs:
        writer.writerow(_brief_to_flat_row(brief))
    return buf.getvalue().encode("utf-8-sig")


def generate_sheet_xlsx(briefs: list[CompanyBrief]) -> bytes:
    """Export one or more company briefs into a formatted Excel workbook."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Company Briefs"

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    ws.append(SHEET_HEADERS)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

    for brief in briefs:
        ws.append(_brief_to_flat_row(brief))

    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    widths = [22, 22, 24, 42, 26, 30, 42, 34, 34, 38, 38, 38, 48]
    for idx, width in enumerate(widths, start=1):
        col_letter = ws.cell(row=1, column=idx).column_letter
        ws.column_dimensions[col_letter].width = width

    ws_sources = wb.create_sheet(title="Verified Sources")
    ws_sources.append(["Company Name", "Source ID", "Type", "Domain", "Title", "URL"])
    for cell in ws_sources[1]:
        cell.fill = header_fill
        cell.font = header_font

    for brief in briefs:
        for src in brief.sources:
            ws_sources.append([brief.company_name, src.id, src.source_type, src.domain, src.title, src.url])

    for idx, width in enumerate([22, 10, 10, 22, 42, 55], start=1):
        col_letter = ws_sources.cell(row=1, column=idx).column_letter
        ws_sources.column_dimensions[col_letter].width = width

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
