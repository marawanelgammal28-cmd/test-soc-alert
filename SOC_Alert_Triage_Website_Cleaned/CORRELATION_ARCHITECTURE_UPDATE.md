# Correlation architecture update

Implemented from the supplied *SOC Alert-to-Incident Grouping Architecture & Playbook Guide*.

## Included changes

- Replaced the fixed network-key grouping algorithm with seven ordered, configurable rules: same-rule/entity deduplication, host/user correlation, MITRE tactic progression, shared IOC, network graph, process lineage and fuzzy similarity.
- Added canonical host, username, IP, process and event-time normalization, plus a standalone correlation override.
- Added a single-active-parent database constraint and audit entries for matched rule, canonical keys, match time and Primary/Secondary role.
- Added case-level occurrence count, primary alert, MITRE tactic sequence, unique entities, risk score and escalation gate.
- Added 4-hour inactivity and 24-hour maximum-duration bounds. Closed related incidents are linked as historical context while a new case is created.
- Added Settings controls for rule enablement, priority, time window and fuzzy threshold.
- Rebuilt synthetic telemetry generation around UTC event-time windows, irregular background intervals, 150 ms–4 s attack bursts, coherent multi-stage campaigns, session/correlation identifiers, MITRE technique IDs, confidence, raw log summaries and variable ingestion lag. Profiles and a deterministic seed are supported; the generator returns events in chronological order.
- Added post-correlation fragmentation, collision and noise-reduction metrics.
- Expanded case management with correlation explainability and audit detail.

## Safety / operational notes

- `metadata.expected_incident_id` is used only by the benchmark after grouping; it is not used by matching.
- False Positive alerts are excluded from automatic grouping.
- Automatic benign auto-close is not enabled because this project does not yet contain an approved benign scanner / maintenance / test-account allowlist.
- External threat-intelligence enrichment is not fabricated; it remains dependent on configured integrations and credentials.
