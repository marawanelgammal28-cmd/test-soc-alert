from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.database import clear_all_data, get_settings, save_settings
from modules.ui import page_header, section_heading
from modules.tenancy import ROLES, create_company, create_user, list_companies, list_users, set_user_active
from modules.correlation import get_correlation_rules, save_correlation_rules, RULE_LIMITS


def render_settings() -> None:
    page_header("Settings", "Manage application defaults, organization records and role-based accounts")
    saved = get_settings()
    section_heading("Application Configuration")
    currencies = ["USD", "EGP", "EUR", "GBP"]
    current_currency = saved.get("currency", "USD")
    if current_currency not in currencies:
        currencies.append(current_currency)
    with st.form("application_settings_form"):
        organization = st.text_input("Organization / lab name", value=saved.get("organization_name", "University SOC Lab"))
        default_owner = st.text_input("Default case owner", value=saved.get("default_case_owner", "SOC Analyst"))
        currency = st.selectbox("Display currency", currencies, index=currencies.index(current_currency))
        save = st.form_submit_button("Save application settings", type="primary", use_container_width=True)
    if save:
        if not organization.strip() or not default_owner.strip():
            st.error("Organization name and default case owner are required.")
        else:
            try:
                save_settings({"organization_name": organization.strip(), "default_case_owner": default_owner.strip(),
                               "currency": currency})
                st.success("Settings saved. They will remain available after restarting the application.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not save application settings: {exc}")

    section_heading("Current Saved Values")
    refreshed = get_settings()
    a, b = st.columns(2)
    a.metric("Organization", refreshed.get("organization_name", "University SOC Lab"))
    b.metric("Default display currency", refreshed.get("currency", "USD"))
    st.caption("Incident calculations use the selected organization's own uploaded or generated financial dataset. Company financial assumptions are managed only by that organization through its separate portal.")
    st.divider()
    section_heading("Alert Correlation Rules", "Configure deterministic alert-to-incident matching")
    st.caption("Rules are evaluated in ascending priority order (lower number wins). The standalone override always runs first. Windows are bounded by the approved architecture ranges; all matches are tenant-scoped and use event time.")
    rule_rows = get_correlation_rules()
    if rule_rows:
        rule_df = pd.DataFrame(rule_rows)
        edited_rules = st.data_editor(
            rule_df,
            key="correlation_rules_editor",
            hide_index=True,
            use_container_width=True,
            disabled=["rule_id", "rule_name"],
            column_config={
                "rule_id": st.column_config.TextColumn("Rule ID"),
                "rule_name": st.column_config.TextColumn("Grouping rule", width="large"),
                "priority": st.column_config.NumberColumn("Priority", min_value=1, max_value=999, step=1),
                "enabled": st.column_config.CheckboxColumn("Enabled"),
                "window_minutes": st.column_config.NumberColumn("Window (minutes)", min_value=5, max_value=1440, step=5),
                "min_similarity": st.column_config.NumberColumn("Min. similarity", min_value=0.0, max_value=1.0, step=0.01, format="%.2f"),
            },
        )
        if st.button("Save correlation rules", type="primary", use_container_width=True, key="save_correlation_rules"):
            try:
                save_correlation_rules(edited_rules.to_dict(orient="records"))
                st.success("Correlation rule settings saved.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not save correlation rules: {exc}")
        ranges_text = " · ".join(
            f"{rule_id.replace('_', ' ')}: {bounds[0]}-{bounds[1]} min"
            for rule_id, bounds in RULE_LIMITS.items()
        )
        st.caption("Allowed per-rule windows: " + ranges_text + ". Fuzzy similarity is configurable from 0.50 to 1.00.")

    st.divider()
    section_heading("Access & Organization Management", "Create tenant-isolated company records and provision role-based accounts")
    companies = list_companies(viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    with st.expander("Create organization", expanded=False):
        with st.form("create_organization_form"):
            company_name = st.text_input("Company / organization name")
            company_cols = st.columns(2)
            with company_cols[0]:
                sector = st.text_input("Industry sector", value="")
            with company_cols[1]:
                jurisdiction = st.text_input("Jurisdiction", value="")
            create_company_submit = st.form_submit_button("Create organization", type="primary", use_container_width=True)
        if create_company_submit:
            try:
                company_id = create_company(company_name, industry_sector=sector, jurisdiction=jurisdiction, created_by=st.session_state.get("authenticated_user", {}).get("username", "SOC Analyst"), actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
                st.success(f"Organization created. Company ID: {company_id}. The Organization user must upload a verified financial dataset or generate an illustrative baseline from their own portal.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not create organization: {exc}")

    companies = list_companies(viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    company_names = {str(row.company_id): str(row.company_name) for row in companies.itertuples()} if not companies.empty else {}
    with st.expander("Create user account", expanded=False):
        with st.form("create_application_user_form"):
            new_username = st.text_input("Username")
            new_password = st.text_input("Temporary password (12+ characters)", type="password")
            confirm_password = st.text_input("Confirm temporary password", type="password")
            new_role = st.selectbox("Role", ROLES)
            org_choices = [""] + list(company_names)
            linked_company = st.selectbox("Linked organization (required for Organization User)", org_choices, format_func=lambda x: "Select organization" if not x else company_names.get(x, x))
            user_submit = st.form_submit_button("Create account", type="primary", use_container_width=True)
        if user_submit:
            try:
                if new_password != confirm_password:
                    raise ValueError("The passwords do not match.")
                create_user(new_username, new_password, new_role, linked_company or None)
                st.success(f"Account created for {new_username.strip().lower()} ({new_role}). Share temporary credentials securely, not in project files.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not create account: {exc}")

    section_heading("Organizations", f"{len(companies):,} organization(s)")
    if not companies.empty:
        st.dataframe(companies.drop(columns=["created_at"], errors="ignore"), use_container_width=True, hide_index=True)
    users = list_users(viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    section_heading("User Accounts", f"{len(users):,} account(s)")
    if not users.empty:
        st.dataframe(users.drop(columns=["user_id"], errors="ignore"), use_container_width=True, hide_index=True)
        for item in users.to_dict(orient="records"):
            user_col, state_col, action_col = st.columns([2, 1, 1])
            user_col.write(f"**{item['username']}** · {item['role']}")
            state_col.caption("Active" if item["is_active"] else "Inactive")
            current_user_id = st.session_state.get("authenticated_user", {}).get("user_id")
            is_self = item["user_id"] == current_user_id
            action = "Deactivate" if item["is_active"] else "Reactivate"
            if action_col.button(action, key=f"toggle_user_{item['user_id']}", disabled=is_self):
                try:
                    set_user_active(item["user_id"], not bool(item["is_active"]), actor_user_id=current_user_id)
                    st.success(f"Updated account {item['username']}.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not update account: {exc}")

    st.divider()
    section_heading("Clear All Data")
    with st.expander("Clear stored records", expanded=False):
        confirmed = st.checkbox(
            "I understand this permanently deletes all alerts, incidents, assessments, notes and activity history.",
            key="confirm_clear_all_data",
        )
        if st.button("Clear All Data", type="primary", disabled=not confirmed, key="clear_all_data_button"):
            try:
                clear_all_data()
                for key in list(st.session_state.keys()):
                    if key.startswith(("alert_", "case_", "financial_", "report_", "analytics_")):
                        del st.session_state[key]
                st.session_state["active_page"] = "Dashboard"
                st.success("All stored records were deleted.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not clear the stored data: {exc}")
