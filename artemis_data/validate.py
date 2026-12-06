"""Run ISO-01 probe, V2.1+V2.2+V2.3 tests, build data artefacts. Lab only."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import unittest
from io import StringIO
from pathlib import Path

LAB = Path(r"E:\artémis\artemis-v2-lab")
BOT = Path(r"E:\artémis\bot-pc")
REPORTS = LAB / "reports"
SNAPSHOT = LAB / "fixtures" / "data" / "snapshot"
BASELINE = BOT / "logs" / "audit" / "BASELINE_ACTIVE_20261123T230611Z-0cbf688_hashes.json"
EXPECTED = "a66e94a747be104f99bc57a45899a3af2511ad5e92b7f0f469b5e1fd86ff33d1"
LOCK = BOT / "logs" / "demo_singleton.pid"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pid_alive(pid: int) -> bool:
    import ctypes

    handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return False
    ctypes.windll.kernel32.CloseHandle(handle)
    return True


def _build_artefacts() -> dict:
    from artemis_data.feature_store import build_feature_rows, temporal_split, write_feature_store
    from artemis_data.inventory import write_inventory
    from artemis_data.liquidity import summarize_liquidity
    from artemis_data.memory import build_opportunities, write_opportunities
    from artemis_data.readiness import write_readiness
    from artemis_data.regime import summarize_regime
    from artemis_data.registry import write_registry

    inv = write_inventory(REPORTS / "data_inventory.json")
    write_registry(REPORTS / "feature_registry.json")

    events = []
    for line in (SNAPSHOT / "obs_events_sample.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(json.loads(line))
    closed = json.loads((SNAPSHOT / "demo_closed_snapshot.json").read_text(encoding="utf-8")).get("closed") or []
    mid = []
    for line in (SNAPSHOT / "jupiter_midhold_sample.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            mid.append(json.loads(line))

    era = "lab_snapshot_v23"
    opps, mem_stats = build_opportunities(events, era_id=era, closed_rows=closed)
    write_opportunities(REPORTS / "opportunity_memory.jsonl", opps)
    (REPORTS / "opportunity_memory_stats.json").write_text(json.dumps(mem_stats, indent=2), encoding="utf-8")

    rows = build_feature_rows(opps, era_id=era)
    split = temporal_split(rows)
    fs_meta = write_feature_store(REPORTS / "feature_store.jsonl", rows, split)

    liq = summarize_liquidity(mid)
    (REPORTS / "liquidity_summary.json").write_text(json.dumps(liq, indent=2), encoding="utf-8")
    regime = summarize_regime(events)
    # trim series for report size
    regime_out = {k: regime[k] for k in regime if k != "series"}
    regime_out["series_head"] = (regime.get("series") or [])[:12]
    (REPORTS / "regime_summary.json").write_text(json.dumps(regime_out, indent=2), encoding="utf-8")

    ready = write_readiness(REPORTS / "v24_predictive_readiness.json")
    return {
        "inventory_sources": len(inv.get("sources") or []),
        "memory": mem_stats,
        "feature_store": fs_meta,
        "liquidity_coverage": liq.get("impact_field_coverage"),
        "readiness_capabilities": list((ready.get("capabilities") or {}).keys()),
    }


def main() -> int:
    os.chdir(LAB)
    if str(LAB) not in sys.path:
        sys.path.insert(0, str(LAB))
    REPORTS.mkdir(parents=True, exist_ok=True)
    sha_before = _sha(BASELINE)

    from artemis_exec.firewall import write_probe_report

    probe = write_probe_report(REPORTS / "iso01_probe.txt")
    if not probe["ok"]:
        (REPORTS / "v23_STOP.txt").write_text(
            "STOP: ISO-01 could not prove BASELINE writes are blocked.\n"
            + json.dumps(probe, indent=2)
            + "\n",
            encoding="utf-8",
        )
        print("STOP ISO-01", probe)
        return 2

    loader = unittest.TestLoader()
    names = [
        "tests.test_fin_books",
        "tests.test_lab_isolation",
        "tests.test_exec_v22",
        "tests.test_data_v23",
    ]
    suite = loader.loadTestsFromNames(names)
    buf = StringIO()
    res = unittest.TextTestRunner(stream=buf, verbosity=2).run(suite)
    (REPORTS / "v23_unittest.txt").write_text(buf.getvalue(), encoding="utf-8")
    # also refresh unittest.txt with V2.1 portion note
    (REPORTS / "unittest.txt").write_text(
        "See v23_unittest.txt for full V2.1+V2.2+V2.3 run.\n" + buf.getvalue()[-2000:],
        encoding="utf-8",
    )
    if not res.wasSuccessful():
        print("STOP: tests failed")
        print(buf.getvalue()[-4000:])
        return 4

    arts = _build_artefacts()
    sha_after = _sha(BASELINE)
    pid = int(LOCK.read_text(encoding="utf-8").strip().split()[0])
    alive = _pid_alive(pid)
    extra = {
        "baseline_sha_before": sha_before,
        "baseline_sha_after": sha_after,
        "baseline_unchanged": sha_before == sha_after == EXPECTED,
        "paper_pid": pid,
        "paper_alive": alive,
        "tests_run": res.testsRun,
        "tests_ok": res.wasSuccessful(),
        "iso01_ok": probe["ok"],
        "iso02_resolved": False,
        "REAL_ORDERS": "no",
        "phase9": "forbidden",
        "wired_to_baseline": False,
        "artefacts": arts,
    }
    (REPORTS / "v23_post.txt").write_text(json.dumps(extra, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(extra, indent=2))
    print(buf.getvalue().splitlines()[-6:])
    if sha_after != EXPECTED or not alive:
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
