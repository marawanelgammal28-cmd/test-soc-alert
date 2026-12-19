"""Transparent single-incident financial impact engine.

Organization financial rates and insurance terms are read only inside this backend.
SOC Analysts record non-financial operational facts; Organization users calculate and
review a single finalized incident using the five cost categories in the methodology.
"""
from __future__ import annotations

import json
import math
from typing import Any

from modules.database import get_connection, utc_now


METHODOLOGY_VERSION = "per_incident_v1"


def _num(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
        if not math.isfinite(result) or result < 0:
            return default
        return result
    except (TypeError, ValueError, OverflowError):
        return default


def _text_list(value: Any) -> list[str]:
    if isinstance(value, str):
        values = value.split(",")
    elif isinstance(value, (list, tuple, set)):
        values = list(value)
    else:
        values = []
    return list(dict.fromkeys(str(item).strip() for item in values if str(item).strip()))


def get_incident_inputs(case_id: str, company_id: str, viewer_user_id: str) -> dict[str, Any]:
    """Return operational facts to an authorized SOC Analyst for the selected tenant."""
    conn = get_connection()
    try:
        user = conn.execute(
            "SELECT role FROM app_users WHERE user_id=? AND is_active=1", (viewer_user_id,)
        ).fetchone()
        case = conn.execute("SELECT company_id FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if not user or user["role"] != "SOC Analyst" or not case or case["company_id"] != company_id:
            raise PermissionError("Only the selected organization's SOC Analyst may access internal incident operational inputs.")
        row = conn.execute("SELECT inputs_json FROM incident_cost_inputs WHERE case_id=?", (case_id,)).fetchone()
        raw = json.loads(row[0]) if row else {}
        # Never return Organization-entered financial amounts through the SOC fact reader.
        allowed = {
            "downtime_hours", "degraded_hours", "cloud_failover_hours", "external_dfir_hours",
            "internal_overtime_hours", "legal_hours", "exposure_status", "confirmed_exposed_records",
            "restore_asset_ids", "replace_asset_ids",
        }
        facts = {key: raw[key] for key in allowed if key in raw}
        facts.setdefault("exposure_status", "Confirmed" if raw.get("confirmed_exposure") else "No Evidence")
        facts.setdefault("confirmed_exposed_records", raw.get("exposed_records", 0))
        if facts["exposure_status"] == "No Evidence":
            facts["confirmed_exposed_records"] = 0
        return facts
    finally:
        conn.close()


def _load_incident_inputs_for_engine(case_id: str) -> dict[str, Any]:
    """Private engine-only read of SOC-recorded operational facts."""
    conn = get_connection()
    try:
        row = conn.execute("SELECT inputs_json FROM incident_cost_inputs WHERE case_id=?", (case_id,)).fetchone()
        raw = json.loads(row[0]) if row else {}
        allowed = {
            "downtime_hours", "degraded_hours", "cloud_failover_hours", "external_dfir_hours",
            "internal_overtime_hours", "legal_hours", "exposure_status", "confirmed_exposed_records",
            "restore_asset_ids", "replace_asset_ids",
        }
        facts = {key: raw[key] for key in allowed if key in raw}
        facts.setdefault("exposure_status", "Confirmed" if raw.get("confirmed_exposure") else "No Evidence")
        facts.setdefault("confirmed_exposed_records", raw.get("exposed_records", 0))
        if facts["exposure_status"] == "No Evidence":
            facts["confirmed_exposed_records"] = 0
        return facts
    finally:
        conn.close()


def save_incident_inputs(
    case_id: str,
    values: dict[str, Any],
    analyst: str,
    actor_user_id: str,
    company_id: str,
) -> None:
    """Save non-financial incident facts; company rates and monetary calculations are not accepted."""
    supplied = dict(values or {})

    # Accept legacy field names on read/update so existing cases can be migrated safely.
    exposure_status = str(
        supplied.get("exposure_status")
        or ("Confirmed" if supplied.get("confirmed_exposure") else "No Evidence")
    ).strip()
    if exposure_status not in {"Confirmed", "No Evidence"}:
        raise ValueError("Exposure Status must be Confirmed or No Evidence.")

    clean: dict[str, Any] = {"exposure_status": exposure_status}
    for target in (
        "downtime_hours", "degraded_hours", "cloud_failover_hours", "external_dfir_hours",
        "internal_overtime_hours", "legal_hours", "confirmed_exposed_records",
    ):
        value = _num(supplied.get(target, 0), -1)
        if value < 0:
            raise ValueError(f"{target.replace('_', ' ').title()} must be a non-negative number.")
        clean[target] = value
    records = clean["confirmed_exposed_records"]
    if not float(records).is_integer():
        raise ValueError("Confirmed exposed records must be a whole number.")
    clean["confirmed_exposed_records"] = (
        clean["confirmed_exposed_records"] if exposure_status == "Confirmed" else 0
    )
    clean["restore_asset_ids"] = _text_list(supplied.get("restore_asset_ids", []))
    clean["replace_asset_ids"] = _text_list(supplied.get("replace_asset_ids", []))

    conn = get_connection()
    try:
        case = conn.execute(
            "SELECT company_id,status,approved_for_company FROM cases WHERE case_id=?", (case_id,)
        ).fetchone()
        if not case:
            raise ValueError("Incident case not found.")
        actor = conn.execute(
            "SELECT role FROM app_users WHERE user_id=? AND is_active=1", (actor_user_id,)
        ).fetchone()
        if not actor or actor["role"] != "SOC Analyst" or case["company_id"] != company_id:
            raise PermissionError("Only the selected organization's authenticated SOC Analyst may save incident operational inputs.")
        if case["status"] == "Sent to Organization" or case["approved_for_company"]:
            raise PermissionError("Incident inputs are locked after the case has been sent to the organization. Revoke access before making changes.")
        conn.execute(
            "UPDATE cases SET approved_for_company=0,finalized_at=NULL,updated_at=? WHERE case_id=?",
            (utc_now(), case_id),
        )
        conn.execute("DELETE FROM financial_engine_results WHERE case_id=?", (case_id,))
        conn.execute(
            "INSERT INTO incident_cost_inputs(case_id,inputs_json,updated_by,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(case_id) DO UPDATE SET inputs_json=excluded.inputs_json,updated_by=excluded.updated_by,updated_at=excluded.updated_at",
            (case_id, json.dumps(clean, ensure_ascii=False), analyst, utc_now()),
        )
        conn.commit()
    finally:
        conn.close()


def _company_case_context(case_id: str) -> tuple[str, dict[str, Any], list[str]]:
    """Load the owning company's private profile and case-linked asset identifiers."""
    conn = get_connection()
    try:
        case = conn.execute("SELECT company_id FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if not case:
            raise ValueError("Incident case not found.")
        company_id = case["company_id"]
        if not company_id:
            raise ValueError("Link this incident case to an organization before calculating company-based financial impact.")
        profile_row = conn.execute(
            "SELECT profile_json FROM company_financial_profiles WHERE company_id=?", (company_id,)
        ).fetchone()
        if not profile_row:
            raise ValueError("The selected organization has no financial dataset. Ask the company user to upload one.")
        risk = conn.execute(
            "SELECT affected_assets_json FROM case_risk_assessments WHERE case_id=?", (case_id,)
        ).fetchone()
        try:
            affected_assets = _text_list(json.loads(risk["affected_assets_json"] or "[]")) if risk else []
        except (TypeError, ValueError, json.JSONDecodeError):
            affected_assets = []
        return company_id, json.loads(profile_row[0]), affected_assets
    finally:
        conn.close()


def calculate_per_incident_components(
    values: dict[str, Any],
    profile: dict[str, Any],
    affected_asset_ids: list[str] | None = None,
    company_expenses: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pure five-category incident calculation, suitable for repeatable unit tests."""
    values = dict(values or {})
    company_expenses = dict(company_expenses or {})
    finance = profile.get("corporate_finance", {}) or {}
    response = profile.get("response_legal_sla", {}) or {}
    insurance = profile.get("cyber_insurance", {}) or {}
    assets = profile.get("assets", []) or []
    currency = str(profile.get("company_profile", {}).get("currency") or "USD").upper()

    # Organization-owned financial rates. A zero downtime rate means derive it
    # from annual revenue, working days and contribution margin in the same currency.
    workforce_rate = _num(
        finance.get("blended_hourly_labor_rate", response.get("internal_it_overtime_rate", 0))
    )
    downtime_rate = _num(finance.get("hourly_downtime_loss_rate", 0))
    if downtime_rate <= 0:
        annual_revenue = _num(finance.get("annual_revenue", 0))
        operating_days = max(1.0, _num(finance.get("operating_days_per_year", 365), 365))
        contribution_margin = _num(
            finance.get("contribution_margin_pct", 1 - _num(finance.get("variable_cost_pct", 0)))
        )
        downtime_rate = (annual_revenue / operating_days / 24.0) * contribution_margin

    dfir_rate = _num(response.get("external_dfir_hourly_rate", 0))
    legal_rate = _num(response.get("external_legal_hourly_rate", 0))
    if "cost_per_record" in response:
        cost_per_record = _num(response.get("cost_per_record", 0))
    else:
        # Compatibility for older organization datasets that pre-date the explicit field.
        cost_per_record = (
            _num(response.get("notification_cost_per_record", 0))
            + _num(response.get("monitoring_cost_per_record", 0))
            * min(1.0, _num(response.get("monitoring_enrollment_pct", 0)))
        )

    downtime_hours = _num(values.get("downtime_hours", 0))
    degraded_hours = _num(values.get("degraded_hours", 0))
    workforce_hours = _num(values.get("internal_overtime_hours", 0))
    external_dfir_hours = _num(values.get("external_dfir_hours", 0))
    legal_hours = _num(values.get("legal_hours", 0))
    cloud_hours = _num(values.get("cloud_failover_hours", 0))

    workforce_cost = workforce_hours * workforce_rate
    # Treat outage, degraded-operation and failover windows as separate, verified
    # durations; the analyst UI explicitly prevents overlap to avoid double counting.
    business_impact_hours = downtime_hours + degraded_hours + cloud_hours
    business_downtime_cost = business_impact_hours * downtime_rate

    exposure_status = str(
        values.get("exposure_status")
        or ("Confirmed" if values.get("confirmed_exposure") else "No Evidence")
    ).strip()
    if exposure_status not in {"Confirmed", "No Evidence"}:
        exposure_status = "No Evidence"
    exposed_records = _num(
        values.get("confirmed_exposed_records", values.get("exposed_records", 0))
    ) if exposure_status == "Confirmed" else 0.0
    data_exposure_cost = exposed_records * cost_per_record

    # Only affected asset IDs with a corresponding organization asset-register
    # entry receive restoration/replacement/cloud cost values.
    asset_map = {str(item.get("asset_id", "")): item for item in assets if item.get("asset_id")}
    restore_ids = set(_text_list(values.get("restore_asset_ids", [])))
    replace_ids = set(_text_list(values.get("replace_asset_ids", [])))
    linked_ids = set(_text_list(affected_asset_ids or []))
    unregistered_asset_ids = sorted((restore_ids | replace_ids | linked_ids) - set(asset_map))

    restoration_cost = sum(
        _num(asset_map[item].get("standard_restoration_cost", 0))
        for item in restore_ids if item in asset_map
    )
    replacement_cost = sum(
        min(
            _num(asset_map[item].get("replacement_value", 0)),
            _num((values.get("replacement_costs") or {}).get(item, asset_map[item].get("replacement_value", 0))),
        )
        for item in replace_ids if item in asset_map
    )
    cloud_asset_ids = (restore_ids | replace_ids | linked_ids) & set(asset_map)
    cloud_hourly_rate = sum(
        _num(asset_map[item].get("emergency_cloud_hourly_rate", 0)) for item in cloud_asset_ids
    )
    logistics_cost = _num(company_expenses.get("expedited_logistics_cost", 0))
    recovery_cost = restoration_cost + replacement_cost + cloud_hours * cloud_hourly_rate + logistics_cost

    dfir_cost = external_dfir_hours * dfir_rate
    legal_cost = legal_hours * legal_rate
    sla_penalties = _num(company_expenses.get("confirmed_sla_penalties", 0))
    sla_rebates = _num(company_expenses.get("confirmed_sla_rebates", 0))
    confirmed_fine = _num(company_expenses.get("confirmed_regulatory_fine", 0))
    incident_response_cost = max(0.0, dfir_cost + legal_cost + sla_penalties + confirmed_fine - sla_rebates)

    categories = {
        "Workforce Cost": round(workforce_cost, 2),
        "Business Downtime Cost": round(business_downtime_cost, 2),
        "Incident Response Cost": round(incident_response_cost, 2),
        "Recovery Cost": round(recovery_cost, 2),
        "Data Exposure Cost": round(data_exposure_cost, 2),
    }
    calculated_gross = round(sum(categories.values()), 2)
    gross_loss_override = _num(
        company_expenses.get("gross_loss_override", 0)
    )
    gross = round(gross_loss_override if gross_loss_override > 0 else calculated_gross, 2)
    override_reason = str(company_expenses.get("gross_loss_override_reason") or "").strip()

    policy_active = bool(insurance.get("policy_active", False))
    deductible = _num(insurance.get("retention_deductible", 0))
    coverage_limit = _num(insurance.get("aggregate_limit", 0))
    eligible_loss = gross
    insurance_recovery = (
        min(coverage_limit, max(0.0, eligible_loss - deductible)) if policy_active else 0.0
    )
    insurance_recovery = round(min(gross, insurance_recovery), 2)
    net_company_loss = round(gross - insurance_recovery, 2)

    component_breakdown = {
        "workforce": {"hours": workforce_hours, "hourly_rate": workforce_rate, "cost": categories["Workforce Cost"]},
        "business_downtime": {
            "business_downtime_hours": downtime_hours,
            "degraded_operation_hours": degraded_hours,
            "emergency_cloud_failover_hours": cloud_hours,
            "total_non_overlapping_impact_hours": business_impact_hours,
            "hourly_loss_rate": downtime_rate,
            "cost": categories["Business Downtime Cost"],
        },
        "incident_response": {
            "external_dfir_hours": external_dfir_hours, "external_dfir_hourly_rate": dfir_rate,
            "external_dfir_cost": round(dfir_cost, 2), "external_legal_hours": legal_hours,
            "external_legal_hourly_rate": legal_rate, "external_legal_cost": round(legal_cost, 2),
            "confirmed_sla_penalties": sla_penalties, "confirmed_sla_rebates": sla_rebates,
            "confirmed_regulatory_fine": confirmed_fine, "cost": categories["Incident Response Cost"],
        },
        "recovery": {
            "restoration_asset_ids": sorted(restore_ids), "replacement_asset_ids": sorted(replace_ids),
            "restoration_cost": round(restoration_cost, 2), "replacement_cost": round(replacement_cost, 2),
            "cloud_failover_hours": cloud_hours, "cloud_hourly_rate": round(cloud_hourly_rate, 2),
            "expedited_logistics_cost": logistics_cost, "cost": categories["Recovery Cost"],
        },
        "data_exposure": {
            "exposure_status": exposure_status, "confirmed_exposed_records": int(exposed_records),
            "cost_per_record": cost_per_record, "cost": categories["Data Exposure Cost"],
        },
    }

    metadata = {
        "methodology_version": METHODOLOGY_VERSION,
        "currency": currency,
        "calculated_gross_incident_loss": calculated_gross,
        "gross_loss_override": gross_loss_override if gross_loss_override > 0 else None,
        "gross_loss_override_reason": override_reason if gross_loss_override > 0 else None,
        "eligible_loss": eligible_loss,
        "policy_active": policy_active,
        "policy_deductible": deductible,
        "coverage_limit": coverage_limit,
        "potential_regulatory_exposure": _num(company_expenses.get("potential_regulatory_exposure", 0)),
        "exposure_status": exposure_status,
        "confirmed_exposed_records": int(exposed_records),
        "unregistered_asset_ids_not_costed": unregistered_asset_ids,
        "component_breakdown": component_breakdown,
        "formula_notes": [
            "Gross Incident Loss = Workforce Cost + Business Downtime Cost + Incident Response Cost + Recovery Cost + Data Exposure Cost, unless an audited gross-loss override is supplied.",
            "Workforce Cost = Internal IT overtime hours × organization blended hourly labor rate. External responders are excluded from workforce cost.",
            "Business Downtime Cost = (Business downtime hours + non-overlapping degraded-operation hours + non-overlapping emergency cloud failover hours) × organization hourly downtime loss rate. A zero configured rate is derived from annual revenue, operating days and contribution margin.",
            "Incident Response Cost = External DFIR hours × DFIR rate + External legal hours × legal rate + confirmed SLA penalties + confirmed regulatory fines − confirmed SLA rebates, floored at zero.",
            "Recovery Cost = registered asset restoration costs + registered asset replacement costs + emergency cloud failover cost + expedited logistics cost.",
            "Data Exposure Cost = Confirmed exposed records × organization cost per record. It is USD 0.00 (or the organization's currency equivalent) when Exposure Status is No Evidence.",
            "Insurance Recovery = min(Policy Coverage Limit, max(0, Eligible Loss − Policy Deductible)); Eligible Loss is the gross incident loss in this calculation.",
            "Net Company Loss = Gross Incident Loss − Insurance Recovery. No annualized frequency multiplier or multi-year projection is applied.",
            "All financial rates, costs, deductible and coverage limit are read from the organization-owned dataset and use the organization's configured currency.",
        ],
    }
    return {
        "categories": categories,
        "gross_incident_loss": gross,
        "calculated_gross_incident_loss": calculated_gross,
        "insurance_recovery": insurance_recovery,
        "net_company_loss": net_company_loss,
        "metadata": metadata,
    }


def calculate_company_incident(
    case_id: str,
    values: dict[str, Any] | None = None,
    save: bool = True,
    actor_user_id: str | None = None,
) -> dict[str, Any]:
    """Calculate one finalized incident for the authenticated owning Organization user."""
    if not actor_user_id:
        raise PermissionError("An authenticated Organization account is required to trigger financial calculations.")
    conn = get_connection()
    try:
        actor = conn.execute(
            "SELECT role,company_id,username FROM app_users WHERE user_id=? AND is_active=1", (actor_user_id,)
        ).fetchone()
        case_access = conn.execute(
            "SELECT company_id,finalized_at,approved_for_company FROM cases WHERE case_id=?", (case_id,)
        ).fetchone()
        if not actor or actor["role"] != "Organization (Company User)":
            raise PermissionError("SOC Analysts cannot trigger or edit company financial calculations.")
        if not case_access or actor["company_id"] != case_access["company_id"]:
            raise PermissionError("This finalized incident does not belong to your organization.")
        if not case_access["finalized_at"] or not case_access["approved_for_company"]:
            raise PermissionError("Financial evaluation is available only for finalized cases approved for your organization.")
    finally:
        conn.close()

    if values is not None:
        raise PermissionError("Organization users cannot edit SOC-recorded incident facts through the financial calculation request.")
    company_id, profile, affected_asset_ids = _company_case_context(case_id)
    incident_values = _load_incident_inputs_for_engine(case_id)
    conn = get_connection()
    try:
        expense_row = conn.execute(
            "SELECT inputs_json FROM company_incident_financial_inputs WHERE case_id=? AND company_id=?",
            (case_id, company_id),
        ).fetchone()
        company_expenses = json.loads(expense_row[0]) if expense_row else {}
    finally:
        conn.close()
    calculation = calculate_per_incident_components(
        incident_values, profile, affected_asset_ids, company_expenses=company_expenses
    )
    result = {
        "case_id": case_id,
        "company_id": company_id,
        **calculation,
        "computed_at": utc_now(),
    }

    if save:
        conn = get_connection()
        try:
            conn.execute(
                "INSERT INTO financial_engine_results("
                "case_id,company_id,gross_incident_loss,insurance_recovery,net_company_loss,"
                "annualized_loss_exposure,churn_npv,renewal_surcharge_3yr,recurrence_count,is_repeat,"
                "category_json,metadata_json,computed_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(case_id) DO UPDATE SET company_id=excluded.company_id,"
                "gross_incident_loss=excluded.gross_incident_loss,insurance_recovery=excluded.insurance_recovery,"
                "net_company_loss=excluded.net_company_loss,annualized_loss_exposure=0,churn_npv=0,"
                "renewal_surcharge_3yr=0,recurrence_count=0,is_repeat=0,category_json=excluded.category_json,"
                "metadata_json=excluded.metadata_json,computed_at=excluded.computed_at",
                (
                    case_id, company_id, result["gross_incident_loss"], result["insurance_recovery"],
                    result["net_company_loss"], 0.0, 0.0, 0.0, 0, 0,
                    json.dumps(result["categories"], ensure_ascii=False),
                    json.dumps(result["metadata"], ensure_ascii=False), result["computed_at"],
                ),
            )
            conn.execute(
                "INSERT INTO access_audit(user_id,company_id,action,details,created_at) VALUES(?,?,?,?,?)",
                (actor_user_id, company_id, "Per-incident financial impact calculated",
                 f"Calculated single-incident financial impact for finalized case {case_id} using {METHODOLOGY_VERSION}.", utc_now()),
            )
            conn.commit()
        finally:
            conn.close()
    return result


def get_saved_financial_result(case_id: str, company_id: str, viewer_user_id: str) -> dict[str, Any] | None:
    """Return per-incident outputs to an assigned SOC Analyst or the owning Organization user."""
    conn = get_connection()
    try:
        actor = conn.execute(
            "SELECT role,company_id FROM app_users WHERE user_id=? AND is_active=1", (viewer_user_id,)
        ).fetchone()
        case = conn.execute("SELECT company_id FROM cases WHERE case_id=?", (case_id,)).fetchone()
        if not actor or not case or case["company_id"] != company_id:
            raise PermissionError("The requested financial result is outside the selected organization.")
        if actor["role"] == "SOC Analyst":
            pass
        elif actor["role"] == "Organization (Company User)" and actor["company_id"] == company_id:
            pass
        else:
            raise PermissionError("This account cannot view the requested financial output.")
        row = conn.execute("SELECT * FROM financial_engine_results WHERE case_id=?", (case_id,)).fetchone()
        if not row:
            return None
        out = dict(row)
        categories = json.loads(out.pop("category_json") or "{}")
        metadata = json.loads(out.pop("metadata_json") or "{}")
        if metadata.get("methodology_version") != METHODOLOGY_VERSION:
            # Legacy annualized calculations are retained in storage for audit history,
            # but are not presented as results under the new single-incident methodology.
            return None
        for legacy_key in (
            "annualized_loss_exposure", "churn_npv", "renewal_surcharge_3yr",
            "recurrence_count", "is_repeat",
        ):
            out.pop(legacy_key, None)
        if actor["role"] == "SOC Analyst":
            # SOC can view the three headline totals only, never company rates,
            # incident-specific money inputs, category values or formula details.
            categories = {}
            metadata = {
                "methodology_version": metadata.get("methodology_version"),
                "currency": metadata.get("currency", "USD"),
            }
        elif not conn.execute(
            "SELECT 1 FROM cases WHERE case_id=? AND finalized_at IS NOT NULL AND approved_for_company=1",
            (case_id,),
        ).fetchone():
            raise PermissionError("Organization users can only view financial results for finalized cases shared with them.")
        out["categories"] = categories
        out["metadata"] = metadata
        return out
    finally:
        conn.close()
