"""Read-only SOC view of per-incident company calculations."""
from __future__ import annotations

import streamlit as st

from modules.database import get_cases
from modules.financial_engine import get_saved_financial_result
from modules.ui import page_header, section_heading
from modules.utils import money


def render_financial_impact() -> None:
    page_header(
        "Financial Impact",
        "Read-only single-incident results. Company financial rates, policy terms and dataset records remain inaccessible to SOC users.",
    )
    company_id = st.session_state.get("active_company_id")
    if not company_id:
        st.warning("Select a target organization in the sidebar before viewing its calculated results.")
        return

    viewer_user_id = st.session_state.get("authenticated_user", {}).get("user_id")
    cases = get_cases(company_id=company_id, viewer_user_id=viewer_user_id)
    if cases.empty:
        st.info("No incident cases exist for this organization yet.")
        return

    results = []
    for case in cases.to_dict(orient="records"):
        saved = get_saved_financial_result(
            str(case["case_id"]), company_id=company_id, viewer_user_id=viewer_user_id
        )
        if saved:
            results.append((case, saved))

    if not results:
        st.info(
            "No per-incident calculations are available yet. The organization user must select a finalized case and calculate it using the organization's own financial dataset."
        )
        return

    labels = {
        str(case["case_id"]): f"{case['case_id']} · {case.get('title') or 'Incident'}"
        for case, _ in results
    }
    selected_id = st.selectbox(
        "Calculated incident", list(labels), format_func=lambda x: labels[x], key="soc_financial_result_case"
    )
    case, result = next(pair for pair in results if str(pair[0]["case_id"]) == selected_id)
    metadata = result.get("metadata", {}) or {}
    currency = str(metadata.get("currency") or "USD")

    section_heading("Calculated Incident Result", str(case.get("title") or selected_id))
    kpi_cols = st.columns(3)
    kpi_cols[0].metric("Gross incident loss", money(result.get("gross_incident_loss", 0), currency))
    kpi_cols[1].metric("Insurance recovery", money(result.get("insurance_recovery", 0), currency))
    kpi_cols[2].metric("Net company loss", money(result.get("net_company_loss", 0), currency))

    st.info(
        "The SOC view is limited to the three calculated incident totals. "
        "The Organization account holds the financial rates, policy terms, cost-category breakdown, "
        "incident-specific financial inputs and calculation methodology."
    )
    st.caption(
        f"Calculation timestamp: {result.get('computed_at') or 'not available'}. "
        "No Organization financial parameters or detailed calculations are exposed in the SOC workspace."
    )
