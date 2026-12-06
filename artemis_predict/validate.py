"""ARTEMIS V2.4 validate — run tickets T1–T8 offline. No train. No PAPER write."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from artemis_exec.firewall import install, uninstall, write_probe_report
from artemis_fin.guard import LAB_ROOT
from artemis_predict.availability import build_availability_report
from artemis_predict.corpus_copy import default_dest_dir, run_corpus_copy
from artemis_predict.enr import enr_components_template, estimate_enr
from artemis_predict.labels_p1 import summarize_p1_closed, summarize_p1_midhold
from artemis_predict.model_registry import write_registry
from artemis_predict.regime_dash import build_regime_dashboard, write_regime_dashboard
from artemis_predict.shadow import run_shadow_batch
from artemis_predict.validate_harness import (
    chronological_groups,
    cluster_bootstrap_mean,
    compare_abcd,
    leak_status,
    walk_forward_windows,
)


def _load_jsonl(path: Path, *, limit: int | None = None) -> list[dict]:
    rows: list[dict] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(row, dict):
                rows.append(row)
                if limit is not None and len(rows) >= limit:
                    break
    return rows


def main() -> int:
    install()
    try:
        probe = write_probe_report(LAB_ROOT / "reports" / "iso01_probe_v24.txt")
    finally:
        uninstall()
    if not probe.get("ok"):
        print("ISO-01 probe FAILED", probe)
        return 2

    # T1 — may already exist; re-run is idempotent overwrite
    stamp = "20261125"
    dest = default_dest_dir(stamp)
    if not (dest / "MANIFEST.json").is_file():
        print("T1 corpus copy…")
        man = run_corpus_copy(stamp=stamp, probe=True)
    else:
        print("T1 corpus already present — reuse")
        man = json.loads((dest / "MANIFEST.json").read_text(encoding="utf-8"))
    if not man.get("ok"):
        print("T1 FAILED", man.get("missing"), man.get("sha_mismatches"))
        return 3

    # T2 availability
    avail = build_availability_report(dest)
    (LAB_ROOT / "reports" / "v24_feature_availability.json").write_text(
        json.dumps(avail, indent=2), encoding="utf-8"
    )

    # Load slices for P1/P2/P3
    closed_path = dest / "demo_closed_full.json"
    closed = list(json.loads(closed_path.read_text(encoding="utf-8")).get("closed") or [])
    mid_rows = _load_jsonl(dest / "jupiter_midhold_marks.jsonl", limit=5000)
    # regime: stratified sample of events for speed in validate; full avail already scanned
    obs_sample = _load_jsonl(dest / "obs_events.jsonl", limit=8000)

    p1_closed = summarize_p1_closed(closed)
    p1_mid = summarize_p1_midhold(mid_rows)
    (LAB_ROOT / "reports" / "v24_p1_labels.json").write_text(
        json.dumps({"closed": p1_closed, "midhold_sample": p1_mid}, indent=2),
        encoding="utf-8",
    )

    enr = estimate_enr(closed).to_dict()
    enr["components"] = enr_components_template()
    (LAB_ROOT / "reports" / "v24_enr.json").write_text(json.dumps(enr, indent=2), encoding="utf-8")

    dash = build_regime_dashboard(obs_sample)
    write_regime_dashboard(LAB_ROOT / "reports" / "v24_regime_dashboard.json", dash)

    # T6 harness smoke
    refs = chronological_groups(closed, ts_key="closed_at")
    tss = [r.ts for r in refs]
    wf = []
    if len(tss) >= 2:
        specs = walk_forward_windows(min(tss), max(tss), n_folds=2, embargo_hours=None)
        wf = [
            {
                "train_end": s.train_end_ts,
                "val_end": s.val_end_ts,
                "leak": leak_status(s.embargo_hours),
            }
            for s in specs
        ]
    by_mint: dict[str, list[float]] = {}
    for row in closed:
        mint = str(row.get("mint") or "")
        sm = row.get("sol_multiple")
        if mint and sm is not None:
            try:
                by_mint.setdefault(mint, []).append(float(sm))
            except (TypeError, ValueError):
                pass
    boot = cluster_bootstrap_mean(by_mint, n_boot=100, seed=24)
    abcd = compare_abcd(0.0, 0.0, 0.0, -1.0)  # D not better — structural
    (LAB_ROOT / "reports" / "v24_validation_smoke.json").write_text(
        json.dumps(
            {
                "walk_forward": wf,
                "cluster_bootstrap_sol_m": boot,
                "abcd_smoke": abcd,
                "embargo_null_tag": leak_status(None),
                "y_windows_used": True,
                "holdout_independent": False,
                "edge_claim": False,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # T7 shadow stubs
    sh_mid = run_shadow_batch(mid_rows, channel="midhold", limit=30)
    sh_cl = run_shadow_batch(closed, channel="closed", limit=30)

    # T8 registry
    reg = write_registry()

    summary = {
        "ok": True,
        "REAL_ORDERS": "no",
        "ISO_02": "unresolved",
        "probe_ok": True,
        "baseline_sha": probe.get("baseline_sha_after"),
        "corpus_dir": str(dest),
        "availability": {
            "obs_n": avail.get("obs_events", {}).get("n_rows"),
            "mid_n": avail.get("midhold", {}).get("n_rows"),
            "mid_mints": avail.get("midhold", {}).get("n_mints"),
            "closed_n": avail.get("closed", {}).get("n_closed"),
            "paper_p_absent_on_events": avail.get("diagnoses", {}).get("paper_p_absent_on_events"),
            "m1_null": avail.get("diagnoses", {}).get("m1_volume_usd_null"),
        },
        "p1": {"closed": p1_closed, "midhold_sample": p1_mid},
        "enr_n": enr.get("n"),
        "enr_claim_allowed": enr.get("claim_allowed"),
        "shadow": {"midhold": sh_mid, "closed": sh_cl},
        "registry_n": len(reg.get("models") or []),
        "registry_trained": reg.get("n_trained"),
        "training": False,
        "phase9": "forbidden",
    }
    out = LAB_ROOT / "reports" / "v24_validate.json"
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
