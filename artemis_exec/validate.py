"""Run ISO-01 probe, then V2.1+V2.2 tests, then offline A/B benches. Lab only."""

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


def main() -> int:
    os.chdir(LAB)
    if str(LAB) not in sys.path:
        sys.path.insert(0, str(LAB))
    REPORTS.mkdir(parents=True, exist_ok=True)
    sha_before = _sha(BASELINE)

    from artemis_exec.firewall import write_probe_report

    probe = write_probe_report(REPORTS / "iso01_probe.txt")
    if not probe["ok"]:
        (REPORTS / "v22_STOP.txt").write_text(
            "STOP: ISO-01 could not prove BASELINE writes are blocked.\n"
            + json.dumps(probe, indent=2)
            + "\n",
            encoding="utf-8",
        )
        print("STOP ISO-01", probe)
        return 2

    loader = unittest.TestLoader()
    v21 = loader.loadTestsFromNames(["tests.test_fin_books", "tests.test_lab_isolation"])
    buf21 = StringIO()
    res21 = unittest.TextTestRunner(stream=buf21, verbosity=2).run(v21)
    (REPORTS / "unittest.txt").write_text(buf21.getvalue(), encoding="utf-8")
    if not res21.wasSuccessful():
        print("STOP: V2.1 tests failed")
        print(buf21.getvalue())
        return 3

    v22 = loader.loadTestsFromName("tests.test_exec_v22")
    buf22 = StringIO()
    res22 = unittest.TextTestRunner(stream=buf22, verbosity=2).run(v22)
    (REPORTS / "v22_unittest.txt").write_text(buf22.getvalue(), encoding="utf-8")
    if not res22.wasSuccessful():
        print("STOP: V2.2 tests failed")
        print(buf22.getvalue())
        return 4

    from artemis_exec.replay import compare_ab, load_tape

    summary = []
    for name in (
        "tape_cliff",
        "tape_429_then_rug",
        "tape_scan_starve",
        "tape_budget_10",
        "tape_trail_hot",
    ):
        tape = load_tape(LAB / "fixtures" / "exec" / f"{name}.json")
        cmp = compare_ab(tape)
        (REPORTS / f"bench_{name}.json").write_text(
            json.dumps(cmp, indent=2),
            encoding="utf-8",
        )
        summary.append(
            {
                "tape": name,
                "A_quotes": cmp["quotes_spent_A"],
                "B_quotes": cmp["quotes_spent_B"],
                "A_recovered": cmp["recovered_errors_A"],
                "B_recovered": cmp["recovered_errors_B"],
                "A_stale": cmp["stale_A"],
                "B_stale": cmp["stale_B"],
                "A_missed": cmp["A"].get("missed_exit_hyp"),
                "B_missed": cmp["B"].get("missed_exit_hyp"),
                "A_pnl": cmp["A"].get("pnl_sim_net"),
                "B_pnl": cmp["B"].get("pnl_sim_net"),
                "A_mark_lat": cmp["A"].get("mark_latency_mean"),
                "B_mark_lat": cmp["B"].get("mark_latency_mean"),
                "A_exit_lat": cmp["A"].get("exit_latency_ticks"),
                "B_exit_lat": cmp["B"].get("exit_latency_ticks"),
                "starved_B": cmp["starved_B"],
            }
        )
    (REPORTS / "bench_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    sha_after = _sha(BASELINE)
    pid_text = LOCK.read_text(encoding="utf-8").strip().split()[0]
    pid = int(pid_text)
    alive = _pid_alive(pid)
    extra = [
        f"baseline_sha_before={sha_before}",
        f"baseline_sha_after={sha_after}",
        f"baseline_unchanged={sha_before == sha_after == EXPECTED}",
        f"paper_pid={pid}",
        f"paper_alive={alive}",
        f"v21_tests={res21.testsRun}",
        f"v21_ok={res21.wasSuccessful()}",
        f"v22_tests={res22.testsRun}",
        f"v22_ok={res22.wasSuccessful()}",
        "REAL_ORDERS=no",
        "phase9=forbidden",
        "wired_to_baseline=no",
    ]
    (REPORTS / "v22_post.txt").write_text("\n".join(extra) + "\n", encoding="utf-8")
    print("\n".join(extra))
    print(buf21.getvalue().splitlines()[-3:])
    print(buf22.getvalue().splitlines()[-5:])
    if sha_after != EXPECTED or not alive:
        return 5
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
