import json

from modules.tenancy import (
    ASSET_INVENTORY_COLUMNS,
    DEFAULT_COMPANY_PROFILE,
    asset_inventory_from_dataframe,
    asset_inventory_to_dataframe,
    make_asset_inventory_template_csv,
    validate_company_profile,
)


def test_asset_inventory_template_exposes_general_asset_id_field():
    csv_text = make_asset_inventory_template_csv().decode("utf-8-sig")
    header = csv_text.splitlines()[0].split(",")
    assert "Asset ID" in header
    assert len(header) == len(ASSET_INVENTORY_COLUMNS)
    # The template is intentionally reusable and does not hard-code incident IDs.
    assert "WKSTN-ENG-203" not in csv_text
    assert "WKSTN-FIN-042" not in csv_text
    assert "WKSTN-OPS-007" not in csv_text


def test_inventory_table_round_trip_supports_arbitrary_asset_ids():
    profile = json.loads(json.dumps(DEFAULT_COMPANY_PROFILE))
    original_ids = {row["asset_id"] for row in profile["assets"]}
    new_asset = {
        "asset_id": "ORG-SERVER-918",
        "hostname": "Finance Application Server",
        "mapped_unit_id": "BU-03",
        "replacement_value": 85000,
        "standard_restoration_cost": 12000,
        "emergency_cloud_hourly_rate": 65,
        "stores_pii": True,
        "max_records": 40000,
        "criticality_tier": "Critical",
        "materiality_weight": 1.2,
        "business_process": "Finance application hosting",
        "rto_hours": 4,
        "rpo_hours": 1,
        "mtd_hours": 12,
        "hourly_loss_rates": {"1h": 1000, "4h": 1500, "8h": 2000, "24h": 3000},
        "operational_state_weights": {"outage": 1.0, "degraded": 0.5, "failover": 0.35},
        "assumption_status": "Organization supplied",
    }
    profile["assets"].append(new_asset)

    table = asset_inventory_to_dataframe(profile["assets"])
    rebuilt = asset_inventory_from_dataframe(table)
    rebuilt_by_id = {asset["asset_id"]: asset for asset in rebuilt}

    assert set(original_ids).issubset(rebuilt_by_id)
    assert rebuilt_by_id["ORG-SERVER-918"]["hostname"] == "Finance Application Server"
    assert rebuilt_by_id["ORG-SERVER-918"]["hourly_loss_rates"]["24h"] == 3000.0
    assert rebuilt_by_id["ORG-SERVER-918"]["operational_state_weights"]["failover"] == 0.35
    profile["assets"] = rebuilt
    assert validate_company_profile(profile) == []


def test_inventory_can_register_case_asset_ids_without_hard_coding_them():
    profile = json.loads(json.dumps(DEFAULT_COMPANY_PROFILE))
    asset = json.loads(json.dumps(profile["assets"][0]))
    asset.update({
        "asset_id": "CUSTOM-ORG-ASSET-001",
        "hostname": "Custom Organization Asset",
        "mapped_unit_id": "BU-01",
    })
    profile["assets"].append(asset)
    table = asset_inventory_to_dataframe(profile["assets"])
    assert "CUSTOM-ORG-ASSET-001" in set(table["Asset ID"])
    assert validate_company_profile(profile) == []


def test_financial_validation_uses_general_asset_id_field_for_case_references():
    from modules.financial_engine import validate_financial_assessment_dataset

    profile = json.loads(json.dumps(DEFAULT_COMPANY_PROFILE))
    case_asset_id = "CUSTOM-CASE-ASSET-77"
    facts = {"restore_asset_ids": [], "replace_asset_ids": []}

    errors = validate_financial_assessment_dataset(profile, facts, [case_asset_id])
    assert any(case_asset_id in error and "Asset ID field" in error for error in errors)

    asset_row = json.loads(json.dumps(profile["assets"][0]))
    asset_row.update({"asset_id": case_asset_id, "hostname": "Company Asset 77"})
    table = asset_inventory_to_dataframe(profile["assets"] + [asset_row])
    profile["assets"] = asset_inventory_from_dataframe(table)

    errors = validate_financial_assessment_dataset(profile, facts, [case_asset_id])
    assert not any("Missing Asset IDs" in error for error in errors)


class _UploadedInventory:
    name = "asset_inventory.csv"

    def __init__(self, csv_bytes):
        self._csv_bytes = csv_bytes

    def getvalue(self):
        return self._csv_bytes


def test_inventory_csv_parser_rejects_duplicate_asset_id_values():
    import pandas as pd
    from modules.tenancy import parse_asset_inventory_upload

    frame = asset_inventory_to_dataframe([DEFAULT_COMPANY_PROFILE["assets"][0]])
    duplicate_frame = pd.concat([frame, frame], ignore_index=True)
    uploaded = _UploadedInventory(duplicate_frame.to_csv(index=False).encode("utf-8"))
    assets, error = parse_asset_inventory_upload(uploaded)
    assert assets is None
    assert error is not None and "Duplicate IDs" in error


def test_inventory_csv_parser_accepts_a_user_supplied_asset_id():
    import pandas as pd
    from modules.tenancy import parse_asset_inventory_upload

    source = json.loads(json.dumps(DEFAULT_COMPANY_PROFILE["assets"][0]))
    source.update({"asset_id": "USER-DEFINED-ASSET-900", "hostname": "User Defined Asset"})
    frame = asset_inventory_to_dataframe([source])
    uploaded = _UploadedInventory(frame.to_csv(index=False).encode("utf-8"))
    assets, error = parse_asset_inventory_upload(uploaded)
    assert error is None
    assert assets is not None
    assert assets[0]["asset_id"] == "USER-DEFINED-ASSET-900"
