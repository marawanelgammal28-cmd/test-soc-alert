"""Single-card authentication for SOC Analyst and Organization roles."""
from __future__ import annotations

import hmac
import streamlit as st

from config import BRAND_ICON_PATH
from modules.tenancy import (
    authenticate,
    bootstrap_key_details,
    create_user,
    get_active_user,
    register_company_user,
)

ORG_ROLE = "Organization (Company User)"
SOC_ROLE = "SOC Analyst"
ROLE_OPTIONS = [SOC_ROLE, ORG_ROLE]


def _activate_user(user: dict) -> None:
    st.session_state["authenticated_user"] = user
    st.session_state["active_page"] = "Dashboard" if user["role"] == SOC_ROLE else "Organization Dashboard"
    st.session_state.pop("active_company_id", None)
    st.rerun()


def _render_sign_in(role: str) -> None:
    with st.form("unified_sign_in_form"):
        username = st.text_input("Username", key="unified_login_username")
        password = st.text_input("Password", type="password", key="unified_login_password")
        submitted = st.form_submit_button("Sign In", type="primary", use_container_width=True)
    if submitted:
        user = authenticate(username, password, expected_role=role)
        if not user:
            st.error("The username or password is incorrect, or the account does not match the selected role.")
        else:
            _activate_user(user)


def _render_organization_signup() -> None:
    with st.form("unified_organization_signup_form"):
        company_name = st.text_input("Organization name", key="unified_org_name")
        col_a, col_b = st.columns(2)
        with col_a:
            industry = st.text_input("Industry sector", key="unified_org_industry")
            currency = st.selectbox("Company currency", ["USD", "EGP", "EUR", "GBP"], key="unified_org_currency")
        with col_b:
            jurisdiction = st.text_input("Jurisdiction", key="unified_org_jurisdiction")
            role = st.selectbox("User role", [ORG_ROLE], key="unified_org_role")
        username = st.text_input("Username", key="unified_org_username")
        password = st.text_input("Password (12+ characters)", type="password", key="unified_org_password")
        confirm = st.text_input("Password confirmation", type="password", key="unified_org_confirm")
        submitted = st.form_submit_button("Create Organization Account", type="primary", use_container_width=True)
    if submitted:
        try:
            if role != ORG_ROLE:
                raise ValueError("Select the Organization role to create a company account.")
            user = register_company_user(company_name, username, password, confirm, industry, jurisdiction, currency)
            st.success("Organization account created. Your organization now has its own isolated workspace.")
            _activate_user(user)
        except ValueError as exc:
            st.error(str(exc))
        except Exception as exc:
            st.error(f"Organization registration failed: {exc}")


def _render_soc_signup() -> None:
    key, key_source, diagnostic = bootstrap_key_details()
    if not key:
        st.warning("A private bootstrap key is required before creating a SOC Analyst account.")
        st.error(f"Configuration check: {diagnostic}")
        st.markdown("For Streamlit Community Cloud, add this exact top-level entry under **Manage app → Settings → Secrets**:")
        st.code('soc_bootstrap_key = "YOUR_PRIVATE_RANDOM_KEY"', language="toml")
        st.caption("Keep the key at the TOML root level, save the Secrets editor, and reboot this app. The key value is never displayed by the application.")
        with st.expander("Other supported setup options"):
            st.code('SOC_BOOTSTRAP_KEY = "YOUR_PRIVATE_RANDOM_KEY"', language="toml")
            st.caption("The uppercase spelling is accepted as a top-level Streamlit Secret.")
            st.code('$env:SOC_BOOTSTRAP_KEY = "YOUR_PRIVATE_RANDOM_KEY"\nstreamlit run app.py', language="powershell")
            st.caption("Local Windows PowerShell option. Do not put the real key in GitHub or the project ZIP.")
            st.code('python -c "import secrets; print(secrets.token_urlsafe(32))"', language="powershell")
        return

    st.success(f"Private bootstrap key detected from {key_source}. The key value is hidden.")
    with st.form("unified_soc_signup_form"):
        entered_key = st.text_input("Private bootstrap key", type="password", key="unified_soc_bootstrap_key")
        username = st.text_input("Analyst username", key="unified_soc_username")
        role = st.selectbox("User role", [SOC_ROLE], key="unified_soc_role")
        password = st.text_input("Password (12+ characters)", type="password", key="unified_soc_password")
        confirm = st.text_input("Password confirmation", type="password", key="unified_soc_confirm")
        submitted = st.form_submit_button("Create SOC Analyst Account", type="primary", use_container_width=True)
    if submitted:
        if not hmac.compare_digest(entered_key or "", key):
            st.error("The private bootstrap key is incorrect.")
        elif password != confirm:
            st.error("The passwords do not match.")
        elif role != SOC_ROLE:
            st.error("Only the SOC Analyst role can be created through this bootstrap process.")
        else:
            try:
                create_user(username, password, role)
                st.success("SOC Analyst account created. Switch to Sign In to access the SOC workspace.")
            except ValueError as exc:
                st.error(str(exc))
            except Exception as exc:
                st.error(f"SOC Analyst registration failed: {exc}")


AUTH_PAGE_CSS = r"""
/* Standalone authentication screen. Loaded only while the user is signed out. */
:root { color-scheme: dark; }
html, body, [data-testid="stAppViewContainer"] {
  background: #0b1423 !important;
  color: #edf5ff !important;
  font-family: Inter, "Segoe UI", Arial, sans-serif;
}
[data-testid="stMain"] {
  background:
    radial-gradient(ellipse at 13% 18%, rgba(21, 129, 163, .17), transparent 36%),
    radial-gradient(ellipse at 88% 80%, rgba(106, 74, 171, .15), transparent 35%),
    #0b1423 !important;
}
[data-testid="stHeader"], [data-testid="stToolbar"] { visibility: hidden; height: 0; }
.block-container { max-width: 1120px !important; padding: 4.2rem 1.6rem 2.2rem !important; }
.auth-eyebrow { color: #58d7e9; font-size: .68rem; font-weight: 800; letter-spacing: .19em; text-transform: uppercase; margin: .15rem 0 1rem; }
.auth-hero-title { color: #f3f8ff; font-size: clamp(2.3rem, 4.5vw, 3.65rem); line-height: 1.08; letter-spacing: -.055em; font-weight: 800; max-width: 560px; margin: .15rem 0 1.05rem; }
.auth-hero-copy { color: #9cacc1; font-size: 1rem; line-height: 1.75; max-width: 490px; margin: 0 0 1.7rem; }
.auth-feature-list { display: grid; gap: .83rem; margin: 1.5rem 0 2rem; max-width: 470px; }
.auth-feature { display: flex; align-items: center; gap: .8rem; color: #dce8f6; font-size: .88rem; }
.auth-feature-mark { width: 27px; height: 27px; display: grid; place-items: center; flex: 0 0 27px; border: 1px solid rgba(76, 207, 226, .38); border-radius: 8px; color: #5bd7e8; background: rgba(38, 166, 190, .10); font-size: .78rem; }
.auth-hero-foot { border-top: 1px solid rgba(139, 165, 194, .17); padding-top: 1.05rem; color: #778ba5; font-size: .7rem; letter-spacing: .08em; text-transform: uppercase; max-width: 470px; }
.auth-card-title { color: #f5f8fd; font-size: 1.72rem; line-height: 1.2; font-weight: 750; letter-spacing: -.035em; margin: .1rem 0 .35rem; }
.auth-card-subtitle { color: #91a4bd; font-size: .82rem; line-height: 1.5; margin: 0 0 1.35rem; }
.auth-section-label { color: #8fa3bd; font-size: .64rem; font-weight: 750; letter-spacing: .13em; text-transform: uppercase; margin: .55rem 0 .45rem; }
.auth-security-note { color: #8195af; text-align: center; font-size: .68rem; line-height: 1.5; margin: 1rem .1rem .2rem; }
[data-testid="stVerticalBlockBorderWrapper"] {
  background: linear-gradient(150deg, rgba(27, 43, 64, .98), rgba(16, 29, 47, .98)) !important;
  border: 1px solid rgba(111, 142, 177, .26) !important;
  border-radius: 20px !important;
  padding: 1.5rem 1.45rem 1.15rem !important;
  box-shadow: 0 22px 65px rgba(0, 0, 0, .28), inset 0 1px 0 rgba(255,255,255,.025) !important;
}
[data-testid="stTextInput"] label, [data-testid="stSelectbox"] label { color: #cbd8e8 !important; font-size: .77rem !important; font-weight: 600 !important; }
[data-testid="stTextInput"] input {
  min-height: 2.85rem !important; background: #0d1a2b !important; color: #f0f6ff !important;
  border: 1px solid #334a64 !important; border-radius: 9px !important;
}
[data-testid="stTextInput"] input:focus { border-color: #45c6dc !important; box-shadow: 0 0 0 1px rgba(69,198,220,.16) !important; }
[data-testid="stTextInput"] input::placeholder { color: #667d98 !important; }
[data-testid="stRadio"] div[role="radiogroup"] { gap: .38rem !important; }
[data-testid="stRadio"] div[role="radiogroup"] label {
  background: #101f32 !important; border: 1px solid #31475f !important; border-radius: 9px !important;
  padding: .48rem .7rem !important; color: #b9c9dc !important;
}
[data-testid="stRadio"] div[role="radiogroup"] label:has(input:checked) {
  background: rgba(42, 164, 189, .16) !important; border-color: #36a9c1 !important; color: #e9fbff !important;
}
[data-testid="stRadio"] div[role="radiogroup"] label p { color: inherit !important; font-size: .76rem !important; font-weight: 650 !important; }
[data-testid="stRadio"] div[role="radiogroup"] label > div:first-child { display: none; }
[data-testid="stForm"] { background: transparent !important; border: 0 !important; padding: .4rem 0 0 !important; box-shadow: none !important; }
[data-testid="stFormSubmitButton"] button {
  min-height: 2.85rem; border-radius: 9px !important; border: 1px solid #42c8dc !important;
  color: #061522 !important; background: linear-gradient(100deg, #56d8e8, #3caecc) !important;
  font-weight: 800 !important; box-shadow: 0 8px 23px rgba(32, 180, 205, .19) !important;
}
[data-testid="stFormSubmitButton"] button:hover { filter: brightness(1.08); border-color: #8beaf3 !important; }
[data-testid="stAlert"] { border-radius: 10px !important; }
[data-testid="stCaptionContainer"] p { color: #8fa3bb !important; font-size: .72rem !important; }
.auth-divider { height: 1px; background: rgba(139,165,194,.16); margin: 1rem 0; }
@media (max-width: 760px) {
  .block-container { padding: 1.5rem .85rem 1.5rem !important; }
  .auth-hero-title { font-size: 2.35rem; }
  .auth-hero-copy { font-size: .9rem; margin-bottom: .7rem; }
  .auth-feature-list, .auth-hero-foot { display: none; }
  [data-testid="stVerticalBlockBorderWrapper"] { padding: 1.15rem 1rem .95rem !important; }
}
"""


def render_auth_gate() -> bool:
    """Return True only for a valid active user; otherwise render the authentication screen."""
    session_user = st.session_state.get("authenticated_user")
    if session_user and session_user.get("user_id"):
        active = get_active_user(session_user["user_id"])
        if active:
            if active.get("role") != session_user.get("role") or active.get("company_id") != session_user.get("company_id"):
                st.session_state.pop("authenticated_user", None)
            else:
                st.session_state["authenticated_user"] = active
                return True
        else:
            st.session_state.pop("authenticated_user", None)

    st.markdown(f"<style>{AUTH_PAGE_CSS}</style>", unsafe_allow_html=True)
    left, right = st.columns([1.12, .88], gap="large", vertical_alignment="center")

    with left:
        if BRAND_ICON_PATH.is_file():
            st.image(str(BRAND_ICON_PATH), width=118)
        st.markdown(
            "<div class='auth-eyebrow'>Security Operations Platform</div>"
            "<div class='auth-hero-title'>Clarity in every alert.<br>Confidence in every response.</div>"
            "<div class='auth-hero-copy'>A focused workspace for security teams to investigate alerts, connect incidents, and understand the financial impact of cyber risk.</div>"
            "<div class='auth-feature-list'>"
            "<div class='auth-feature'><span class='auth-feature-mark'>✓</span><span>Investigate and prioritize security alerts</span></div>"
            "<div class='auth-feature'><span class='auth-feature-mark'>↗</span><span>Correlate related activity into incident cases</span></div>"
            "<div class='auth-feature'><span class='auth-feature-mark'>◎</span><span>Assess operational and financial exposure</span></div>"
            "</div>"
            "<div class='auth-hero-foot'>Role-based access &nbsp; • &nbsp; Isolated workspaces &nbsp; • &nbsp; Secure operations</div>",
            unsafe_allow_html=True,
        )

    with right:
        with st.container(border=True):
            st.markdown(
                "<div class='auth-card-title'>Welcome back</div>"
                "<div class='auth-card-subtitle'>Sign in or create an account to continue to your workspace.</div>",
                unsafe_allow_html=True,
            )
            st.markdown("<div class='auth-section-label'>Choose your workspace</div>", unsafe_allow_html=True)
            role = st.radio(
                "Account role", ROLE_OPTIONS, horizontal=True, key="unified_auth_role",
                format_func=lambda value: "Organization" if value == ORG_ROLE else value,
                label_visibility="collapsed",
            )
            st.markdown("<div class='auth-divider'></div><div class='auth-section-label'>Access</div>", unsafe_allow_html=True)
            mode = st.radio(
                "Access mode", ["Sign In", "Create Account"], horizontal=True,
                key="unified_auth_mode", label_visibility="collapsed",
            )

            if mode == "Sign In":
                _render_sign_in(role)
            elif role == ORG_ROLE:
                st.caption("Create a company account and a private organization workspace.")
                _render_organization_signup()
            else:
                st.caption("SOC Analyst registration is protected by a private bootstrap key.")
                _render_soc_signup()
            st.markdown(
                "<div class='auth-security-note'>Protected access for authorized users only.<br>Keep your account credentials private.</div>",
                unsafe_allow_html=True,
            )
    return False


def logout() -> None:
    user = st.session_state.get("authenticated_user") or {}
    for key in (
        "authenticated_user", "active_page", "investigating_alert_id", "active_case_id",
        "active_company_id", "org_selected_case_id",
    ):
        st.session_state.pop(key, None)
    st.success(f"Signed out {user.get('username', '')}.")
    st.rerun()
