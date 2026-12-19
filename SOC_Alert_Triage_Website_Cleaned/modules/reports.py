"""Data-driven PDF incident reports and the Streamlit report download page."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from io import BytesIO
from xml.sax.saxutils import escape
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.shapes import Drawing, String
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


def _financial_bar_chart(title: str, labels: list[str], values: list[float], axis_label: str) -> Drawing | None:
    """Build a small, print-friendly chart for the approved assessment report."""
    clean_values = []
    clean_labels = []
    for label, value in zip(labels, values):
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if number < 0 or number != number:
            continue
        clean_labels.append(str(label))
        clean_values.append(number)
    if not clean_values:
        return None

    drawing = Drawing(750, 220)
    drawing.add(String(10, 202, title, fontName="Helvetica-Bold", fontSize=10, fillColor=NAVY))
    chart = VerticalBarChart()
    chart.x = 62
    chart.y = 42
    chart.height = 140
    chart.width = 660
    chart.data = [tuple(clean_values)]
    chart.categoryAxis.categoryNames = clean_labels
    chart.categoryAxis.labels.fontName = "Helvetica"
    chart.categoryAxis.labels.fontSize = 7
    chart.categoryAxis.labels.angle = 0
    chart.categoryAxis.labels.boxAnchor = "n"
    chart.valueAxis.valueMin = 0
    maximum = max(clean_values)
    chart.valueAxis.valueMax = maximum * 1.15 if maximum > 0 else 1
    chart.valueAxis.valueStep = max(1, chart.valueAxis.valueMax / 4)
    chart.valueAxis.labels.fontName = "Helvetica"
    chart.valueAxis.labels.fontSize = 7
    chart.bars[0].fillColor = CYAN
    chart.bars[0].strokeColor = DARK_BLUE
    drawing.add(chart)
    drawing.add(String(62, 22, axis_label, fontName="Helvetica", fontSize=7, fillColor=MUTED))
    return drawing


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



def _append_five_method_assessment(
    story: list[Any], assessment: dict[str, Any], currency: str, styles: dict[str, ParagraphStyle],
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append the five agreed method outputs using the same stored assessment version."""
    if not assessment:
        return
    metadata = metadata or {}
    version = metadata.get("assessment_version") or "not recorded"
    dataset_version = metadata.get("dataset_version") or "not recorded"
    source_ref = metadata.get("dataset_reference") or "Organization financial dataset"
    story.append(Paragraph("Five-Method Financial Assessment", styles["section"]))
    story.append(_paragraph(
        f"Assessment version: {version} · Dataset: {source_ref} · Dataset version: {dataset_version} · "
        f"Calculated: {_report_timestamp(metadata.get('computed_at')) if metadata.get('computed_at') else 'timestamp recorded in assessment row'}.",
        styles["small"],
    ))

    cost = assessment.get("cost_based_accounting", {}) or {}
    story.append(Paragraph("1. Cost-Based Accounting", styles["subsection"]))
    cost_rows = [
        [_paragraph("Measure", styles["table_header"]), _paragraph("Value", styles["table_header"])],
        [_paragraph("Gross incident loss", styles["table_cell"]), _paragraph(money(cost.get("gross_incident_loss", 0), currency), styles["table_cell"])],
        [_paragraph("Insurance recovery", styles["table_cell"]), _paragraph(money(cost.get("insurance_recovery", 0), currency), styles["table_cell"])],
        [_paragraph("Net company loss", styles["table_cell"]), _paragraph(money(cost.get("net_company_loss", 0), currency), styles["table_cell"])],
    ]
    story.append(_table(cost_rows, [125 * mm, 120 * mm]))

    bia = assessment.get("business_impact_analysis", {}) or {}
    story.append(Paragraph("2. Time-Phased Business Impact Analysis (BIA)", styles["subsection"]))
    story.append(_paragraph(bia.get("formula", "BIA results unavailable."), styles["small"]))
    bia_rows = [[_paragraph("Horizon / output", styles["table_header"]), _paragraph("Value", styles["table_header"])]]
    for horizon, amount in (bia.get("cumulative_loss") or {}).items():
        bia_rows.append([_paragraph(horizon, styles["table_cell"]), _paragraph(money(amount, currency), styles["table_cell"])])
    if bia.get("actual_incident_duration_loss") is not None:
        bia_rows.append([_paragraph("Actual incident-duration loss", styles["table_cell"]), _paragraph(money(bia.get("actual_incident_duration_loss"), currency), styles["table_cell"])])
    bia_rows.append([_paragraph("Actual disruption hours", styles["table_cell"]), _paragraph(_safe_text(bia.get("actual_incident_duration_hours"), "0"), styles["table_cell"])])
    story.append(_table(bia_rows, [125 * mm, 120 * mm]))
    bia_horizons = bia.get("cumulative_loss") or {}
    bia_chart = _financial_bar_chart(
        "Cumulative BIA loss by disruption horizon",
        list(bia_horizons.keys()), list(bia_horizons.values()), f"Loss ({currency})",
    )
    if bia_chart:
        story.append(Spacer(1, 2 * mm))
        story.append(bia_chart)
    breaches = bia.get("recovery_objective_breaches") or []
    story.append(_paragraph("Recovery objective breaches: " + (_safe_text(breaches, "None") if breaches else "None"), styles["small"]))

    fair = assessment.get("fair_loss_magnitude", {}) or {}
    story.append(Paragraph("3. FAIR Loss Magnitude", styles["subsection"]))
    story.append(_paragraph(fair.get("formula", "FAIR loss magnitude results unavailable."), styles["small"]))
    range_rows = [[_paragraph("Loss range", styles["table_header"]), _paragraph("Minimum", styles["table_header"]), _paragraph("Most likely", styles["table_header"]), _paragraph("Maximum", styles["table_header"])]]
    for label, key in (("Primary loss", "primary_loss_range"), ("Secondary loss", "secondary_loss_range"), ("Total loss magnitude", "total_loss_magnitude_range")):
        values = fair.get(key) or {}
        range_rows.append([
            _paragraph(label, styles["table_cell"]),
            _paragraph(money(values.get("minimum", 0), currency), styles["table_cell"]),
            _paragraph(money(values.get("most_likely", 0), currency), styles["table_cell"]),
            _paragraph(money(values.get("maximum", 0), currency), styles["table_cell"]),
        ])
    story.append(_table(range_rows, [70 * mm, 58 * mm, 58 * mm, 59 * mm]))
    total_range = fair.get("total_loss_magnitude_range") or {}
    fair_chart = _financial_bar_chart(
        "FAIR total loss magnitude range",
        ["Minimum", "Most likely", "Maximum"],
        [total_range.get("minimum", 0), total_range.get("most_likely", 0), total_range.get("maximum", 0)],
        f"Loss ({currency})",
    )
    if fair_chart:
        story.append(Spacer(1, 2 * mm))
        story.append(fair_chart)
    if fair.get("scope_note"):
        story.append(_paragraph(fair.get("scope_note"), styles["small"]))

    mam = assessment.get("fair_mam_materiality", {}) or {}
    story.append(Paragraph("4. FAIR-MAM Materiality Assessment", styles["subsection"]))
    story.append(_paragraph(mam.get("formula", "FAIR-MAM results unavailable."), styles["small"]))
    mam_rows = [
        [_paragraph("Measure", styles["table_header"]), _paragraph("Value", styles["table_header"])],
        [_paragraph("Materiality classification", styles["table_cell"]), _paragraph(mam.get("materiality_classification", "Not available"), styles["table_cell"])],
        [_paragraph("Weighted materiality assessment", styles["table_cell"]), _paragraph(money(mam.get("weighted_materiality_value", 0), currency), styles["table_cell"])],
        [_paragraph("Aggregated value", styles["table_cell"]), _paragraph(money(mam.get("aggregated_materiality_value", 0), currency), styles["table_cell"])],
        [_paragraph("Related-incident loss in aggregation window", styles["table_cell"]), _paragraph(money(mam.get("related_incident_aggregated_loss", 0), currency), styles["table_cell"])],
    ]
    story.append(_table(mam_rows, [125 * mm, 120 * mm]))
    story.append(_paragraph("Exceeded thresholds: " + (", ".join(mam.get("exceeded_thresholds", [])) or "None"), styles["small"]))
    if mam.get("threshold_rule"):
        story.append(_paragraph(mam.get("threshold_rule"), styles["small"]))

    monte = assessment.get("monte_carlo_simulation", {}) or {}
    story.append(Paragraph("5. Monte Carlo Simulation", styles["subsection"]))
    story.append(_paragraph(monte.get("formula", "Monte Carlo simulation results unavailable."), styles["small"]))
    mc_rows = [
        [_paragraph("Measure", styles["table_header"]), _paragraph("Value", styles["table_header"])],
        [_paragraph("Mean financial loss", styles["table_cell"]), _paragraph(money(monte.get("mean_financial_loss", 0), currency), styles["table_cell"])],
        [_paragraph("Standard deviation", styles["table_cell"]), _paragraph(money(monte.get("standard_deviation", 0), currency), styles["table_cell"])],
        *[[_paragraph(p, styles["table_cell"]), _paragraph(money(monte.get(p, 0), currency), styles["table_cell"])] for p in ("P50", "P90", "P95")],
        [_paragraph("Deductible exceedance probability", styles["table_cell"]), _paragraph(f"{100 * float(monte.get('deductible_exceedance_probability', 0) or 0):.2f}%", styles["table_cell"])],
        [_paragraph("Materiality exceedance probability", styles["table_cell"]), _paragraph((f"{100 * float(monte.get('materiality_exceedance_probability')):.2f}%" if monte.get("materiality_exceedance_probability") is not None else "Not configured"), styles["table_cell"])],
        [_paragraph("Iterations / random seed", styles["table_cell"]), _paragraph(f"{_safe_text(monte.get('simulation_iteration_count'))} / {_safe_text(monte.get('random_seed'))}", styles["table_cell"])],
    ]
    story.append(_table(mc_rows, [125 * mm, 120 * mm]))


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
                "The SOC report contains the five method results and approved financial summaries. Organization rates, "
                "invoice records, private policy terms and detailed calculation inputs remain restricted.",
                styles["body"],
            ))
        report_metadata = {**engine_metadata, "computed_at": engine_result.get("computed_at")}
        _append_five_method_assessment(
            story, engine_result.get("assessment_results", {}), engine_currency, styles, report_metadata
        )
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
    engine_result = get_saved_financial_result(case_id, company_id=company_id, viewer_user_id=viewer_user_id)
    if engine_result:
        categories = engine_result.get("categories", {}) or {}
        metadata = engine_result.get("metadata", {}) or {}
        record["gross_incident_loss"] = engine_result.get("gross_incident_loss")
        record["insurance_recovery"] = engine_result.get("insurance_recovery")
        record["net_company_loss"] = engine_result.get("net_company_loss")
    else:
        categories = {}
        metadata = {}
        record["gross_incident_loss"] = None
        record["insurance_recovery"] = None
        record["net_company_loss"] = None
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
        ("Data loss (hours)", "data_loss_hours", "number"),
        ("Internal IT overtime hours", "internal_overtime_hours", "number"),
        ("External DFIR hours", "external_dfir_hours", "number"),
        ("External legal hours", "legal_hours", "number"),
        ("Exposure Status", "exposure_status", "text"),
        ("Confirmed exposed records", "confirmed_exposed_records", "number"),
        ("Asset IDs requiring restoration", "restore_asset_ids", "list"),
        ("Asset IDs requiring replacement", "replace_asset_ids", "list"),
        ("Confirmed SLA penalties", "confirmed_sla_penalties", "number"),
        ("Confirmed SLA rebates", "confirmed_sla_rebates", "number"),
        ("Confirmed regulatory fines", "confirmed_regulatory_fine", "number"),
        ("Expedited logistics costs", "expedited_logistics_cost", "number"),
        ("Non-overlapping operational states confirmed", "non_overlapping_states_confirmed", "text"),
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
        elif key == "non_overlapping_states_confirmed":
            display = "Confirmed" if value else "Not recorded"
        else:
            display = str(value or "No Evidence")
        operational_rows.append([_paragraph(label, styles["table_cell"]), _paragraph(display, styles["table_cell"])])
    story.append(_table(operational_rows, [125 * mm, 120 * mm]))
    if viewer_role == "Organization (Company User)" and company_financial_inputs:
        story.append(Paragraph("Organization-Supplied Incident Financial Inputs", styles["section"]))
        expense_rows = [[_paragraph("Financial input", styles["table_header"]), _paragraph("Amount", styles["table_header"])]]
        for label, key in [
            ("Customer compensation estimate", "customer_compensation"),
            ("Additional legal claims / defense estimate", "legal_claims"),
            ("Potential / unassessed regulatory exposure (conditional)", "potential_regulatory_exposure"),
        ]:
            expense_rows.append([_paragraph(label, styles["table_cell"]), _paragraph(money(company_financial_inputs.get(key, 0), currency), styles["table_cell"])])
        story.append(_table(expense_rows, [125 * mm, 120 * mm]))
        if float(company_financial_inputs.get("gross_loss_override", 0) or 0) > 0:
            story.append(_paragraph(
                f"Audited gross-loss override: {money(company_financial_inputs.get('gross_loss_override'), currency)}. Reason: {company_financial_inputs.get('gross_loss_override_reason') or 'Not supplied'}.",
                styles["body"],
            ))
        invoice_overrides = company_financial_inputs.get("invoice_overrides") or {}
        approved_invoices = [
            (key, item) for key, item in invoice_overrides.items()
            if str((item or {}).get("approval_status", "")) == "Approved"
        ]
        if approved_invoices:
            story.append(Paragraph("Approved Invoice and Settlement Overrides", styles["subsection"]))
            invoice_rows = [[
                _paragraph("Override", styles["table_header"]),
                _paragraph("Approved amount", styles["table_header"]),
                _paragraph("Source reference", styles["table_header"]),
                _paragraph("Approved by / timestamp", styles["table_header"]),
            ]]
            invoice_labels = {
                "dfir": "DFIR invoice", "legal": "Legal invoice", "recovery": "Recovery invoice",
                "logistics": "Logistics invoice", "insurance_settlement": "Insurance settlement",
            }
            for key, item in approved_invoices:
                invoice_rows.append([
                    _paragraph(invoice_labels.get(key, key), styles["table_cell"]),
                    _paragraph(money(item.get("amount", 0), currency), styles["table_cell"]),
                    _paragraph(item.get("reference") or "Not supplied", styles["table_cell"]),
                    _paragraph(f"{item.get('approved_by') or 'Not recorded'} · {_report_timestamp(item.get('approved_at')) if item.get('approved_at') else 'timestamp not recorded'}", styles["table_cell"]),
                ])
            story.append(_table(invoice_rows, [48 * mm, 42 * mm, 72 * mm, 83 * mm]))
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
        cost_chart = _financial_bar_chart(
            "Gross incident loss by cost category", list(categories.keys()), list(categories.values()), f"Amount ({currency})"
        )
        if cost_chart:
            story.append(Spacer(1, 2 * mm))
            story.append(cost_chart)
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
            "The SOC-facing report includes all five method results and financial summaries. Company rates, "
            "invoice records, private insurance terms and detailed calculation inputs remain restricted.",
            styles["small"],
        ))
    if engine_result:
        report_metadata = {**metadata, "computed_at": engine_result.get("computed_at")}
        _append_five_method_assessment(
            story, engine_result.get("assessment_results", {}), currency, styles, report_metadata
        )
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
