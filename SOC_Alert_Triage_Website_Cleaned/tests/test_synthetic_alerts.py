"""Regression tests for realistic synthetic SOC telemetry generation."""
from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone

from modules.synthetic_alerts import generate_synthetic_alerts, iter_synthetic_alerts


class _Upload:
    name = "synthetic.json"

    def __init__(self, content: bytes) -> None:
        self._content = content

    def getvalue(self) -> bytes:
        return self._content


class SyntheticAlertGeneratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 12, 18, 0, 0, 0, tzinfo=timezone.utc)

    def test_seed_reproduces_batch_with_fixed_reference_clock(self) -> None:
        first = generate_synthetic_alerts(40, profile="mixed-shift", seed="repeatable", lookback=360, now=self.now)
        second = generate_synthetic_alerts(40, profile="mixed-shift", seed="repeatable", lookback=360, now=self.now)
        self.assertEqual(first, second)

    def test_timestamps_are_unique_utc_and_chronological(self) -> None:
        for profile in ("normal-operations", "brute-force-spike", "ransomware-intrusion", "mixed-shift"):
            records = generate_synthetic_alerts(250, profile=profile, seed=99, lookback=15, now=self.now)
            timestamps = [datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")) for row in records]
            self.assertEqual(timestamps, sorted(timestamps))
            self.assertEqual(len(timestamps), len(set(timestamps)))
            self.assertTrue(all(value.tzinfo is not None for value in timestamps))
            self.assertTrue(all(self.now.timestamp() - 15 * 60 <= value.timestamp() <= self.now.timestamp() for value in timestamps))

    def test_background_spacing_is_irregular_and_not_uniform(self) -> None:
        records = generate_synthetic_alerts(80, profile="normal-operations", seed=14, lookback=60, now=self.now)
        timestamps = [datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")) for row in records]
        gaps = [(right - left).total_seconds() for left, right in zip(timestamps, timestamps[1:])]
        self.assertGreater(min(gaps), 0.9)
        self.assertGreater(max(gaps) - min(gaps), 1.0)

    def test_brute_force_has_a_realistic_burst_and_follow_on_chain(self) -> None:
        records = generate_synthetic_alerts(70, profile="brute-force-spike", seed=55, lookback=60, now=self.now)
        burst = [row for row in records if row.get("test_case") == "authentication_burst"]
        self.assertGreaterEqual(len(burst), 2)
        burst_times = [datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")) for row in burst]
        burst_gaps = [(right - left).total_seconds() for left, right in zip(burst_times, burst_times[1:])]
        self.assertTrue(all(0.15 <= gap <= 4.0 for gap in burst_gaps))

        campaign_ids = {row["correlation_id"] for row in records if row["category"] != "Benign Background"}
        self.assertEqual(len(campaign_ids), 1)
        campaign = [row for row in records if row["correlation_id"] in campaign_ids]
        self.assertEqual(len({row["host"] for row in campaign}), 1)
        self.assertEqual(len({row["username"] for row in campaign}), 1)
        techniques = {row["mitre_technique_id"] for row in campaign}
        self.assertTrue({"T1110.003", "T1078", "T1059.001", "T1003.001"}.issubset(techniques))

    def test_ransomware_sequence_includes_lateral_exfiltration_and_impact(self) -> None:
        records = generate_synthetic_alerts(60, profile="ransomware-intrusion", seed=17, lookback=180, now=self.now)
        techniques = {row["mitre_technique_id"] for row in records}
        self.assertTrue({"T1566.002", "T1218.005", "T1053.005", "T1003.001", "T1021.002", "T1041", "T1490", "T1486"}.issubset(techniques))
        campaign = [row for row in records if row["category"] != "Benign Background"]
        self.assertEqual(len({row["correlation_id"] for row in campaign}), 1)
        self.assertEqual(len({row["session_id"] for row in campaign}), 1)

    def test_detection_lag_and_triage_schema_are_preserved(self) -> None:
        records = generate_synthetic_alerts(24, profile="mixed-shift", seed=27, lookback=1440, now=self.now)
        required = {"alert_id", "timestamp", "source", "username", "host", "source_ip", "event_type", "description", "severity_hint", "severity", "classification", "status", "original_data_json"}
        for row in records:
            self.assertTrue(required.issubset(row))
            self.assertIn(row["severity"], {"Low", "Medium", "High", "Critical"})
            payload = json.loads(row["original_data_json"])
            event = datetime.fromisoformat(payload["timestamp"].replace("Z", "+00:00"))
            detected = datetime.fromisoformat(payload["detectedAt"].replace("Z", "+00:00"))
            ingested = datetime.fromisoformat(payload["ingestedAt"].replace("Z", "+00:00"))
            self.assertLessEqual(event, detected)
            self.assertLessEqual(detected, ingested)
            self.assertGreaterEqual((ingested - event).total_seconds(), 0.2)
            self.assertLessEqual((ingested - event).total_seconds(), 15.001)
            self.assertTrue(payload["metadata"]["synthetic"])

    def test_normal_profile_is_labeled_as_noise_for_benchmark(self) -> None:
        records = generate_synthetic_alerts(18, profile="normal-operations", seed=4, lookback=60, now=self.now)
        labels = {json.loads(row["original_data_json"])["metadata"]["expected_incident_id"] for row in records}
        self.assertEqual(labels, {"NOISE"})

    def test_tick_iterator_yields_event_time_order(self) -> None:
        records = list(iter_synthetic_alerts(20, profile="mixed-shift", seed=5, lookback=15))
        timestamps = [datetime.fromisoformat(row["timestamp"].replace("Z", "+00:00")) for row in records]
        self.assertEqual(timestamps, sorted(timestamps))

    def test_correlation_engine_can_extract_shared_context(self) -> None:
        from modules.correlation import _alert_context

        records = generate_synthetic_alerts(12, profile="ransomware-intrusion", seed=81, lookback=60, now=self.now)
        attack = next(row for row in records if row["category"] != "Benign Background")
        context = _alert_context(attack)
        self.assertTrue(context["host_key"])
        self.assertTrue(context["user_key"])
        self.assertTrue(context["session_key"])
        self.assertTrue(context["process_guid_key"])
        self.assertTrue(context["mitre_tactic_key"])

    def test_legacy_event_viewer_import_path_still_works(self) -> None:
        from modules.event_viewer import generate_synthetic_alerts as legacy_generator

        self.assertEqual(len(legacy_generator(3)), 3)

    def test_generated_json_remains_compatible_with_triage_import_parser(self) -> None:
        from modules.utils import parse_triage_alert_upload

        records = generate_synthetic_alerts(5, profile="normal-operations", seed=6, lookback=15, now=self.now)
        parsed, errors = parse_triage_alert_upload(_Upload(json.dumps(records).encode("utf-8")))
        self.assertEqual(errors, [])
        self.assertEqual(len(parsed), len(records))


if __name__ == "__main__":
    unittest.main()
