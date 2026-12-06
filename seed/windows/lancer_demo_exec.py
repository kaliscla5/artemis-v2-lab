"""Démo one-shot: acquire singleton puis exec main.py (pas de sous-processus).

Évite l'arbre lancer→lancer→main→main observé sous Windows / wrappers.
Même env que lancer_demo.py. PAPER only.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from windows._demo_singleton import acquire  # noqa: E402


def _apply_demo_env() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        print("Installez d'abord les dépendances dans le venv. Aucun ordre.", flush=True)
        raise SystemExit(2)
    load_dotenv(ROOT / ".env")
    os.environ["DEMO"] = "yes"
    os.environ["SIMULATION"] = "true"
    os.environ["REAL_ORDERS"] = "no"
    e = os.environ
    e.setdefault("BOT_STRATEGY", "base_real")
    e.setdefault("DEMO_START_USD", "500")
    e["DEMO_FRESH_REASON"] = "base_neuve_clean_v3_tp_stack"
    e.setdefault("DEMO_EDGE", "yes")
    e.setdefault("DEMO_PAPER_MIN_LIQ", "3000")
    e.setdefault("DEMO_P_HI", "0.39")
    e.setdefault("DEMO_STAKE_HI", "22")
    e.setdefault("DEMO_STAKE_LO", "10")
    # Combo entrée v1 (CF) : P1 + sells≤28 + LAR_MAX≤25k + buys≤85. Sortie inchangée.
    e["DEMO_ENTRY_COMBO"] = "p1_s28_larmax25k_buys85"
    e["DEMO_P_MIN"] = "0.38"
    e["DEMO_M5_SELLS_MAX"] = "28"
    e["DEMO_M5_BUYS_MAX"] = "85"
    e["DEMO_LIQ_AGE_MAX"] = "25000"
    # Floor P3 retiré du force (hors combo final).
    e["DEMO_M5_SELLS_MIN"] = ""
    e["DEMO_SELLS_RATIO_MIN"] = ""
    e.setdefault("DEMO_SKIP_NO_PAPER_P", "yes")
    e.setdefault("DEMO_LIQ_AGE_MIN", "4000")
    e.setdefault("DEMO_EXPECTANCY_FLOOR", "0.5")
    e.setdefault("DEMO_JUPITER_MIDHOLD_LOG", "yes")
    e.setdefault("DEMO_JUPITER_MIDHOLD_EXIT", "yes")
    e.setdefault("DEMO_MIDHOLD_DUST_SOL_M", "0.05")
    e.setdefault("DEMO_MIDHOLD_MIN_SELLABLE_FRAC", "0.05")
    e.setdefault("DEMO_KILL_SWITCH", "yes")
    # Force (pas setdefault): shells Cursor héritent parfois KILL_DAILY=80 → freeze.
    e["DEMO_KILL_DAILY_LOSS_USD"] = "120"
    e["DEMO_KILL_SESSION_DD_USD"] = "120"
    e["DEMO_KILL_LOSS_STREAK"] = "6"
    e.setdefault("DEMO_BAG_NO_ML_P", "no")
    e.setdefault("DEMO_BAG_NO_ML_P_MAX", "2")
    e.setdefault("DEMO_BAG_NO_ML_P_REPLACE", "yes")
    e.setdefault("DEMO_BAG_NO_ML_P_MIN_CLOSED", "10")
    # Densifier fills flat (pas re-grille entrée) : cycle 5s à vide ; 1s si bag ouvert/hot.
    e["SIMULATION_CYCLE_SLEEP"] = "5"
    e["DEMO_CYCLE_SLEEP_OPEN"] = "1"
    e["DEMO_CYCLE_SLEEP_HOT"] = "1"
    e.setdefault("DEMO_SCAN_FORCE_PAGE1", "yes")
    e["DEMO_STAKE_WARMUP"] = "yes"
    e.setdefault("DEMO_STAKE_WARMUP_MIN_CLOSED", "10")
    e["DEMO_STAKE_WARMUP_MEAN_FLOOR"] = "1.0"
    # Cap CD Gecko: 12 tronquait backoff 429 → hammer. 45 = settle OK.
    e["DEMO_GECKO_COOLDOWN_MAX_SEC"] = "45"
    # Pause salvage followups : le worker 429-refreshait le CD (~45s collé) → 0 scan.
    # Ops densité fills combo ; pas re-grille entrée. Remettre yes après sample.
    e["DEMO_OBS_FOLLOWUPS"] = "no"
    # CATE live: peak 1.36 puis giveback — arm 1.40 n'avait jamais déclenché.
    e["DEMO_TRAIL_ARM"] = "1.30"
    e["DEMO_TRAIL_DROP"] = "0.22"
    e["DEMO_TRAIL_TIGHT_PEAK"] = "2.0"
    e["DEMO_TRAIL_DROP_HOT"] = "0.12"
    # 3 bursts/cycle + sleep 1 → quasi 0 HTTP 200 (JENSEN hot). 1 = protect sans famine scan.
    e["DEMO_EXIT_TURBO_BURSTS"] = "1"
    # FOMO peak 3.06 → stop 0.09: lock full exit at x2 (ops, pas VALIDATED).
    e["DEMO_TAKE_PROFIT"] = "2.0"


def main() -> None:
    acquire("demo_singleton")
    _apply_demo_env()
    start = (os.environ.get("DEMO_START_USD") or "500").strip() or "500"
    combo = (os.environ.get("DEMO_ENTRY_COMBO") or "").strip() or "default"
    print(
        f"Mode démo (exec). Départ {start} USD. Entrée combo={combo}. "
        "PAPER. Sortie inchangée. Aucun SOL envoyé.",
        flush=True,
    )
    os.chdir(ROOT)
    # In-process (Windows-safe) — un seul PID, pas de sous-arbre.
    import main as bot_main

    raise SystemExit(bot_main.main())


if __name__ == "__main__":
    main()
