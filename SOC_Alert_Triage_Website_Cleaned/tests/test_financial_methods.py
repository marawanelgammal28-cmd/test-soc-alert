import json

from modules.financial_engine import calculate_per_incident_components, validate_financial_assessment_dataset
from modules.financial_methods import calculate_five_methods
from modules.tenancy import (
    DEFAULT_COMPANY_PROFILE,
    make_company_template_csv,
    parse_profile_upload,
    validate_company_profile,
)


class _UploadedTemplate:
    name = "company_financial_dataset_template.csv"

    def getvalue(self):
        return make_company_template_csv()


def _sample_facts():
    return {
        "downtime_hours": 2,
        "degraded_hours": 1,
        "cloud_failover_hours": 0,
        "data_loss_hours": 0.5,
        "internal_overtime_hours": 3,
        "external_dfir_hours": 2,
        "legal_hours": 1,
        "exposure_status": "Confirmed",
        "confirmed_exposed_records": 200,
        "restore_asset_ids": ["AST-ERP-01"],
        "replace_asset_ids": [],
        "non_overlapping_states_confirmed": True,
        "confirmed_sla_penalties": 2500,
        "confirmed_sla_rebates": 200,
        "confirmed_regulatory_fine": 0,
        "expedited_logistics_cost": 500,
    }


def test_default_financial_dataset_and_template_are_valid():
    profile = json.loads(json.dumps(DEFAULT_COMPANY_PROFILE))
    assert validate_company_profile(profile) == []

    parsed, error = parse_profile_upload(_UploadedTemplate())
    assert error is None
    assert parsed is not None
    assert parsed["financial_assessment"]["uncertainty"]["simulation_iterations"] == 10000
    assert validate_company_profile(parsed) == []


def test_complete_dataset_validation_matches_soc_assets():
    errors = validate_financial_assessment_dataset(
        DEFAULT_COMPANY_PROFILE, _sample_facts(), ["AST-ERP-01"]
    )
    assert errors == []

    errors = validate_financial_assessment_dataset(
        DEFAULT_COMPANY_PROFILE, _sample_facts(), ["UNKNOWN-ASSET"]
    )
    assert any("UNKNOWN-ASSET" in error for error in errors)


def test_five_assessment_methods_return_expected_outputs_and_repeatable_simulation():
    profile = json.loads(json.dumps(DEFAULT_COMPANY_PROFILE))
    profile["financial_assessment"]["uncertainty"]["simulation_iterations"] = 1000
    facts = _sample_facts()
    assets = ["AST-ERP-01"]
    accounting = calculate_per_incident_components(facts, profile, assets)

    kwargs = dict(
        categories=accounting["categories"],
        component_breakdown=accounting["metadata"]["component_breakdown"],
        facts=facts,
        profile=profile,
        company_expenses={},
        affected_asset_ids=assets,
        gross_incident_loss=accounting["gross_incident_loss"],
        deductible=accounting["metadata"]["policy_deductible"],
        insurance_recovery=accounting["insurance_recovery"],
        net_company_loss=accounting["net_company_loss"],
    )
    first = calculate_five_methods(**kwargs)
    second = calculate_five_methods(**kwargs)

    assert set(first) == {
        "cost_based_accounting", "business_impact_analysis", "fair_loss_magnitude",
        "fair_mam_materiality", "monte_carlo_simulation",
    }
    assert first["cost_based_accounting"]["net_company_loss"] == accounting["net_company_loss"]
    assert list(first["business_impact_analysis"]["cumulative_loss"]) == ["1h", "4h", "8h", "24h"]
    assert first["fair_loss_magnitude"]["total_loss_magnitude_range"]["minimum"] <= first["fair_loss_magnitude"]["total_loss_magnitude_range"]["most_likely"]
    assert first["fair_loss_magnitude"]["total_loss_magnitude_range"]["most_likely"] <= first["fair_loss_magnitude"]["total_loss_magnitude_range"]["maximum"]
    assert first["fair_mam_materiality"]["materiality_classification"] in {"Material", "Non-Material"}
    assert first["monte_carlo_simulation"]["simulation_iteration_count"] == 1000
    assert first["monte_carlo_simulation"]["percentiles"] == second["monte_carlo_simulation"]["percentiles"]


def test_invoice_override_only_applies_when_approved():
    profile = json.loads(json.dumps(DEFAULT_COMPANY_PROFILE))
    facts = {"external_dfir_hours": 2, "exposure_status": "No Evidence"}
    pending = calculate_per_incident_components(
        facts, profile,
        company_expenses={"invoice_overrides": {"dfir": {
            "amount": 2500, "reference": "INV-PENDING", "approval_status": "Pending"
        }}},
    )
    approved = calculate_per_incident_components(
        facts, profile,
        company_expenses={"invoice_overrides": {"dfir": {
            "amount": 2500, "reference": "INV-APPROVED", "approval_status": "Approved",
            "approved_by": "org_user", "approved_at": "2026-12-19T20:00:00+00:00"
        }}},
    )

    assert pending["categories"]["Incident Response Cost"] == 590.0
    assert approved["categories"]["Incident Response Cost"] == 2500.0
    assert approved["metadata"]["component_breakdown"]["incident_response"]["approved_invoice_overrides"]["dfir"]["reference"] == "INV-APPROVED"
