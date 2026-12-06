"""ARTEMIS V2.4 predictive tests. Fixtures / LAB corpus. Firewall on. No train."""

from __future__ import annotations

import json
import socket
import unittest
from pathlib import Path

from artemis_exec.firewall import BASELINE, EXPECTED_BASELINE_SHA, install, sha256_file
from artemis_fin.guard import BOT_PC_ROOT, LAB_ROOT, LabWriteForbidden, assert_lab_write
from artemis_predict.availability import build_availability_report
from artemis_predict.enr import estimate_enr
from artemis_predict.labels_p1 import (
    LABEL_EXTREME_LOSS,
    LABEL_UNKNOWN,
    label_extreme_loss,
    label_no_exit_route,
    label_rug_confirmed,
    summarize_p1_closed,
)
from artemis_predict.model_registry import default_registry, write_registry  # noqa: F401
from artemis_predict.regime_dash import build_regime_dashboard
from artemis_predict.shadow import shadow_predict_row
from artemis_predict.validate_harness import (
    ValidationError,
    assert_claim_allowed,
    chronological_groups,
    cluster_bootstrap_mean,
    compare_abcd,
    holm_correction,
    leak_status,
    temporal_mint_split,
    walk_forward_windows,
    SplitSpec,
    assert_feature_label_order,
)

SNAPSHOT = LAB_ROOT / "fixtures" / "data" / "snapshot"
CORPUS = LAB_ROOT / "fixtures" / "data" / "full_20261125"


def _block_network() -> None:
    def _denied(*_a, **_k):
        raise AssertionError("network forbidden in V2.4 lab tests")

    socket.socket = _denied  # type: ignore[misc,assignment]


def _closed_snap() -> list[dict]:
    return list(
        json.loads((SNAPSHOT / "demo_closed_snapshot.json").read_text(encoding="utf-8")).get("closed")
        or []
    )


def _mid_snap() -> list[dict]:
    rows = []
    for line in (SNAPSHOT / "jupiter_midhold_sample.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _events_snap() -> list[dict]:
    rows = []
    for line in (SNAPSHOT / "obs_events_sample.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


class TestPredictV24(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _block_network()
        install()

    def test_P01_baseline_unchanged(self):
        self.assertEqual(sha256_file(BASELINE), EXPECTED_BASELINE_SHA)

    def test_P02_no_write_bot_pc(self):
        with self.assertRaises(LabWriteForbidden):
            assert_lab_write(BOT_PC_ROOT / "logs" / "demo_state.json")

    def test_P03_package_no_secrets_strings(self):
        blob = ""
        pkg = LAB_ROOT / "artemis_predict"
        for path in pkg.glob("*.py"):
            blob += path.read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE" + "_KEY", blob)
        self.assertNotIn("XAI_" + "API_KEY", blob)
        self.assertNotIn("execute_order(", blob)

    def test_P04_training_flag_false(self):
        import artemis_predict as ap

        self.assertFalse(ap.TRAINING_ENABLED)
        self.assertEqual(ap.REAL_ORDERS, "no")

    def test_P05_extreme_loss_unknown_without_fill(self):
        lab = label_extreme_loss({"mint": "M", "size_usd": 10})
        self.assertEqual(lab.kind, LABEL_UNKNOWN)
        self.assertEqual(lab.value, -1)

    def test_P06_extreme_loss_on_dust_fill(self):
        row = {
            "mint": "M",
            "size_usd": 10.0,
            "out_lamports": 1,
            "cost_lamports": 100_000_000,
        }
        lab = label_extreme_loss(row)
        self.assertEqual(lab.kind, LABEL_EXTREME_LOSS)
        self.assertEqual(lab.value, 1)

    def test_P07_rug_never_invented(self):
        lab = label_rug_confirmed({"mint": "M"})
        self.assertEqual(lab.value, -1)

    def test_P08_no_exit_from_reason(self):
        lab = label_no_exit_route({"mint": "M", "reason": "missing_route"})
        self.assertEqual(lab.value, 1)

    def test_P09_enr_no_claim(self):
        est = estimate_enr(_closed_snap())
        self.assertFalse(est.claim_allowed)
        self.assertGreaterEqual(est.n, 1)

    def test_P10_p1_summarize_mints(self):
        s = summarize_p1_closed(_closed_snap())
        self.assertIn("n_mints", s)
        self.assertLessEqual(s["n_mints"], s["n_rows"])

    def test_P11_regime_not_filter(self):
        dash = build_regime_dashboard(_events_snap()[:200])
        self.assertFalse(dash["is_trading_filter"])
        self.assertFalse(dash["opportunity_quality"]["operational_filter"])

    def test_P12_leak_null_tag(self):
        self.assertEqual(leak_status(None), "LEAK_UNCHECKED")

    def test_P13_claim_blocked_without_embargo(self):
        with self.assertRaises(ValidationError):
            assert_claim_allowed(embargo_hours=None, holdout_independent=True)

    def test_P14_claim_blocked_y_windows(self):
        with self.assertRaises(ValidationError):
            assert_claim_allowed(embargo_hours=6.0, holdout_independent=False)

    def test_P15_mint_disjoint_split(self):
        rows = chronological_groups(
            [
                {"mint": "A", "closed_at": 1.0},
                {"mint": "B", "closed_at": 10.0},
                {"mint": "C", "closed_at": 20.0},
            ],
            ts_key="closed_at",
        )
        parts = temporal_mint_split(
            rows, SplitSpec(train_end_ts=5.0, val_end_ts=15.0, embargo_hours=0.0)
        )
        self.assertTrue(parts["train"])
        self.assertTrue(parts["val"] or parts["test"])

    def test_P16_cluster_bootstrap_uses_mints(self):
        out = cluster_bootstrap_mean({"m1": [1.0, 1.0], "m2": [0.0]}, n_boot=20, seed=1)
        self.assertEqual(out["n_mints"], 2.0)
        self.assertIsNotNone(out["mean"])

    def test_P17_abcd_no_auto_claim(self):
        r = compare_abcd(1.0, 1.0, 1.0, 2.0)
        self.assertTrue(r["all_three"])
        self.assertFalse(r["edge_claim"])

    def test_P18_holm(self):
        flags = holm_correction([0.001, 0.04, 0.5], alpha=0.05)
        self.assertTrue(flags[0])

    def test_P19_feature_label_order(self):
        assert_feature_label_order(100.0, 200.0)
        with self.assertRaises(AssertionError):
            assert_feature_label_order(300.0, 200.0)

    def test_P20_walk_forward(self):
        specs = walk_forward_windows(0.0, 100.0, n_folds=2, embargo_hours=None)
        self.assertEqual(len(specs), 2)

    def test_P21_shadow_untrained(self):
        pred = shadow_predict_row({"mint": "M", "reason": "ok"}, channel="midhold")
        self.assertFalse(pred["trained"])
        self.assertFalse(pred["promotion"])

    def test_P22_registry_zero_trained(self):
        cards = default_registry()
        self.assertEqual(sum(1 for c in cards if c.trained), 0)
        payload = write_registry(LAB_ROOT / "reports" / "_test_model_registry.json")
        self.assertEqual(payload["n_trained"], 0)

    def test_P23_availability_snapshot_closed_has_p(self):
        # snapshot dir lacks full obs; closed extract path may be corpus — use snap closed via custom
        # Build mini report from midhold+closed snap files by temporary structure not required:
        closed = _closed_snap()
        with_p = sum(
            1
            for r in closed
            if isinstance(r.get("demo_edge"), dict) and r["demo_edge"].get("p") is not None
        )
        self.assertGreater(with_p, 0)

    def test_P24_corpus_manifest_if_present(self):
        man = CORPUS / "MANIFEST.json"
        if not man.is_file():
            self.skipTest("corpus not copied yet")
        payload = json.loads(man.read_text(encoding="utf-8"))
        self.assertTrue(payload.get("ok"))
        names = {f["name"] for f in payload.get("files") or []}
        self.assertIn("obs_events.jsonl", names)
        self.assertIn("jupiter_midhold_marks.jsonl", names)
        for f in payload["files"]:
            if f.get("src_sha256"):
                self.assertEqual(f["src_sha256"], f["sha256"])
            self.assertFalse(f.get("samefile", False))

    def test_P25_availability_full_diagnoses(self):
        if not CORPUS.is_dir():
            self.skipTest("corpus not copied yet")
        rep = build_availability_report(CORPUS)
        self.assertTrue(rep["diagnoses"]["paper_p_absent_on_events"])
        self.assertTrue(rep["diagnoses"]["m1_volume_usd_null"])
        self.assertGreater(rep["obs_events"]["n_rows"], 1000)
        self.assertGreater(rep["midhold"]["n_mints"], 1)
        # midhold rows >> mints
        self.assertGreater(rep["midhold"]["n_rows"], rep["midhold"]["n_mints"] * 10)

    def test_P26_collapse_zero_is_collapse(self):
        from artemis_data.collapse_labels import is_collapse_sol_m

        self.assertTrue(is_collapse_sol_m(0.0))
        self.assertTrue(is_collapse_sol_m(0.05))
        self.assertFalse(is_collapse_sol_m(0.0500001))
        self.assertFalse(is_collapse_sol_m(None))

    def test_P27_collapse_gap_vs_slide(self):
        from artemis_data.collapse_labels import (
            LABEL_COLLAPSE_AT_ENTRY,
            LABEL_COLLAPSE_GAP,
            LABEL_COLLAPSE_SLIDE,
            LABEL_NOT_COLLAPSE,
            classify_collapse,
        )

        base = {
            "mint": "M",
            "opened_at": 1000.0,
            "closed_at": 1100.0,
            "sol_multiple": 0.0,
        }
        gap_ticks = [
            {"ts": 1010.0, "marks": {"1": {"sol_m": 1.2, "ok": True}}},
            {"ts": 1012.0, "marks": {"1": {"sol_m": 0.0, "ok": True}}},
        ]
        lab = classify_collapse(base, gap_ticks)
        self.assertEqual(lab.kind, LABEL_COLLAPSE_GAP)

        slide_ticks = [
            {"ts": 1010.0, "marks": {"1": {"sol_m": 1.2, "ok": True}}},
            {"ts": 1011.0, "marks": {"1": {"sol_m": 0.40, "ok": True}}},
            {"ts": 1012.0, "marks": {"1": {"sol_m": 0.0, "ok": True}}},
        ]
        lab2 = classify_collapse(base, slide_ticks)
        self.assertEqual(lab2.kind, LABEL_COLLAPSE_SLIDE)

        at_entry = [
            {"ts": 1001.0, "marks": {"1": {"sol_m": 0.01, "ok": True}}},
        ]
        lab3 = classify_collapse(base, at_entry)
        self.assertEqual(lab3.kind, LABEL_COLLAPSE_AT_ENTRY)

        ok = dict(base, sol_multiple=1.2)
        self.assertEqual(classify_collapse(ok, gap_ticks).kind, LABEL_NOT_COLLAPSE)

    def test_P28_c_rule_enr_rejected_in_registry(self):
        cards = {c.model_id: c for c in default_registry()}
        self.assertEqual(cards["C-RULE-ENR"].status, "REJECTED")
        self.assertTrue(any("outcome" in n.lower() or "lit l" in n.lower() for n in cards["C-RULE-ENR"].notes))

    def test_P29_collapse_does_not_mutate_source(self):
        from artemis_data.collapse_labels import classify_collapse

        row = {
            "mint": "M",
            "opened_at": 1.0,
            "closed_at": 10.0,
            "sol_multiple": 0.0,
            "reason": "stop",
        }
        before = json.dumps(row, sort_keys=True)
        classify_collapse(row, [])
        self.assertEqual(json.dumps(row, sort_keys=True), before)


if __name__ == "__main__":
    unittest.main()
