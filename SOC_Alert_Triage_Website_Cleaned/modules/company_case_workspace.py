"""SOC-only NIST assessment, case handoff and read-only financial result view.

Company financial datasets remain owned and edited only by Organization users.
SOC Analysts may record incident facts before handoff and may view calculation
outputs after the Organization has generated them.
"""
from __future__ import annotations

import ipaddress
import json
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import streamlit as st

from modules.database import get_case_alerts, get_case_notes
from modules.tenancy import (
    get_case_risk_for_analyst,
    save_case_risk_assessment,
    approve_case_for_company,
    revoke_case_company_access,
)
from modules.financial_engine import (
    get_incident_inputs,
    save_incident_inputs,
    get_saved_financial_result,
)
from modules.ui import section_heading
from modules.utils import money


def _list_field(value: str) -> list[str]:
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def _truthy(value: Any) -> bool:
    return str(value or "").strip().casefold() in {"1", "true", "yes", "confirmed", "detected", "exposed"}


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    merged = dict(row)
    raw = row.get("original_data_json")
    if raw:
        try:
            decoded = json.loads(raw) if isinstance(raw, str) else raw
            if isinstance(decoded, dict):
                for key, value in decoded.items():
                    normalized = str(key).strip().lower().replace(" ", "_")
                    if normalized not in merged or merged.get(normalized) in (None, ""):
                        merged[normalized] = value
        except (TypeError, ValueError, json.JSONDecodeError):
            pass
    return merged


def _value(row: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = str(row.get(key) or "").strip()
        if value and value.casefold() not in {"unknown", "none", "null", "n/a", "-"}:
            return value
    return ""


def _auto_nist_fields(linked_alerts: pd.DataFrame) -> dict[str, Any]:
    """Derive reviewable first-pass NIST fields from the alerts linked to a case."""
    rows = [_payload(item) for item in linked_alerts.to_dict(orient="records")] if not linked_alerts.empty else []
    count = len(rows)
    if not rows:
        return {
            "threat_source": "Unknown - analyst verification required",
            "threat_event": "No linked alerts are available to draft a threat scenario.",
            "affected_assets": [], "exposure_status": "No Evidence", "confirmed_exposed_records": 0,
            "likelihood": "Low", "overall_risk": "Low", "control_effectiveness": 0.50,
            "alert_count": 0, "time_range": "Not available", "max_severity": "Low",
        }

    timestamps: list[datetime] = []
    source_ips: list[str] = []
    target_assets: list[str] = []
    event_names: list[str] = []
    source_labels: list[str] = []
    severities: list[str] = []
    exposure_flagged = False
    exposed_counts: list[int] = []

    for row in rows:
        stamp = _value(row, "timestamp", "event_time", "created_at")
        if stamp:
            try:
                parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                timestamps.append(parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc))
            except ValueError:
                pass

        src = _value(row, "source_ip", "src_ip", "source_address", "src")
        if src and src not in source_ips:
            source_ips.append(src)
        host = _value(row, "host", "hostname", "computer", "computer_name", "device_name", "target_host", "asset_id", "asset")
        if host and host not in target_assets:
            target_assets.append(host)
        event = _value(row, "event_type", "title", "rule_name", "category", "type")
        if event and event not in event_names:
            event_names.append(event)
        source_label = _value(row, "source", "vendor", "integration", "product")
        if source_label and source_label not in source_labels:
            source_labels.append(source_label)
        severity = _value(row, "severity", "severity_hint", "priority").title()
        if severity:
            severities.append(severity)

        exposure_status = _value(row, "exposure_status").casefold()
        if exposure_status in {"confirmed", "exposed"}:
            exposure_flagged = True
        for flag in (
            "confirmed_exposure", "exposure_confirmed", "data_exfiltration_detected",
            "exfiltration_detected", "confirmed_data_exposure", "record_exposure_confirmed",
        ):
            if _truthy(row.get(flag)):
                exposure_flagged = True
        for field in ("confirmed_exposed_records", "exposed_records", "records_exposed", "exfiltrated_records"):
            try:
                value = int(float(row.get(field) or 0))
                if value > 0:
                    exposure_flagged = True
                    exposed_counts.append(value)
            except (TypeError, ValueError):
                continue

    # Infer only a cautious initial source label. The analyst must verify it.
    joined_sources = " ".join(source_labels).casefold()
    joined_events = " ".join(event_names).casefold()
    if any(word in joined_sources for word in ("supplier", "vendor", "third party", "integration")):
        threat_source = "Supplier or integration source (auto-inferred)"
    elif source_ips:
        is_global = False
        uncertain = False
        for source_ip in source_ips:
            try:
                ip = ipaddress.ip_address(source_ip)
                if ip.is_global:
                    is_global = True
                elif ip.is_reserved or ip.is_unspecified or ip.is_multicast:
                    uncertain = True
                elif ip.is_private or ip.is_loopback or ip.is_link_local:
                    pass
                else:
                    uncertain = True
            except ValueError:
                uncertain = True
        if is_global:
            threat_source = "External source IP observed (verify as external attacker)"
        elif uncertain:
            threat_source = "Source IP observed - origin requires analyst verification"
        elif any(word in joined_events for word in ("account", "login", "authentication", "privilege", "mfa")):
            threat_source = "Internal or compromised account (auto-inferred)"
        else:
            threat_source = "Internal host or service source (auto-inferred)"
    elif any(word in joined_events for word in ("vendor", "supplier", "integration")):
        threat_source = "Supplier or integration source (auto-inferred)"
    elif any(word in joined_events for word in ("account", "login", "authentication", "privilege", "mfa")):
        threat_source = "Insider or compromised account (auto-inferred)"
    else:
        threat_source = "Unknown - analyst verification required"

    start_time = min(timestamps) if timestamps else None
    end_time = max(timestamps) if timestamps else None
    time_range = (
        f"{start_time.isoformat()} to {end_time.isoformat()}" if start_time and end_time else "Timestamp unavailable"
    )
    event_summary = ", ".join(event_names[:3]) or "Security activity"
    source_summary = ", ".join(source_ips[:3]) or "not recorded"
    target_summary = ", ".join(target_assets[:5]) or "not identified"
    threat_event = (
        f"Correlated {event_summary} activity from source IP(s) {source_summary}, "
        f"targeting host/asset(s) {target_summary}; observed time range: {time_range}."
    )

    # Only explicit event/log fields can override the No Evidence / zero-record defaults.
    exposure_status = "Confirmed" if exposure_flagged else "No Evidence"
    confirmed_exposed_records = max(exposed_counts, default=0) if exposure_flagged else 0

    severity_rank = {"Low": 1, "Normal": 1, "Medium": 2, "High": 3, "Critical": 4}
    max_severity = max(severities or ["Low"], key=lambda value: severity_rank.get(value, 1))
    severity_score = severity_rank.get(max_severity, 1)
    count_bonus = 0 if count == 1 else 1 if count <= 3 else 2
    frequency_bonus = 1 if count >= 3 and timestamps and (end_time - start_time).total_seconds() <= 5 * 60 else 0
    default_control_effectiveness = 0.50
    # The default 0.50 control factor is explicit and intentionally neutral.
    control_adjustment = int(round((0.50 - default_control_effectiveness) * 2))
    risk_score = max(1, severity_score + count_bonus + frequency_bonus + control_adjustment)
    # Severity is included in both initial triage outputs, alongside alert count
    # and frequency. The 0.50 default control factor is neutral until verified.
    likelihood_score = max(1, severity_score + count_bonus + frequency_bonus + control_adjustment)
    overall_risk = "High" if risk_score >= 5 else "Moderate" if risk_score >= 3 else "Low"
    likelihood = "High" if likelihood_score >= 4 else "Moderate" if likelihood_score >= 2 else "Low"

    return {
        "threat_source": threat_source,
        "threat_event": threat_event,
        "affected_assets": target_assets,
        "exposure_status": exposure_status,
        "confirmed_exposed_records": confirmed_exposed_records,
        "likelihood": likelihood,
        "overall_risk": overall_risk,
        "control_effectiveness": default_control_effectiveness,
        "alert_count": count,
        "time_range": time_range,
        "max_severity": max_severity,
    }


def _render_auto_fields(auto: dict[str, Any]) -> None:
    st.markdown("**Automated extraction from correlated alerts**")
    cols = st.columns(4)
    cols[0].metric("Linked alerts", auto["alert_count"])
    cols[1].metric("Highest severity", auto["max_severity"])
    cols[2].metric("Initial likelihood", auto["likelihood"])
    cols[3].metric("Initial NIST rating", auto["overall_risk"])
    st.write(f"**Threat source (draft):** {auto['threat_source']}")
    st.write(f"**Threat event / scenario (draft):** {auto['threat_event']}")
    st.write("**Affected asset IDs:** " + (", ".join(auto["affected_assets"]) if auto["affected_assets"] else "None extracted"))
    exp_col, records_col = st.columns(2)
    exp_col.metric("Exposure status", auto["exposure_status"])
    records_col.metric("Confirmed exposed records", f"{auto['confirmed_exposed_records']:,}")
    st.caption(
        "Initial likelihood and risk are a triage heuristic based on alert severity, alert count/frequency, "
        "and default control effectiveness of 0.50. The analyst must verify the fields and may apply a documented override."
    )


def render_company_case_workspace(case: dict) -> None:
    case_id = case["case_id"]
    user = st.session_state.get("authenticated_user") or {}
    user_id = user.get("user_id")
    actor = str(user.get("username") or "SOC Analyst")
    company_id = str(case.get("company_id") or st.session_state.get("active_company_id") or "")
    sent_to_company = bool(case.get("approved_for_company")) or case.get("status") == "Sent to Organization"
    if not company_id:
        st.warning("Assign this incident to the selected organization before preparing the company handoff.")
        return

    section_heading("Organization Assignment", "The target organization is selected in the SOC sidebar")
    st.caption(f"Target organization ID: {company_id}")

    risk = get_case_risk_for_analyst(case_id, company_id=company_id, viewer_user_id=user_id) or {}
    linked_alerts = get_case_alerts(case_id, company_id=company_id, viewer_user_id=user_id)
    auto = _auto_nist_fields(linked_alerts)

    with st.expander("NIST SP 800-30 Risk Assessment", expanded=not bool(risk.get("approved_summary"))):
        _render_auto_fields(auto)
        if sent_to_company:
            st.markdown("---")
            st.markdown("**Analyst-verified fields (read-only after handoff)**")
            st.write(f"**Threat source:** {risk.get('threat_source') or auto['threat_source']}")
            st.write(f"**Threat event / scenario:** {risk.get('threat_event') or auto['threat_event']}")
            st.write(f"**Likelihood:** {risk.get('likelihood') or auto['likelihood']}")
            st.write(f"**Overall NIST rating:** {risk.get('overall_risk') or auto['overall_risk']}")
            st.write(f"**Vulnerability / predisposing conditions:** {risk.get('vulnerability') or 'Not recorded'}")
            st.write(f"**Existing controls:** {risk.get('existing_controls') or 'Not recorded'}")
            st.write(f"**Adverse impact:** {risk.get('adverse_impact') or 'Not recorded'}")
            st.write(f"**Recommended corrective actions:** {risk.get('recommended_actions') or 'Not recorded'}")
            st.write(f"**Approved company-facing summary:** {risk.get('approved_summary') or 'Not recorded'}")
            st.write(f"**Internal SOC technical findings:** {risk.get('technical_findings') or 'Not recorded'}")
            st.write("**Affected asset identifiers:** " + (", ".join(risk.get("affected_assets", [])) or "None recorded"))
        else:
            with st.form(f"nist_case_assessment_{case_id}"):
                col1, col2 = st.columns(2)
                with col1:
                    threat_source = st.text_input(
                        "Threat source (auto-drafted; verify or correct)",
                        value=risk.get("threat_source") or auto["threat_source"],
                    )
                    threat_event = st.text_area(
                        "Threat event / scenario (auto-drafted; verify or correct)",
                        value=risk.get("threat_event") or auto["threat_event"], height=105,
                    )
                    vulnerability = st.text_area(
                        "Vulnerability and predisposing conditions", value=risk.get("vulnerability", ""), height=85,
                    )
                    existing_controls = st.text_area(
                        "Existing controls and effectiveness", value=risk.get("existing_controls", ""), height=85,
                    )
                    control_effectiveness = st.slider(
                        "Analyst-verified control effectiveness", 0.0, 1.0,
                        float(risk.get("control_effectiveness", 0.5) if risk.get("control_effectiveness") is not None else 0.5),
                        0.05,
                        help="The initial automated NIST score uses 0.50 by default. This field records the analyst's verified assessment.",
                    )
                with col2:
                    likelihood_options = ["Very Low", "Low", "Moderate", "High", "Very High"]
                    likelihood_default = risk.get("likelihood") or auto["likelihood"]
                    likelihood_index = likelihood_options.index(likelihood_default) if likelihood_default in likelihood_options else 2
                    likelihood = st.selectbox("Likelihood assessment (manual verification / override)", likelihood_options, index=likelihood_index)
                    impact = st.text_area("Adverse impact analysis", value=risk.get("adverse_impact", ""), height=85)
                    risk_options = ["Low", "Moderate", "High", "Critical"]
                    risk_default = risk.get("overall_risk") or auto["overall_risk"]
                    risk_index = risk_options.index(risk_default) if risk_default in risk_options else 1
                    overall_risk = st.selectbox("Overall NIST SP 800-30 rating (manual verification / override)", risk_options, index=risk_index)
                    recommendations = st.text_area("Recommended corrective actions", value=risk.get("recommended_actions", ""), height=85)
                st.markdown("**Human accountability and sharing controls**")
                approved_summary = st.text_area(
                    "Approved company-facing summary",
                    value=risk.get("approved_summary", ""), height=100,
                    help="This sanitized summary is visible to the linked organization after you select Send to Company.",
                )
                technical_findings = st.text_area(
                    "Internal SOC technical findings (never shared with the organization)",
                    value=risk.get("technical_findings", ""), height=90,
                )
                affected_assets_text = st.text_input(
                    "Affected asset identifiers (auto-extracted; verify or correct)",
                    value=", ".join(risk.get("affected_assets") or auto["affected_assets"]),
                )
                st.caption(
                    f"Evidence-based exposure default: {auto['exposure_status']} · "
                    f"{auto['confirmed_exposed_records']:,} confirmed exposed records. "
                    "Only an explicit log/rule flag changes the automated default."
                )
                confirmed_incident = st.checkbox(
                    "Confirmed security incident (used for 12-month recurrence tracking)",
                    value=bool(risk.get("confirmed_incident", False)),
                )
                save_risk = st.form_submit_button("Save NIST Assessment and Mark Case Ready", type="primary", use_container_width=True)
            if save_risk:
                values = {
                    "threat_source": threat_source,
                    "threat_event": threat_event,
                    "vulnerability": vulnerability,
                    "existing_controls": existing_controls,
                    "control_effectiveness": control_effectiveness,
                    "likelihood": likelihood,
                    "adverse_impact": impact,
                    "overall_risk": overall_risk,
                    "recommended_actions": recommendations,
                    "approved_summary": approved_summary,
                    "technical_findings": technical_findings,
                    "affected_assets": _list_field(affected_assets_text),
                    "confirmed_incident": confirmed_incident,
                    "auto_threat_source": auto["threat_source"],
                    "auto_threat_event": auto["threat_event"],
                    "auto_affected_assets": auto["affected_assets"],
                    "exposure_status": auto["exposure_status"],
                    "confirmed_exposed_records": auto["confirmed_exposed_records"],
                    "auto_likelihood": auto["likelihood"],
                    "auto_overall_risk": auto["overall_risk"],
                    "auto_control_effectiveness": auto["control_effectiveness"],
                    "auto_alert_count": auto["alert_count"],
                }
                try:
                    save_case_risk_assessment(case_id, company_id, values, actor, actor_user_id=user_id)
                    st.success("NIST assessment saved. The case is ready for the Send to Company step after at least one investigation note is recorded.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not save the NIST assessment: {exc}")

    saved_inputs = get_incident_inputs(case_id, company_id=company_id, viewer_user_id=user_id)
    section_heading("Step A — Incident Operational Facts", "SOC records verified non-financial evidence before the organization handoff")
    if sent_to_company:
        st.caption("These operational facts were finalized by the SOC Analyst and are read-only after handoff.")
        if saved_inputs:
            read_only_rows = [
                {"Operational fact": "Business downtime (hours)", "Recorded value": saved_inputs.get("downtime_hours", 0)},
                {"Operational fact": "Degraded-operation hours", "Recorded value": saved_inputs.get("degraded_hours", 0)},
                {"Operational fact": "Emergency cloud failover hours", "Recorded value": saved_inputs.get("cloud_failover_hours", 0)},
                {"Operational fact": "External DFIR hours", "Recorded value": saved_inputs.get("external_dfir_hours", 0)},
                {"Operational fact": "Internal IT overtime hours", "Recorded value": saved_inputs.get("internal_overtime_hours", 0)},
                {"Operational fact": "External legal hours", "Recorded value": saved_inputs.get("legal_hours", 0)},
                {"Operational fact": "Confirmed data-loss duration (hours)", "Recorded value": saved_inputs.get("data_loss_hours", 0)},
                {"Operational fact": "Confirmed SLA penalties", "Recorded value": saved_inputs.get("confirmed_sla_penalties", 0)},
                {"Operational fact": "Confirmed SLA rebates", "Recorded value": saved_inputs.get("confirmed_sla_rebates", 0)},
                {"Operational fact": "Confirmed regulatory fines", "Recorded value": saved_inputs.get("confirmed_regulatory_fine", 0)},
                {"Operational fact": "Expedited logistics cost", "Recorded value": saved_inputs.get("expedited_logistics_cost", 0)},
                {"Operational fact": "Exposure Status", "Recorded value": saved_inputs.get("exposure_status", "Confirmed" if saved_inputs.get("confirmed_exposure") else "No Evidence")},
                {"Operational fact": "Confirmed exposed records", "Recorded value": saved_inputs.get("confirmed_exposed_records", saved_inputs.get("exposed_records", 0))},
                {"Operational fact": "Asset IDs requiring restoration", "Recorded value": ", ".join(saved_inputs.get("restore_asset_ids", [])) or "None recorded"},
                {"Operational fact": "Asset IDs requiring replacement", "Recorded value": ", ".join(saved_inputs.get("replace_asset_ids", [])) or "None recorded"},
            ]
            st.dataframe(pd.DataFrame(read_only_rows), use_container_width=True, hide_index=True)
        else:
            st.info("No operational impact facts were recorded for this case.")
    else:
        with st.form(f"company_incident_operational_inputs_{case_id}"):
            st.caption("Record verified operational quantities and confirmed financial facts (SLA penalties, rebates, regulatory fines and logistics). Organization rates, estimated costs, invoices and insurance settlements are entered after handoff.")
            c1, c2, c3 = st.columns(3)
            with c1:
                downtime = st.number_input("Business downtime (hours)", min_value=0.0, max_value=8760.0, value=float(saved_inputs.get("downtime_hours", 0) or 0), step=0.5)
                degraded_hours = st.number_input("Degraded-operation hours (exclude overlap with other windows)", min_value=0.0, max_value=8760.0, value=float(saved_inputs.get("degraded_hours", 0) or 0), step=0.5)
                cloud_hours = st.number_input("Emergency cloud failover hours (exclude overlap with other windows)", min_value=0.0, max_value=8760.0, value=float(saved_inputs.get("cloud_failover_hours", 0) or 0), step=0.5)
            with c2:
                exposure_status = st.selectbox(
                    "Exposure Status",
                    ["No Evidence", "Confirmed"],
                    index=1 if saved_inputs.get("exposure_status", "Confirmed" if saved_inputs.get("confirmed_exposure") else "No Evidence") == "Confirmed" else 0,
                    help="Data Exposure Cost is charged only when analyst evidence confirms exposure.",
                )
                default_records = saved_inputs.get("confirmed_exposed_records", saved_inputs.get("exposed_records", 0))
                exposed_records = st.number_input("Confirmed exposed records", min_value=0, max_value=1_000_000_000, value=int(default_records or 0), step=100, disabled=exposure_status != "Confirmed")
                ext_dfir_hours = st.number_input("External DFIR hours", min_value=0.0, value=float(saved_inputs.get("external_dfir_hours", 0) or 0), step=1.0)
            with c3:
                overtime_hours = st.number_input("Internal IT overtime hours", min_value=0.0, value=float(saved_inputs.get("internal_overtime_hours", 0) or 0), step=1.0)
                legal_hours = st.number_input("External legal hours", min_value=0.0, value=float(saved_inputs.get("legal_hours", 0) or 0), step=1.0)
                data_loss_hours = st.number_input("Confirmed data-loss duration (hours)", min_value=0.0, value=float(saved_inputs.get("data_loss_hours", 0) or 0), step=0.25)
            active_state_count = sum(float(x or 0) > 0 for x in (downtime, degraded_hours, cloud_hours))
            non_overlap_confirmed = st.checkbox(
                "I confirm outage, degraded-operation and failover durations are separate, non-overlapping periods.",
                value=bool(saved_inputs.get("non_overlapping_states_confirmed", False)),
                help="Required whenever more than one operational state has a duration. This prevents the same hour being counted more than once.",
                disabled=active_state_count <= 1,
            )
            st.markdown("**SOC-confirmed penalties, fines and logistics amounts**")
            money_a, money_b, money_c, money_d = st.columns(4)
            with money_a:
                sla_penalties = st.number_input("Confirmed SLA penalties", min_value=0.0, value=float(saved_inputs.get("confirmed_sla_penalties", 0) or 0), step=100.0)
            with money_b:
                sla_rebates = st.number_input("Confirmed SLA rebates", min_value=0.0, value=float(saved_inputs.get("confirmed_sla_rebates", 0) or 0), step=100.0)
            with money_c:
                regulatory_fine = st.number_input("Confirmed regulatory fines", min_value=0.0, value=float(saved_inputs.get("confirmed_regulatory_fine", 0) or 0), step=1000.0)
            with money_d:
                logistics_cost = st.number_input("Expedited logistics cost", min_value=0.0, value=float(saved_inputs.get("expedited_logistics_cost", 0) or 0), step=100.0)
            st.caption("Record amounts only when supported by SOC investigation evidence, contracts or confirmed notices. Estimated invoices and insurer settlements are handled separately by the Organization.")
            st.markdown("**Asset restoration and replacement evidence**")
            auto_restore_ids = saved_inputs.get("restore_asset_ids") or auto["affected_assets"]
            restore_ids_text = st.text_input(
                "Asset IDs requiring restoration (comma-separated)",
                value=", ".join(auto_restore_ids),
                help="Auto-prefilled from affected assets where available. Verify against the incident and asset register.",
            )
            replace_ids_text = st.text_input("Asset IDs requiring replacement (comma-separated)", value=", ".join(saved_inputs.get("replace_asset_ids", [])))
            save_inputs = st.form_submit_button("Save Incident Operational Facts", type="primary", use_container_width=True)
        if save_inputs:
            values = {
                "downtime_hours": downtime,
                "degraded_hours": degraded_hours,
                "cloud_failover_hours": cloud_hours,
                "exposure_status": exposure_status,
                "confirmed_exposed_records": exposed_records if exposure_status == "Confirmed" else 0,
                "external_dfir_hours": ext_dfir_hours,
                "internal_overtime_hours": overtime_hours,
                "legal_hours": legal_hours,
                "data_loss_hours": data_loss_hours,
                "non_overlapping_states_confirmed": non_overlap_confirmed if active_state_count > 1 else True,
                "confirmed_sla_penalties": sla_penalties,
                "confirmed_sla_rebates": sla_rebates,
                "confirmed_regulatory_fine": regulatory_fine,
                "expedited_logistics_cost": logistics_cost,
                "restore_asset_ids": _list_field(restore_ids_text),
                "replace_asset_ids": _list_field(replace_ids_text),
            }
            try:
                save_incident_inputs(case_id, values, actor, actor_user_id=user_id, company_id=company_id)
                st.success("Verified incident operational facts saved. The organization will calculate the financial impact from its own rates and policy terms after handoff.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not save incident operational facts: {exc}")

    result = get_saved_financial_result(case_id, company_id=company_id, viewer_user_id=user_id)
    section_heading("Financial Results", "Read-only calculated outputs; company financial inputs remain private")
    if result:
        currency = result.get("metadata", {}).get("currency", "USD")
        cols = st.columns(3)
        cols[0].metric("Gross incident loss", money(result["gross_incident_loss"], currency))
        cols[1].metric("Insurance recovery", money(result["insurance_recovery"], currency))
        cols[2].metric("Net company loss", money(result["net_company_loss"], currency))
        categories = result.get("categories", {})
        if categories:
            st.dataframe(
                pd.DataFrame([{"Loss category": name, "Calculated result": money(value, currency)} for name, value in categories.items()]),
                use_container_width=True, hide_index=True,
            )
        metadata = result.get("metadata", {}) or {}
        if metadata.get("potential_regulatory_exposure", 0) > 0:
            st.caption("Potential / unassessed regulatory exposure (conditional; excluded from gross and net incident loss): " + money(metadata.get("potential_regulatory_exposure"), currency))
        assessment = result.get("assessment_results", {}) or {}
        if assessment:
            st.markdown("**Five-method financial assessment (read only)**")
            bia = assessment.get("business_impact_analysis", {}) or {}
            fair = assessment.get("fair_loss_magnitude", {}) or {}
            mam = assessment.get("fair_mam_materiality", {}) or {}
            monte = assessment.get("monte_carlo_simulation", {}) or {}
            with st.expander("Time-Phased Business Impact Analysis (BIA)", expanded=False):
                st.write("Cumulative BIA losses", bia.get("cumulative_loss", {}))
                st.metric("Actual-duration BIA loss", money(bia.get("actual_incident_duration_loss", 0), currency))
                st.write("Recovery objective breaches", bia.get("recovery_objective_breaches", []))
            with st.expander("FAIR Loss Magnitude", expanded=False):
                st.write("Primary loss range", fair.get("primary_loss_range", {}))
                st.write("Secondary loss range", fair.get("secondary_loss_range", {}))
                st.write("Total loss magnitude range", fair.get("total_loss_magnitude_range", {}))
            with st.expander("FAIR-MAM Materiality Assessment", expanded=False):
                st.metric("Materiality classification", mam.get("materiality_classification", "Not available"))
                st.write("Weighted value", money(mam.get("weighted_materiality_value", 0), currency))
                st.write("Exceeded thresholds", mam.get("exceeded_thresholds", []))
            with st.expander("Monte Carlo Simulation", expanded=False):
                st.write("Mean loss", money(monte.get("mean_financial_loss", 0), currency))
                st.write("P50 / P90 / P95", {k: money(monte.get(k), currency) for k in ("P50", "P90", "P95")})
                st.write("Deductible exceedance probability", monte.get("deductible_exceedance_probability"))
                st.write("Materiality exceedance probability", monte.get("materiality_exceedance_probability"))
        st.caption("The SOC Analyst can view completed method outputs, but cannot view or modify the organization's financial dataset, rates, policy terms, invoice records or calculation assumptions.")
    else:
        st.info("No financial calculation is available yet. After the case is sent, the Organization user uploads or generates its financial dataset and the calculation runs automatically.")

    if sent_to_company:
        st.success(f"Case sent to the organization on {case.get('finalized_at') or 'the recorded handoff date'}. The company can now view its approved report and perform its own financial evaluation.")
        if st.button("Revoke Organization Access", key=f"revoke_company_case_{case_id}"):
            try:
                revoke_case_company_access(case_id, actor, actor_user_id=user_id, company_id=company_id)
                st.success("Organization access revoked. The case returned to In Progress for controlled updates.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not revoke organization access: {exc}")
    else:
        notes = get_case_notes(case_id, company_id=company_id, viewer_user_id=user_id)
        has_summary = bool((risk.get("approved_summary") or "").strip())
        ready = bool(notes) and has_summary
        if not notes:
            st.info("Step B is locked until at least one investigation note is recorded.")
        if not has_summary:
            st.info("Step B is locked until the NIST assessment and approved company-facing summary are saved.")
        if st.button("Send to Company", type="primary", disabled=not ready, key=f"send_to_company_{case_id}"):
            try:
                approve_case_for_company(case_id, actor, actor_user_id=user_id, company_id=company_id)
                st.success("Case sent to the selected organization. Its portal now has read-only access to the approved case report.")
                st.rerun()
            except Exception as exc:
                st.error(f"Could not send the case to the organization: {exc}")
