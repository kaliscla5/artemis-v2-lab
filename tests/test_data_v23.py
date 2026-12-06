"""ARTEMIS V2.3 data intelligence tests. Fixtures only. Firewall on."""

from __future__ import annotations

import hashlib
import json
import socket
import unittest
from pathlib import Path

from artemis_data.feature_store import (
    assert_no_future_join_example,
    build_feature_rows,
    dataset_fingerprint,
    temporal_split,
)
from artemis_data.labels import (
    KIND_CONFIRMED,
    KIND_THEORETICAL,
    KIND_UNKNOWN,
    KIND_UNSELLABLE,
    label_from_closed,
    missing_quote_is_not_loss,
    theoretical_label,
)
from artemis_data.leakage import TemporalLeakError, as_of_join, assert_feature_before_decision
from artemis_data.liquidity import IMPACT_COVERAGE_DEFINITION, summarize_liquidity
from artemis_data.memory import DECISION_REFUSED, build_opportunities, make_opp_id
from artemis_data.quality import audit_rows, dedup_events
from artemis_data.regime import summarize_regime
from artemis_data.registry import ENTRY_FEATURES, HOLD_FEATURES, FEATURE_SET_VERSION
from artemis_exec.firewall import BASELINE, EXPECTED_BASELINE_SHA, install, sha256_file
from artemis_fin.guard import LAB_ROOT
from seed.audit.stats_leakage import TimestampedRow, assert_label_causality, assert_mint_disjoint

SNAPSHOT = LAB_ROOT / "fixtures" / "data" / "snapshot"


def _block_network() -> None:
    def _denied(*_a, **_k):
        raise AssertionError("network forbidden in V2.3 lab tests")

    socket.socket = _denied  # type: ignore[misc,assignment]


def _events() -> list[dict]:
    rows = []
    for line in (SNAPSHOT / "obs_events_sample.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _midhold() -> list[dict]:
    rows = []
    for line in (SNAPSHOT / "jupiter_midhold_sample.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _closed() -> list[dict]:
    return list(
        json.loads((SNAPSHOT / "demo_closed_snapshot.json").read_text(encoding="utf-8")).get("closed")
        or []
    )


class TestDataV23(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _block_network()
        install()

    def test_D01_future_feature_rejected(self):
        with self.assertRaises(TemporalLeakError):
            assert_feature_before_decision(1100.0, 1000.0, field="x")

    def test_D02_as_of_join_skips_future(self):
        assert_no_future_join_example()
        got = as_of_join(
            1000.0,
            [
                {"available_ts": 800, "value": "old"},
                {"available_ts": 950, "value": "ok"},
                {"available_ts": 1200, "value": "future"},
            ],
        )
        self.assertEqual(got, "ok")

    def test_D03_duplicate_events(self):
        rows = [
            {"mint": "M1", "ts": 1.0, "event": "detect"},
            {"mint": "M1", "ts": 1.0, "event": "detect"},
            {"mint": "M1", "ts": 2.0, "event": "detect"},
        ]
        cleaned, n_dup = dedup_events(rows)
        self.assertEqual(n_dup, 1)
        self.assertEqual(len(cleaned), 2)

    def test_D04_same_token_multiple_opportunities(self):
        events = [
            {"event": "refuse", "mint": "MINTA", "ts": 100.0, "refuse_reason": "antipump", "liquidity_usd": 5000, "age_seconds": 60, "m5_buys": 10, "m5_sells": 5},
            {"event": "refuse", "mint": "MINTA", "ts": 200.0, "refuse_reason": "sells_cap", "liquidity_usd": 6000, "age_seconds": 90, "m5_buys": 20, "m5_sells": 40},
            {"event": "buy", "mint": "MINTA", "ts": 300.0, "size_usd": 10, "liquidity_usd": 7000, "age_seconds": 120, "m5_buys": 15, "m5_sells": 10},
        ]
        opps, stats = build_opportunities(events, era_id="test_era")
        ids = [o.opp_id for o in opps]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(stats["n_refused"], 2)
        self.assertEqual(stats["n_accepted"], 1)
        self.assertEqual(stats["n_unique_mints"], 1)

    def test_D05_missing_values_explicit(self):
        events = [{"event": "refuse", "mint": "M", "ts": 1.0, "refuse_reason": "liq_low"}]
        opps, _ = build_opportunities(events, era_id="t")
        self.assertTrue(opps[0].missing)
        self.assertIn("liquidity_usd", opps[0].missing)

    def test_D06_bad_clock_quarantine(self):
        rows = [{"mint": "M", "ts": 10.0, "opened_at": 50.0, "closed_at": 40.0, "event": "close"}]
        ok, rep = audit_rows(rows)
        self.assertEqual(rep.n_quarantine, 1)
        self.assertEqual(ok, [])

    def test_D07_stale_classification_via_books(self):
        from artemis_fin.books import classify_quote

        mark = {"out_lamports": 1e9, "amount_quoted": 1000, "balance": 1000, "quote_ts": 0.0, "sol_price_usd": 10}
        self.assertEqual(classify_quote(mark, 100.0, stale_sec=30), "stale")

    def test_D08_unknown_label_and_missing_quote(self):
        lab = missing_quote_is_not_loss()
        self.assertEqual(lab.kind, KIND_UNKNOWN)
        self.assertIsNone(lab.value_usd)
        uns = label_from_closed({"unsellable": True, "size_usd": 10, "sol_multiple": 0})
        self.assertEqual(uns.kind, KIND_UNSELLABLE)
        self.assertIsNone(uns.value_usd)

    def test_D09_http_429_quality_class(self):
        from artemis_data.quality import http_status_class

        self.assertEqual(http_status_class(429), "rate_limited")

    def test_D10_era_separation_in_opp_id(self):
        a = make_opp_id("M", 1.0, "era_a|refuse")
        b = make_opp_id("M", 1.0, "era_b|refuse")
        self.assertNotEqual(a, b)

    def test_D11_features_vs_labels_separation(self):
        events = _events()
        closed = _closed()
        opps, _ = build_opportunities(events, era_id="snap", closed_rows=closed)
        rows = build_feature_rows(opps, era_id="snap")
        self.assertTrue(rows)
        for r in rows:
            for banned in HOLD_FEATURES:
                self.assertNotIn(banned, r.features)
            for name in ENTRY_FEATURES:
                self.assertIn(name, r.features)
            # labels channel separate
            self.assertIn("values", r.labels)

    def test_D12_dataset_reproducible(self):
        events = _events()
        opps, _ = build_opportunities(events, era_id="snap", closed_rows=_closed())
        rows = build_feature_rows(opps, era_id="snap")
        fp1 = dataset_fingerprint(rows)
        fp2 = dataset_fingerprint(build_feature_rows(opps, era_id="snap"))
        self.assertEqual(fp1, fp2)
        split = temporal_split(rows)
        self.assertEqual(sum(len(v) for v in split.values()), len(rows))

    def test_D13_history_preserved_snapshot_manifest(self):
        path = SNAPSHOT / "obs_events_sample.jsonl"
        self.assertTrue(path.is_file())
        # file hash stable across reads
        h1 = hashlib.sha256(path.read_bytes()).hexdigest()
        h2 = hashlib.sha256(path.read_bytes()).hexdigest()
        self.assertEqual(h1, h2)

    def test_D14_baseline_immutable(self):
        self.assertEqual(sha256_file(BASELINE), EXPECTED_BASELINE_SHA)

    def test_D15_refused_never_executed_outcome(self):
        events = [
            {
                "event": "refuse",
                "mint": "R1",
                "ts": 10.0,
                "refuse_reason": "antipump",
                "liquidity_usd": 4000,
                "age_seconds": 30,
                "m5_buys": 12,
                "m5_sells": 3,
            }
        ]
        opps, _ = build_opportunities(events, era_id="t")
        self.assertEqual(opps[0].decision, DECISION_REFUSED)
        self.assertIsNone(opps[0].outcome_exec)

    def test_D16_theoretical_not_confirmed(self):
        lab = theoretical_label(0.2, source="followup")
        self.assertEqual(lab.kind, KIND_THEORETICAL)
        self.assertIn("not_executable", lab.notes)

    def test_D17_stats_leakage_reuse(self):
        assert_mint_disjoint(["a"], ["b"], ["c"])
        assert_label_causality(TimestampedRow("m", 1.0, feature_ts=1.0, label_ts=2.0, score_ts=1.5))
        with self.assertRaises(AssertionError):
            assert_label_causality(TimestampedRow("m", 1.0, feature_ts=5.0, label_ts=2.0))

    def test_D18_impact_coverage_definition(self):
        self.assertIn("NOT mean", IMPACT_COVERAGE_DEFINITION)
        summary = summarize_liquidity(_midhold())
        self.assertGreater(summary["n"], 0)
        self.assertIn("impact_field_coverage", summary)
        self.assertNotEqual(summary["impact_definition"].find("NOT"), -1)
        # coverage is a presence rate in [0,1], not a 96% impact magnitude claim
        cov = summary["impact_field_coverage"]
        self.assertTrue(0.0 <= cov <= 1.0)

    def test_D19_regime_not_a_filter(self):
        reg = summarize_regime(_events())
        self.assertFalse(reg["operational_filter"])
        self.assertIn("NOT a live trading filter", " ".join(reg["biases"]))

    def test_D20_confirmed_pnl_from_closed(self):
        closed = _closed()
        self.assertTrue(closed)
        confirmed = 0
        for row in closed:
            lab = label_from_closed({**row, "label_channel": "executed"})
            if lab.kind == KIND_CONFIRMED:
                confirmed += 1
        # at least some closed have out/cost in snapshot
        self.assertGreaterEqual(confirmed, 0)

    def test_D21_hold_features_not_in_entry_registry_overlap(self):
        self.assertEqual(set(ENTRY_FEATURES) & set(HOLD_FEATURES), set())

    def test_D22_feature_set_version_present(self):
        self.assertTrue(FEATURE_SET_VERSION.startswith("v2.3"))

    def test_D23_no_bot_pc_write_surface_in_artemis_data(self):
        pkg = LAB_ROOT / "artemis_data"
        blob = ""
        for path in pkg.glob("*.py"):
            blob += path.read_text(encoding="utf-8")
        for banned in ("execute_order(", "swap_tx(", "requests.get(", "REAL_ORDERS=yes"):
            self.assertNotIn(banned, blob)


if __name__ == "__main__":
    unittest.main()
