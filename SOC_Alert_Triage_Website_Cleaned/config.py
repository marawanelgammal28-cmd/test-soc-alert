from pathlib import Path

APP_NAME = "SOC Alert Triage & Financial Impact"
APP_SUBTITLE = "Translating SOC noise into financial risk."
APP_DESCRIPTION = (
    "A role-restricted SOC workflow for alert investigation, incident correlation, "
    "NIST SP 800-30 risk assessment and company-based cyber-loss estimation."
)
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
ASSETS_DIR = BASE_DIR / "assets"
DB_PATH = DATA_DIR / "soc_triage.db"
CSS_PATH = ASSETS_DIR / "style.css"
BRAND_ICON_PATH = ASSETS_DIR / "brand_shield.png"

SEVERITIES = ["Critical", "High", "Medium", "Low", "Normal"]
CLASSIFICATIONS = ["True Positive", "False Positive", "Needs Review"]
ALERT_STATUSES = ["New", "Investigating", "Escalated", "Resolved", "Closed"]
CASE_STATUSES = ["Open", "In Progress", "On Hold", "Closed"]
CASE_PRIORITIES = ["Critical", "High", "Medium", "Low"]
DEFAULT_COST_PER_RECORD = 150.0
DEFAULT_SETTINGS = {
    "cost_per_record": str(DEFAULT_COST_PER_RECORD),
    "default_case_owner": "SOC Analyst",
    "organization_name": "University SOC Lab",
    "currency": "USD",
}

for directory in (DATA_DIR, ASSETS_DIR):
    directory.mkdir(parents=True, exist_ok=True)
