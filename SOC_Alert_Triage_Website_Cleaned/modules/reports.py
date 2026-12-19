"""Data-driven PDF incident reports and the Streamlit report download page."""
from __future__ import annotations

from datetime import datetime, timezone
from io import BytesIO
from xml.sax.saxutils import escape
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from config import APP_NAME, APP_SUBTITLE
from modules.database import (
    get_case,
    get_case_alerts,
    get_case_notes,
    get_case_timeline,
    get_cases,
    get_setting,
    get_connection,
)
from modules.tenancy import get_case_risk_for_analyst
from modules.financial_engine import get_saved_financial_result
from modules.utils import display_timestamp, money


# Page palette is intentionally restrained and print-friendly.
NAVY = colors.HexColor("#101C35")
DARK_BLUE = colors.HexColor("#1D3152")
CYAN = colors.HexColor("#087F98")
PALE_BLUE = colors.HexColor("#EAF3F7")
PALE_GREY = colors.HexColor("#F4F6F9")
GRID = colors.HexColor("#D5DEE8")
TEXT = colors.HexColor("#26334A")
MUTED = colors.HexColor("#68758B")
WHITE = colors.white


def _safe_text(value: Any, blank: str = "—") -> str:
    if value is None:
        return blank
    # Pandas can surface SQL NULLs as NaN/NA in DataFrame rows.
    if isinstance(value, float) and value != value:
        return blank
    if type(value).__name__ in {"NAType", "NaTType"}:
        return blank
    text = str(value).strip()
    return text if text else blank


def _paragraph(value: Any, style: ParagraphStyle, blank: str = "—") -> Paragraph:
    """Create escaped Paragraph text so imported data cannot inject report markup."""
    text = escape(_safe_text(value, blank=blank)).replace("\r\n", "\n").replace("\n", "<br/>")
    return Paragraph(text, style)


def _report_timestamp(value: Any) -> str:
    """Render valid timestamps in UTC and clearly identify missing/invalid ones."""
    if value is None or not str(value).strip():
        return "Timestamp unavailable"
    raw = str(value).strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    except (TypeError, ValueError, OverflowError):
        return f"Invalid timestamp: {raw}"


def _styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle(
            "SOCReportTitle", parent=base["Title"], fontName="Helvetica-Bold", fontSize=21,
            leading=25, alignment=TA_LEFT, textColor=NAVY, spaceAfter=4,
        ),
        "subtitle": ParagraphStyle(
            "SOCReportSubtitle", parent=base["Normal"], fontName="Helvetica", fontSize=8.5,
            leading=11, textColor=MUTED, spaceAfter=2,
        ),
        "case_title": ParagraphStyle(
            "SOCReportCaseTitle", parent=base["Heading1"], fontName="Helvetica-Bold",
            fontSize=16, leading=19, textColor=NAVY, spaceBefore=8, spaceAfter=8,
        ),
        "section": ParagraphStyle(
            "SOCReportSection", parent=base["Heading2"], fontName="Helvetica-Bold",
            fontSize=11.5, leading=14, textColor=CYAN, spaceBefore=13, spaceAfter=6,
            keepWithNext=True,
        ),
        "subsection": ParagraphStyle(
            "SOCReportSubsection", parent=base["Heading3"], fontName="Helvetica-Bold",
            fontSize=9.5, leading=12, textColor=DARK_BLUE, spaceBefore=8, spaceAfter=5,
            keepWithNext=True,
        ),
        "body": ParagraphStyle(
            "SOCReportBody", parent=base["BodyText"], fontName="Helvetica", fontSize=8.2,
            leading=11.2, textColor=TEXT, spaceAfter=3,
        ),
        "small": ParagraphStyle(
            "SOCReportSmall", parent=base["BodyText"], fontName="Helvetica", fontSize=7.1,
            leading=9.2, textColor=TEXT,
        ),
        "table_header": ParagraphStyle(
            "SOCReportTableHeader", parent=base["BodyText"], fontName="Helvetica-Bold",
            fontSize=6.7, leading=8, textColor=WHITE,
        ),
        "table_cell": ParagraphStyle(
            "SOCReportTableCell", parent=base["BodyText"], fontName="Helvetica",
            fontSize=6.5, leading=8.2, textColor=TEXT,
        ),
        "table_cell_small": ParagraphStyle(
            "SOCReportTableCellSmall", parent=base["BodyText"], fontName="Helvetica",
            fontSize=6.1, leading=7.5, textColor=TEXT,
        ),
        "muted": ParagraphStyle(
            "SOCReportMuted", parent=base["BodyText"], fontName="Helvetica-Oblique",
            fontSize=7.3, leading=9.3, textColor=MUTED,
        ),
    }


def _table(
    rows: list[list[Any]],
    col_widths: list[float],
    *,
    repeat_rows: int = 1,
    font_size: float = 7.5,
    highlight_last: bool = False,
) -> Table:
    table = Table(rows, colWidths=col_widths, repeatRows=repeat_rows, hAlign="LEFT")
    commands: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), DARK_BLUE),
        ("TEXTCOLOR", (0, 0), (-1, 0), WHITE),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), font_size),
        ("GRID", (0, 0), (-1, -1), 0.35, GRID),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [WHITE, PALE_GREY]),
    ]
    if highlight_last and len(rows) > 1:
        commands.extend([
            ("BACKGROUND", (0, -1), (-1, -1), PALE_BLUE),
            ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
            ("LINEABOVE", (0, -1), (-1, -1), 0.8, CYAN),
        ])
    table.setStyle(TableStyle(commands))
    return table


def _page_footer(page_canvas: canvas.Canvas, doc: SimpleDocTemplate) -> None:
    page_canvas.saveState()
    page_width, _ = doc.pagesize
    page_canvas.setStrokeColor(GRID)
    page_canvas.setLineWidth(0.5)
    page_canvas.line(doc.leftMargin, 11 * mm, page_width - doc.rightMargin, 11 * mm)
    page_canvas.setFont("Helvetica", 7)
    page_canvas.setFillColor(MUTED)
    page_canvas.drawString(doc.leftMargin, 7 * mm, APP_NAME)
    page_canvas.drawRightString(page_width - doc.rightMargin, 7 * mm, f"Page {doc.page}")
    page_canvas.restoreState()


def _case_summary_table(case: dict[str, Any], alert_count: int, styles: dict[str, ParagraphStyle]) -> Table:
    closed_at = case.get("closed_at")
    rows = [
        ["Incident case ID", _paragraph(case.get("case_id"), styles["body"]), "Status", _paragraph(case.get("status"), styles["body"])],
        ["Case owner", _paragraph(case.get("owner"), styles["body"]), "Priority", _paragraph(case.get("priority"), styles["body"])],
        ["Created", _paragraph(_report_timestamp(case.get("created_at")), styles["body"]), "Linked alerts", _paragraph(alert_count, styles["body"])],
        ["Last updated", _paragraph(_report_timestamp(case.get("updated_at")), styles["body"]), "Closed at", _paragraph(_report_timestamp(closed_at) if closed_at else "Not closed", styles["body"])],
    ]
    table = Table(rows, colWidths=[30 * mm, 82 * mm, 25 * mm, 82 * mm])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), PALE_BLUE),
        ("BACKGROUND", (2, 0), (2, -1), PALE_BLUE),
        ("TEXTCOLOR", (0, 0), (0, -1), CYAN),
        ("TEXTCOLOR", (2, 0), (2, -1), CYAN),
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.4, GRID),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]))
    return table


def _build_alert_table(alerts, styles: dict[str, ParagraphStyle]) -> Table | None:
    if alerts.empty:
        return None

    headers = ["Alert ID", "Timestamp", "Source", "Host", "Username", "Source IP", "Destination IP", "Event type", "Description", "Severity", "Classification", "Status"]
    rows: list[list[Any]] = [[_paragraph(label, styles["table_header"]) for label in headers]]
    for _, alert in alerts.iterrows():
        host = alert.get("host") or alert.get("hostname") or ""
        source = alert.get("source") or ""
        timestamp = _report_timestamp(alert.get("timestamp"))
        rows.append([
            _paragraph(alert.get("alert_id"), styles["table_cell_small"]),
            _paragraph(timestamp, styles["table_cell_small"]),
            _paragraph(source, styles["table_cell_small"]),
            _paragraph(host, styles["table_cell_small"]),
            _paragraph(alert.get("username"), styles["table_cell_small"]),
            _paragraph(alert.get("source_ip"), styles["table_cell_small"]),
            _paragraph(alert.get("destination_ip"), styles["table_cell_small"]),
            _paragraph(alert.get("event_type") or alert.get("title"), styles["table_cell_small"]),
            _paragraph(alert.get("description"), styles["table_cell_small"]),
            _paragraph(alert.get("severity"), styles["table_cell_small"]),
            _paragraph(alert.get("classification"), styles["table_cell_small"]),
            _paragraph(alert.get("status"), styles["table_cell_small"]),
        ])

    # Landscape A4 content width is approximately 269 mm. The table columns total 252 mm.
    widths = [
        20 * mm, 22 * mm, 17 * mm, 20 * mm, 18 * mm, 18 * mm,
        20 * mm, 22 * mm, 34 * mm, 15 * mm, 22 * mm, 24 * mm,
    ]
    return _table(rows, widths, repeat_rows=1, font_size=6.2)


def build_case_pdf(case_id: str, company_id: str | None = None, viewer_user_id: str | None = None) -> bytes:
    """Build an internal SOC PDF, optionally restricted to the selected organization."""
    case = get_case(case_id, company_id=company_id, viewer_user_id=viewer_user_id)
    if not case:
        raise ValueError("Incident case was not found.")

    currency = get_setting("currency", "USD") or "USD"
    alerts = get_case_alerts(case_id, company_id=company_id, viewer_user_id=viewer_user_id)
    notes = get_case_notes(case_id, company_id=company_id, viewer_user_id=viewer_user_id)
    timeline = get_case_timeline(case_id, company_id=company_id, viewer_user_id=viewer_user_id)
    styles = _styles()

    buffer = BytesIO()
    page_size = landscape(A4)
    doc = SimpleDocTemplate(
        buffer,
        pagesize=page_size,
        rightMargin=14 * mm,
        leftMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=17 * mm,
        title=f"{case_id} - Incident Report",
        author=APP_NAME,
        subject=f"Security incident report for {case_id}",
    )

    generated_at = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    story: list[Any] = [
        Paragraph("SECURITY INCIDENT REPORT", styles["title"]),
        _paragraph(APP_NAME, styles["subtitle"]),
        _paragraph(APP_SUBTITLE, styles["subtitle"]),
        _paragraph(f"Generated: {display_timestamp(generated_at)}", styles["muted"]),
        Spacer(1, 4 * mm),
        _paragraph(case.get("title"), styles["case_title"]),
        _case_summary_table(case, len(alerts), styles),
        Paragraph("Incident Description", styles["section"]),
        _paragraph(case.get("description"), styles["body"], blank="No incident description has been recorded."),
    ]

    risk_assessment = get_case_risk_for_analyst(case_id, company_id=company_id, viewer_user_id=viewer_user_id)
    if risk_assessment:
        story.append(Paragraph("NIST SP 800-30 Scenario Risk Assessment", styles["section"]))
        risk_rows = [
            [_paragraph("Assessment element", styles["table_header"]), _paragraph("Recorded assessment", styles["table_header"])],
            [_paragraph("Threat source and event", styles["table_cell"]), _paragraph(f"{risk_assessment.get('threat_source','')} · {risk_assessment.get('threat_event','')}", styles["table_cell"])],
            [_paragraph("Vulnerability / predisposing conditions", styles["table_cell"]), _paragraph(risk_assessment.get("vulnerability"), styles["table_cell"])],
            [_paragraph("Existing controls", styles["table_cell"]), _paragraph(risk_assessment.get("existing_controls"), styles["table_cell"])],
            [_paragraph("Likelihood", styles["table_cell"]), _paragraph(risk_assessment.get("likelihood"), styles["table_cell"])],
            [_paragraph("Adverse impact", styles["table_cell"]), _paragraph(risk_assessment.get("adverse_impact"), styles["table_cell"])],
            [_paragraph("Overall risk", styles["table_cell"]), _paragraph(risk_assessment.get("overall_risk"), styles["table_cell"])],
            [_paragraph("Recommended corrective actions", styles["table_cell"]), _paragraph(risk_assessment.get("recommended_actions"), styles["table_cell"])],
            [_paragraph("Approved company-facing summary", styles["table_cell"]), _paragraph(risk_assessment.get("approved_summary"), styles["table_cell"])],
            [_paragraph("Internal SOC technical findings", styles["table_cell"]), _paragraph(risk_assessment.get("technical_findings"), styles["table_cell"])],
        ]
        story.append(_table(risk_rows, [60 * mm, 185 * mm]))

    next_review_action = _safe_text(case.get("next_review_action"), blank="Not specified")
    story.extend([
        Paragraph("Next Review Action", styles["section"]),
        _paragraph(next_review_action, styles["body"]),
        Paragraph("Containment Actions", styles["section"]),
        _paragraph(
            case.get("containment_actions"), styles["body"],
            blank="No containment actions have been recorded.",
        ),
        Paragraph("Remediation Actions", styles["section"]),
        _paragraph(
            case.get("remediation_actions"), styles["body"],
            blank="No remediation actions have been recorded.",
        ),
    ])

    story.append(Paragraph("Associated Security Alerts", styles["section"]))
    alert_table = _build_alert_table(alerts, styles)
    if alert_table is not None:
        story.append(alert_table)
    else:
        story.append(_paragraph("No security alerts are currently linked to this incident.", styles["body"]))

    # Do not create empty headings or empty tables for sections with no saved records.
    if notes:
        story.append(Paragraph("Investigation Notes", styles["section"]))
        for note in notes:
            note_prefix = (
                f"{_report_timestamp(note.get('created_at'))} · "
                f"{_safe_text(note.get('author'), blank='Analyst unavailable')}: "
            )
            story.append(_paragraph(note_prefix + _safe_text(note.get("note"), blank="Note unavailable"), styles["small"]))
            story.append(Spacer(1, 1.5 * mm))

    if timeline:
        story.append(Paragraph("Chronological Incident Timeline", styles["section"]))
        timeline_rows = [[
            _paragraph("Timestamp", styles["table_header"]),
            _paragraph("Event", styles["table_header"]),
            _paragraph("Analyst / actor", styles["table_header"]),
            _paragraph("Details", styles["table_header"]),
            _paragraph("Source", styles["table_header"]),
        ]]
        for event in timeline:
            timestamp_label = "Timestamp unavailable" if event.get("timestamp_missing") else _report_timestamp(event.get("created_at"))
            timeline_rows.append([
                _paragraph(timestamp_label, styles["table_cell"]),
                _paragraph(event.get("event_type"), styles["table_cell"]),
                _paragraph(event.get("actor"), styles["table_cell"]),
                _paragraph(event.get("description"), styles["table_cell"]),
                _paragraph(event.get("source"), styles["table_cell"]),
            ])
        story.append(_table(timeline_rows, [48 * mm, 42 * mm, 40 * mm, 125 * mm, 30 * mm]))

    engine_result = get_saved_financial_result(case_id, company_id=company_id, viewer_user_id=viewer_user_id)
    if engine_result:
        story.append(PageBreak())
        story.append(Paragraph("Per-Incident Financial Impact Assessment", styles["section"]))
        story.append(_paragraph("Single-incident loss accounting using five observable cost categories, evidence-gated data exposure, and the organization's deductible and coverage limit. No annualized exposure or multi-year projection is applied.", styles["body"]))
        engine_metadata = engine_result.get("metadata", {}) or {}
        engine_currency = engine_metadata.get("currency", currency)
        totals = [
            [_paragraph("Financial measure", styles["table_header"]), _paragraph("Calculated amount", styles["table_header"])],
            [_paragraph("Gross incident loss", styles["table_cell"]), _paragraph(money(engine_result.get("gross_incident_loss", 0), engine_currency), styles["table_cell"])],
            [_paragraph("Insurance recovery", styles["table_cell"]), _paragraph(money(engine_result.get("insurance_recovery", 0), engine_currency), styles["table_cell"])],
            [_paragraph("Net company loss", styles["table_cell"]), _paragraph(money(engine_result.get("net_company_loss", 0), engine_currency), styles["table_cell"])],
        ]
        story.append(_table(totals, [125 * mm, 120 * mm]))
        if engine_result.get("categories"):
            category_rows = [[_paragraph("Cost category", styles["table_header"]), _paragraph("Calculated loss", styles["table_header"])]]
            for name, amount in engine_result.get("categories", {}).items():
                category_rows.append([_paragraph(name, styles["table_cell"]), _paragraph(money(amount, engine_currency), styles["table_cell"])])
            story.append(Spacer(1, 3 * mm))
            story.append(_table(category_rows, [165 * mm, 80 * mm]))
            if engine_metadata.get("gross_loss_override"):
                story.append(_paragraph(
                    f"Audited gross-loss override: {money(engine_metadata.get('gross_loss_override'), engine_currency)}. Reason: {engine_metadata.get('gross_loss_override_reason') or 'Not supplied'}.",
                    styles["body"],
                ))
            potential_exposure = engine_metadata.get("potential_regulatory_exposure", 0)
            if potential_exposure:
                story.append(_paragraph(
                    f"Potential / unassessed regulatory exposure (conditional; excluded from gross and net incident loss): {money(potential_exposure, engine_currency)}.",
                    styles["body"],
                ))
            insurance_rows = [
                [_paragraph("Insurance calculation input", styles["table_header"]), _paragraph("Amount", styles["table_header"])],
                [_paragraph("Eligible loss", styles["table_cell"]), _paragraph(money(engine_metadata.get("eligible_loss", engine_result.get("gross_incident_loss", 0)), engine_currency), styles["table_cell"])],
                [_paragraph("Policy deductible", styles["table_cell"]), _paragraph(money(engine_metadata.get("policy_deductible", 0), engine_currency), styles["table_cell"])],
                [_paragraph("Policy coverage limit", styles["table_cell"]), _paragraph(money(engine_metadata.get("coverage_limit", 0), engine_currency), styles["table_cell"])],
            ]
            story.append(Spacer(1, 3 * mm))
            story.append(_table(insurance_rows, [125 * mm, 120 * mm]))
            for note in engine_metadata.get("formula_notes", []):
                story.append(_paragraph("• " + note, styles["small"]))
        else:
            story.append(_paragraph(
                "The SOC report is restricted to the three calculated totals. The detailed cost breakdown, "
                "financial inputs, policy terms and calculation formulas are available only to the Organization.",
                styles["body"],
            ))
    else:
        story.extend([
            Paragraph("Financial Impact Assessment", styles["section"]),
            _paragraph(
                "Company financial evaluation is pending. The Organization user will upload or generate its private dataset and select this finalized incident to calculate the financial impact.",
                styles["body"],
            ),
        ])

    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return buffer.getvalue()


def build_company_case_pdf(case_id: str, company_id: str, viewer_user_id: str) -> bytes:
    """Build a sanitized report for an authenticated SOC user or the owning company user."""
    conn = get_connection()
    try:
        viewer = conn.execute("SELECT role,company_id FROM app_users WHERE user_id=? AND is_active=1", (viewer_user_id,)).fetchone()
        if not viewer:
            raise PermissionError("An authenticated account is required to build a company-facing report.")
        if viewer["role"] == "Organization (Company User)" and viewer["company_id"] != company_id:
            raise PermissionError("You cannot build a report for another organization.")
        if viewer["role"] not in {"SOC Analyst", "Organization (Company User)"}:
            raise PermissionError("This account cannot build a company-facing report.")
        viewer_role = viewer["role"]
        row = conn.execute(
            "SELECT c.case_id,c.title,c.priority,c.status,c.created_at,c.finalized_at,co.company_name,co.currency, "
            "r.threat_source,r.threat_event,r.existing_controls,r.control_effectiveness,r.likelihood,r.adverse_impact, "
            "r.overall_risk,r.recommended_actions,r.approved_summary, f.gross_incident_loss,f.insurance_recovery, "
            "f.net_company_loss,f.category_json,f.metadata_json,i.inputs_json,ci.inputs_json AS company_financial_inputs_json "
            "FROM cases c JOIN companies co ON co.company_id=c.company_id "
            "JOIN case_risk_assessments r ON r.case_id=c.case_id "
            "LEFT JOIN financial_engine_results f ON f.case_id=c.case_id "
            "LEFT JOIN incident_cost_inputs i ON i.case_id=c.case_id "
            "LEFT JOIN company_incident_financial_inputs ci ON ci.case_id=c.case_id AND ci.company_id=c.company_id "
            "WHERE c.case_id=? AND c.company_id=? AND c.finalized_at IS NOT NULL AND c.approved_for_company=1",
            (case_id, company_id),
        ).fetchone()
        if not row:
            raise ValueError("This case is not finalized and approved for organization sharing.")
        record = dict(row)
    finally:
        conn.close()

    currency = record.get("currency") or "USD"
    try:
        import json
        metadata = json.loads(record.get("metadata_json") or "{}")
    except Exception:
        metadata = {}
    if metadata.get("methodology_version") == "per_incident_v1":
        try:
            categories = json.loads(record.get("category_json") or "{}")
        except Exception:
            categories = {}
    else:
        categories = {}
        record["gross_incident_loss"] = None
        record["insurance_recovery"] = None
        record["net_company_loss"] = None
        metadata = {}
    if viewer_role == "SOC Analyst":
        # SOC-facing reports are restricted to headline totals; no company rates,
        # direct expense amounts, category breakdown or insurance terms.
        categories = {}
        metadata = {
            "methodology_version": metadata.get("methodology_version"),
            "currency": metadata.get("currency", currency),
        } if metadata else {}
    try:
        incident_facts = json.loads(record.get("inputs_json") or "{}")
    except Exception:
        incident_facts = {}
    try:
        company_financial_inputs = json.loads(record.get("company_financial_inputs_json") or "{}")
    except Exception:
        company_financial_inputs = {}
    styles = _styles()
    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), rightMargin=14 * mm, leftMargin=14 * mm,
                            topMargin=14 * mm, bottomMargin=17 * mm, title=f"{case_id} - Approved Company Report",
                            author=APP_NAME, subject="Sanitized finalized incident report")
    story: list[Any] = [
        Paragraph("FINALIZED INCIDENT REPORT", styles["title"]),
        _paragraph(record.get("company_name"), styles["subtitle"]),
        _paragraph(f"Case: {case_id} · Finalized: {_report_timestamp(record.get('finalized_at'))}", styles["muted"]),
        Spacer(1, 4 * mm),
        _paragraph(record.get("title"), styles["case_title"]),
        _paragraph(f"Priority: {record.get('priority')} · Status: {record.get('status')}", styles["body"]),
        Paragraph("Approved Incident Summary", styles["section"]),
        _paragraph(record.get("approved_summary"), styles["body"]),
        Paragraph("NIST SP 800-30 Scenario Risk Assessment", styles["section"]),
    ]
    risk_rows = [
        [_paragraph("Element", styles["table_header"]), _paragraph("Approved assessment", styles["table_header"])],
        [_paragraph("Threat source and event", styles["table_cell"]), _paragraph(f"{record.get('threat_source') or ''} · {record.get('threat_event') or ''}", styles["table_cell"])],
        [_paragraph("Existing controls", styles["table_cell"]), _paragraph(record.get("existing_controls"), styles["table_cell"])],
        [_paragraph("Control effectiveness", styles["table_cell"]), _paragraph(f"{float(record.get('control_effectiveness') or 0)*100:.1f}%", styles["table_cell"])],
        [_paragraph("Likelihood", styles["table_cell"]), _paragraph(record.get("likelihood"), styles["table_cell"])],
        [_paragraph("Adverse impact", styles["table_cell"]), _paragraph(record.get("adverse_impact"), styles["table_cell"])],
        [_paragraph("Overall risk", styles["table_cell"]), _paragraph(record.get("overall_risk"), styles["table_cell"])],
        [_paragraph("Recommended corrective actions", styles["table_cell"]), _paragraph(record.get("recommended_actions"), styles["table_cell"])],
    ]
    story.append(_table(risk_rows, [70 * mm, 175 * mm]))
    story.append(Paragraph("Incident Operational Facts", styles["section"]))
    operational_rows = [[_paragraph("Operational fact", styles["table_header"]), _paragraph("SOC-approved value", styles["table_header"])]]
    fact_specs = [
        ("Business downtime (hours)", "downtime_hours", "number"),
        ("Degraded-operation hours", "degraded_hours", "number"),
        ("Emergency cloud failover hours", "cloud_failover_hours", "number"),
        ("External DFIR hours", "external_dfir_hours", "number"),
        ("Internal IT overtime hours", "internal_overtime_hours", "number"),
        ("External legal hours", "legal_hours", "number"),
        ("Exposure Status", "exposure_status", "text"),
        ("Confirmed exposed records", "confirmed_exposed_records", "number"),
        ("Asset IDs requiring restoration", "restore_asset_ids", "list"),
        ("Asset IDs requiring replacement", "replace_asset_ids", "list"),
    ]
    for label, key, kind in fact_specs:
        value = incident_facts.get(key)
        if key == "confirmed_exposed_records" and value is None:
            value = incident_facts.get("exposed_records", 0)
        if kind == "number":
            display = f"{float(value or 0):,.2f}"
        elif kind == "list":
            display = ", ".join(value or []) if isinstance(value, list) else str(value or "None recorded")
            display = display or "None recorded"
        else:
            display = str(value or "No Evidence")
        operational_rows.append([_paragraph(label, styles["table_cell"]), _paragraph(display, styles["table_cell"])])
    story.append(_table(operational_rows, [125 * mm, 120 * mm]))
    if viewer_role == "Organization (Company User)" and company_financial_inputs:
        story.append(Paragraph("Organization-Supplied Incident Financial Inputs", styles["section"]))
        expense_rows = [[_paragraph("Financial input", styles["table_header"]), _paragraph("Amount", styles["table_header"])]]
        for label, key in [
            ("Expedited logistics expense", "expedited_logistics_cost"),
            ("Confirmed SLA penalties", "confirmed_sla_penalties"),
            ("Confirmed SLA rebates", "confirmed_sla_rebates"),
            ("Confirmed regulatory fine", "confirmed_regulatory_fine"),
            ("Potential / unassessed regulatory exposure (conditional)", "potential_regulatory_exposure"),
        ]:
            expense_rows.append([_paragraph(label, styles["table_cell"]), _paragraph(money(company_financial_inputs.get(key, 0), currency), styles["table_cell"])])
        story.append(_table(expense_rows, [125 * mm, 120 * mm]))
        if float(company_financial_inputs.get("gross_loss_override", 0) or 0) > 0:
            story.append(_paragraph(
                f"Audited gross-loss override: {money(company_financial_inputs.get('gross_loss_override'), currency)}. Reason: {company_financial_inputs.get('gross_loss_override_reason') or 'Not supplied'}.",
                styles["body"],
            ))
    story.append(Paragraph("Financial Impact", styles["section"]))
    if record.get("net_company_loss") is None:
        story.append(_paragraph("The Organization has not yet recalculated this incident using the current per-incident methodology and company dataset.", styles["body"]))
    else:
        financial_rows = [
            [_paragraph("Measure", styles["table_header"]), _paragraph("Calculated value", styles["table_header"])],
            [_paragraph("Gross incident loss", styles["table_cell"]), _paragraph(money(record.get("gross_incident_loss") or 0, currency), styles["table_cell"])],
            [_paragraph("Insurance recovery", styles["table_cell"]), _paragraph(money(record.get("insurance_recovery") or 0, currency), styles["table_cell"])],
            [_paragraph("Net company loss", styles["table_cell"]), _paragraph(money(record.get("net_company_loss") or 0, currency), styles["table_cell"])],
        ]
        story.append(_table(financial_rows, [125 * mm, 120 * mm]))
    if viewer_role == "Organization (Company User)" and metadata.get("potential_regulatory_exposure", 0) > 0:
        story.append(_paragraph(
            f"Potential / unassessed regulatory exposure (conditional; excluded from gross and net loss): {money(metadata.get('potential_regulatory_exposure', 0), currency)}.",
            styles["body"],
        ))
    if categories:
        category_rows = [[_paragraph("Loss category", styles["table_header"]), _paragraph("Estimated amount", styles["table_header"])]]
        for name, value in categories.items():
            category_rows.append([_paragraph(name, styles["table_cell"]), _paragraph(money(value, currency), styles["table_cell"])])
        story.append(Spacer(1, 3 * mm))
        story.append(_table(category_rows, [165 * mm, 80 * mm]))
        if viewer_role == "Organization (Company User)":
            insurance_rows = [
                [_paragraph("Insurance calculation input", styles["table_header"]), _paragraph("Amount", styles["table_header"])],
                [_paragraph("Eligible loss", styles["table_cell"]), _paragraph(money(metadata.get("eligible_loss", record.get("gross_incident_loss") or 0), currency), styles["table_cell"])],
                [_paragraph("Policy deductible", styles["table_cell"]), _paragraph(money(metadata.get("policy_deductible", 0), currency), styles["table_cell"])],
                [_paragraph("Policy coverage limit", styles["table_cell"]), _paragraph(money(metadata.get("coverage_limit", 0), currency), styles["table_cell"])],
            ]
            story.append(Spacer(1, 3 * mm))
            story.append(_table(insurance_rows, [125 * mm, 120 * mm]))
    if viewer_role == "Organization (Company User)" and metadata.get("gross_loss_override"):
        story.append(_paragraph(
            f"Audited gross-loss override applied: {money(metadata.get('gross_loss_override'), currency)}. Reason: {metadata.get('gross_loss_override_reason') or 'Not supplied'}.",
            styles["body"],
        ))
    if viewer_role == "Organization (Company User)":
        for note in metadata.get("formula_notes", []):
            story.append(_paragraph("• " + note, styles["small"]))
    else:
        story.append(_paragraph(
            "The SOC-facing report includes calculated incident totals only. Financial assumptions, "
            "category amounts, insurance terms and calculation formulas are restricted to the Organization.",
            styles["small"],
        ))
    story.append(Spacer(1, 4 * mm))
    story.append(_paragraph("This report contains only information approved for organization sharing. It excludes raw alerts, internal SOC notes, restricted technical evidence and case-editing history. Financial figures are estimates based on the organization's submitted assumptions and require validation against actual invoices, insurance terms and accounting records.", styles["small"]))
    doc.build(story, onFirstPage=_page_footer, onLaterPages=_page_footer)
    return buffer.getvalue()


def render_reports() -> None:
    """Render the Streamlit report page; imports stay local for testable PDF generation."""
    import streamlit as st
    from modules.ui import page_header, section_heading

    page_header("Incident Reports", "Generate print-ready PDF reports from saved incident records")
    company_id = st.session_state.get("active_company_id")
    if not company_id:
        st.warning("Select a target organization in the sidebar to view its reports.")
        return
    cases = get_cases(company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    if cases.empty:
        st.info("No incident cases are available to report on.")
        return

    section_heading("Generate Case Report", "The report is compiled from the selected case's current SQLite records")
    case_id = st.selectbox("Select incident case", cases["case_id"].astype(str).tolist(), key="report_case_id")
    case = get_case(case_id, company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    if not case:
        st.error("The selected incident case could not be found.")
        return

    alerts = get_case_alerts(case_id, company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    notes = get_case_notes(case_id, company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    engine_result = get_saved_financial_result(case_id, company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    summary_cols = st.columns(4)
    summary_cols[0].metric("Case status", case.get("status") or "—")
    summary_cols[1].metric("Linked alerts", len(alerts))
    summary_cols[2].metric("Investigation notes", len(notes))
    if engine_result:
        currency = engine_result.get("metadata", {}).get("currency") or "USD"
        summary_cols[3].metric("Calculated net company loss", money(engine_result.get("net_company_loss", 0), currency))
    else:
        summary_cols[3].metric("Company calculation", "Pending")

    st.markdown(f"**{case.get('title') or 'Untitled incident'}** · Owner: {case.get('owner') or '—'}")
    st.caption(f"Next review action: {case.get('next_review_action') or 'Not specified'}")
    try:
        pdf_bytes = build_case_pdf(case_id, company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
        if not pdf_bytes.startswith(b"%PDF"):
            raise RuntimeError("The generated file did not have a valid PDF signature.")
        st.download_button(
            "Generate and download PDF report",
            data=pdf_bytes,
            file_name=f"{case_id}_incident_report.pdf",
            mime="application/pdf",
            type="primary",
            use_container_width=True,
        )
    except Exception as exc:
        st.error(f"Could not generate the PDF report: {exc}")

    if case.get("finalized_at") and case.get("approved_for_company"):
        st.markdown("### Approved company-facing report")
        st.caption("This version excludes raw alerts, internal SOC notes and restricted technical evidence.")
        try:
            company_pdf = build_company_case_pdf(case_id, company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
            st.download_button(
                "Download sanitized company report", data=company_pdf,
                file_name=f"{case_id}_approved_company_report.pdf", mime="application/pdf",
                use_container_width=True,
            )
        except Exception as exc:
            st.error(f"Could not generate the approved company report: {exc}")
