import copy
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import consensus  # noqa: E402

BASE = json.loads((Path(__file__).resolve().parent / "data.json").read_text(encoding="utf-8"))


def snap(**overrides):
    row = {"symbol": "NVDA", "metric": "EPS", "period": "FY2027 Q3", "periodType": "quarter", "scope": "연결", "basis": "GAAP",
           "currency": "USD", "unit": "USD", "value": 2.50, "estimateCount": 40, "asOf": "2026-12-01",
           "capturedAt": "2026-12-01T23:00:00Z", "provider": "tauric", "kind": "market-consensus"}
    row.update(overrides)
    return row


class ConsensusTests(unittest.TestCase):
    def test_seed_is_valid_and_unconnected(self):
        self.assertEqual(consensus.validate(BASE), [])
        self.assertEqual(BASE["snapshots"], {})
        self.assertTrue(all(p["status"] != "connected" for p in BASE["providers"].values()))

    def test_unconfirmed_provider_rejected(self):
        with self.assertRaises(ValueError):
            consensus.add_snapshot(copy.deepcopy(BASE), snap())

    def test_pre_release_snapshot_and_surprise(self):
        data = copy.deepcopy(BASE)
        data["providers"]["tauric"]["status"] = "connected"
        self.assertTrue(consensus.add_snapshot(data, snap()))
        self.assertTrue(consensus.add_snapshot(data, snap(value=2.60, asOf="2026-12-09", capturedAt="2026-12-09T20:00:00Z")))
        self.assertTrue(consensus.add_snapshot(data, snap(value=2.75, asOf="2026-12-10", capturedAt="2026-12-10T23:00:00Z")))  # 발표 후
        self.assertFalse(consensus.add_snapshot(data, snap()))  # 중복
        rows = data["snapshots"]["NVDA"]
        before = consensus.pre_release(rows, metric="EPS", period="FY2027 Q3", scope="연결", basis="GAAP", released_at="2026-12-09T21:20:00Z")
        self.assertEqual(before["value"], 2.60)
        result = consensus.surprise(2.70, before, "USD")
        self.assertAlmostEqual(result["pct"], 3.846, places=2)
        none = consensus.pre_release(rows, metric="EPS", period="FY2027 Q3", scope="별도", basis="GAAP", released_at="2026-12-09T21:20:00Z")
        self.assertEqual(consensus.surprise(2.70, none, "USD")["label"], "미확인")
        self.assertEqual(consensus.validate(data), [])

    def test_negative_base_has_no_percentage(self):
        self.assertIsNone(consensus.surprise(-0.1, snap(value=-0.3, unit="USD"), "USD")["pct"])

    def test_collected_sample_latest_per_broker(self):
        estimates = [
            {"broker": "A", "published": "2026-11-01", "value": 100, "period": "2026 Q4", "scope": "연결", "basis": "K-IFRS", "unit": "십억원"},
            {"broker": "A", "published": "2026-11-20", "value": 110, "period": "2026 Q4", "scope": "연결", "basis": "K-IFRS", "unit": "십억원"},
            {"broker": "B", "published": "2026-11-15", "value": 130, "period": "2026 Q4", "scope": "연결", "basis": "K-IFRS", "unit": "십억원"},
            {"broker": "C", "published": "2026-12-20", "value": 999, "period": "2026 Q4", "scope": "연결", "basis": "K-IFRS", "unit": "십억원"},
        ]
        result = consensus.aggregate_collected(estimates, as_of="2026-12-11")
        self.assertEqual((result["value"], result["median"], result["estimateCount"], result["label"]), (120, 120, 2, "수집 리포트 표본 평균"))
        estimates.append({"broker": "D", "published": "2026-12-01", "value": 1, "period": "2026 Q4", "scope": "별도", "basis": "K-IFRS", "unit": "십억원"})
        with self.assertRaises(ValueError):
            consensus.aggregate_collected(estimates, as_of="2026-12-11")


if __name__ == "__main__":
    unittest.main()
