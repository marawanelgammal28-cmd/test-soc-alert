"""Shared visual components and layout helpers."""
from html import escape
from pathlib import Path

import streamlit as st

from config import APP_DESCRIPTION, APP_NAME, APP_SUBTITLE, BRAND_ICON_PATH, CSS_PATH


LIGHT_THEME_CSS = """
:root, [data-testid="stAppViewContainer"] {
  color-scheme:light;
  --background-color:#f4f7fb;
  --secondary-background-color:#ffffff;
  --text-color:#1d2939;
  --primary-color:#087f9d;
  --border-color:#d6e0eb;
}
html, body, .stApp, [data-testid="stAppViewContainer"], [data-testid="stMain"],
[data-testid="stMainBlockContainer"], [data-testid="stMarkdownContainer"] { background:#f4f7fb !important; color:#1d2939 !important; }
p, li, label, [data-testid="stWidgetLabel"] p, [data-testid="stMarkdownContainer"] p,
[data-testid="stMarkdownContainer"] li { color:#1d2939; }
[data-testid="stMain"] { background:#f4f7fb !important; }
[data-testid="stSidebar"], [data-testid="stSidebarContent"] { background:#ffffff !important; border-right-color:#d7e0eb !important; }
.sidebar-brand-title { color:#172638 !important; }
.sidebar-brand-sub { color:#087f9d !important; }
.sidebar-brand-rule, .page-heading { border-color:#d4deea !important; background-color:transparent !important; }
[data-testid="stSidebar"] [data-testid="stButton"] button { color:#344054 !important; }
[data-testid="stSidebar"] [data-testid="stButton"] button:hover { background:#edf3f8 !important; border-color:#d6e0eb !important; color:#152638 !important; }
[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"] { background:#e8f4f8 !important; border-left-color:#0886a5 !important; color:#12384a !important; }
[data-testid="stSidebar"] [data-testid="stButton"] button[kind="primary"] p { color:#12384a !important; }
.product-brand-title, .page-title, .section-heading, .reference-panel-heading, .reference-progress-head, .reference-activity-title, .reference-domain-label { color:#172638 !important; }
.product-brand-tagline { color:#087f9d !important; }
.product-brand-description { color:#315c73 !important; }
.reference-kpi { background:linear-gradient(145deg,#ffffff 0%,#f0f5f9 100%) !important; border-color:#d8e1eb !important; box-shadow:0 5px 16px rgba(24,45,70,.07) !important; }
.reference-kpi-ring { box-shadow:none !important; }
.reference-kpi-ring-core, .reference-domain-core { background:#ffffff !important; border-color:#e2e8f0 !important; }
.reference-kpi-label { color:#25364a !important; }
[data-testid="stVerticalBlockBorderWrapper"], [data-testid="stForm"], [data-testid="stExpander"], [data-testid="stMetric"] { background:#ffffff !important; background-image:none !important; border-color:#d6e0eb !important; box-shadow:0 3px 12px rgba(24,45,70,.045) !important; }
[data-testid="stTextInput"] input, [data-testid="stTextArea"] textarea, [data-testid="stNumberInput"] input,
[data-testid="stSelectbox"] [data-baseweb="select"] > div, [data-testid="stMultiSelect"] [data-baseweb="select"] > div,
[data-testid="stDateInput"] input { background:#ffffff !important; color:#182536 !important; border-color:#c8d4e2 !important; }
[data-testid="stTextInput"] input::placeholder, [data-testid="stTextArea"] textarea::placeholder { color:#77869a !important; }
[data-testid="stMain"] [data-testid="stButton"] button[kind="secondary"] { background:#ffffff !important; border-color:#cbd6e2 !important; color:#26384b !important; }
[data-testid="stMain"] [data-testid="stButton"] button[kind="primary"], [data-testid="stFormSubmitButton"] button, [data-testid="stDownloadButton"] button { background:linear-gradient(100deg,#087694,#0b91a9) !important; border-color:#138ba8 !important; color:#ffffff !important; }
[data-testid="stMetricValue"] { color:#087f9d !important; }
[data-testid="stMetricLabel"] { color:#48586d !important; }
[data-testid="stDataFrame"], [data-testid="stDataEditor"] { border-color:#d5dfeb !important; color:#172638 !important; }
[data-testid="stAlert"] { border-color:#d5dfeb !important; color:#26384b !important; }
[data-testid="stTabs"] button, [data-testid="stRadio"] label, [data-testid="stCheckbox"] label,
[data-testid="stToggle"] label, [data-testid="stExpander"] summary, [data-testid="stFileUploader"] label { color:#26384b !important; }
[data-testid="stSelectbox"] svg, [data-testid="stMultiSelect"] svg { fill:#344054 !important; }
hr { border-color:#d5dfeb !important; }
div[data-baseweb="popover"] *, ul[data-testid="stSelectboxVirtualDropdown"] * { color:#172638 !important; }
"""


def apply_theme(theme: str = "dark") -> None:
    try:
        css = Path(CSS_PATH).read_text(encoding="utf-8")
        if str(theme).lower() == "light":
            css += "\n" + LIGHT_THEME_CSS
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
    except OSError:
        pass


def page_header(title: str, subtitle: str = "") -> None:
    icon_col, brand_col = st.columns([0.78, 8], vertical_alignment="center")
    with icon_col:
        if Path(BRAND_ICON_PATH).is_file():
            st.image(str(BRAND_ICON_PATH), width=78)
    with brand_col:
        st.markdown(
            "<div class='product-brand-title'>" + escape(APP_NAME) + "</div>"
            "<div class='product-brand-tagline'>" + escape(APP_SUBTITLE) + "</div>"
            "<div class='product-brand-description'>" + escape(APP_DESCRIPTION) + "</div>",
            unsafe_allow_html=True,
        )
    st.markdown(
        "<div class='page-heading'><div class='page-title'>" + escape(title) + "</div>"
        "<div class='page-subtitle'>" + escape(subtitle) + "</div></div>",
        unsafe_allow_html=True,
    )


def metric_card(label: str, value: int | str, helper: str, accent: str = "cyan", icon: str = "◉") -> None:
    safe_accent = accent if accent in {"cyan", "pink", "lime", "purple", "blue", "orange"} else "cyan"
    st.markdown(
        f"<div class='metric-card accent-{safe_accent}'><div class='metric-top'><span>{label}</span><span class='metric-icon'>{icon}</span></div>"
        f"<div class='metric-value'>{value}</div><div class='metric-helper'>{helper}</div><div class='metric-glow'></div></div>",
        unsafe_allow_html=True,
    )


def section_heading(title: str, hint: str | None = None) -> None:
    suffix = f"<span>{escape(hint)}</span>" if hint else ""
    st.markdown(f"<div class='section-heading'><strong>{escape(title)}</strong>{suffix}</div>", unsafe_allow_html=True)
