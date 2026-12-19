from copy import deepcopy

from modules.financial_engine import validate_financial_assessment_dataset
from modules.tenancy import (
    DEFAULT_COMPANY_PROFILE,
    _merge_case_assets_into_baseline,
    validate_company_profile,
)


def test_baseline_adds_all_soc_case_assets_as_unverified_rows_without_fake_prices():
    profile = deepcopy(DEFAULT_COMPANY_PROFILE)
    _merge_case_assets_into_baseline(
        profile,
        affected_asset_ids=["WKSTN-ENG-203", "WKSTN-FIN-042", "WKSTN-OPS-007"],
        restore_asset_ids=["WKSTN-ENG-203"],
        replace_asset_ids=["WKSTN-FIN-042"],
        case_id="CASE-123",
    )

    added = {
        asset["asset_id"]: asset
        for asset in profile["assets"]
        if asset.get("asset_verification_status") == "Requires Organization Verification"
    }
    assert set(added) == {"WKSTN-ENG-203", "WKSTN-FIN-042", "WKSTN-OPS-007"}
    for asset in added.values():
        assert asset["replacement_value"] is None
        assert asset["standard_restoration_cost"] is None
        assert asset["business_process"] == "Organization mapping required"
        assert "CASE-123" in asset["asset_verification_note"]


def test_generated_asset_placeholders_can_be_saved_but_cannot_be_assessed():
    profile = deepcopy(DEFAULT_COMPANY_PROFILE)
    asset_ids = ["WKSTN-ENG-203", "WKSTN-FIN-042", "WKSTN-OPS-007"]
    _merge_case_assets_into_baseline(profile, affected_asset_ids=asset_ids, case_id="CASE-456")

    # A baseline draft must be persistable so that the Organization can complete it.
    assert validate_company_profile(profile) == []

    errors = validate_financial_assessment_dataset(
        profile,
        {
            "restore_asset_ids": ["WKSTN-ENG-203"],
            "replace_asset_ids": ["WKSTN-FIN-042"],
        },
        affected_asset_ids=asset_ids,
    )
    assert not any("missing from the Organization Asset & BIA Inventory" in error for error in errors)
    assert any("still require Organization verification" in error for error in errors)


def test_asset_merge_does_not_duplicate_existing_inventory_entries():
    profile = deepcopy(DEFAULT_COMPANY_PROFILE)
    original_count = len(profile["assets"])
    existing_id = profile["assets"][0]["asset_id"]
    _merge_case_assets_into_baseline(
        profile,
        affected_asset_ids=[existing_id, "WKSTN-NEW-001"],
    )

    ids = [asset["asset_id"] for asset in profile["assets"]]
    assert ids.count(existing_id) == 1
    assert ids.count("WKSTN-NEW-001") == 1
    assert len(profile["assets"]) == original_count + 1


def test_verified_placeholder_must_have_valid_asset_values_before_save():
    profile = deepcopy(DEFAULT_COMPANY_PROFILE)
    _merge_case_assets_into_baseline(profile, affected_asset_ids=["WKSTN-NEW-002"])
    asset = next(item for item in profile["assets"] if item["asset_id"] == "WKSTN-NEW-002")
    asset["asset_verification_status"] = "Verified"

    errors = validate_company_profile(profile)
    assert any("assets[3].replacement_value" in error for error in errors)
    assert any("assets[3].standard_restoration_cost" in error for error in errors)
    assert any("assets[3].criticality_tier" in error for error in errors)
    assert any("assets[3].business_process" in error for error in errors)
