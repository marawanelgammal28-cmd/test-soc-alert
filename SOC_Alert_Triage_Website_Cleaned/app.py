from __future__ import annotations

import streamlit as st

from config import APP_NAME, BRAND_ICON_PATH
from modules.database import init_db
from modules.tenancy import init_tenant_schema
from modules.auth_ui import render_auth_gate, logout
from modules.ui import apply_theme
from modules.tenancy import list_companies

st.set_page_config(page_title=APP_NAME, page_icon="🛡️", layout="wide", initial_sidebar_state="expanded")
init_db()
init_tenant_schema()

if not render_auth_gate():
    st.stop()

user = st.session_state["authenticated_user"]
role = user.get("role")
is_analyst = role == "SOC Analyst"

ANALYST_ROUTES = {
    "Dashboard": "Dashboard",
    "Alert Management": "Alert Management",
    "Alert Investigation": "Alert Investigation",
    "Incident Management": "Cases",
    "Financial Impact": "Financial Impact",
    "Incident Reports": "Reports",
    "Threat & Incident Analytics": "Threat Analytics",
    "Settings": "Settings",
}
ORGANIZATION_ROUTES = {
    "Organization Dashboard": "Org Dashboard",
    "Organization Datasets": "Org Datasets",
    "Finalized Cases": "Org Finalized Cases",
    "Financial Impact": "Org Financial Impact",
}
PAGE_ROUTES = ANALYST_ROUTES if is_analyst else ORGANIZATION_ROUTES


def _set_page(page_name: str) -> None:
    st.session_state["active_page"] = page_name


def _nav_button(label: str, page_name: str, active_page: str, icon: str = "") -> None:
    active = active_page == page_name
    prefix = "▌" if active else (icon or "·")
    st.button(
        f"{prefix}   {label}",
        key=f"sidebar_nav_{page_name.lower().replace(' ', '_')}",
        type="primary" if active else "secondary",
        use_container_width=True,
        on_click=_set_page,
        args=(page_name,),
    )


if "active_page" not in st.session_state or st.session_state["active_page"] not in PAGE_ROUTES:
    st.session_state["active_page"] = "Dashboard" if is_analyst else "Organization Dashboard"

with st.sidebar:
    brand_icon_col, brand_text_col = st.columns([0.9, 2.5], vertical_alignment="center", gap="small")
    with brand_icon_col:
        st.image(str(BRAND_ICON_PATH), width=48)
    with brand_text_col:
        st.markdown(
            "<div class='sidebar-brand-title'>SOC ALERT TRIAGE</div>"
            "<div class='sidebar-brand-sub'>FINANCIAL IMPACT</div>",
            unsafe_allow_html=True,
        )
    st.markdown("<div class='sidebar-brand-rule'></div>", unsafe_allow_html=True)
    st.caption(f"Signed in as **{user.get('username')}**")
    st.caption("SOC Analyst" if is_analyst else "Organization User")
    if is_analyst:
        companies = list_companies(viewer_user_id=user.get("user_id"))
        if not companies.empty:
            company_ids = companies["company_id"].astype(str).tolist()
            company_names = {str(row.company_id): str(row.company_name) for row in companies.itertuples()}
            stored_target = st.session_state.get("sidebar_target_company", "")
            if stored_target not in company_ids:
                stored_target = ""
                st.session_state["sidebar_target_company"] = ""
            selected_target = st.selectbox(
                "Target organization (required before ingestion)",
                [""] + company_ids,
                index=( [""] + company_ids).index(stored_target),
                format_func=lambda value: "Select target organization" if not value else company_names.get(value, value),
                key="sidebar_target_company",
            )
            if selected_target:
                st.session_state["active_company_id"] = selected_target
            else:
                st.session_state.pop("active_company_id", None)
        else:
            st.session_state.pop("active_company_id", None)
            st.warning("No organization exists yet. Create one in Settings before ingesting telemetry.")
    st.markdown("<div class='sidebar-brand-rule'></div>", unsafe_allow_html=True)

    active_page = st.session_state["active_page"]
    if is_analyst:
        _nav_button("Dashboard", "Dashboard", active_page, "▦")
        _nav_button("Alert Management", "Alert Management", active_page, "♧")
        _nav_button("Alert Investigation", "Alert Investigation", active_page, "⌕")
        _nav_button("Incident Management", "Incident Management", active_page, "▤")
        _nav_button("Financial Impact", "Financial Impact", active_page, "▧")
        _nav_button("Incident Reports", "Incident Reports", active_page, "▤")
        _nav_button("Threat & Incident Analytics", "Threat & Incident Analytics", active_page, "▥")
        _nav_button("Settings", "Settings", active_page, "⚙")
    else:
        _nav_button("Dashboard", "Organization Dashboard", active_page, "▦")
        _nav_button("My Datasets", "Organization Datasets", active_page, "▤")
        _nav_button("Finalized Cases", "Finalized Cases", active_page, "▣")
        _nav_button("Financial Impact", "Financial Impact", active_page, "▧")
    st.markdown("<div class='sidebar-brand-rule'></div>", unsafe_allow_html=True)
    st.toggle("Light mode", key="light_mode_toggle")
    if st.button("Sign out", use_container_width=True, key="sign_out_button"):
        logout()

apply_theme("light" if st.session_state.get("light_mode_toggle", False) else "dark")
route = PAGE_ROUTES.get(st.session_state["active_page"])

if is_analyst and not st.session_state.get("active_company_id") and route != "Settings":
    st.warning("Select a target organization in the sidebar before viewing SOC operational data or ingesting telemetry. This prevents records from different organizations being mixed.")
    st.stop()

if is_analyst:
    if route == "Dashboard":
        from modules.dashboard import render_dashboard
        render_dashboard()
    elif route in {"Alert Management", "Alert Investigation"}:
        from modules.alert_triage import render_alert_management, render_alert_investigation
        if route == "Alert Management":
            render_alert_management()
        else:
            render_alert_investigation()
    elif route == "Threat Analytics":
        from modules.threat_analytics import render_threat_analytics
        render_threat_analytics()
    elif route == "Cases":
        from modules.case_management import render_case_management
        render_case_management("Incident Management")
    elif route == "Financial Impact":
        from modules.financial_impact import render_financial_impact
        render_financial_impact()
    elif route == "Reports":
        from modules.reports import render_reports
        render_reports()
    elif route == "Settings":
        from modules.settings import render_settings
        render_settings()
else:
    from modules.organization_portal import (
        render_organization_dashboard, render_organization_datasets,
        render_finalized_cases, render_organization_financial_impact,
    )
    if route == "Org Dashboard":
        render_organization_dashboard()
    elif route == "Org Datasets":
        render_organization_datasets()
    elif route == "Org Finalized Cases":
        render_finalized_cases()
    elif route == "Org Financial Impact":
        render_organization_financial_impact()

st.markdown(
    "<div class='reference-app-footer'>SOC Alert Triage &amp; Financial Impact · role-restricted environment</div>",
    unsafe_allow_html=True,
)
