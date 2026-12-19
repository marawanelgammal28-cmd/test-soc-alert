import json
import sqlite3

import pytest

from modules import financial_engine


@pytest.fixture
def financial_access_db(tmp_path, monkeypatch):
    db_path = tmp_path / "financial_access_test.db"

    def connect():
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        return conn

    monkeypatch.setattr(financial_engine, "get_connection", connect)
    conn = connect()
    conn.executescript(
        """
        CREATE TABLE app_users (
            user_id TEXT PRIMARY KEY, role TEXT NOT NULL,
            company_id TEXT, is_active INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE cases (
            case_id TEXT PRIMARY KEY, company_id TEXT NOT NULL,
            finalized_at TEXT, approved_for_company INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE financial_engine_results (
            case_id TEXT PRIMARY KEY, company_id TEXT NOT NULL,
            gross_incident_loss REAL NOT NULL DEFAULT 0,
            insurance_recovery REAL NOT NULL DEFAULT 0,
            net_company_loss REAL NOT NULL DEFAULT 0,
            category_json TEXT NOT NULL DEFAULT '{}',
            metadata_json TEXT NOT NULL DEFAULT '{}',
            computed_at TEXT NOT NULL DEFAULT ''
        );
        INSERT INTO app_users(user_id, role, company_id, is_active)
            VALUES('analyst-1', 'SOC Analyst', NULL, 1);
        INSERT INTO cases(case_id, company_id, finalized_at, approved_for_company)
            VALUES('INC-DRAFT', 'company-1', NULL, 0);
        """
    )
    conn.commit()
    conn.close()
    return db_path


def test_soc_analyst_gets_no_result_for_case_before_organization_handoff(financial_access_db):
    # The case is a valid in-progress SOC case, but has not been finalized/shared.
    # It must not crash the incident workspace or expose any saved assessment.
    conn = sqlite3.connect(str(financial_access_db))
    conn.execute(
        "INSERT INTO financial_engine_results("
        "case_id,company_id,gross_incident_loss,insurance_recovery,net_company_loss,category_json,metadata_json,computed_at"
        ") VALUES(?,?,?,?,?,?,?,?)",
        ("INC-DRAFT", "company-1", 1000, 100, 900, "{}", "{}", "2026-12-19T00:00:00+00:00"),
    )
    conn.commit()
    conn.close()

    result = financial_engine.get_saved_financial_result(
        "INC-DRAFT", company_id="company-1", viewer_user_id="analyst-1"
    )

    assert result is None


def test_soc_analyst_cannot_read_another_tenants_financial_result(financial_access_db):
    with pytest.raises(PermissionError, match="outside the selected organization"):
        financial_engine.get_saved_financial_result(
            "INC-DRAFT", company_id="company-2", viewer_user_id="analyst-1"
        )


def test_soc_analyst_can_read_result_only_after_finalized_handoff(financial_access_db):
    conn = sqlite3.connect(str(financial_access_db))
    conn.execute(
        "UPDATE cases SET finalized_at=?, approved_for_company=1 WHERE case_id=?",
        ("2026-12-19T10:00:00+00:00", "INC-DRAFT"),
    )
    metadata = {
        "methodology_version": financial_engine.METHODOLOGY_VERSION,
        "currency": "USD",
        "assessment_version": "per_incident_v2-1",
        "assessment_results": {},
    }
    conn.execute(
        "INSERT INTO financial_engine_results("
        "case_id,company_id,gross_incident_loss,insurance_recovery,net_company_loss,category_json,metadata_json,computed_at"
        ") VALUES(?,?,?,?,?,?,?,?)",
        ("INC-DRAFT", "company-1", 1000, 100, 900, json.dumps({"Private company rate": 99}),
         json.dumps(metadata), "2026-12-19T10:05:00+00:00"),
    )
    conn.commit()
    conn.close()

    result = financial_engine.get_saved_financial_result(
        "INC-DRAFT", company_id="company-1", viewer_user_id="analyst-1"
    )

    assert result is not None
    assert result["net_company_loss"] == 900
    # Company-owned cost breakdown remains hidden from the SOC role.
    assert result["categories"] == {}
