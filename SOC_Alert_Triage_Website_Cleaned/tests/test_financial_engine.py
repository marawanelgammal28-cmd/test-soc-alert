import pytest

from modules.financial_engine import calculate_per_incident_components
from modules.tenancy import save_company_incident_financial_inputs


@pytest.fixture
def profile():
    return {
        "company_profile": {"currency": "USD"},
        "corporate_finance": {
            "blended_hourly_labor_rate": 100,
            "hourly_downtime_loss_rate": 200,
        },
        "response_legal_sla": {
            "external_dfir_hourly_rate": 300,
            "external_legal_hourly_rate": 400,
            "cost_per_record": 2,
        },
        "cyber_insurance": {
            "policy_active": True,
            "aggregate_limit": 5000,
            "retention_deductible": 1000,
        },
        "assets": [],
    }


def test_five_category_gross_loss_and_insurance_formula(profile):
    facts = {
        "internal_overtime_hours": 2,
        "downtime_hours": 3,
        "degraded_hours": 1,
        "external_dfir_hours": 2,
        "legal_hours": 1,
        "exposure_status": "Confirmed",
        "confirmed_exposed_records": 10,
    }
    company_expenses = {
        "expedited_logistics_cost": 75,
        "confirmed_sla_penalties": 100,
        "confirmed_sla_rebates": 25,
        "confirmed_regulatory_fine": 50,
    }

    result = calculate_per_incident_components(facts, profile, company_expenses=company_expenses)

    assert result["categories"] == {
        "Workforce Cost": 200.0,
        "Business Downtime Cost": 800.0,
        "Incident Response Cost": 1125.0,
        "Recovery Cost": 75.0,
        "Data Exposure Cost": 20.0,
    }
    assert result["gross_incident_loss"] == 2220.0
    assert result["insurance_recovery"] == 1220.0
    assert result["net_company_loss"] == 1000.0
    assert result["metadata"]["eligible_loss"] == 2220.0


def test_data_exposure_is_zero_without_evidence_even_with_record_count(profile):
    result = calculate_per_incident_components(
        {"exposure_status": "No Evidence", "confirmed_exposed_records": 500},
        profile,
    )

    assert result["categories"]["Data Exposure Cost"] == 0.0
    assert result["metadata"]["confirmed_exposed_records"] == 0


def test_soc_facts_allow_confirmed_penalties_but_not_company_only_estimates(profile):
    result = calculate_per_incident_components(
        {
            "exposure_status": "No Evidence",
            "confirmed_sla_penalties": 99999,
            "confirmed_regulatory_fine": 99999,
            "potential_regulatory_exposure": 99999,
            "gross_loss_override": 99999,
        },
        profile,
    )

    # Confirmed SLA penalties and regulatory fines are approved operational facts.
    assert result["categories"]["Incident Response Cost"] == 199998.0
    assert result["gross_incident_loss"] == 199998.0
    # Organization-only speculative exposure and gross-loss override are not accepted from SOC facts.
    assert result["metadata"]["potential_regulatory_exposure"] == 0.0
    assert result["metadata"]["gross_loss_override"] is None


def test_audited_gross_loss_override_replaces_calculated_gross(profile):
    result = calculate_per_incident_components(
        {"internal_overtime_hours": 2},
        profile,
        company_expenses={
            "gross_loss_override": 3000,
            "gross_loss_override_reason": "Approved ledger reconciliation INV-2026-19",
        },
    )

    assert result["calculated_gross_incident_loss"] == 200.0
    assert result["gross_incident_loss"] == 3000.0
    assert result["insurance_recovery"] == 2000.0
    assert result["net_company_loss"] == 1000.0


def test_override_requires_audit_reason_before_database_write():
    with pytest.raises(ValueError, match="audit reason"):
        save_company_incident_financial_inputs(
            "CASE-1",
            "COMPANY-1",
            "USER-1",
            {"gross_loss_override": 1000, "gross_loss_override_reason": ""},
        )


def test_failover_hours_are_included_in_business_downtime_and_recovery(profile):
    profile["assets"] = [{
        "asset_id": "CLOUD-01",
        "emergency_cloud_hourly_rate": 50,
        "standard_restoration_cost": 0,
        "replacement_value": 0,
    }]
    result = calculate_per_incident_components(
        {
            "downtime_hours": 1,
            "degraded_hours": 2,
            "cloud_failover_hours": 3,
            "restore_asset_ids": ["CLOUD-01"],
        },
        profile,
        affected_asset_ids=["CLOUD-01"],
    )

    assert result["categories"]["Business Downtime Cost"] == 1200.0
    assert result["categories"]["Recovery Cost"] == 150.0
    assert result["metadata"]["component_breakdown"]["business_downtime"]["total_non_overlapping_impact_hours"] == 6


def test_insurance_recovery_is_capped_by_policy_limit(profile):
    result = calculate_per_incident_components(
        {"internal_overtime_hours": 100},
        profile,
    )

    assert result["gross_incident_loss"] == 10000.0
    assert result["insurance_recovery"] == 5000.0
    assert result["net_company_loss"] == 5000.0
