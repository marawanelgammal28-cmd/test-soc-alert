"""Standalone, tenant-isolated Organization portal and company-owned financial workflow."""
from __future__ import annotations

import json
import streamlit as st
import pandas as pd
import plotly.express as px

from modules.ui import page_header, section_heading
from modules.tenancy import (
    get_company_metadata_for_owner, get_company_profile_for_owner,
    get_finalized_cases_for_company, make_company_template_csv,
    get_company_incident_financial_inputs, save_company_incident_financial_inputs,
    parse_profile_upload, save_company_profile_for_owner,
    validate_company_profile, generate_company_baseline_profile,
    org_log_upload_records, upload_company_logs, get_org_log_summary,
    ADJUSTMENT_CATEGORIES, add_company_case_adjustment,
    get_company_case_adjustments, download_company_case_adjustment,
)
from modules.financial_engine import calculate_company_incident


def _user():
    return st.session_state["authenticated_user"]


def _currency(meta: dict) -> str:
    return str(meta.get("currency") or "USD")


def _money(value, currency: str) -> str:
    try:
        if value is None or pd.isna(value):
            return "Not calculated"
        return f"{currency} {float(value):,.2f}"
    except (TypeError, ValueError):
        return f"{currency} 0.00"


def _render_incident_operational_facts(case: dict, currency: str) -> None:
    """Display the SOC-approved operational facts without exposing internal analyst-only notes."""
    facts = case.get("incident_operational_facts") or {}
    if not facts:
        st.info("No Incident Operational Facts were supplied for this case.")
    else:
        rows = [
            {"Operational fact": "Business downtime", "Value": f"{float(facts.get('downtime_hours', 0) or 0):,.2f} hours"},
            {"Operational fact": "Degraded operation", "Value": f"{float(facts.get('degraded_hours', 0) or 0):,.2f} hours"},
            {"Operational fact": "Emergency cloud failover", "Value": f"{float(facts.get('cloud_failover_hours', 0) or 0):,.2f} hours"},
            {"Operational fact": "External DFIR effort", "Value": f"{float(facts.get('external_dfir_hours', 0) or 0):,.2f} hours"},
            {"Operational fact": "Internal IT overtime", "Value": f"{float(facts.get('internal_overtime_hours', 0) or 0):,.2f} hours"},
            {"Operational fact": "External legal effort", "Value": f"{float(facts.get('legal_hours', 0) or 0):,.2f} hours"},
            {"Operational fact": "Exposure Status", "Value": facts.get("exposure_status", "No Evidence")},
            {"Operational fact": "Confirmed exposed records", "Value": f"{int(facts.get('confirmed_exposed_records', 0) or 0):,}"},
            {"Operational fact": "Asset IDs requiring restoration", "Value": ", ".join(facts.get("restore_asset_ids", []) or []) or "None recorded"},
            {"Operational fact": "Asset IDs requiring replacement", "Value": ", ".join(facts.get("replace_asset_ids", []) or []) or "None recorded"},
        ]
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    company_inputs = case.get("company_incident_financial_inputs") or {}
    if company_inputs:
        st.markdown("**Organization-supplied incident financial inputs**")
        company_rows = [
            {"Financial input": "Expedited logistics expense", "Value": _money(company_inputs.get("expedited_logistics_cost", 0), currency)},
            {"Financial input": "Confirmed SLA penalties", "Value": _money(company_inputs.get("confirmed_sla_penalties", 0), currency)},
            {"Financial input": "Confirmed SLA rebates", "Value": _money(company_inputs.get("confirmed_sla_rebates", 0), currency)},
            {"Financial input": "Confirmed regulatory fine", "Value": _money(company_inputs.get("confirmed_regulatory_fine", 0), currency)},
            {"Financial input": "Potential / unassessed regulatory exposure (conditional)", "Value": _money(company_inputs.get("potential_regulatory_exposure", 0), currency)},
        ]
        if float(company_inputs.get("gross_loss_override", 0) or 0) > 0:
            company_rows.extend([
                {"Financial input": "Audited gross-loss override", "Value": _money(company_inputs.get("gross_loss_override"), currency)},
                {"Financial input": "Override audit reason", "Value": company_inputs.get("gross_loss_override_reason") or "Not supplied"},
            ])
        st.dataframe(pd.DataFrame(company_rows), use_container_width=True, hide_index=True)
    st.caption("SOC-approved operational facts are kept separate from Organization-entered direct expenses, rates, policy deductible and coverage limit.")


def _render_company_per_incident_parameters(profile: dict, user: dict, company_id: str, selected_case_id: str | None) -> None:
    """Organization-only editor for financial rates and policy limits used by the engine."""
    finance = profile.get("corporate_finance", {}) or {}
    response = profile.get("response_legal_sla", {}) or {}
    insurance = profile.get("cyber_insurance", {}) or {}
    fallback_record_cost = (
        float(response.get("notification_cost_per_record", 0) or 0)
        + float(response.get("monitoring_cost_per_record", 0) or 0)
        * float(response.get("monitoring_enrollment_pct", 0) or 0)
    )
    with st.expander("Per-incident financial parameters", expanded=True):
        st.caption("These organization-owned values are used to calculate incident loss. Keep all rates and policy amounts in the currency selected for this organization.")
        with st.form("org_per_incident_financial_parameters"):
            left, middle, right = st.columns(3)
            with left:
                blended_rate = st.number_input("Blended hourly labor rate", min_value=0.0, value=float(finance.get("blended_hourly_labor_rate", response.get("internal_it_overtime_rate", 0)) or 0), step=1.0, format="%.2f")
                downtime_rate = st.number_input("Hourly business downtime loss rate", min_value=0.0, value=float(finance.get("hourly_downtime_loss_rate", 0) or 0), step=10.0, format="%.2f", help="Enter 0 to derive this from annual revenue, operating days and contribution margin.")
            with middle:
                per_record = st.number_input("Data exposure cost per record", min_value=0.0, value=float(response.get("cost_per_record", fallback_record_cost) or 0), step=0.5, format="%.2f")
                dfir_rate = st.number_input("External DFIR hourly rate", min_value=0.0, value=float(response.get("external_dfir_hourly_rate", 0) or 0), step=5.0, format="%.2f")
                legal_rate = st.number_input("External legal hourly rate", min_value=0.0, value=float(response.get("external_legal_hourly_rate", 0) or 0), step=5.0, format="%.2f")
            with right:
                deductible = st.number_input("Policy deductible", min_value=0.0, value=float(insurance.get("retention_deductible", 0) or 0), step=1000.0, format="%.2f")
                coverage_limit = st.number_input("Policy coverage limit", min_value=0.0, value=float(insurance.get("aggregate_limit", 0) or 0), step=10000.0, format="%.2f")
                policy_active = st.checkbox("Cyber insurance policy active", value=bool(insurance.get("policy_active", False)))
            save_parameters = st.form_submit_button("Save financial parameters", type="primary", use_container_width=True)
        if save_parameters:
            updated = json.loads(json.dumps(profile))
            updated.setdefault("corporate_finance", {})["blended_hourly_labor_rate"] = blended_rate
            updated["corporate_finance"]["hourly_downtime_loss_rate"] = downtime_rate
            updated.setdefault("response_legal_sla", {})["cost_per_record"] = per_record
            updated["response_legal_sla"]["external_dfir_hourly_rate"] = dfir_rate
            updated["response_legal_sla"]["external_legal_hourly_rate"] = legal_rate
            updated.setdefault("cyber_insurance", {})["retention_deductible"] = deductible
            updated["cyber_insurance"]["aggregate_limit"] = coverage_limit
            updated["cyber_insurance"]["policy_active"] = policy_active
            try:
                save_company_profile_for_owner(
                    company_id, user["user_id"], updated, "Per-incident financial parameters", data_source="uploaded"
                )
                st.success("Per-incident financial parameters saved.")
                if selected_case_id:
                    _auto_calculate_case(user, company_id, selected_case_id)
                st.rerun()
            except Exception as exc:
                st.error(f"Could not save financial parameters: {exc}")


def _render_company_incident_financial_inputs(
    selected_case: dict | None, user: dict, company_id: str
) -> None:
    """Organization-only inputs for documented direct expenses and audited overrides."""
    if not selected_case:
        return
    case_id = selected_case["case_id"]
    current = selected_case.get("company_incident_financial_inputs") or get_company_incident_financial_inputs(
        case_id, company_id, user["user_id"]
    )
    st.markdown("### Incident-specific direct and conditional expenses")
    st.caption(
        "Enter amounts only when supported by invoices, contracts, settlement records or legal judgment. "
        "Potential regulatory exposure remains conditional and is excluded from settled gross/net loss."
    )
    with st.form(f"org_incident_expenses_{case_id}"):
        a, b, c = st.columns(3)
        with a:
            logistics = st.number_input(
                "Expedited logistics expense", min_value=0.0,
                value=float(current.get("expedited_logistics_cost", 0) or 0), step=100.0, format="%.2f",
            )
            penalties = st.number_input(
                "Confirmed SLA penalties", min_value=0.0,
                value=float(current.get("confirmed_sla_penalties", 0) or 0), step=100.0, format="%.2f",
            )
        with b:
            rebates = st.number_input(
                "Confirmed SLA rebates", min_value=0.0,
                value=float(current.get("confirmed_sla_rebates", 0) or 0), step=100.0, format="%.2f",
            )
            fine = st.number_input(
                "Confirmed regulatory fine", min_value=0.0,
                value=float(current.get("confirmed_regulatory_fine", 0) or 0), step=1000.0, format="%.2f",
            )
        with c:
            potential = st.number_input(
                "Potential / unassessed regulatory exposure", min_value=0.0,
                value=float(current.get("potential_regulatory_exposure", 0) or 0), step=1000.0, format="%.2f",
            )
            override = st.number_input(
                "Audited gross-loss override (0 = calculated gross)", min_value=0.0,
                value=float(current.get("gross_loss_override", 0) or 0), step=1000.0, format="%.2f",
            )
        reason = st.text_area(
            "Override audit reason / evidence reference",
            value=str(current.get("gross_loss_override_reason", "") or ""), height=70,
            help="Required when the gross-loss override is greater than zero.",
        )
        save_inputs = st.form_submit_button("Save incident financial inputs and recalculate", type="primary", use_container_width=True)
    if save_inputs:
        try:
            save_company_incident_financial_inputs(
                case_id, company_id, user["user_id"], {
                    "expedited_logistics_cost": logistics,
                    "confirmed_sla_penalties": penalties,
                    "confirmed_sla_rebates": rebates,
                    "confirmed_regulatory_fine": fine,
                    "potential_regulatory_exposure": potential,
                    "gross_loss_override": override,
                    "gross_loss_override_reason": reason,
                },
            )
            _auto_calculate_case(user, company_id, case_id)
            st.rerun()
        except Exception as exc:
            st.error(f"Could not save incident-specific financial inputs: {exc}")


def _tenant_context():
    user = _user()
    company_id = user.get("company_id")
    if not company_id:
        st.error("This account is not linked to an organization. Contact support.")
        st.stop()
    metadata = get_company_metadata_for_owner(company_id, user["user_id"])
    return user, company_id, metadata


def _load_cases(company_id: str, user_id: str) -> list[dict]:
    return get_finalized_cases_for_company(company_id, user_id)


def _case_options(cases: list[dict]) -> dict[str, dict]:
    return {f"{case['case_id']} · {case['title']}": case for case in cases}


def _auto_calculate_case(user: dict, company_id: str, case_id: str) -> None:
    """Run the engine as the company owner; raw company data never leaves its backend call."""
    try:
        result = calculate_company_incident(
            case_id, values=None, save=True, actor_user_id=user["user_id"],
        )
        st.success(
            f"Financial evaluation completed for {case_id}. Net company loss: "
            f"{_money(result['net_company_loss'], result['metadata'].get('currency') or 'USD')}"
        )
    except Exception as exc:
        st.error(f"Financial calculation could not be completed: {exc}")


def _render_dataset_evaluation_controls(user: dict, company_id: str, metadata: dict, cases: list[dict]) -> None:
    profile = get_company_profile_for_owner(company_id, user["user_id"])
    options = _case_options(cases)
    st.markdown("### Select finalized case for financial evaluation")
    if options:
        labels = list(options)
        label_to_id = {label: options[label]["case_id"] for label in labels}
        current_id = st.session_state.get("org_selected_case_id")
        current_label = next((label for label, value in label_to_id.items() if value == current_id), labels[0])
        selected_label = st.selectbox(
            "Finalized incident case", labels, index=labels.index(current_label),
            key="org_financial_evaluation_case",
        )
        selected_case_id = label_to_id[selected_label]
        st.session_state["org_selected_case_id"] = selected_case_id
        selected_case = options[selected_label]
        st.caption("Only cases finalized and approved by the SOC for this organization appear here.")
    else:
        selected_case_id = None
        selected_case = None
        st.info("No finalized cases have been shared with your organization yet. Select a SOC-finalized case before uploading a new financial dataset or generating a baseline. You can still view and edit an existing company dataset.")

    st.markdown("### Company financial dataset")
    st.caption("Only your Organization account can upload, generate, inspect or edit this dataset. It is never shown to SOC Analysts.")
    st.download_button(
        "Download approved financial dataset template (CSV)",
        data=make_company_template_csv(),
        file_name="company_financial_dataset_template.csv",
        mime="text/csv",
        type="secondary",
    )

    upload_tab, generate_tab, edit_tab = st.tabs(["Upload dataset", "Generate baseline", "View / edit saved dataset"])
    with upload_tab:
        uploaded = st.file_uploader(
            "Company financial dataset (.csv or Excel)",
            type=["csv", "xlsx", "xls"], key="company_financial_upload_new",
            disabled=not bool(selected_case_id),
        )
        if uploaded is not None:
            parsed, error = parse_profile_upload(uploaded)
            if error:
                st.error(error)
            elif parsed:
                errors = validate_company_profile(parsed)
                with st.expander("Review uploaded financial dataset", expanded=True):
                    st.json(parsed)
                if errors:
                    st.error("The uploaded dataset did not pass validation:")
                    for issue in errors:
                        st.write(f"- {issue}")
                elif st.button("Save dataset and calculate selected case", type="primary", key="save_uploaded_dataset", disabled=not bool(selected_case_id)):
                    try:
                        save_company_profile_for_owner(
                            company_id, user["user_id"], parsed, uploaded.name, data_source="uploaded",
                        )
                        st.success("Your company dataset was saved and validated.")
                        if selected_case_id:
                            _auto_calculate_case(user, company_id, selected_case_id)
                        else:
                            st.info("Dataset saved. Select a finalized case when one becomes available to trigger its financial evaluation.")
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not save the uploaded dataset: {exc}")

    with generate_tab:
        st.write("Generate an illustrative baseline populated with company finance, business-unit, asset, response and insurance assumptions. Review and replace the values with verified company data before using the result operationally.")
        if st.button("Generate company baseline dataset", type="primary", key="generate_company_baseline", disabled=not bool(selected_case_id)):
            try:
                generated = generate_company_baseline_profile(company_id, user["user_id"])
                errors = validate_company_profile(generated)
                if errors:
                    raise ValueError("Generated baseline validation failed: " + "; ".join(errors))
                save_company_profile_for_owner(
                    company_id, user["user_id"], generated, "Generated illustrative baseline", data_source="generated",
                )
                st.success("Illustrative company baseline generated and saved to your organization.")
                if selected_case_id:
                    _auto_calculate_case(user, company_id, selected_case_id)
                else:
                    st.info("Baseline saved. Financial evaluation will run after you select a finalized case.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not generate the baseline: {exc}")

    with edit_tab:
        if not profile:
            st.info("No company financial dataset exists yet. Upload a template or generate a baseline first.")
        else:
            _render_company_per_incident_parameters(profile, user, company_id, selected_case_id)
            _render_company_incident_financial_inputs(selected_case, user, company_id)
            st.markdown("**Complete saved dataset**")
            st.json(profile)
            with st.expander("Edit every financial dataset field (JSON)", expanded=False):
                edited_json = st.text_area(
                    "Company financial dataset JSON",
                    value=json.dumps(profile, ensure_ascii=False, indent=2),
                    height=520, key="company_financial_dataset_json_editor",
                )
                if st.button("Validate and save dataset changes", type="primary", key="save_company_dataset_json"):
                    try:
                        edited_profile = json.loads(edited_json)
                        errors = validate_company_profile(edited_profile)
                        if errors:
                            raise ValueError("Dataset validation failed:\n" + "\n".join(errors))
                        save_company_profile_for_owner(
                            company_id, user["user_id"], edited_profile,
                            "Organization JSON edit", data_source="uploaded",
                        )
                        st.success("Your financial dataset changes were validated and saved.")
                        if selected_case_id:
                            _auto_calculate_case(user, company_id, selected_case_id)
                        st.rerun()
                    except (json.JSONDecodeError, ValueError, TypeError) as exc:
                        st.error(f"Could not save dataset changes: {exc}")
                    except Exception as exc:
                        st.error(f"Dataset update failed: {exc}")

    # A case selected after a dataset was already prepared should calculate automatically too.
    if selected_case_id and profile:
        from modules.financial_engine import get_saved_financial_result
        result = get_saved_financial_result(selected_case_id, company_id=company_id, viewer_user_id=user["user_id"])
        if not result:
            _auto_calculate_case(user, company_id, selected_case_id)
            st.rerun()


def render_organization_dashboard() -> None:
    user, company_id, metadata = _tenant_context()
    cases = _load_cases(company_id, user["user_id"])
    profile = get_company_profile_for_owner(company_id, user["user_id"])
    log_count, uploads = get_org_log_summary(company_id, user["user_id"])
    currency = _currency(metadata)
    calculated = [case for case in cases if case.get("net_company_loss") is not None]
    pending = len(cases) - len(calculated)
    page_header(f"{metadata['company_name']} Dashboard", "Independent company workspace · tenant isolated")
    cols = st.columns(4)
    cols[0].metric("Finalized shared cases", len(cases))
    cols[1].metric("Cases awaiting financial evaluation", pending)
    cols[2].metric("Total net company loss", _money(sum(float(x.get("net_company_loss") or 0) for x in calculated), currency))
    cols[3].metric("Total gross incident loss", _money(sum(float(x.get("gross_incident_loss") or 0) for x in calculated), currency))
    st.caption("Only approved finalized cases for your organization are shown. Raw alerts, detailed alert telemetry and internal SOC notes are not available here.")
    section_heading("Recent finalized cases")
    if cases:
        display = [{
            "Case ID": x["case_id"], "Incident": x["title"], "Finalized": x.get("finalized_at"),
            "Financial status": "Calculated" if x.get("net_company_loss") is not None else "Awaiting company evaluation",
            "Net company loss": _money(x.get("net_company_loss"), currency),
        } for x in cases[:8]]
        st.dataframe(pd.DataFrame(display), use_container_width=True, hide_index=True)
    else:
        st.info("No finalized cases have been shared with your organization yet.")
    section_heading("Your company dataset")
    if profile:
        company_profile = profile.get("company_profile", {})
        finance = profile.get("corporate_finance", {})
        a, b, c = st.columns(3)
        a.metric("Dataset source", metadata.get("data_source", "—").title())
        b.metric("Annual revenue", _money(finance.get("annual_revenue"), currency))
        c.metric("Contribution margin", f"{float(finance.get('contribution_margin_pct', 0))*100:.1f}%")
        st.caption(f"Industry: {company_profile.get('industry_sector') or metadata.get('industry_sector') or 'Not specified'} · Currency: {currency}")
    else:
        st.warning("Your company financial dataset has not been uploaded or generated yet. Open My Datasets to prepare it.")
    if uploads:
        st.caption("Private log uploads retained in your organization: " + " · ".join(f"{x['source_file']}: {x['records']} records" for x in uploads[:3]))
    if log_count:
        st.caption(f"Total private log records stored: {log_count:,}. These records are not inserted into the SOC alert queue from this portal.")


def render_organization_datasets() -> None:
    user, company_id, metadata = _tenant_context()
    page_header("My Datasets", "Company-owned financial dataset management and case-based evaluation")
    cases = _load_cases(company_id, user["user_id"])
    _render_dataset_evaluation_controls(user, company_id, metadata, cases)

    st.divider()
    st.markdown("### Optional private log dataset storage")
    st.caption("These files are retained only in your organization's private storage. They are not converted into SOC alerts from the company portal; SOC Analysts ingest logs after selecting your organization in their own portal.")
    log_file = st.file_uploader("Operational log dataset (.csv, .json, .xlsx)", type=["csv", "json", "xlsx", "xls"], key="company_private_log_upload")
    if log_file:
        records, error = org_log_upload_records(log_file)
        if error:
            st.error(error)
        elif records:
            st.caption(f"Ready to store {len(records):,} private record(s).")
            st.dataframe(pd.DataFrame(records).head(10), use_container_width=True, hide_index=True)
            if st.button("Save private log dataset", type="secondary", key="save_company_private_logs"):
                try:
                    total = upload_company_logs(company_id, user["user_id"], records, log_file.name)
                    st.success(f"Stored {total:,} record(s) in your organization's private log area. No SOC alert records were created.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"The private log upload failed: {exc}")
    log_count, uploads = get_org_log_summary(company_id, user["user_id"])
    if uploads:
        section_heading("Private log upload history", f"{log_count:,} stored record(s)")
        st.dataframe(pd.DataFrame(uploads), use_container_width=True, hide_index=True)


def render_finalized_cases() -> None:
    user, company_id, metadata = _tenant_context()
    cases = _load_cases(company_id, user["user_id"])
    page_header("Finalized Cases", "SOC-approved incident reports for your organization · read only")
    if not cases:
        st.info("There are no finalized cases approved for your organization yet.")
        return
    options = _case_options(cases)
    labels = list(options)
    selected_label = st.selectbox("Select a finalized case", labels, key="org_finalized_case_selection")
    case = options[selected_label]
    st.session_state["org_selected_case_id"] = case["case_id"]
    st.markdown(f"### {case['case_id']} · {case['title']}")
    cols = st.columns(3)
    cols[0].metric("NIST SP 800-30 overall risk", case.get("overall_risk") or "—")
    cols[1].metric("Likelihood", case.get("likelihood") or "—")
    cols[2].metric("Finalized", str(case.get("finalized_at") or "—")[:19].replace("T", " "))
    st.markdown("**Approved incident summary**")
    st.write(case.get("approved_summary") or "No approved summary was provided.")
    with st.expander("Incident Operational Facts (SOC-approved, read-only)", expanded=True):
        _render_incident_operational_facts(case, case.get("currency") or _currency(metadata))
    with st.expander("Approved NIST SP 800-30 scenario assessment", expanded=True):
        st.write(f"**Threat source:** {case.get('threat_source') or 'Not specified'}")
        st.write(f"**Threat event:** {case.get('threat_event') or 'Not specified'}")
        st.write(f"**Existing controls:** {case.get('existing_controls') or 'Not specified'}")
        st.write(f"**Control effectiveness:** {float(case.get('control_effectiveness') or 0)*100:.1f}%")
        st.write(f"**Adverse impact:** {case.get('adverse_impact') or 'Not specified'}")
        st.write(f"**Recommended corrective actions:** {case.get('recommended_actions') or 'Not specified'}")
    st.markdown("### Financial evaluation")
    if case.get("net_company_loss") is None:
        st.info("This case is finalized and ready for your financial evaluation. Open My Datasets, select this case, then upload or generate your company's financial dataset.")
    else:
        currency = case.get("currency") or _currency(metadata)
        a, b, c = st.columns(3)
        a.metric("Gross incident loss", _money(case.get("gross_incident_loss"), currency))
        b.metric("Insurance recovery", _money(case.get("insurance_recovery"), currency))
        c.metric("Net company loss", _money(case.get("net_company_loss"), currency))
    if st.button("Evaluate this case", type="primary", key=f"evaluate_case_{case['case_id']}"):
        st.session_state["active_page"] = "Organization Datasets"
        st.session_state["org_selected_case_id"] = case["case_id"]
        st.rerun()
    st.caption("This page excludes raw alerts, detailed alert telemetry, internal SOC notes, technical evidence and case-editing controls.")


def render_organization_financial_impact() -> None:
    user, company_id, metadata = _tenant_context()
    profile = get_company_profile_for_owner(company_id, user["user_id"])
    cases = _load_cases(company_id, user["user_id"])
    currency = _currency(metadata)
    page_header("Financial Impact", "Transparent single-incident loss accounting, insurance recovery and auditable formulas")
    if not profile:
        st.warning("No financial dataset is available yet. Open My Datasets to upload or generate one.")
        if st.button("Open My Datasets", type="primary"):
            st.session_state["active_page"] = "Organization Datasets"
            st.rerun()
        return

    finance = profile.get("corporate_finance", {})
    response = profile.get("response_legal_sla", {})
    insurance = profile.get("cyber_insurance", {})
    st.markdown("### Organization financial parameters")
    parameter_rows = [
        {"Parameter": "Blended hourly labor rate", "Value": _money(finance.get("blended_hourly_labor_rate", response.get("internal_it_overtime_rate", 0)), currency)},
        {"Parameter": "Hourly business downtime loss rate", "Value": _money(finance.get("hourly_downtime_loss_rate", 0), currency) + (" (derived from annual revenue when 0)" if float(finance.get("hourly_downtime_loss_rate", 0) or 0) == 0 else "")},
        {"Parameter": "External DFIR hourly rate", "Value": _money(response.get("external_dfir_hourly_rate", 0), currency)},
        {"Parameter": "External legal hourly rate", "Value": _money(response.get("external_legal_hourly_rate", 0), currency)},
        {"Parameter": "Data exposure cost per record", "Value": _money(response.get("cost_per_record", float(response.get("notification_cost_per_record", 0) or 0) + float(response.get("monitoring_cost_per_record", 0) or 0) * float(response.get("monitoring_enrollment_pct", 0) or 0)), currency)},
        {"Parameter": "Policy deductible", "Value": _money(insurance.get("retention_deductible", 0), currency)},
        {"Parameter": "Policy coverage limit", "Value": _money(insurance.get("aggregate_limit", 0), currency)},
        {"Parameter": "Policy status", "Value": "Active" if insurance.get("policy_active") else "Inactive"},
    ]
    st.dataframe(pd.DataFrame(parameter_rows), use_container_width=True, hide_index=True)
    st.caption("These rates and policy terms are owned and editable by the Organization account in My Datasets. Every calculation uses the currency configured for this organization.")

    st.markdown("### Finalized incident financial evaluations")
    calculated = [case for case in cases if case.get("net_company_loss") is not None]
    pending = [case for case in cases if case.get("net_company_loss") is None]
    if pending:
        st.info(f"{len(pending)} finalized case(s) still await a per-incident financial calculation. Open My Datasets and select a case to calculate it.")
    if not calculated:
        st.info("No per-incident calculations are available yet. Select a finalized case in My Datasets after preparing your company's financial dataset.")
        return

    summary = pd.DataFrame([{
        "Case ID": item["case_id"], "Incident": item["title"],
        "Gross incident loss": _money(item.get("gross_incident_loss"), currency),
        "Insurance recovery": _money(item.get("insurance_recovery"), currency),
        "Net company loss": _money(item.get("net_company_loss"), currency),
    } for item in calculated])
    st.dataframe(summary, use_container_width=True, hide_index=True)
    labels = [f"{item['case_id']} · {item['title']}" for item in calculated]
    selected_label = st.selectbox("View detailed financial evaluation", labels, key="org_financial_result_detail")
    selected = calculated[labels.index(selected_label)]
    st.markdown(f"### {selected['case_id']} · {selected['title']}")
    _render_incident_operational_facts(selected, currency)

    kpis = st.columns(3)
    kpis[0].metric("Gross incident loss", _money(selected.get("gross_incident_loss"), currency))
    kpis[1].metric("Insurance recovery", _money(selected.get("insurance_recovery"), currency))
    kpis[2].metric("Net company loss", _money(selected.get("net_company_loss"), currency))

    breakdown = selected.get("financial_breakdown") or {}
    financial_metadata = selected.get("financial_metadata") or {}
    if breakdown:
        frame = pd.DataFrame([{"Cost category": name, "Amount": amount} for name, amount in breakdown.items()])
        chart = px.bar(
            frame,
            x="Cost category",
            y="Amount",
            title="Single-incident gross loss by cost category",
            text="Amount",
        )
        # Keep chart labels consistent with the methodology's currency-code and
        # two-decimal formatting requirement; avoid Plotly's abbreviated 2.2k style.
        chart.update_traces(
            texttemplate=f"{currency} %{{y:,.2f}}",
            textposition="outside",
            cliponaxis=False,
        )
        chart.update_layout(
            showlegend=False,
            margin=dict(l=10, r=10, t=55, b=10),
            yaxis_title=f"Amount ({currency})",
            yaxis_tickformat=",.2f",
        )
        st.plotly_chart(chart, use_container_width=True)
        st.dataframe(pd.DataFrame([{"Cost category": name, "Calculated amount": _money(amount, currency)} for name, amount in breakdown.items()]), use_container_width=True, hide_index=True)

    component_breakdown = financial_metadata.get("component_breakdown", {}) or {}
    if component_breakdown:
        with st.expander("Detailed calculation inputs", expanded=False):
            st.write("**Workforce Cost**", component_breakdown.get("workforce", {}))
            st.write("**Business Downtime Cost**", component_breakdown.get("business_downtime", {}))
            st.write("**Incident Response Cost**", component_breakdown.get("incident_response", {}))
            st.write("**Recovery Cost**", component_breakdown.get("recovery", {}))
            st.write("**Data Exposure Cost**", component_breakdown.get("data_exposure", {}))

    st.markdown("### Insurance recovery and net loss")
    insurance_cols = st.columns(3)
    insurance_cols[0].metric("Eligible loss", _money(financial_metadata.get("eligible_loss", selected.get("gross_incident_loss")), currency))
    insurance_cols[1].metric("Policy deductible", _money(financial_metadata.get("policy_deductible", insurance.get("retention_deductible", 0)), currency))
    insurance_cols[2].metric("Coverage limit", _money(financial_metadata.get("coverage_limit", insurance.get("aggregate_limit", 0)), currency))
    st.caption("Insurance Recovery = min(Policy Coverage Limit, max(0, Eligible Loss − Policy Deductible)). Net Company Loss = Gross Incident Loss − Insurance Recovery.")

    if financial_metadata.get("gross_loss_override"):
        st.warning("Audited gross-loss override applied: " + _money(financial_metadata.get("gross_loss_override"), currency) + ". Reason: " + str(financial_metadata.get("gross_loss_override_reason") or "Not supplied"))
    if financial_metadata.get("potential_regulatory_exposure", 0) > 0:
        st.write("**Potential / unassessed regulatory exposure (conditional; excluded from gross and net loss):** " + _money(financial_metadata.get("potential_regulatory_exposure"), currency))
    if financial_metadata.get("unregistered_asset_ids_not_costed"):
        st.caption("Asset IDs not found in the organization asset register and therefore not costed: " + ", ".join(financial_metadata["unregistered_asset_ids_not_costed"]))

    with st.expander("Calculation methodology and formulas", expanded=True):
        for note in financial_metadata.get("formula_notes", []):
            st.write(f"- {note}")
        st.caption("All displayed monetary values use the organization's currency code and two decimal places. No annualized exposure or multi-year renewal projection is included.")

    st.markdown("### Invoice and insurance settlement evidence")
    st.caption("Authorized company users can append actual vendor invoices and insurer settlement records. Entries are immutable, tenant-scoped and recorded with file provenance.")
    with st.expander("Add actual financial evidence / override", expanded=False):
        with st.form(f"company_actual_adjustment_form_{selected['case_id']}"):
            adjustment_type = st.selectbox("Evidence type", ["Vendor Invoice", "Insurer Settlement"])
            adjustment_category = st.selectbox("Loss category to mark Actual", list(ADJUSTMENT_CATEGORIES))
            actual_amount = st.number_input("Actual category total / insurer settlement amount", min_value=0.0, step=100.0)
            invoice_reference = st.text_input("Invoice / settlement reference")
            invoice_notes = st.text_area("Notes", height=70)
            evidence_file = st.file_uploader("Evidence file (PDF, CSV, Excel or image; max 10 MB)", type=["pdf", "csv", "xlsx", "xls", "png", "jpg", "jpeg"], key=f"company_actual_evidence_file_{selected['case_id']}")
            add_evidence = st.form_submit_button("Save actual override and audit record", type="primary", use_container_width=True)
        if add_evidence:
            if not evidence_file:
                st.error("Upload the invoice or insurer settlement evidence file.")
            else:
                try:
                    category = "Insurance Recovery" if adjustment_type == "Insurer Settlement" else adjustment_category
                    entry_id = add_company_case_adjustment(
                        company_id, user["user_id"], selected["case_id"], adjustment_type,
                        category, actual_amount, invoice_reference, invoice_notes,
                        evidence_file.name, evidence_file.getvalue(),
                    )
                    st.success(f"Actual value saved as immutable audit entry #{entry_id}.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not save the actual evidence: {exc}")

    adjustment_rows = get_company_case_adjustments(company_id, user["user_id"], selected["case_id"])
    if adjustment_rows:
        st.markdown("**Immutable actual-value audit trail**")
        visible = [{key: row.get(key) for key in ("adjustment_id", "adjustment_type", "category", "amount", "value_status", "reference", "source_filename", "source_sha256", "uploaded_by", "uploaded_at")} for row in adjustment_rows]
        st.dataframe(pd.DataFrame(visible), use_container_width=True, hide_index=True)
        adjusted_categories = dict(breakdown)
        actual_settlement = None
        for item in adjustment_rows:
            if item["adjustment_type"] == "Vendor Invoice":
                adjusted_categories[item["category"]] = float(item["amount"])
            elif item["adjustment_type"] == "Insurer Settlement":
                actual_settlement = float(item["amount"])
        adjusted_gross = sum(float(value or 0) for value in adjusted_categories.values())
        applied_recovery = actual_settlement if actual_settlement is not None else float(selected.get("insurance_recovery") or 0)
        adjusted_net = max(0.0, adjusted_gross - applied_recovery)
        st.markdown("**Adjusted presentation using actual evidence**")
        x, y, z = st.columns(3)
        x.metric("Actual-overridden gross loss", _money(adjusted_gross, currency))
        y.metric("Applied insurance recovery", _money(applied_recovery, currency), "Actual settlement" if actual_settlement is not None else "Engine estimate")
        z.metric("Adjusted net company loss", _money(adjusted_net, currency))
        st.caption("Vendor invoices replace a category estimate. Insurer settlements replace estimated insurance recovery. Original calculation outputs remain unchanged for audit.")

