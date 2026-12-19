# SOC Alert Triage & Financial Impact

A Streamlit security-operations application with a unified role-based sign-in card, tenant-isolated alert triage, deterministic alert-to-incident correlation, NIST SP 800-30 case assessment and company-owned financial evaluation.

**Live application:** https://soc-alert-triage-financial-impact.streamlit.app/

## Role-based workflow

### Organization (Company User)

Users start from one centered entry card. Select **Organization**, then **Sign In** or **Create Account**. Organization registration collects organization name, industry sector, jurisdiction, company currency, user role, username, password and password confirmation. Registration creates a separate organization and binds the account to its organization ID. Organization users never access the SOC Analyst workspace.

After signing in, the company user can:

1. View only incident cases the SOC Analyst has finalized and explicitly approved for that organization.
2. Read the approved summary and sanitized NIST SP 800-30 findings. Raw alerts, detailed telemetry, internal SOC notes and case-editing controls are not available.
3. Select a finalized case for financial evaluation.
4. Upload a company financial dataset using the CSV/Excel template, or generate an illustrative baseline tailored to the company profile.
5. Inspect and edit the complete company financial dataset at any time from **My Datasets**.
6. View the detailed incident-loss calculation and its breakdown in **Financial Impact**.

Financial calculation is triggered automatically after a dataset upload or generation when a finalized case is selected. If the dataset is prepared before a case is finalized, the calculation runs when the company user selects that newly shared case. Uploaded or generated values remain company-owned and are not visible to SOC Analysts.

The company portal can also retain optional company log files as private organization records. These files are not converted into SOC alerts from the company portal; the SOC Analyst must ingest telemetry from the SOC portal after selecting the target organization.

### SOC Analyst

SOC Analysts select **SOC Analyst** on the same centered entry card. Sign-in requires only username and password. Create Account requires the private bootstrap key, analyst username, role, password and password confirmation. The key is checked against the value stored in Streamlit Secrets or the `SOC_BOOTSTRAP_KEY` environment variable; it is never hardcoded in the source code.

The Analyst workflow is:

1. Explicitly choose a target organization in the sidebar. The app will not show operational data or allow ingestion until a target has been selected.
2. Ingest security telemetry from supported CSV/JSON files, Windows Event Viewer integration or synthetic test data. Each imported alert is bound to the selected organization ID.
3. Review all alerts and historical records belonging to that organization. Critical and High alerts are shown in the active SOC queue; Normal, Medium and Low alerts remain searchable in historical records.
4. Run automatic correlation. The engine normalizes entity keys and event timestamps, then evaluates configurable correlation rules in ascending numeric priority. It supports same-rule/entity deduplication, host/user multi-rule grouping, MITRE tactic progression, shared IOC infrastructure, network-graph lateral movement, process lineage and fuzzy similarity. Each alert is assigned to at most one active incident. Standalone overrides bypass merging.
5. Follow the analyst workflow: **Create Case → Add Notes → Send to Company → Read-Only Results**. Review the automated NIST extraction, verify or override the initial likelihood and risk rating, record internal findings and corrective actions, and write a sanitized company-facing summary.
6. Select **Send to Company**. The case is assigned to the selected organization and changes to `Sent to Organization`. The organization receives a read-only approved case report. After the organization uploads or generates its financial dataset, the engine calculates the results automatically; SOC Analysts can view calculated totals only.

SOC Analysts can view only the three headline results: gross incident loss, insurance recovery and net company loss. The category breakdown, financial rates, direct-expense amounts, policy terms and calculation formulas remain Organization-only. SOC Analysts cannot manually enter, autofill, generate, upload, view or edit company financial dataset records.

## Alert-to-incident correlation architecture

The correlation engine follows the four-layer architecture in the Alert-to-Incident Grouping Architecture & Playbook Guide:

1. **Deduplication:** repeated alerts with the same rule and canonical entity are grouped as occurrences instead of creating separate incidents.
2. **Entity correlation:** alerts sharing a normalized host or user can join an active incident.
3. **Attack-chain and campaign correlation:** later MITRE tactics and shared infrastructure indicators connect related activity into an incident story.
4. **Primary/secondary hierarchy:** one highest-severity alert is marked Primary; supporting alerts are recorded as Secondary. If a later alert becomes the highest-severity anchor, the audit roles are updated.

The Settings page exposes seven ordered rules. Lower numeric priority wins. Default windows and allowed configuration ranges are:

| Rule | Default window | Allowed range |
|---|---:|---:|
| Same rule + same entity | 30 minutes | 5–60 minutes |
| Same host / user multi-rule | 120 minutes | 60–240 minutes |
| MITRE tactic / campaign pivot | 720 minutes | 120–1,440 minutes |
| Shared IOC / infrastructure | 360 minutes | 60–720 minutes |
| Network graph / lateral movement | 180 minutes | 60–360 minutes |
| Process tree / lineage | 30 minutes | 10–60 minutes |
| Similarity / fuzzy clustering | 60 minutes | 30–120 minutes |

A standalone override (`rule.disable_correlation=true` or `#DONT_CORR#` in the description) bypasses all merge rules. Correlation is tenant-scoped, based on event time rather than import time, and bounded by a 4-hour inactivity timeout and a 24-hour maximum incident duration. Closed incidents are never silently reopened: a later related alert creates a new case and records the prior case as historical context. A partial unique index and the manual case-link workflow enforce one active parent incident per alert. When an alert is moved from a closed case, its old association is retained as unlinked history.

Each automatic assignment writes an explainability record containing the matched rule ID, canonical matched keys, match timestamp and Primary/Secondary role. Incident state tracks the primary alert, deduplication occurrence count, MITRE tactic sequence, unique entities and a composite risk score. High-confidence multi-stage incidents involving privileged users or critical assets may be escalated. Automatic benign auto-close is deliberately not enabled until an approved benign/maintenance allowlist is configured; False Positive alerts are excluded from automatic correlation.

### Synthetic correlation benchmark

The synthetic generator creates chronological UTC event streams with sub-second precision, irregular background gaps, short burst windows, variable detection/ingestion lag, realistic identity and network context, Windows/EDR/proxy event summaries, detection confidence and MITRE ATT&CK mappings. Generated batches support four profiles: `normal-operations`, `brute-force-spike`, `ransomware-intrusion` and `mixed-shift`. The generator accepts an optional deterministic seed and a sliding event-time window from 15 minutes to 24 hours. A hidden `metadata.expected_incident_id` label is stored in each generated alert for evaluation only. The grouping engine does not read that label. After correlation, the benchmark reports:

- **Fragmentation rate:** proportion of labeled attack campaigns split across more than one incident.
- **Collision rate:** proportion of resulting cases that contain more than one attack-campaign label.
- **Noise reduction ratio:** reduction in case count relative to the number of labeled synthetic alerts.

These are synthetic test metrics, not operational SOC performance measurements.

Example generator calls (the original `generate_synthetic_alerts(count)` call remains supported):

```python
from modules.synthetic_alerts import generate_synthetic_alerts, iter_synthetic_alerts

# Reproducible event pattern; pass a fixed `now` for identical absolute timestamps.
alerts = generate_synthetic_alerts(50, profile="ransomware-intrusion", seed=42, lookback=360)

# Tick-based event-time replay (returns immediately). Set pace=True to wait each
# modeled inter-arrival interval and emit timestamps from the current UTC clock.
for alert in iter_synthetic_alerts(20, profile="brute-force-spike", seed=7, pace=False):
    handle_alert(alert)
```

All public-looking external IPs are RFC 5737 TEST-NET documentation addresses and the ASN value is a private-use synthetic label. They are intentionally not real threat-intelligence indicators. Batch alerts retain the triage database fields; richer telemetry is kept in `original_data_json` so existing filters, triage decisions, correlation and financial-risk flows remain compatible.

## End-to-end financial impact assessment

The financial assessment is scoped to one finalized SOC incident. It follows the Organization handoff workflow and retains the SOC investigation facts as immutable evidence. When the SOC Analyst selects **Send to Company**, the case and SOC-approved operational facts are transferred to the selected Organization, the facts become read-only, and the audit history is preserved. The Organization can then review the case and run the financial assessment against its own validated dataset.

### Five connected dataset parts

1. **Organization baseline and policy parameters:** annual revenue and operating margin inputs, working/calendar-hours basis, internal labor rate, DFIR and legal rates, cost per exposed record, insurance status, deductible, coverage limit, sub-limits, co-insurance, coverage exclusions, and absolute/relative materiality thresholds.
2. **Asset and BIA inventory:** unique Asset IDs, criticality tier, materiality weight, associated business process, RTO, RPO, MTD/MTPD, +1h/+4h/+8h/+24h loss rates, outage/degraded/failover weights, restoration and replacement costs, and emergency cloud failover rate. SOC asset identifiers must match this inventory.
3. **SOC incident operational facts:** business downtime, degraded-operation and emergency failover hours, data-loss hours, internal overtime, external DFIR and legal hours, exposure status and confirmed record count, assets requiring restoration/replacement, expedited logistics, and confirmed SLA penalties/rebates and regulatory fines. These facts are imported from the finalized case; the Organization cannot edit them. The system requires confirmation that multiple operational-state durations do not overlap and enforces zero confirmed exposed records when exposure is **No Evidence**.
4. **Uncertainty and distribution parameters:** per-module minimum/most-likely/maximum factors, distribution type (triangular, PERT or lognormal), Monte Carlo iteration count, fixed random seed, and configured output percentiles. The default simulation uses 10,000 iterations and reports P50, P90 and P95.
5. **Invoice and insurance settlement overrides:** optional DFIR, legal, recovery and logistics invoices, plus an insurance settlement. Each entry includes an amount, source reference, approval status, authenticated approver and timestamp. Only approved overrides replace modeled estimates; pending or rejected entries do not change the calculation.

The downloadable company CSV template stores the business-unit and asset inventories and the nested `financial_assessment` settings as JSON cells. The Organization portal also provides a dedicated, editable Asset & BIA inventory table with a general **Asset ID** field on every row, plus a separate multi-row Asset & BIA CSV template. Organizations can add, update, import, or remove as many assets as their register requires; the application does not hard-code IDs from a particular incident. SOC affected, restoration, and replacement IDs are validated against the organization's entered asset register. Uploads are checked for required fields, numeric values, range ordering, unique IDs, asset mapping, insurance inputs, exposure evidence, and missing restoration/replacement costs. Missing prices are flagged; they are never silently treated as zero. An invalid dataset prevents calculation and returns validation messages for correction.

### Five calculation methods

1. **Cost-Based Accounting:** deterministic and auditable amounts for Workforce, Business Downtime, Incident Response, Recovery and Data Exposure. Gross incident loss is the sum of these categories (subject to the existing audited gross-loss override). Approved cost invoices replace their corresponding estimates before adjusted gross loss is calculated. Insurance recovery applies policy exclusions, the forensic/notification sub-limits, deductible, coverage limit and co-insurance; an approved insurer settlement replaces the calculated recovery. Net company loss is floored at zero after final insurance recovery.
2. **Time-Phased Business Impact Analysis (BIA):** integrates the configured time-phased hourly loss curves for affected assets and their business processes. It accounts for asset materiality and outage/degraded/failover weights, then evaluates RTO, RPO and MTD/MTPD breaches and configured breach penalties. Results include cumulative loss at +1h, +4h, +8h and +24h, actual incident-duration loss, recovery-objective breaches, and a comparison with the flat-rate downtime result.
3. **FAIR Loss Magnitude:** separates primary losses (workforce, productivity/business interruption, investigation, asset recovery) from secondary losses (regulatory penalties, customer compensation, legal claims, contractual penalties and evidence-supported data exposure). Each module is reported as minimum, most likely and maximum; this is a single-incident loss estimate and does not multiply by annualized event frequency.
4. **FAIR-MAM Materiality Assessment:** applies the configured primary and secondary module weights and compares the weighted value, including related-incident aggregation, with the absolute currency threshold, percentage of annual revenue and percentage of the insurance deductible. It reports the weighted value, aggregated value, exceeded thresholds and Material / Non-Material classification. **This is the project's configured materiality model, not a universal standardized FAIR-MAM formula.**
5. **Monte Carlo Simulation:** repeatedly samples the configured FAIR module ranges using the selected triangular, PERT or lognormal distribution and fixed seed. Results include mean loss, standard deviation, P50/P90/P95, deductible and materiality exceedance probabilities, a loss-distribution histogram, iteration count and seed.

All five methods use the same SOC-approved incident facts and the same saved Organization dataset version. The system records a dataset hash/version, assessment methodology version, validation status, source reference and calculation timestamp. Updating the Organization dataset invalidates prior results until the selected finalized incidents are recalculated.

### Role permissions and reports

- **Organization account:** can upload/generate/edit its own five-part dataset, review the locked SOC facts, manage invoice and settlement approval records, run/re-run assessments, view the full formulas and detailed Organization inputs, inspect all five methods and charts, and export the finalized financial assessment report.
- **SOC Analyst account:** can view the finalized incident and the completed outputs from all five methods, including gross/net totals, BIA outcomes, FAIR ranges, materiality classification and Monte Carlo results. The Analyst cannot view or edit Organization rates, private dataset records, invoice evidence, detailed cost inputs or insurance-policy terms. Financial outputs are read-only in the SOC workspace.

Both roles can export a report for the same approved assessment version. Reports include the executive incident summary, identification/classification, investigation findings, affected assets/business processes, confirmed SOC facts, dataset reference/version, all five method outputs, gross loss, insurance recovery, approved adjustments, final net loss, charts where available, assessment version and report-generation timestamp. The SOC report omits Organization-only assumptions and invoice records.

The outputs are estimates based on the organization's submitted data and SOC-recorded incident facts. They are not a formal accounting opinion, insurer coverage determination, legal assessment or actuarial certification. Generated baselines are illustrative and should be replaced or verified before operational use.

## Local setup (Windows PowerShell)

Use Python 3.10 or newer. From the extracted project directory:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Configure the private SOC bootstrap key before creating the first SOC Analyst:

```powershell
$env:SOC_BOOTSTRAP_KEY = "replace-with-a-long-random-private-key"
streamlit run app.py
```

Or place the secret in `.streamlit/secrets.toml` (create it locally; never commit it):

```toml
soc_bootstrap_key = "replace-with-a-long-random-private-key"
```

Generate a strong key with:

```powershell
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

On the centered entry card, select **SOC Analyst → Create Account**. Enter the configured private key, analyst username, role, password (at least 12 characters) and password confirmation. The app displays a safe configuration diagnostic if the key cannot be loaded. Keep the key configured while bootstrap-based SOC account creation is required; removing it disables that sign-up path. An authorized analyst administrator may still provision accounts from Settings. Organization sign-up does not require the SOC bootstrap key.

### Streamlit Community Cloud secrets

1. Open the exact deployed app's **Manage app → Settings → Secrets** (not a local `.streamlit/secrets.toml` file and not another Streamlit app).
2. Add this as a **top-level** TOML entry (case-sensitive):

   ```toml
   soc_bootstrap_key = "YOUR_PRIVATE_RANDOM_KEY"
   ```

3. Save the Secrets editor, then choose **Manage app → Reboot app**.
4. The SOC sign-up screen should show a confirmation that a key was detected. If it does not, the screen displays a safe diagnostic explaining whether Streamlit Secrets were unavailable or the expected key name was not found. It never displays the secret value.
5. Create the SOC Analyst account. Keep the key available for additional bootstrap sign-ups, or remove it to disable self-service SOC sign-up. Existing analysts can still sign in.

The loader also accepts top-level `SOC_BOOTSTRAP_KEY` in Streamlit Secrets and the `SOC_BOOTSTRAP_KEY` process environment variable. The preferred Cloud format remains the lowercase top-level TOML key above. Do not put the key in GitHub, screenshots, or a public project file.

Never put a real key, password or API secret in GitHub, a project ZIP or a screenshot.

## First-use sequence

1. The app owner configures the private SOC bootstrap key. A SOC Analyst account is created through the bootstrap-protected sign-up form.
2. Organization users register from the same entry card by selecting Organization → Create Account.
3. The SOC Analyst selects the target organization before importing or ingesting logs.
4. The Analyst reviews alerts and runs the ordered, configurable correlation rules described above.
5. The Analyst creates or opens a case, records at least one internal investigation note, completes the automated/manual NIST assessment, and saves the approved company-facing summary.
6. The Analyst selects **Send to Company**. The case status changes to `Sent to Organization`, and the organization receives the sanitized read-only report.
7. The Organization user selects the shared case and uploads a verified dataset or generates an illustrative baseline. The engine automatically calculates financial impact.
8. The Organization views the full five-method assessment, manages its private financial inputs and exports the report. SOC Analysts can view the completed method outputs and high-level financial results in read-only form, but cannot inspect or edit the Organization's underlying financial inputs.

## Project structure

```text
app.py                           Streamlit entry point and role-based routing
config.py                        Application constants and SQLite configuration
requirements.txt                 Python dependencies
assets/                           Theme stylesheet and brand icon
data/soc_triage.db                Starter SQLite database and sample records
data/alerts.csv                  Sample alert dataset
modules/auth_ui.py               Unified centered role selector, sign-in and bootstrap-protected sign-up
modules/tenancy.py                User roles, organization tenancy and company dataset controls
modules/organization_portal.py    Company-only case, dataset and financial pages
modules/alert_triage.py           SOC ingestion, alert triage and investigation
modules/correlation.py            Tenant-scoped ordered alert-to-incident correlation and explainability audit
modules/case_management.py        SOC incident case management
modules/company_case_workspace.py Automated/manual NIST assessment, company handoff and read-only financial results
modules/financial_engine.py       Per-incident cost accounting, insurance, validation and tenant access controls
modules/financial_methods.py      BIA, FAIR loss magnitude, FAIR-MAM and Monte Carlo calculation methods
modules/financial_impact.py       Read-only SOC view of all five assessment method outputs
modules/database.py               SQLite persistence and organization-scoped dashboard queries
modules/reports.py                Internal SOC and sanitized company PDF reports
```

## Security and deployment notes

- Passwords are stored as salted PBKDF2-HMAC-SHA256 hashes. Passwords must be at least 12 characters.
- Company user registration creates a unique company record and links the new user to that organization ID. Tenant-owned queries validate the authenticated user's role and company ID.
- The unified entry card verifies the selected role on sign-in and routes users to separate role-restricted workspaces. Organization users cannot access raw alert queues, detailed telemetry, SOC notes, case-editing tools or another tenant's information through the application interface and tenant-aware backend helpers.
- The supplied app uses SQLite. SQLite does not provide PostgreSQL-style row-level security. For production multi-tenant use, migrate to PostgreSQL and configure database row-level security, HTTPS, managed secrets, persistent backups, MFA/SSO, rate limiting and access reviews.
- Persist `data/soc_triage.db` when deploying. Ephemeral container storage can lose user accounts, uploaded datasets and audit history during redeployment.
- Optional VirusTotal, AbuseIPDB and AlienVault OTX integrations are not enabled in this build because no API credentials were supplied.
- Keep generated company baselines and all synthetic test records clearly distinguished from verified organization data.
