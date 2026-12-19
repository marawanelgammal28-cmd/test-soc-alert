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
    asset_inventory_to_dataframe, asset_inventory_from_dataframe,
    make_asset_inventory_template_csv, parse_asset_inventory_upload,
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
            {"Operational fact": "Confirmed data-loss duration", "Value": f"{float(facts.get('data_loss_hours', 0) or 0):,.2f} hours"},
            {"Operational fact": "Confirmed SLA penalties", "Value": _money(facts.get("confirmed_sla_penalties", 0), currency)},
            {"Operational fact": "Confirmed SLA rebates", "Value": _money(facts.get("confirmed_sla_rebates", 0), currency)},
            {"Operational fact": "Confirmed regulatory fines", "Value": _money(facts.get("confirmed_regulatory_fine", 0), currency)},
            {"Operational fact": "Expedited logistics costs", "Value": _money(facts.get("expedited_logistics_cost", 0), currency)},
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
            {"Financial input": "Customer compensation estimate", "Value": _money(company_inputs.get("customer_compensation", 0), currency)},
            {"Financial input": "Additional legal claims / defense estimate", "Value": _money(company_inputs.get("legal_claims", 0), currency)},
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
                coinsurance = st.number_input("Company co-insurance share (%)", min_value=0.0, max_value=100.0, value=float(insurance.get("coinsurance_pct", 0) or 0) * 100, step=1.0) / 100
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
            updated["cyber_insurance"]["coinsurance_pct"] = coinsurance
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

    assessment = profile.get("financial_assessment", {}) or {}
    materiality = assessment.get("materiality", {}) or {}
    uncertainty = assessment.get("uncertainty", {}) or {}
    breach = assessment.get("bia_breach_penalties", {}) or {}
    with st.expander("Five-method assessment policy, BIA and uncertainty settings", expanded=False):
        st.caption("These controls configure time-phased BIA, FAIR uncertainty ranges, FAIR-MAM materiality and reproducible Monte Carlo simulation. Asset-specific BIA rates, recovery objectives and loss-module ranges remain editable in the full dataset JSON below.")
        with st.form("org_five_method_policy_settings"):
            p1, p2, p3 = st.columns(3)
            with p1:
                hours_basis = st.selectbox("Operating-hours basis", ["working", "calendar"], index=0 if assessment.get("operating_hours_basis", "working") == "working" else 1)
                absolute_threshold = st.number_input("Absolute materiality threshold", min_value=0.0, value=float(materiality.get("absolute_currency_threshold", 0) or 0), step=10000.0)
                revenue_pct = st.number_input("Annual revenue materiality (%)", min_value=0.0, max_value=100.0, value=float(materiality.get("annual_revenue_pct", 0) or 0) * 100, step=0.1) / 100
            with p2:
                deductible_pct = st.number_input("Deductible materiality (%)", min_value=0.0, max_value=1000.0, value=float(materiality.get("deductible_pct", 0) or 0) * 100, step=1.0) / 100
                aggregation_hours = st.number_input("Related-incident aggregation window (hours)", min_value=0, max_value=8760, value=int(materiality.get("aggregation_window_hours", 168) or 0), step=24)
                distribution = st.selectbox("Uncertainty distribution", ["triangular", "pert", "lognormal"], index=["triangular", "pert", "lognormal"].index(uncertainty.get("distribution_type", "triangular")) if uncertainty.get("distribution_type", "triangular") in ["triangular", "pert", "lognormal"] else 0)
            with p3:
                iterations = st.number_input("Monte Carlo iterations", min_value=1000, max_value=100000, value=int(uncertainty.get("simulation_iterations", 10000) or 10000), step=1000)
                seed = st.number_input("Fixed random seed", min_value=0, max_value=2147483647, value=int(uncertainty.get("random_seed", 20261219) or 0), step=1)
                forensic_sublimit = st.number_input("Forensics sub-limit", min_value=0.0, value=float(insurance.get("sublimit_forensics", 0) or 0), step=1000.0)
                notification_sublimit = st.number_input("Notification sub-limit", min_value=0.0, value=float(insurance.get("sublimit_notification", 0) or 0), step=1000.0)
            st.markdown("**Configured recovery-objective breach penalties**")
            b1, b2, b3 = st.columns(3)
            rto_penalty = b1.number_input("RTO breach", min_value=0.0, value=float(breach.get("rto_breach_cost", 0) or 0), step=1000.0)
            rpo_penalty = b2.number_input("RPO breach", min_value=0.0, value=float(breach.get("rpo_breach_cost", 0) or 0), step=1000.0)
            mtd_penalty = b3.number_input("MTD/MTPD breach", min_value=0.0, value=float(breach.get("mtd_breach_cost", 0) or 0), step=1000.0)
            save_policy = st.form_submit_button("Save five-method policy settings", type="primary", use_container_width=True)
        if save_policy:
            updated = json.loads(json.dumps(profile))
            updated.setdefault("financial_assessment", {})["operating_hours_basis"] = hours_basis
            updated["financial_assessment"].setdefault("materiality", {}).update({
                "absolute_currency_threshold": absolute_threshold, "annual_revenue_pct": revenue_pct,
                "deductible_pct": deductible_pct, "aggregation_window_hours": aggregation_hours,
            })
            updated["financial_assessment"].setdefault("uncertainty", {}).update({
                "distribution_type": distribution, "simulation_iterations": int(iterations), "random_seed": int(seed),
            })
            updated["financial_assessment"].setdefault("bia_breach_penalties", {}).update({
                "rto_breach_cost": rto_penalty, "rpo_breach_cost": rpo_penalty, "mtd_breach_cost": mtd_penalty,
            })
            updated.setdefault("cyber_insurance", {}).update({
                "sublimit_forensics": forensic_sublimit, "sublimit_notification": notification_sublimit,
            })
            try:
                save_company_profile_for_owner(company_id, user["user_id"], updated, "Five-method assessment policy settings", data_source="uploaded")
                st.success("Five-method assessment policy settings saved. Previous calculations are marked stale and will be recalculated.")
                if selected_case_id:
                    _auto_calculate_case(user, company_id, selected_case_id)
                st.rerun()
            except Exception as exc:
                st.error(f"Could not save assessment policy settings: {exc}")


def _render_company_incident_financial_inputs(
    selected_case: dict | None, user: dict, company_id: str
) -> None:
    """Organization-only secondary-loss assumptions and approval-gated invoice overrides."""
    if not selected_case:
        return
    case_id = selected_case["case_id"]
    current = selected_case.get("company_incident_financial_inputs") or get_company_incident_financial_inputs(
        case_id, company_id, user["user_id"]
    )
    st.markdown("### Organization-only secondary-loss assumptions")
    st.caption("Use documented organization estimates for secondary loss modules. Confirmed SLA penalties, rebates, regulatory fines and logistics costs are imported from the SOC-approved operational facts above.")
    with st.form(f"org_incident_expenses_{case_id}"):
        a, b, c = st.columns(3)
        with a:
            customer_compensation = st.number_input("Customer compensation estimate", min_value=0.0, value=float(current.get("customer_compensation", 0) or 0), step=100.0)
        with b:
            legal_claims = st.number_input("Additional legal claims / defense estimate", min_value=0.0, value=float(current.get("legal_claims", 0) or 0), step=100.0)
        with c:
            potential = st.number_input("Potential / unassessed regulatory exposure (excluded from settled loss)", min_value=0.0, value=float(current.get("potential_regulatory_exposure", 0) or 0), step=1000.0)
        override = st.number_input("Audited gross-loss override (0 = calculated gross)", min_value=0.0, value=float(current.get("gross_loss_override", 0) or 0), step=1000.0)
        reason = st.text_area("Override audit reason / evidence reference", value=str(current.get("gross_loss_override_reason", "") or ""), height=70, help="Required when the audited gross-loss override is greater than zero.")
        save_inputs = st.form_submit_button("Save Organization assumptions and recalculate", type="primary", use_container_width=True)
    if save_inputs:
        try:
            save_company_incident_financial_inputs(
                case_id, company_id, user["user_id"], {
                    "customer_compensation": customer_compensation,
                    "legal_claims": legal_claims,
                    "potential_regulatory_exposure": potential,
                    "gross_loss_override": override,
                    "gross_loss_override_reason": reason,
                    "invoice_overrides": current.get("invoice_overrides", {}),
                },
            )
            _auto_calculate_case(user, company_id, case_id)
            st.rerun()
        except Exception as exc:
            st.error(f"Could not save Organization assumptions: {exc}")

    st.markdown("### Invoice and insurance settlement overrides")
    st.caption("An approved invoice replaces its corresponding estimated cost. Pending or rejected entries do not affect the calculation. Every approved entry must include a source reference; the system records approver and timestamp.")
    existing = current.get("invoice_overrides") or {}
    labels = {
        "dfir": "External DFIR invoice",
        "legal": "External legal invoice",
        "recovery": "Recovery invoice (replaces the recovery estimate)",
        "logistics": "Expedited logistics invoice",
        "insurance_settlement": "Insurance settlement (replaces calculated recovery)",
    }
    invoice_values = {}
    with st.form(f"org_invoice_overrides_{case_id}"):
        for key, label in labels.items():
            old = existing.get(key) or {}
            st.markdown(f"**{label}**")
            amount_col, reference_col, status_col = st.columns([1, 2, 1])
            amount_col_value = amount_col.number_input(
                f"Amount ({key})", min_value=0.0, value=float(old.get("amount", 0) or 0), step=100.0,
                key=f"invoice_amount_{case_id}_{key}", label_visibility="collapsed",
            )
            reference_value = reference_col.text_input(
                f"Source reference ({key})", value=str(old.get("reference", "") or ""),
                key=f"invoice_reference_{case_id}_{key}", placeholder="Invoice / settlement reference",
                label_visibility="collapsed",
            )
            current_status = str(old.get("approval_status", "Pending") or "Pending")
            status_value = status_col.selectbox(
                f"Approval status ({key})", ["Pending", "Approved", "Rejected"],
                index=["Pending", "Approved", "Rejected"].index(current_status) if current_status in ["Pending", "Approved", "Rejected"] else 0,
                key=f"invoice_status_{case_id}_{key}", label_visibility="collapsed",
            )
            invoice_values[key] = {"amount": amount_col_value, "reference": reference_value, "approval_status": status_value}
        save_invoices = st.form_submit_button("Save invoice overrides and recalculate", type="primary", use_container_width=True)
    if save_invoices:
        try:
            save_company_incident_financial_inputs(
                case_id, company_id, user["user_id"], {
                    "customer_compensation": current.get("customer_compensation", 0),
                    "legal_claims": current.get("legal_claims", 0),
                    "potential_regulatory_exposure": current.get("potential_regulatory_exposure", 0),
                    "gross_loss_override": current.get("gross_loss_override", 0),
                    "gross_loss_override_reason": current.get("gross_loss_override_reason", ""),
                    "invoice_overrides": invoice_values,
                },
            )
            _auto_calculate_case(user, company_id, case_id)
            st.rerun()
        except Exception as exc:
            st.error(f"Could not save invoice overrides: {exc}")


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
    st.caption("The validated dataset has five connected parts: (1) organization baseline and policy parameters, (2) Asset & BIA inventory, (3) locked SOC-approved incident operational facts, (4) uncertainty and distribution parameters, and (5) invoice and insurance settlement overrides. Only the Organization can edit its private financial assumptions.")
    st.download_button(
        "Download approved financial dataset template (CSV)",
        data=make_company_template_csv(),
        file_name="company_financial_dataset_template.csv",
        mime="text/csv",
        type="secondary",
    )

    upload_tab, generate_tab, edit_tab, assets_tab = st.tabs([
        "Upload dataset", "Generate baseline", "View / edit saved dataset", "Asset & BIA Inventory",
    ])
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
        st.info(
            "The baseline contains example assets only. After generating it, open the **Asset & BIA Inventory** tab "
            "to enter your organization's full asset register using the general Asset ID field. IDs shown in a "
            "validation message are references from the selected incident, not a fixed list to hard-code."
        )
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

            st.markdown("**Complete five-part saved dataset**")
            st.caption("Asset IDs must match the SOC-approved affected hosts. Each asset needs a criticality tier, business process, RTO/RPO/MTD, positive +1h/+4h/+8h/+24h loss rates, operational-state weights, restoration price and replacement value. Missing prices are validation errors, not zero-cost assumptions.")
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

    with assets_tab:
        if not profile:
            st.info("Generate a baseline or upload a company financial dataset first. You can then maintain your organization's Asset & BIA inventory here.")
        else:
            st.markdown("### Organization Asset & BIA Inventory")
            st.caption(
                "Add your organization's full asset register here. The Asset ID column is a general field "
                "for every asset row; it is not limited to the IDs shown in an incident validation message. "
                "Enter the real Asset IDs used by your organization, along with their BIA and recovery values."
            )
            export_col, template_col = st.columns(2)
            with template_col:
                st.download_button(
                    "Download blank Asset & BIA CSV template",
                    data=make_asset_inventory_template_csv(),
                    file_name="organization_asset_bia_inventory_template.csv",
                    mime="text/csv",
                    key="download_asset_bia_inventory_template",
                    use_container_width=True,
                )
            with export_col:
                current_inventory_csv = asset_inventory_to_dataframe(profile.get("assets", [])).to_csv(index=False).encode("utf-8-sig")
                st.download_button(
                    "Export current Asset & BIA inventory",
                    data=current_inventory_csv,
                    file_name="organization_asset_bia_inventory.csv",
                    mime="text/csv",
                    key="export_current_asset_bia_inventory",
                    use_container_width=True,
                )
            asset_upload = st.file_uploader(
                "Import or update multiple assets from CSV",
                type=["csv"],
                key="organization_asset_inventory_csv_upload",
                help="The CSV must contain an Asset ID column and one row per asset. Existing assets not included in the file are preserved.",
            )
            if asset_upload is not None:
                imported_assets, import_error = parse_asset_inventory_upload(asset_upload)
                if import_error:
                    st.error(import_error)
                elif imported_assets is not None:
                    st.dataframe(asset_inventory_to_dataframe(imported_assets), use_container_width=True, hide_index=True)
                    if st.button("Add / update assets from CSV", key="save_asset_inventory_csv", type="secondary"):
                        try:
                            updated_profile = json.loads(json.dumps(profile))
                            existing = {
                                str(item.get("asset_id", "")).strip(): item
                                for item in updated_profile.get("assets", [])
                                if isinstance(item, dict) and str(item.get("asset_id", "")).strip()
                            }
                            for asset in imported_assets:
                                asset_id = str(asset.get("asset_id", "")).strip()
                                if asset_id:
                                    existing[asset_id] = asset
                            updated_profile["assets"] = list(existing.values())
                            inventory_errors = validate_company_profile(updated_profile)
                            if inventory_errors:
                                raise ValueError("Asset inventory validation failed:\n" + "\n".join(inventory_errors))
                            save_company_profile_for_owner(
                                company_id, user["user_id"], updated_profile,
                                "Organization Asset & BIA inventory CSV import", data_source="uploaded",
                            )
                            st.success(f"Saved {len(imported_assets)} imported asset row(s). Existing assets not in the CSV were preserved.")
                            if selected_case_id:
                                _auto_calculate_case(user, company_id, selected_case_id)
                            st.rerun()
                        except Exception as exc:
                            st.error(f"Could not import the Asset & BIA inventory: {exc}")

            st.markdown("**Edit Asset IDs and BIA details**")
            st.caption("Use the editable table to add, update or remove any number of assets. Each row must have a unique Asset ID and complete BIA fields.")
            asset_frame = asset_inventory_to_dataframe(profile.get("assets", []))
            edited_asset_frame = st.data_editor(
                asset_frame,
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                key="organization_asset_bia_inventory_editor",
                column_config={
                    "Asset ID": st.column_config.TextColumn("Asset ID", help="Unique organization asset identifier; must match SOC case asset references."),
                    "Stores PII": st.column_config.CheckboxColumn("Stores PII"),
                    "Business Unit ID": st.column_config.TextColumn("Business Unit ID", help="Must match a Business Unit ID in this dataset."),
                },
            )
            if st.button("Validate and save Asset & BIA inventory", type="primary", key="save_asset_bia_inventory"):
                try:
                    updated_profile = json.loads(json.dumps(profile))
                    updated_profile["assets"] = asset_inventory_from_dataframe(edited_asset_frame)
                    inventory_errors = validate_company_profile(updated_profile)
                    if inventory_errors:
                        raise ValueError("Asset inventory validation failed:\n" + "\n".join(inventory_errors))
                    save_company_profile_for_owner(
                        company_id, user["user_id"], updated_profile,
                        "Organization Asset & BIA inventory editor", data_source="uploaded",
                    )
                    st.success(f"Saved {len(updated_profile['assets'])} organization asset(s).")
                    if selected_case_id:
                        _auto_calculate_case(user, company_id, selected_case_id)
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not save the Asset & BIA inventory: {exc}")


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
    try:
        from modules.reports import build_company_case_pdf
        report_bytes = build_company_case_pdf(case["case_id"], company_id, user["user_id"])
        st.download_button(
            "Export finalized incident and financial assessment report (PDF)",
            data=report_bytes, file_name=f"{case['case_id']}_financial_assessment_report.pdf",
            mime="application/pdf", key=f"org_finalized_report_{case['case_id']}",
        )
    except Exception as exc:
        st.warning(f"The incident report could not be generated: {exc}")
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
    try:
        from modules.reports import build_company_case_pdf
        report_bytes = build_company_case_pdf(selected["case_id"], company_id, user["user_id"])
        st.download_button(
            "Export final financial assessment report (PDF)",
            data=report_bytes, file_name=f"{selected['case_id']}_financial_assessment_report.pdf",
            mime="application/pdf", key=f"org_financial_report_{selected['case_id']}",
        )
    except Exception as exc:
        st.warning(f"The report could not be generated: {exc}")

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

    assessment_results = selected.get("assessment_results") or financial_metadata.get("assessment_results") or {}
    if assessment_results:
        st.markdown("## Five financial assessment methods")
        st.caption("The five methods are calculated against the same finalized SOC incident facts and the same approved Organization dataset version.")
        cost_method = assessment_results.get("cost_based_accounting", {})
        bia = assessment_results.get("business_impact_analysis", {})
        fair = assessment_results.get("fair_loss_magnitude", {})
        mam = assessment_results.get("fair_mam_materiality", {})
        monte = assessment_results.get("monte_carlo_simulation", {})

        with st.expander("1. Cost-Based Accounting", expanded=True):
            st.write("Purpose: deterministic and auditable accounting for workforce, downtime, response, recovery and evidence-confirmed exposure costs.")
            st.code("Gross Loss = Workforce + Business Downtime + Incident Response + Recovery + Data Exposure\nNet Loss = max(0, Adjusted Gross Loss - Final Insurance Recovery)")
            st.write("Approved invoice overrides replace their corresponding estimates before adjusted gross loss is calculated.")
            st.json({"category_costs": breakdown, "gross_incident_loss": selected.get("gross_incident_loss"), "insurance_recovery": selected.get("insurance_recovery"), "net_company_loss": selected.get("net_company_loss"), "dataset_version": financial_metadata.get("dataset_version")})

        with st.expander("2. Time-Phased Business Impact Analysis (BIA)", expanded=True):
            st.write(bia.get("formula", "BIA uses time-dependent business losses."))
            st.caption(bia.get("rate_interpolation", ""))
            horizons = bia.get("cumulative_loss", {})
            if horizons:
                bia_frame = pd.DataFrame([{"Horizon": label, "Cumulative loss": amount} for label, amount in horizons.items()])
                bia_chart = px.line(bia_frame, x="Horizon", y="Cumulative loss", markers=True, title="Cumulative time-phased business impact")
                bia_chart.update_layout(yaxis_title=f"Loss ({currency})", yaxis_tickformat=",.2f")
                st.plotly_chart(bia_chart, use_container_width=True)
                st.dataframe(pd.DataFrame([{"Horizon": label, "Cumulative loss": _money(amount, currency)} for label, amount in horizons.items()]), use_container_width=True, hide_index=True)
            bia_kpis = st.columns(3)
            bia_kpis[0].metric("Actual-duration BIA loss", _money(bia.get("actual_incident_duration_loss", 0), currency))
            bia_kpis[1].metric("Actual disruption hours", f"{float(bia.get('actual_incident_duration_hours', 0) or 0):,.2f}")
            bia_kpis[2].metric("Difference vs flat-rate", _money(bia.get("time_phased_vs_flat_rate_difference", 0), currency))
            st.write("**Recovery objective breaches**", bia.get("recovery_objective_breaches", []))
            st.write("**Per-asset BIA result**", bia.get("asset_loss_breakdown", []))

        with st.expander("3. FAIR Loss Magnitude", expanded=True):
            st.write(fair.get("formula", "FAIR estimates primary and secondary loss magnitudes."))
            fair_ranges = fair.get("total_loss_magnitude_range", {})
            fair_cols = st.columns(3)
            fair_cols[0].metric("Minimum", _money(fair_ranges.get("minimum", 0), currency))
            fair_cols[1].metric("Most likely", _money(fair_ranges.get("most_likely", 0), currency))
            fair_cols[2].metric("Maximum", _money(fair_ranges.get("maximum", 0), currency))
            st.write("**Primary losses**", fair.get("primary_loss_range", {}))
            st.write("**Secondary losses**", fair.get("secondary_loss_range", {}))
            st.write("**Category ranges**", {"primary": fair.get("primary_loss_categories", {}), "secondary": fair.get("secondary_loss_categories", {})})
            st.caption(fair.get("scope_note", ""))

        with st.expander("4. FAIR-MAM Materiality Assessment", expanded=True):
            st.write(mam.get("formula", "Configured loss-module weighting model."))
            m1, m2, m3 = st.columns(3)
            m1.metric("Classification", mam.get("materiality_classification", "Not available"))
            m2.metric("Weighted materiality value", _money(mam.get("weighted_materiality_value", 0), currency))
            m3.metric("Aggregated value", _money(mam.get("aggregated_materiality_value", 0), currency))
            st.write("**Configured thresholds**", {k: _money(v, currency) for k, v in (mam.get("configured_thresholds") or {}).items()})
            st.write("**Exceeded thresholds**", mam.get("exceeded_thresholds", []))
            st.write("**Related incidents in aggregation window**", _money(mam.get("related_incident_aggregated_loss", 0), currency))
            st.caption(mam.get("threshold_rule", ""))

        with st.expander("5. Monte Carlo Simulation", expanded=True):
            st.write(monte.get("formula", "Monte Carlo evaluates uncertain financial outcomes."))
            mc1, mc2, mc3 = st.columns(3)
            mc1.metric("Mean loss", _money(monte.get("mean_financial_loss", 0), currency))
            mc2.metric("Standard deviation", _money(monte.get("standard_deviation", 0), currency))
            mc3.metric("Iterations", f"{int(monte.get('simulation_iteration_count', 0) or 0):,}")
            percentile_rows = [{"Percentile": p, "Estimated loss": _money(monte.get(p), currency)} for p in ("P50", "P90", "P95")]
            st.dataframe(pd.DataFrame(percentile_rows), use_container_width=True, hide_index=True)
            p_cols = st.columns(2)
            p_cols[0].metric("Deductible exceedance probability", f"{float(monte.get('deductible_exceedance_probability', 0) or 0)*100:.2f}%")
            mat_probability = monte.get("materiality_exceedance_probability")
            p_cols[1].metric("Materiality exceedance probability", f"{float(mat_probability)*100:.2f}%" if mat_probability is not None else "Threshold not configured")
            distribution_data = monte.get("loss_distribution", {}) or {}
            edges = distribution_data.get("bin_edges", [])
            counts = distribution_data.get("counts", [])
            if len(edges) == len(counts) + 1 and counts:
                histogram = pd.DataFrame({"Loss range midpoint": [(edges[i] + edges[i+1]) / 2 for i in range(len(counts))], "Simulation count": counts})
                mc_chart = px.bar(histogram, x="Loss range midpoint", y="Simulation count", title="Monte Carlo financial loss distribution")
                mc_chart.update_layout(xaxis_title=f"Loss ({currency})")
                st.plotly_chart(mc_chart, use_container_width=True)
            st.caption(f"Distribution: {monte.get('distribution_type')} · Seed: {monte.get('random_seed')} · Reproducible run.")
        st.caption(f"Dataset reference: {financial_metadata.get('dataset_reference') or 'Organization financial dataset'} · Dataset version: {financial_metadata.get('dataset_version') or 'not recorded'} · Assessment version: {financial_metadata.get('assessment_version') or 'not recorded'}.")

    st.markdown("### Insurance recovery and net loss")
    insurance_cols = st.columns(3)
    insurance_cols[0].metric("Eligible loss", _money(financial_metadata.get("eligible_loss", selected.get("gross_incident_loss")), currency))
    insurance_cols[1].metric("Policy deductible", _money(financial_metadata.get("policy_deductible", insurance.get("retention_deductible", 0)), currency))
    insurance_cols[2].metric("Coverage limit", _money(financial_metadata.get("coverage_limit", insurance.get("aggregate_limit", 0)), currency))
    st.caption("Eligible loss is reduced by coverage exclusions and category sub-limits. Estimated recovery = min(coverage limit, max(0, eligible loss − deductible)) × (1 − company co-insurance share). An approved insurer settlement replaces the estimated recovery. Net Company Loss = Adjusted Gross Loss − Final Insurance Recovery.")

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
    st.caption("Authorized company users can append actual vendor invoices and insurer settlement records. Entries are immutable, tenant-scoped and recorded with file provenance. To affect the five-method calculation, enter the invoice or settlement above and mark it Approved; this evidence archive alone does not change calculated results.")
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
        st.caption("This is an evidence-based presentation comparison only. To update the official assessment, enter the document in the approval-gated invoice and settlement controls above, approve it, and recalculate. Original calculation outputs remain preserved for audit.")

