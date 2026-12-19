"""Alert import, filtering, analyst decisions and per-alert audit history."""
from __future__ import annotations

import json
from datetime import date
from typing import Any

import pandas as pd
import streamlit as st

from config import ALERT_STATUSES, CLASSIFICATIONS, SEVERITIES
from modules.database import (
    create_case,
    get_case,
    get_case_alerts,
    get_cases,
    get_alert,
    get_alert_history,
    get_alert_notes,
    get_alerts,
    insert_alerts,
    update_alert,
    update_case,
    get_setting,
)
from modules.event_viewer import (
    WINDOWS_EVENT_LOGS,
    fetch_windows_event_viewer_alerts,
    is_windows_host,
    generate_synthetic_alerts,
)
from modules.ui import page_header, section_heading
from modules.utils import display_timestamp, filter_alert_dataframe, parse_triage_alert_upload


def _safe_text(value: Any) -> str:
    if value is None:
        return "—"
    text = str(value).strip()
    return text if text else "—"


def _recommended_response(alert: dict[str, Any]) -> list[str]:
    """Return transparent, general response suggestions from saved alert fields."""
    classification = str(alert.get("classification") or "Needs Review")
    severity = str(alert.get("severity") or "Medium")
    event_text = " ".join(str(alert.get(key) or "") for key in ("event_type", "title", "description", "category")).lower()

    if classification == "False Positive":
        return [
            "Confirm the benign explanation with supporting evidence before closing the alert.",
            "Record the reason for the false-positive decision and any detection tuning required.",
        ]

    suggestions = [
        "Preserve the original event record and related evidence before making changes.",
        "Validate the source, destination, affected host and user against authoritative logs.",
    ]
    if any(term in event_text for term in ("login", "auth", "password", "brute", "account", "privilege")):
        suggestions.append("Review authentication and identity-provider activity; verify the account owner and recent privilege changes.")
    if any(term in event_text for term in ("malware", "ransom", "endpoint", "file", "process")):
        suggestions.append("Inspect endpoint telemetry and consider isolating the affected host under the organization's response procedure.")
    if any(term in event_text for term in ("network", "connection", "traffic", "dns", "port", "firewall")):
        suggestions.append("Correlate network, DNS and firewall records; block indicators only after validating the scope and business impact.")
    if severity in {"Critical", "High"}:
        suggestions.append("Escalate to the incident lead promptly and assess containment needs for affected systems and users.")
    if classification == "Needs Review":
        suggestions.append("Keep the alert under investigation until the evidence supports a True Positive or False Positive classification.")
    return suggestions


def _render_alert_case_actions(selected: dict[str, Any]) -> None:
    """Let an analyst create an incident from an alert or link it to an existing case."""
    alert_id = str(selected["alert_id"])
    analyst = (st.session_state.get("triage_analyst") or "SOC Analyst").strip() or "SOC Analyst"
    company_id = st.session_state.get("active_company_id")
    case_df = get_cases(company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))

    section_heading("Incident Case Actions", "Create a case from this alert or associate it with an existing incident")
    with st.expander("＋ Create a new incident from this alert", expanded=False):
        default_title = str(selected.get("event_type") or selected.get("title") or f"Security incident from {alert_id}").strip()
        if len(default_title) > 120:
            default_title = default_title[:117] + "..."
        default_description = (
            f"Incident created from alert {alert_id}.\n"
            f"Event: {selected.get('event_type') or selected.get('title') or 'Not specified'}\n"
            f"Host: {selected.get('host') or selected.get('hostname') or 'Not specified'}\n"
            f"Source IP: {selected.get('source_ip') or 'Not specified'}\n"
            f"Description: {selected.get('description') or 'Not specified'}"
        )
        priorities = ["Critical", "High", "Medium", "Low", "Normal"]
        initial_priority = selected.get("severity") if selected.get("severity") in priorities else "Medium"
        with st.form(f"create_case_from_alert_{alert_id}"):
            case_title = st.text_input("Incident title", value=default_title)
            case_description = st.text_area("Incident description", value=default_description, height=110)
            case_owner = st.text_input("Incident owner", value=get_setting("default_case_owner", analyst) or analyst)
            case_priority = st.selectbox("Incident priority", priorities, index=priorities.index(initial_priority))
            next_action = st.text_area(
                "Next review action",
                value="Validate the alert evidence, determine scope and record containment requirements.",
                height=70,
            )
            create_submitted = st.form_submit_button("Create incident and link this alert", type="primary", use_container_width=True)
        if create_submitted:
            if not case_title.strip() or not case_owner.strip():
                st.error("Incident title and owner are required.")
            else:
                try:
                    new_case_id = create_case(
                        title=case_title,
                        description=case_description,
                        owner=case_owner,
                        status="Open",
                        alert_ids=[alert_id],
                        priority=case_priority,
                        analyst=analyst,
                        next_review_action=next_action,
                        company_id=company_id, actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"),
                    )
                    st.session_state["active_case_id"] = new_case_id
                    st.success(f"Created {new_case_id} and linked {alert_id}.")
                    st.session_state["active_page"] = "Incident Management"
                    st.rerun()
                except Exception as exc:
                    st.error(f"Could not create the incident: {exc}")

    with st.expander("＋ Add this alert to an existing incident", expanded=False):
        linkable_cases = case_df[case_df["status"] != "Closed"].copy() if not case_df.empty else case_df
        if linkable_cases.empty:
            st.info("There are no open incident cases available. Create a new incident or reopen a closed case first.")
        else:
            case_ids = linkable_cases["case_id"].astype(str).tolist()
            case_titles = dict(zip(linkable_cases["case_id"].astype(str), linkable_cases["title"].astype(str)))
            target_case_id = st.selectbox(
                "Existing incident",
                case_ids,
                format_func=lambda value: f"{value} · {case_titles.get(value, '')}",
                key=f"link_alert_case_{alert_id}",
            )
            target_case = get_case(target_case_id, company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
            linked_df = get_case_alerts(target_case_id, company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
            existing_ids = linked_df["alert_id"].astype(str).tolist() if not linked_df.empty else []
            if alert_id in existing_ids:
                st.info(f"{alert_id} is already linked to {target_case_id}.")
            else:
                st.caption(f"Selected incident: {target_case.get('title') if target_case else target_case_id}")
                if st.button("Link alert to selected incident", type="primary", key=f"confirm_link_{alert_id}", use_container_width=True):
                    try:
                        if not target_case:
                            raise ValueError("The selected incident no longer exists.")
                        update_case(
                            case_id=target_case_id,
                            title=target_case["title"],
                            description=target_case.get("description") or "",
                            owner=target_case["owner"],
                            status=target_case["status"],
                            alert_ids=existing_ids + [alert_id],
                            priority=target_case.get("priority") or "Medium",
                            analyst=analyst,
                            company_id=company_id,
                            actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"),
                        )
                        st.success(f"Linked {alert_id} to {target_case_id}.")
                        st.session_state["active_case_id"] = target_case_id
                        st.session_state["active_page"] = "Incident Management"
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Could not link the alert: {exc}")



def _render_source_ingestion_panel() -> None:
    """Expose exactly three ingestion methods: Event Viewer, generated data and files."""
    company_id = st.session_state.get("active_company_id")
    if not company_id:
        st.warning("Select a target organization in the sidebar before ingesting security telemetry.")
        return
    with st.expander("＋ Add logs", expanded=False):
        st.caption("All imported, Event Viewer and generated records will be bound to the selected organization.")
        event_tab, generated_tab, file_tab = st.tabs(["Event Viewer", "Generated Data", "Imported Files"])

        with event_tab:
            hours_col, max_col = st.columns(2)
            with hours_col:
                hours = int(st.number_input(
                    "Look-back window (hours)", min_value=1, max_value=720, value=24, step=1,
                    key="windows_event_lookback_hours",
                ))
            with max_col:
                max_events = int(st.number_input(
                    "Maximum System events", min_value=1, max_value=1000, value=100, step=25,
                    key="windows_event_max_per_log",
                ))
            if st.button("Load System Events", type="primary", use_container_width=True, key="load_system_event_viewer"):
                try:
                    records, warnings = fetch_windows_event_viewer_alerts(
                        log_names=("System",), hours=hours, max_events_per_log=max_events,
                    )
                    inserted, skipped = insert_alerts(
                        records, analyst=st.session_state.get("triage_analyst", "SOC Analyst"),
                        source_filename="Windows Event Viewer - System", company_id=company_id, actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"),
                    )
                    from modules.correlation import auto_correlate_alerts
                    correlation = auto_correlate_alerts(window_minutes=30, company_id=company_id, actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
                    st.success(f"Loaded {inserted} System event(s). Correlation created {correlation['new_cases']} case(s); {skipped} duplicate record(s) skipped.")
                    for warning in warnings[:5]:
                        st.warning(warning)
                    st.rerun()
                except Exception as exc:
                    st.error(f"Windows Event Viewer import failed: {exc}")

        with generated_tab:
            count = int(st.number_input(
                "Number of synthetic alerts", min_value=1, max_value=500, value=12, step=1,
                key="generated_alert_count",
            ))
            profile_labels = {
                "mixed-shift": "Mixed shift (attack activity + background noise)",
                "normal-operations": "Normal operations (mostly routine telemetry)",
                "brute-force-spike": "Brute-force spike (authentication burst + follow-on activity)",
                "ransomware-intrusion": "Ransomware intrusion (phishing through impact behavior)",
            }
            profile_col, window_col = st.columns(2)
            with profile_col:
                selected_profile = st.selectbox(
                    "Telemetry scenario", options=list(profile_labels),
                    format_func=lambda value: profile_labels[value],
                    key="synthetic_alert_profile",
                )
            with window_col:
                window_options = {
                    "Last 15 minutes": 15,
                    "Last 1 hour": 60,
                    "Last 6 hours": 360,
                    "Last 24 hours": 1440,
                }
                selected_window = st.selectbox(
                    "Event-time look-back", options=list(window_options), index=2,
                    key="synthetic_alert_lookback",
                )
            seed_text = st.text_input(
                "Deterministic seed (optional)", value="",
                help="Repeat the same event pattern. Exact UTC timestamps also require a fixed reference clock in code.",
                key="synthetic_alert_seed",
            )
            st.caption(
                "Events use irregular UTC timestamps, burst windows, multi-stage correlation context and realistic telemetry fields. "
                "External IPs are reserved TEST-NET examples, not live threat indicators."
            )
            if st.button("Generate Synthetic Data", type="primary", use_container_width=True, key="generate_synthetic_alerts"):
                try:
                    seed_value: int | str | None = seed_text.strip() or None
                    if isinstance(seed_value, str) and seed_value.isdigit():
                        seed_value = int(seed_value)
                    records = generate_synthetic_alerts(
                        count, profile=selected_profile, seed=seed_value,
                        lookback=window_options[selected_window],
                    )
                    inserted, skipped = insert_alerts(
                        records, analyst=st.session_state.get("triage_analyst", "SOC Analyst"),
                        source_filename="Generated synthetic data", company_id=company_id, actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"),
                    )
                    from modules.correlation import auto_correlate_alerts
                    correlation = auto_correlate_alerts(window_minutes=30, company_id=company_id, actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
                    st.success(f"Generated {inserted} alert(s) using the {selected_profile} profile. Correlation created {correlation['new_cases']} distinct case(s); {skipped} duplicate or invalid IDs skipped.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Synthetic data generation failed: {exc}")

        with file_tab:
            uploaded = st.file_uploader(
                "Choose a CSV or JSON alert file",
                type=["csv", "json"],
                key="triage_alert_import_file",
            )
            if uploaded is not None:
                with st.spinner("Validating uploaded alert data…"):
                    valid_records, validation_errors = parse_triage_alert_upload(uploaded)
                if valid_records:
                    st.success(f"{len(valid_records)} valid record(s) found.")
                    preview_columns = [
                        "alert_id", "timestamp", "source", "username", "host",
                        "source_ip", "event_type", "severity_hint",
                    ]
                    st.dataframe(
                        pd.DataFrame(valid_records)[preview_columns].head(10),
                        use_container_width=True,
                        hide_index=True,
                    )
                if validation_errors:
                    st.warning(f"{len(validation_errors)} validation issue(s) found.")
                    with st.expander("Validation details", expanded=True):
                        for issue in validation_errors:
                            st.error(issue)
                if valid_records and st.button(
                    "Import File Records", type="primary", use_container_width=True,
                    key="confirm_triage_import",
                ):
                    try:
                        inserted, skipped = insert_alerts(
                            valid_records,
                            analyst=st.session_state.get("triage_analyst", "SOC Analyst"),
                            source_filename=uploaded.name, company_id=company_id, actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"),
                        )
                        from modules.correlation import auto_correlate_alerts
                        correlation = auto_correlate_alerts(window_minutes=30, company_id=company_id, actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
                        st.success(
                            f"Imported {inserted} alert(s). Skipped {skipped} duplicate or invalid ID(s). "
                            f"Correlation created {correlation['new_cases']} case(s) and grouped {correlation['alerts_grouped']} alert(s)."
                        )
                        st.rerun()
                    except Exception as exc:
                        st.error(f"The import could not be saved: {exc}")



def _filter_alerts(alerts: pd.DataFrame) -> pd.DataFrame:
    section_heading("Alert Queue", f"{len(alerts):,} alerts stored")

    search_col, date_col = st.columns([1.6, 1.2])
    with search_col:
        query = st.text_input(
            "Search alerts",
            placeholder="Search ID, event, description, IP or source…",
            key="triage_alert_search",
        )
    timestamps = pd.to_datetime(alerts.get("timestamp", pd.Series(dtype=str)), utc=True, errors="coerce")
    valid_dates = timestamps.dropna().dt.date
    today = date.today()
    min_date = valid_dates.min() if not valid_dates.empty else today
    max_date = valid_dates.max() if not valid_dates.empty else today
    with date_col:
        date_range = st.date_input(
            "Date range",
            value=(min_date, max_date),
            min_value=min_date,
            max_value=max_date,
            key="triage_date_range",
        )

    filter_cols = st.columns(5)
    with filter_cols[0]:
        severity_values = st.multiselect("Severity", SEVERITIES, key="triage_severity_filter")
    with filter_cols[1]:
        host_options = sorted(value for value in alerts.get("host", pd.Series(dtype=str)).fillna("").astype(str).unique() if value)
        host_values = st.multiselect("Host", host_options, key="triage_host_filter")
    with filter_cols[2]:
        username_options = sorted(value for value in alerts.get("username", pd.Series(dtype=str)).fillna("").astype(str).unique() if value)
        username_values = st.multiselect("Username", username_options, key="triage_username_filter")
    with filter_cols[3]:
        classification_value = st.selectbox("Classification", ["All"] + CLASSIFICATIONS, key="triage_classification_filter")
    with filter_cols[4]:
        status_value = st.selectbox("Investigation status", ["All"] + ALERT_STATUSES, key="triage_status_filter")

    return filter_alert_dataframe(
        alerts,
        search=query,
        date_range=date_range if isinstance(date_range, (tuple, list)) and len(date_range) == 2 else None,
        severities=severity_values,
        hosts=host_values,
        usernames=username_values,
        classification=classification_value,
        status=status_value,
    )


def _render_alert_details(alert_id: str) -> None:
    selected = get_alert(alert_id, company_id=st.session_state.get("active_company_id"), viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    if not selected:
        st.error("The selected alert could not be found. Refresh the queue and try again.")
        return

    st.markdown("---")
    section_heading(f"Alert Details · {selected['alert_id']}", _safe_text(selected.get("event_type") or selected.get("category")))

    with st.container(border=True):
        top_left, top_middle, top_right = st.columns([1.15, 1.15, 1])
        with top_left:
            st.markdown("**Event information**")
            st.write(f"**Event:** {_safe_text(selected.get('event_type') or selected.get('title'))}")
            st.write(f"**Description:** {_safe_text(selected.get('description'))}")
            st.write(f"**Source system:** {_safe_text(selected.get('source'))}")
        with top_middle:
            st.markdown("**Identity and asset**")
            st.write(f"**Username:** {_safe_text(selected.get('username'))}")
            st.write(f"**Host:** {_safe_text(selected.get('host') or selected.get('hostname'))}")
            st.write(f"**Hostname:** {_safe_text(selected.get('hostname') or selected.get('host'))}")
            st.write(f"**Source IP:** `{_safe_text(selected.get('source_ip'))}`")
            st.write(f"**Destination IP:** `{_safe_text(selected.get('destination_ip'))}`")
        with top_right:
            st.markdown("**Triage state**")
            st.write(f"**Severity:** {_safe_text(selected.get('severity'))}")
            st.write(f"**Imported severity hint:** {_safe_text(selected.get('severity_hint'))}")
            st.write(f"**Classification:** {_safe_text(selected.get('classification'))}")
            st.write(f"**Status:** {_safe_text(selected.get('status'))}")
            st.write(f"**Exposure Status:** {_safe_text(selected.get('exposure_status') or 'Unassessed')}")
            st.write(f"**Detected:** {display_timestamp(selected.get('timestamp'))}")

        st.caption(
            f"Imported from: {_safe_text(selected.get('original_filename'))} · "
            f"Last updated: {display_timestamp(selected.get('updated_at'))}"
        )

    st.markdown("#### Analyst investigation")
    current_severity = selected.get("severity") if selected.get("severity") in SEVERITIES else "Medium"
    current_classification = selected.get("classification") if selected.get("classification") in CLASSIFICATIONS else "Needs Review"
    current_status = selected.get("status") if selected.get("status") in ALERT_STATUSES else "New"

    with st.form(f"alert_update_form_{alert_id}"):
        controls = st.columns(3)
        with controls[0]:
            severity = st.selectbox("Severity", SEVERITIES, index=SEVERITIES.index(current_severity))
        with controls[1]:
            classification = st.selectbox("Classification", CLASSIFICATIONS, index=CLASSIFICATIONS.index(current_classification))
        with controls[2]:
            status = st.selectbox("Investigation status", ALERT_STATUSES, index=ALERT_STATUSES.index(current_status))

        exposure_options = ["Confirmed", "No Evidence"]
        existing_exposure = selected.get("exposure_status") or ""
        exposure_status = st.selectbox(
            "Exposure Status",
            exposure_options,
            index=exposure_options.index(existing_exposure) if existing_exposure in exposure_options else None,
            key=f"alert_exposure_status_{alert_id}",
        )
        assigned_to = st.text_input("Assigned analyst / owner", value=selected.get("assigned_to") or "")
        note = st.text_area(
            "Add investigation note",
            placeholder="Record evidence reviewed, findings, containment actions or next steps…",
            height=110,
        )
        submitted = st.form_submit_button("Save triage decision", type="primary", use_container_width=True)

    if submitted:
        analyst = (st.session_state.get("triage_analyst") or "SOC Analyst").strip() or "SOC Analyst"
        try:
            decision_fields = {
                "severity": severity,
                "classification": classification,
                "status": status,
                "assigned_to": assigned_to,
            }
            if exposure_status is not None:
                decision_fields["exposure_status"] = exposure_status
            saved = update_alert(
                alert_id,
                decision_fields,
                analyst=analyst,
                note=note,
                company_id=st.session_state.get("active_company_id"),
                actor_user_id=st.session_state.get("authenticated_user", {}).get("user_id"),
            )
            if saved:
                st.success("Triage decision and any note have been saved to SQLite with an analyst audit record.")
                st.rerun()
            st.error("The alert no longer exists. Refresh the alert queue and try again.")
        except (ValueError, RuntimeError) as exc:
            st.error(f"Could not save the investigation update: {exc}")

    viewer_user_id = st.session_state.get("authenticated_user", {}).get("user_id")
    company_id = st.session_state.get("active_company_id")
    notes = get_alert_notes(alert_id, company_id=company_id, viewer_user_id=viewer_user_id)
    history = get_alert_history(alert_id, company_id=company_id, viewer_user_id=viewer_user_id)
    notes_col, history_col = st.columns(2)
    with notes_col:
        with st.expander(f"Investigation notes · {len(notes)}", expanded=bool(notes)):
            if not notes:
                st.caption("No analyst notes have been recorded for this alert.")
            for entry in notes:
                st.markdown(f"**{entry['analyst']}** · {display_timestamp(entry['created_at'])}")
                st.write(entry["note"])
                st.markdown("---")
    with history_col:
        with st.expander(f"Decision history · {len(history)}", expanded=bool(history)):
            if not history:
                st.caption("No decision history is available.")
            for entry in history:
                field = entry["field_name"].replace("_", " ").title()
                if field == "Record":
                    detail = entry["new_value"]
                elif field == "Note":
                    detail = "Investigation note added"
                else:
                    detail = f"{entry['old_value'] or '—'} → {entry['new_value'] or '—'}"
                st.markdown(f"**{entry['action']} · {field}**")
                st.caption(f"{entry['analyst']} · {display_timestamp(entry['created_at'])}")
                st.write(detail)
                st.markdown("---")

    section_heading("Recommended Response", "General suggestions based on alert fields; analyst validation is required")
    for suggestion in _recommended_response(selected):
        st.markdown(f"- {suggestion}")

    original_data = selected.get("original_data_json")
    if original_data:
        with st.expander("Original imported record", expanded=False):
            try:
                st.json(json.loads(original_data))
            except (TypeError, json.JSONDecodeError):
                st.code(str(original_data), language="json")

    _render_alert_case_actions(selected)


def _render_analyst_identity() -> None:
    identity_col, context_col = st.columns([1, 2])
    with identity_col:
        st.text_input(
            "Analyst name",
            key="triage_analyst",
            value=st.session_state.get("triage_analyst", "SOC Analyst"),
            help="This identity is attached to triage decisions, notes and incident actions.",
        )


def _prepare_alert_table(alerts: pd.DataFrame) -> pd.DataFrame:
    alerts = alerts.copy()
    for column in (
        "source", "username", "host", "hostname", "event_type", "title", "description",
        "source_ip", "destination_ip", "severity_hint", "original_data_json", "original_filename", "exposure_status",
    ):
        if column not in alerts.columns:
            alerts[column] = ""
    return alerts


def render_alert_management() -> None:
    """Render the selected organization's active SOC queue and historical records."""
    page_header("Alert Management", "Review alerts for the selected organization and search its historical records")
    _render_analyst_identity()
    company_id = st.session_state.get("active_company_id")
    if not company_id:
        st.warning("Select a target organization in the sidebar before opening the alert queue or ingesting telemetry.")
        return
    _render_source_ingestion_panel()
    alerts = get_alerts(company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    if alerts.empty:
        st.info("No alerts are stored yet. Import a CSV or JSON file to begin.")
        return

    alerts = _prepare_alert_table(alerts)
    active_alerts = alerts[alerts["severity"].astype(str).isin(["Critical", "High"])].copy()
    historical_alerts = alerts[alerts["severity"].astype(str).isin(["Medium", "Low", "Normal"])].copy()
    st.markdown("### Active SOC queue")
    st.caption(f"Critical/High alerts only · {len(active_alerts):,} active queue record(s). Normal/Medium/Low alerts are retained in the searchable historical register below.")
    if active_alerts.empty:
        st.success("No Critical or High alerts are currently in the active queue.")
    else:
        filtered = _filter_alerts(active_alerts)
        if not filtered.empty:
            visible_columns = [
                "alert_id", "title", "description", "source_ip", "destination_ip", "hostname",
                "timestamp", "severity", "classification", "status", "exposure_status",
            ]
            table_data = filtered[visible_columns].copy()
            table_data["exposure_status"] = table_data["exposure_status"].replace("", "Unassessed").fillna("Unassessed")
            table_data["timestamp"] = pd.to_datetime(table_data["timestamp"], utc=True, errors="coerce").dt.tz_convert(None)
            st.dataframe(
                table_data, use_container_width=True, hide_index=True, height=380,
                column_config={
                    "alert_id": st.column_config.TextColumn("Alert ID", width="small"),
                    "title": st.column_config.TextColumn("Alert name", width="medium"),
                    "description": st.column_config.TextColumn("Description", width="large"),
                    "source_ip": "Source IP", "destination_ip": "Destination IP", "hostname": "Hostname",
                    "timestamp": st.column_config.DatetimeColumn("Detected (UTC)", format="YYYY-MM-DD HH:mm:ss.SSS"),
                    "severity": "Severity", "classification": "Classification", "status": "Investigation status",
                    "exposure_status": st.column_config.TextColumn("Exposure Status", width="medium"),
                },
            )
            st.caption(f"Showing {len(filtered):,} of {len(active_alerts):,} active alert(s). All timestamps are displayed in UTC.")
            select_col, metric_col = st.columns([2, 1])
            with select_col:
                selected_id = st.selectbox("Select an active alert", filtered["alert_id"].astype(str).tolist(), key="alert_management_selected_id")
            with metric_col:
                st.metric("Matching alerts", f"{len(filtered):,}")
            if st.button("Open selected alert for investigation", type="primary", use_container_width=True):
                st.session_state["investigating_alert_id"] = selected_id
                st.session_state["active_page"] = "Alert Investigation"
                st.rerun()
        else:
            st.info("No active alerts match the current search and filters.")

    with st.expander(f"Historical alert register · {len(historical_alerts):,} Normal/Medium/Low record(s)", expanded=False):
        if historical_alerts.empty:
            st.caption("No normal/low alerts are stored.")
        else:
            history_query = st.text_input("Search historical alerts", key="historical_alert_search", placeholder="ID, event, host, username or IP")
            history_view = historical_alerts
            if history_query.strip():
                mask = history_view.astype(str).apply(lambda col: col.str.contains(history_query, case=False, na=False)).any(axis=1)
                history_view = history_view[mask]
            history_columns = ["alert_id", "timestamp", "title", "source", "host", "username", "source_ip", "severity", "classification", "status"]
            history_columns = [x for x in history_columns if x in history_view.columns]
            st.dataframe(history_view[history_columns], use_container_width=True, hide_index=True, height=320)
            if not history_view.empty:
                history_id = st.selectbox("Open a historical alert", history_view["alert_id"].astype(str).tolist(), key="historical_alert_selected_id")
                if st.button("Investigate selected historical alert", key="open_historical_alert"):
                    st.session_state["investigating_alert_id"] = history_id
                    st.session_state["active_page"] = "Alert Investigation"
                    st.rerun()

def render_alert_investigation() -> None:
    """Render a focused investigation within the selected organization."""
    page_header("Alert Investigation", "Inspect evidence, record findings and create or update an incident")
    _render_analyst_identity()
    company_id = st.session_state.get("active_company_id")
    if not company_id:
        st.warning("Select a target organization in the sidebar before investigating alerts.")
        return
    alerts = get_alerts(company_id=company_id, viewer_user_id=st.session_state.get("authenticated_user", {}).get("user_id"))
    if alerts.empty:
        st.info("There are no alerts to investigate. Import alerts from Alert Management first.")
        return

    alerts = _prepare_alert_table(alerts)
    alert_ids = alerts["alert_id"].astype(str).tolist()
    stored_selection = st.session_state.get("investigating_alert_id")
    default_index = alert_ids.index(stored_selection) if stored_selection in alert_ids else 0
    selected_id = st.selectbox(
        "Alert under investigation",
        alert_ids,
        index=default_index,
        key="investigation_selected_alert_id",
    )
    st.session_state["investigating_alert_id"] = selected_id
    _render_alert_details(selected_id)


def render_alert_triage(page_title: str = "Alert Management") -> None:
    """Compatibility entry point for the two separate alert workflow pages."""
    if page_title.strip().lower() == "alert investigation":
        render_alert_investigation()
    else:
        render_alert_management()
