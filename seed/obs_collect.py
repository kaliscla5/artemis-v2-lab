"""Observation-only memecoin data collection (DEMO).

Does not gate buys/sells, change stakes, caps, or strategy. Append-only logs
plus a small follow-up queue for refused mints (GeckoTerminal), with cache,
rate limit, and 429 backoff. Safe to call from the trading cycle: disk append
is sync and cheap; HTTP follow-ups run on a background thread.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

import requests

from memecoin_ai.grace_burst_conditional_draft import effective_grace_burst_fetch
from sim_rules import opportunity_score

ROOT = Path(__file__).resolve().parent
EVENTS_PATH = ROOT / "logs" / "obs_events.jsonl"
FOLLOW_PATH = ROOT / "logs" / "obs_followups.json"
SUMMARY_PATH = ROOT / "logs" / "obs_summary.json"

GECKO_POOL = "https://api.geckoterminal.com/api/v2/networks/solana/pools/{address}"
# Label horizons 1m/5m/15m/30m + path marks 2m/3m (MTM soft-stop/TP paper).
# Path 120/180: obs only, NOT in AIConfig.horizons_sec → ignored by train/labels.
FOLLOW_OFFSETS_SEC = (60, 120, 180, 300, 900, 1800)
PATH_OFFSETS = frozenset({120, 180})
# Claim order under scarce RPM. 2026-11-20: 1m exacts abondants (562, shortfall0);
# paper_edge / IA pro cible 5m → prioriser 300. Path mid-priority (évictable).
FOLLOW_PRIORITY = (300, 60, 120, 180, 900, 1800)
# Capacity: protect 5m/15m — never silently drop; count every refusal/eviction.
# Path marks intentionally unprotected (drop first under RPM/soft pressure).
PROTECTED_OFFSETS = frozenset({300, 900})
# Collection Optimization V1 — 30m reserve (can displace over-quota shorts).
COLLECTION_OPT_VERSION = "collection_opt_v1"
# Patch tag for live metrics (verify running process picked up code).
COLLECTION_OPT_PATCH = "v1_path_pause_min_keep"
# When many in-grace jobs wait after a 429, claim up to N (still abort HTTP after
# first 429; in-grace defer is 3s). Evidence post-reboot: 10×15m grace rem~150s
# while single-flight+settle≈45s clears ~3 → rest past_grace; w1h 15m stayed 0.
GRACE_BURST_MIN = 5
GRACE_BURST_FETCH = 3
# Conditional salvage burst (5 when pressure≥2). OFF: calling label_salvage_pressure
# from _claim_fetch_budget under `_lock` deadlocks (non-reentrant Lock). Keep OFF.
GRACE_BURST_CONDITIONAL = False
# Under 429-starved salvage, claim grace jobs up to N sec before due_ts so HTTP
# starts before the jitter stampede. v1 @25s cut p50 152→74s but w1h past_grace
# still ~3× on_time (burst=3 + cluster at T); +20s spreads claims over 4 more ticks.
GRACE_PRECLAIM_SEC = 45.0
# Evidence live ~00:27: 5×15m grace rem 20–33s while short-settle floor=20s →
# after one 429 abort+cd, zero retries before past_grace. Compress settle when
# shortest remaining grace is below this threshold.
DYING_GRACE_SETTLE_REM_SEC = 45.0
DYING_GRACE_SETTLE_FLOOR_SEC = 8.0
# Evidence post dying-settle ~00:36: 12 exact vs 56 past_grace_drain /15m while
# grace_due~18 and ok≪429 — new admits grow a pile we cannot fetch on time.
# Align with label_salvage_pressure hard yield (grace≥8 + lowband starved):
# at 12 we still admitted while scan already skipped (00:40 grace=12, pause=0).
PAUSE_ADMIT_GRACE_MIN = 8
MAX_TRIM_OVER_QUOTA_PER_TICK = 12
# Trim futures over soft for 15m only — 30m lead time is long; proactive trim
# was abandoning_queue_capacity (~24/15m) while 30m exact gap stayed largest.
TRIM_SOFT_OFFSETS = (900,)
# Past-grace jobs skipped by grace-only fetch still occupy soft seats until stale.
MAX_PAST_GRACE_FINALIZE_PER_TICK = 24
# After a 429, claim at most 1 job/tick until a clean OK (not merely 30s).
# Evidence: settle 45s > old 30s timer → post-settle budget=6; first 429 deferred
# the rest (9.3m Δok=1 Δ429=11; 15m grace 7 / 6 deferred_after_429, rem~22).
POST_429_SINGLE_FLIGHT_SEC = 30.0  # legacy floor; until-OK is the real gate
RESERVED_OFFSETS = frozenset({1800})
# Soft quotas sum to MAX_PENDING; MIN_KEEP prevents horizon wipe under eviction.
# Path 120/180: small seats stolen mostly from 30m/15m (not from protected 5m).
# Net +2 marks/mint intra-5m without raising MAX_PENDING / RPM ceiling.
HORIZON_SOFT_QUOTA = {60: 28, 120: 10, 180: 10, 300: 68, 900: 46, 1800: 38}
HORIZON_MIN_KEEP = {60: 8, 120: 2, 180: 2, 300: 35, 900: 22, 1800: 20}
# Paper entry_ok floor (pro_entry_filters.MIN_LIQ) — prefer these 5m seats under RPM scarcity.
# Evidence 2026-11-20: 22 hi-liq/2h → 5 entry_ok ; 5× past_grace + 4× no_followup on hi-liq.
PAPER_ENTRY_LIQ_USD = 5_500.0
MAX_PENDING = 200  # unchanged in V1 — raise only after metrics improve
MAX_REQ_PER_MIN = 20  # absolute ceiling (never exceed)
MAX_FETCH_PER_TICK = 6  # raised; still gated by sliding 60s window
TICK_INTERVAL_SEC = 5.0
MAX_FOLLOW_ATTEMPTS = 10
CACHE_TTL_SEC = 45
HTTP_TIMEOUT = 12
# Stale rule: lateness past target_ts beyond max(2*offset, STALE_FLOOR_SEC)
# → excluded from active fetch and finalized as abandoned_stale (no HTTP).
STALE_FLOOR_SEC = 1800.0
MAX_STALE_FINALIZE_PER_TICK = 40  # drain short-horizon poison backlog faster
# Follow-up jobs with schema < 2 lack detect-based base_ts guarantees.
FOLLOW_SCHEMA_VERSION = 2
# Sampling (documented / measurable / reversible). OFF: 1m is TRAIN_GO bottleneck
# (ETA~19h; 594+ refuse skips) while detect-only left open_1m≈0–2. Reversible.
SAMPLE_REFUSE_SKIP_1M = False
SAMPLE_CONFIG = {
    "version": COLLECTION_OPT_VERSION,
    "refuse_skip_offsets": [60] if SAMPLE_REFUSE_SKIP_1M else [],
    "reason": "1m_train_go_bottleneck_include_refuse_path",
    "reversible": True,
    "detect_horizons": list(FOLLOW_OFFSETS_SEC),
}
OPT_METRICS_PATH = ROOT / "logs" / "ai_collection_opt_metrics_latest.json"
_ENABLED = False

_lock = threading.Lock()
_http_lock = threading.Lock()
_stop = threading.Event()
_thread: threading.Thread | None = None
_cache: OrderedDict[str, tuple[float, dict | None]] = OrderedDict()
_req_times: list[float] = []
_cooldown_until = 0.0
_session = requests.Session()
# Adaptive rate target ∈ [ADAPTIVE_MIN_RPM, MAX_REQ_PER_MIN] after 429 / recovery.
ADAPTIVE_MIN_RPM = 5.0
# Evidence: under frequent 429, 8-ok streaks never complete; 3 oks still prove recovery.
ADAPTIVE_OK_STREAK_FOR_BUMP = 3
# Cooldown at MIN≈15s; 90s quiet was unreachable when real 429s recur ~every tick window.
ADAPTIVE_IDLE_RECOVER_SEC = 45.0  # no 429 for this long → +1 RPM (label yield)
# After 429 at/near floor, hold full idle window (not 45/target≈15s). Evidence
# post urgency reload: adaptive 9→6→5, ok_rt 2 vs 429_rt 10 — at RPM 6 the
# short cooldown re-hammered Gecko and dropped back to floor before exacts moved.
# Remesure v1_lowband_429_settle: climbed to 8 then left <=7 band → cd~10s,
# ok_rt 3 vs 429_rt 9, exacts flat — align settle with soft−1 band (<=10).
ADAPTIVE_LOWBAND_RPM = 10.0
# After an idle bump, defer probes so a same-instant 429 cannot undo +1 (6→5 lock).
ADAPTIVE_IDLE_SETTLE_SEC = 10.0
_adaptive_target_rpm = float(MAX_REQ_PER_MIN)
_ok_streak = 0
_last_429_ts = 0.0
_last_ok_ts = 0.0
_last_idle_recover_ts = 0.0
_http_429_count = 0
_http_ok_count = 0
_http_deferred_count = 0

# Reasons that must NOT finalize a label (retry later).
_RETRYABLE = {
    "rate_limit",
    "http_429",
    "deferred",
    "Timeout",
    "ConnectionError",
    "ConnectTimeout",
    "ReadTimeout",
}


def set_enabled(enabled: bool) -> None:
    """Turn collection on for DEMO only."""
    global _ENABLED
    _ENABLED = bool(enabled)


def is_enabled() -> bool:
    return _ENABLED


RELOAD_REQUEST_PATH = ROOT / "logs" / "_obs_collect_reload.request"


def reload_worker_from_disk_if_requested() -> bool:
    """Hot-reload obs_collect in the DEMO process (worker thread only).

    Touch `logs/_obs_collect_reload.request` after code change; the next main
    cycle calls this — no full DEMO restart, spent/trading state unchanged.
    """
    if not RELOAD_REQUEST_PATH.is_file():
        return False
    try:
        RELOAD_REQUEST_PATH.unlink()
    except OSError:
        return False
    import importlib
    import sys

    stop_worker()
    mod = sys.modules.get(__name__)
    if mod is None:
        return False
    importlib.reload(mod)
    mod.start_worker()
    return True


def start_worker() -> None:
    """Start background follow-up poller (idempotent). Survives re-entry after stop."""
    global _thread
    set_enabled(True)
    _stop.clear()
    try:
        classify_legacy_followups()
    except Exception:
        pass
    try:
        repair_false_429_completions()
    except Exception:
        pass
    try:
        respread_future_due_jitter_once()
    except Exception:
        pass
    try:
        prune_paper_liq_long_horizons_once()
    except Exception:
        pass
    try:
        backfill_paper_liq_5m_from_detects_once()
    except Exception:
        pass
    with _lock:
        if _thread and _thread.is_alive():
            return
        _thread = threading.Thread(target=_follow_loop, name="obs-followups", daemon=True)
        _thread.start()


def _is_test_pollution_detect(ev: dict) -> bool:
    """Skip unit-test leftovers that once wrote into live obs_events."""
    sym = str(ev.get("symbol") or "")
    pair = str(ev.get("pair") or "")
    mint = str(ev.get("mint") or "")
    if pair in {"PoolRep", "PoolHi", "PoolShort", "PoolHi0", "PoolPrn"}:
        return True
    if mint.startswith(("MintHiLiq", "MintRepair", "MintShortOnly", "MintPrune", "TitanProbe")):
        return True
    if sym in {"REP", "HI", "HI0", "SHORT", "PRN"} and pair.startswith("Pool"):
        return True
    return False


def backfill_paper_liq_5m_from_detects_once(
    *,
    lookback_sec: float = 6 * 3600.0,
    max_mints: int = 20,
    now: float | None = None,
) -> dict:
    """Re-seat paper-liq 5m after mint_refs/pending wipes (dual-demo race).

    Evidence 2026-11-20: 3h hi-liq detects 109 / unique 58 but only 17 had any 5m FU;
    41 no_fu with pair set and mint_refs gone → entry_ok famine despite detects.
    Once per COLLECTION_OPT_PATCH. Caps max_mints to protect Gecko RPM.
    """
    now = float(now if now is not None else time.time())
    with _lock:
        state = _load_follow_state()
        metrics = _ensure_metrics(state)
        if str(metrics.get("paper_liq_5m_backfill_for") or "") == str(
            COLLECTION_OPT_PATCH
        ):
            return {"backfilled": 0, "skipped": True, "patch": COLLECTION_OPT_PATCH}
        # Mark early so concurrent start_worker cannot double-run.
        metrics["paper_liq_5m_backfill_for"] = COLLECTION_OPT_PATCH
        metrics["paper_liq_5m_backfill_ts"] = now
        _save_follow_state(state)

    cut = now - float(lookback_sec)
    latest: dict[str, dict] = {}
    for ev in iter_events():
        if ev.get("event") != "detect":
            continue
        if float(ev.get("ts") or 0) < cut:
            continue
        if _is_test_pollution_detect(ev):
            continue
        mint = ev.get("mint")
        pair = ev.get("pair")
        if not mint or not pair:
            continue
        try:
            liq = float(ev.get("liquidity_usd") or 0)
        except (TypeError, ValueError):
            continue
        if liq < float(PAPER_ENTRY_LIQ_USD):
            continue
        prev = latest.get(str(mint))
        if prev is None or float(ev.get("ts") or 0) >= float(prev.get("ts") or 0):
            latest[str(mint)] = ev

    candidates = sorted(
        latest.values(),
        key=lambda e: float(e.get("liquidity_usd") or 0),
        reverse=True,
    )
    n = 0
    considered = 0
    for ev in candidates:
        if n >= int(max_mints):
            break
        mint = str(ev.get("mint"))
        considered += 1
        if not _paper_liq_5m_seat_missing(mint):
            continue
        base_ts = _repair_base_ts_for_paper(mint, now)
        _remember_detect_ref(
            mint,
            ev.get("symbol"),
            ev.get("pair"),
            float(ev.get("ts") or now),
            ev.get("price_usd"),
            ev.get("liquidity_usd"),
            detect_id=ev.get("detect_id"),
        )
        _schedule_followups(
            mint,
            ev.get("symbol"),
            ev.get("pair"),
            float(base_ts),
            ref_price=ev.get("price_usd"),
            ref_liquidity=ev.get("liquidity_usd"),
            detect_id=ev.get("detect_id"),
            source="detect_backfill_paper",
        )
        n += 1
        with _lock:
            state = _load_follow_state()
            metrics = _ensure_metrics(state)
            _bump_metric(metrics, "paper_liq_5m_backfill")
            metrics["paper_liq_5m_backfill_n"] = int(n)
            metrics["paper_liq_5m_backfill_considered"] = int(considered)
            _save_follow_state(state)

    with _lock:
        state = _load_follow_state()
        metrics = _ensure_metrics(state)
        metrics["paper_liq_5m_backfill_n"] = int(n)
        metrics["paper_liq_5m_backfill_considered"] = int(considered)
        metrics["paper_liq_5m_backfill_candidates"] = int(len(candidates))
        _save_follow_state(state)
    return {
        "backfilled": n,
        "candidates": len(candidates),
        "considered": considered,
        "skipped": False,
        "patch": COLLECTION_OPT_PATCH,
    }


def prune_paper_liq_long_horizons_once(now: float | None = None) -> dict:
    """Drop residual 15m/30m seats for paper-liq mints (liq≥PAPER_ENTRY_LIQ_USD).

    Evidence 2026-11-20: GARY liq~14k still had 900/1800 pending after short-only
    patch (dual-demo race / pre-reload schedule) — wastes RPM vs 5m entry_ok.
    Once per COLLECTION_OPT_PATCH.
    """
    now = float(now if now is not None else time.time())
    with _lock:
        state = _load_follow_state()
        metrics = _ensure_metrics(state)
        if str(metrics.get("paper_liq_long_prune_for") or "") == str(
            COLLECTION_OPT_PATCH
        ):
            return {"pruned": 0, "skipped": True, "patch": COLLECTION_OPT_PATCH}
        pending = state.get("pending") or []
        kept = []
        n = 0
        for job in pending:
            if job.get("done"):
                kept.append(job)
                continue
            try:
                liq = float(job.get("ref_liquidity_usd") or 0)
            except (TypeError, ValueError):
                liq = 0.0
            off = int(job.get("offset_sec") or 0)
            if liq >= float(PAPER_ENTRY_LIQ_USD) and off in (900, 1800):
                n += 1
                _bump_metric(metrics, "paper_liq_long_horizons_pruned")
                continue
            kept.append(job)
        metrics["paper_liq_long_prune_for"] = COLLECTION_OPT_PATCH
        metrics["paper_liq_long_prune_n"] = int(n)
        metrics["paper_liq_long_prune_ts"] = now
        state["pending"] = kept
        _save_follow_state(state)
        return {"pruned": n, "skipped": False, "patch": COLLECTION_OPT_PATCH}


def respread_future_due_jitter_once(now: float | None = None) -> dict:
    """Re-apply current JITTER_SPAN to not-yet-due open jobs (once per patch).

    Evidence: `v1_wider_due_jitter` only affected new admits; backlog futures kept
    the old 0–14s 15m stampede clustering. Skip due/claimed/done jobs.
    """
    now = float(now if now is not None else time.time())
    with _lock:
        state = _load_follow_state()
        metrics = _ensure_metrics(state)
        if str(metrics.get("due_jitter_respread_for") or "") == str(COLLECTION_OPT_PATCH):
            return {"respread": 0, "skipped": True, "patch": COLLECTION_OPT_PATCH}
        pending = state.get("pending") or []
        n = 0
        for job in pending:
            if job.get("done") or job.get("claimed"):
                continue
            due = float(job.get("due_ts") or 0)
            if due <= now:
                continue
            base = float(job.get("base_ts") or 0)
            offset = int(job.get("offset_sec") or 0)
            mint = str(job.get("mint") or "")
            if base <= 0 or offset <= 0 or not mint:
                continue
            new_due = base + offset + _schedule_jitter(mint, offset)
            # Keep in the future; if recomputed due already passed, leave as-is.
            if new_due <= now:
                continue
            if abs(new_due - due) < 0.5:
                continue
            job["due_ts"] = float(new_due)
            job["due_jitter_respread"] = COLLECTION_OPT_PATCH
            n += 1
        metrics["due_jitter_respread_for"] = COLLECTION_OPT_PATCH
        metrics["due_jitter_respread_n"] = int(n)
        metrics["due_jitter_respread_ts"] = now
        state["pending"] = pending
        _save_follow_state(state)
        return {"respread": n, "skipped": False, "patch": COLLECTION_OPT_PATCH}


def repair_false_429_completions(grace_sec: float = 3600.0) -> dict:
    """Re-open jobs wrongly finalized on HTTP 429 (pre-P0 bug).

    Only requeues when a measured label does not already exist for (mint, offset),
    detect age is within offset + grace, job is not already stale, and a detect
    price reference is recoverable. Never invents a price.
    """
    measured = set()
    only_429 = {}
    for ev in iter_events():
        if ev.get("event") != "followup":
            continue
        mint = ev.get("mint") or ""
        offset = int(ev.get("offset_sec") or 0)
        key = _completed_key(mint, offset)
        lq = ev.get("label_quality")
        if lq in (
            "measured",
            "measured_on_time",
            "measured_late",
            "measured_very_late",
        ) or (
            ev.get("status") == "ok" and ev.get("price_change_pct_from_detect") is not None
        ):
            measured.add(key)
            only_429.pop(key, None)
            continue
        if ev.get("reason") == "http_429" and key not in measured:
            only_429[key] = ev

    now = time.time()
    reopened = 0
    skipped_no_ref = 0
    skipped_stale = 0
    # Resolve refs outside the follow lock (avoids deadlock with _get_mint_ref).
    plans = []
    for key, ev in only_429.items():
        if key in measured:
            continue
        mint = ev.get("mint") or ""
        offset = int(ev.get("offset_sec") or 0)
        base_ts = float(ev.get("base_ts") or ev.get("detect_ts") or 0)
        if base_ts <= 0:
            continue
        if now > base_ts + offset + float(grace_sec):
            skipped_stale += 1
            continue
        probe = {
            "mint": mint,
            "base_ts": base_ts,
            "offset_sec": offset,
            "ref_price_usd": _safe_float(ev.get("ref_price_usd")),
            "ref_liquidity_usd": _safe_float(ev.get("ref_liquidity_usd")),
        }
        if _is_job_stale(probe, now):
            skipped_stale += 1
            continue
        resolved = _resolve_ref_price(mint, probe)
        if resolved.get("price_usd") is None:
            skipped_no_ref += 1
            continue
        plans.append((key, ev, mint, offset, base_ts, resolved))

    with _lock:
        state = _load_follow_state()
        reopen_keys = {key for key, *_ in plans}
        pending = state.get("pending") or []
        by_key = {
            _completed_key(p.get("mint") or "", int(p.get("offset_sec") or 0)): p
            for p in pending
        }
        for key, ev, mint, offset, base_ts, resolved in plans:
            job = by_key.get(key)
            if job is None:
                job = {
                    "mint": mint,
                    "symbol": ev.get("symbol"),
                    "pair": ev.get("pair"),
                    "offset_sec": offset,
                    "due_ts": now + _schedule_jitter(mint, offset),
                    "base_ts": base_ts,
                    "ref_price_usd": resolved["price_usd"],
                    "ref_liquidity_usd": resolved.get("liquidity_usd"),
                    "ref_source": resolved.get("source"),
                    "schema_version": ev.get("schema_version") or FOLLOW_SCHEMA_VERSION,
                    "legacy": bool(ev.get("legacy")),
                    "done": False,
                    "attempts": 0,
                    "priority": _priority_rank(offset),
                    "reopened_from_429": True,
                }
                pending.append(job)
                by_key[key] = job
            else:
                job["done"] = False
                job["claimed"] = False
                job["attempts"] = 0
                job["due_ts"] = min(
                    float(job.get("due_ts") or now), now + _schedule_jitter(mint, offset)
                )
                job.pop("next_attempt_ts", None)
                job["reopened_from_429"] = True
                job["priority"] = _priority_rank(offset)
                if job.get("ref_price_usd") is None:
                    job["ref_price_usd"] = resolved["price_usd"]
                    job["ref_liquidity_usd"] = resolved.get("liquidity_usd")
                    job["ref_source"] = resolved.get("source")
            reopened += 1
        completed = [
            k for k in (state.get("completed") or []) if k not in reopen_keys
        ]
        state["completed"] = completed
        state["pending"] = pending
        _save_follow_state(state)
    return {
        "reopened": reopened,
        "candidates_429": len(only_429),
        "skipped_no_ref": skipped_no_ref,
        "skipped_stale": skipped_stale,
    }


def new_position_id() -> str:
    return f"pos_{uuid.uuid4().hex}"


def new_detect_id() -> str:
    return f"det_{uuid.uuid4().hex}"


def quote_snapshot(quote: dict | None) -> dict | None:
    if not isinstance(quote, dict):
        return None
    out = {
        "inputMint": quote.get("inputMint"),
        "outputMint": quote.get("outputMint"),
        "inAmount": quote.get("inAmount") or quote.get("inAmount"),
        "outAmount": quote.get("outAmount"),
        "otherAmountThreshold": quote.get("otherAmountThreshold"),
        "priceImpactPct": _safe_float(quote.get("priceImpactPct")),
        "slippageBps": quote.get("slippageBps"),
    }
    # Keep raw keys useful for audit without dumping huge route plans
    return {k: v for k, v in out.items() if v is not None}


def estimate_entry_economics(view, quote, cost_lamports, token_amount_raw, sol_usd=None):
    """Estimate entry slippage vs listed price. All fee fields are estimates only."""
    listed = _safe_float((view or {}).get("price") or (view or {}).get("entry_price"))
    cost = _safe_float(cost_lamports)
    tokens = _safe_float(token_amount_raw)
    sol = _safe_float(sol_usd)
    snap = quote_snapshot(quote)
    expected_tokens = None
    slippage_est_bps = None
    if listed and listed > 0 and cost is not None and sol and sol > 0 and tokens is not None:
        # USD spent ≈ (cost_lamports/1e9)*sol_usd ; expected tokens ≈ usd / listed
        usd_in = (cost / 1_000_000_000.0) * sol
        expected_tokens = usd_in / listed
        if expected_tokens > 0:
            slippage_est_bps = round((1.0 - (tokens / expected_tokens)) * 10_000.0, 4)
    impact = None
    if snap and snap.get("priceImpactPct") is not None:
        impact = snap.get("priceImpactPct")
    return {
        "theoretical_entry_price_usd": listed,
        "jupiter_entry_quote": snap,
        "expected_tokens_from_listed": expected_tokens,
        "slippage_est_bps_entry": slippage_est_bps,
        "price_impact_pct_quote": impact,
        # Demo path does not surface paid fees; never label as paid.
        "fees_estimated_lamports": None,
        "fees_are_estimates": True,
        "fees_paid_actual": False,
    }


def estimate_exit_economics(pos, closed, exit_quote, sol_usd=None):
    """Estimate exit slippage / PnL. Fees remain estimates, never claimed paid."""
    cost = _safe_float((closed or {}).get("cost_lamports") or (pos or {}).get("cost_lamports"))
    out = _safe_float((closed or {}).get("out_lamports"))
    entry_px = _safe_float(
        (closed or {}).get("entry_price") or (pos or {}).get("entry_price")
    )
    exit_px = _safe_float(
        (closed or {}).get("exit_price") or (pos or {}).get("last_price")
    )
    tokens = _safe_float((pos or {}).get("token_amount_raw"))
    sol = _safe_float(sol_usd)
    snap = quote_snapshot(exit_quote)
    pnl_gross_sol = None
    if cost is not None and out is not None:
        pnl_gross_sol = (out - cost) / 1_000_000_000.0
    # Expected SOL out from listed exit price (estimate only)
    expected_out_lamports = None
    slippage_est_bps = None
    if entry_px and exit_px and cost is not None and tokens and tokens > 0 and sol and sol > 0:
        # size_usd path: listed exit value / sol_usd → SOL
        size = _safe_float((closed or {}).get("size_usd") or (pos or {}).get("size_usd"))
        if size is not None and entry_px > 0:
            listed_exit_usd = size * (exit_px / entry_px)
            expected_out_lamports = (listed_exit_usd / sol) * 1_000_000_000.0
            if expected_out_lamports > 0 and out is not None:
                slippage_est_bps = round((1.0 - (out / expected_out_lamports)) * 10_000.0, 4)
    fees_est = None  # unknown on demo book
    pnl_net_est = None
    if pnl_gross_sol is not None:
        fee_sol = (fees_est or 0) / 1_000_000_000.0
        pnl_net_est = pnl_gross_sol - fee_sol
    return {
        "theoretical_exit_price_usd": exit_px,
        "jupiter_exit_quote": snap,
        "expected_out_lamports_from_listed": expected_out_lamports,
        "slippage_est_bps_exit": slippage_est_bps,
        "pnl_gross_sol": pnl_gross_sol,
        "fees_estimated_lamports": fees_est,
        "pnl_net_sol_estimated": pnl_net_est,
        "fees_are_estimates": True,
        "fees_paid_actual": False,
    }


def classify_legacy_followups() -> dict:
    """Tag pre-fix follow-up jobs. Never deletes history or events."""
    with _lock:
        state = _load_follow_state()
        pending = state.get("pending") or []
        legacy_n = 0
        for job in pending:
            schema = job.get("schema_version")
            has_ref = job.get("ref_price_usd") is not None
            if schema is None or int(schema or 0) < FOLLOW_SCHEMA_VERSION or not has_ref:
                if not job.get("legacy"):
                    job["legacy"] = True
                    job["legacy_reason"] = "pre_detect_base_ts_fix"
                    legacy_n += 1
            else:
                job.setdefault("legacy", False)
        state["pending"] = pending
        state["legacy_classified_at"] = time.time()
        _save_follow_state(state)
        return {"legacy_tagged": legacy_n, "pending": len(pending)}


def stop_worker() -> None:
    """Stop poller; flush summary. Does not wipe history."""
    global _thread
    _stop.set()
    set_enabled(False)
    thread = _thread
    if thread and thread.is_alive():
        thread.join(timeout=2.0)
    _thread = None
    try:
        write_summary()
    except Exception:
        pass


def _append_event(event: dict) -> None:
    EVENTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event, ensure_ascii=False)
    with _lock:
        with EVENTS_PATH.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def _safe_float(value, default=None):
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _buy_sell_ratio(buys, sells):
    try:
        b = float(buys or 0)
        s = float(sells or 0)
    except (TypeError, ValueError):
        return None
    total = b + s
    if total <= 0:
        return None
    return round(b / total, 4)


def _pct_change(ref, now):
    """Percent change from ref → now. None if either side missing (never invent)."""
    ref_f = _safe_float(ref)
    now_f = _safe_float(now)
    if ref_f is None or now_f is None or ref_f == 0:
        return None
    return round(((now_f / ref_f) - 1.0) * 100.0, 6)


def view_snapshot(view: dict | None, score_payload: dict | None = None) -> dict:
    view = view or {}
    scored = score_payload or opportunity_score(view)
    buys = view.get("m5_buys")
    sells = view.get("m5_sells")
    price = _safe_float(view.get("price"))
    return {
        "mint": view.get("mint"),
        "symbol": view.get("symbol"),
        "pair": view.get("pair"),
        "age_seconds": _safe_float(view.get("age")),
        "liquidity_usd": _safe_float(view.get("liquidity")),
        "price_usd": price,
        "price_status": "ok" if price is not None else "null",
        "m1_volume_usd": _safe_float(view.get("m1_volume")),
        "m5_volume_usd": _safe_float(view.get("m5_volume")),
        "m5_buys": buys,
        "m5_sells": sells,
        "buy_sell_ratio": _buy_sell_ratio(buys, sells),
        "m5_change_pct": _safe_float(view.get("m5_change")),
        "score": scored.get("score"),
        "score_label": scored.get("label"),
        "score_breakdown": scored.get("breakdown"),
        "holder_share": _safe_float(view.get("holder_share")),
        "resale_ok": view.get("resale_ok"),
    }


def _empty_metrics() -> dict:
    """Persistent collection counters (observation only — never gates trading)."""
    by_h = {str(o): 0 for o in FOLLOW_OFFSETS_SEC}
    return {
        "detects_eligible": 0,
        "detects_first": 0,
        "detects_repeat": 0,
        "tokens_refused": 0,
        "tokens_accepted": 0,
        "followups_created": 0,
        "followups_refused": 0,
        "followups_refused_by_reason": {},
        "jobs_created_by_horizon": dict(by_h),
        "jobs_refused_by_horizon": dict(by_h),
        "jobs_abandoned": 0,
        "jobs_abandoned_stale": 0,
        "jobs_abandoned_past_grace": 0,
        "jobs_abandoned_queue_capacity": 0,
        "jobs_measured": 0,
        "jobs_measured_on_time": 0,
        "scheduled_from_detect": 0,
        "scheduled_from_refuse": 0,
        "scheduled_from_buy": 0,
        # Collection Optimization V1 counters
        "opt_version": COLLECTION_OPT_VERSION,
        "sample_refuse_skip_1m": 0,
        "http_429_noted": 0,
        "http_ok_noted": 0,
        "adaptive_target_rpm_last": float(MAX_REQ_PER_MIN),
        "rate_window_peak": 0,
        "jobs_refused_horizon_quota": 0,
        "jobs_evicted_for_30m_reserve": 0,
        "jobs_evicted_over_quota": 0,
    }


def _ensure_metrics(state: dict) -> dict:
    metrics = state.setdefault("metrics", _empty_metrics())
    for key, default in _empty_metrics().items():
        if key not in metrics:
            metrics[key] = default if not isinstance(default, dict) else dict(default)
        elif isinstance(default, dict) and isinstance(metrics[key], dict):
            for hk, hv in default.items():
                metrics[key].setdefault(hk, hv)
    return metrics


def _bump_metric(metrics: dict, key: str, amount: int = 1) -> None:
    metrics[key] = int(metrics.get(key) or 0) + int(amount)


def _bump_reason(metrics: dict, reason: str) -> None:
    bag = metrics.setdefault("followups_refused_by_reason", {})
    bag[reason] = int(bag.get(reason) or 0) + 1


def _bump_horizon(metrics: dict, field: str, offset_sec: int, amount: int = 1) -> None:
    bag = metrics.setdefault(field, {str(o): 0 for o in FOLLOW_OFFSETS_SEC})
    key = str(int(offset_sec))
    bag[key] = int(bag.get(key) or 0) + int(amount)


def _load_follow_state() -> dict:
    if not FOLLOW_PATH.exists():
        return {"pending": [], "mint_refs": {}, "completed": [], "metrics": _empty_metrics()}
    try:
        data = json.loads(FOLLOW_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"pending": [], "mint_refs": {}, "completed": [], "metrics": _empty_metrics()}
    if not isinstance(data, dict):
        return {"pending": [], "mint_refs": {}, "completed": [], "metrics": _empty_metrics()}
    data.setdefault("pending", [])
    data.setdefault("mint_refs", {})
    data.setdefault("completed", [])
    _ensure_metrics(data)
    return data


def _save_follow_state(data: dict) -> None:
    FOLLOW_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = FOLLOW_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(FOLLOW_PATH)


def _completed_key(mint: str, offset_sec: int) -> str:
    return f"{mint}|{int(offset_sec)}"


def _remember_detect_ref(
    mint: str,
    symbol,
    pair,
    detect_ts: float,
    price,
    liquidity,
    detect_id: str | None = None,
) -> None:
    if not mint:
        return
    with _lock:
        state = _load_follow_state()
        refs = state.setdefault("mint_refs", {})
        # Keep the first detection as the durable price/ts reference.
        if mint not in refs:
            refs[mint] = {
                "detect_ts": float(detect_ts),
                "price_usd": _safe_float(price),
                "liquidity_usd": _safe_float(liquidity),
                "symbol": symbol,
                "pair": pair,
                "detect_id": detect_id,
            }
        # Always refresh latest_detect_id for buy linkage.
        refs[mint]["latest_detect_id"] = detect_id or refs[mint].get("latest_detect_id")
        refs[mint]["latest_detect_ts"] = float(detect_ts)
        _save_follow_state(state)


def _get_mint_ref(mint: str) -> dict | None:
    if not mint:
        return None
    with _lock:
        refs = (_load_follow_state().get("mint_refs") or {})
        row = refs.get(mint)
        return dict(row) if isinstance(row, dict) else None


def _stale_threshold(offset_sec: int) -> float:
    """Lateness past target beyond which a job is excluded from active fetch.

    Evidence: STALE_FLOOR=1800 made 1m/5m sit ~15–20 min overdue (queue p90),
    starving 15m/30m exacts under scarce RPM. Short horizons stale faster.

    2026-11-20: 5m due jobs stayed pending at lateness 600–1400s (attempts 1–5)
    while count_grace_due=0 — zombies past on_time grace clog soft seats.
    Stale shortly after grace (+60s): cannot become exacts anyway.
    """
    off = float(offset_sec or 0)
    if off <= 60:
        # grace(1m)=150 → stale ~210s (was max(120,300)=300)
        return float(_on_time_grace(60)) + 60.0
    if int(offset_sec or 0) in PATH_OFFSETS:
        # Path MTM: grace210 → stale ~270 (EXP-Y36: 120/180 died at late≈154)
        return float(_on_time_grace(int(offset_sec))) + 60.0
    if off <= 300:
        # grace(5m)=150 → stale ~210s (was 120/180; hi-liq past_grace piled at 120–130s)
        return float(_on_time_grace(300)) + 60.0
    return max(2.0 * off, float(STALE_FLOOR_SEC))


def _job_lateness_now(job: dict, now: float | None = None) -> float | None:
    base = float(job.get("base_ts") or 0)
    offset = int(job.get("offset_sec") or 0)
    if base <= 0 or offset <= 0:
        return None
    return float(now if now is not None else time.time()) - (base + offset)


def _is_job_stale(job: dict, now: float | None = None) -> bool:
    lag = _job_lateness_now(job, now)
    if lag is None:
        return False
    return lag > _stale_threshold(int(job.get("offset_sec") or 0))


def _lookup_detect_ref(mint: str, base_ts: float) -> dict | None:
    """Historical detect price for exact mint with coherent timestamp. Never invents."""
    if not mint:
        return None
    best = None
    best_delta = None
    for ev in iter_events():
        if ev.get("event") != "detect":
            continue
        if ev.get("mint") != mint:
            continue
        price = _safe_float(
            ev.get("price_usd") if ev.get("price_usd") is not None else ev.get("price")
        )
        if price is None:
            continue
        dts = float(ev.get("detect_ts") or ev.get("ts") or 0)
        if dts <= 0:
            continue
        if base_ts > 0:
            delta = abs(dts - float(base_ts))
            if delta > 120.0:
                continue
            if best is None or delta < best_delta:
                best_delta = delta
                best = {
                    "price_usd": price,
                    "liquidity_usd": _safe_float(ev.get("liquidity_usd")),
                    "detect_ts": dts,
                    "source": "detect_event",
                }
                if delta < 1e-6:
                    return best
        else:
            best = {
                "price_usd": price,
                "liquidity_usd": _safe_float(ev.get("liquidity_usd")),
                "detect_ts": dts,
                "source": "detect_event",
            }
    return best


def _resolve_ref_price(mint: str, job: dict) -> dict:
    """Resolve detect price reference without inventing values.

    Order: job.ref_price_usd → mint_refs (mint+ts coherent) → detect events.
    """
    out = {
        "price_usd": None,
        "liquidity_usd": None,
        "source": None,
        "detect_ts": None,
    }
    job_ref = _safe_float(job.get("ref_price_usd"))
    base_ts = float(job.get("base_ts") or 0)
    if job_ref is not None:
        out["price_usd"] = job_ref
        out["liquidity_usd"] = _safe_float(job.get("ref_liquidity_usd"))
        out["source"] = "job"
        out["detect_ts"] = base_ts if base_ts > 0 else None
        return out

    mint_ref = _get_mint_ref(mint)
    if mint_ref:
        mprice = _safe_float(mint_ref.get("price_usd"))
        mts = float(mint_ref.get("detect_ts") or 0)
        if mprice is not None and mts > 0 and (base_ts <= 0 or abs(mts - base_ts) <= 120.0):
            out["price_usd"] = mprice
            out["liquidity_usd"] = _safe_float(mint_ref.get("liquidity_usd"))
            out["source"] = "mint_refs"
            out["detect_ts"] = mts
            return out

    detected = _lookup_detect_ref(mint, base_ts)
    if detected:
        return detected
    return out


def lookup_buy_by_position_id(position_id: str | None) -> dict | None:
    if not position_id:
        return None
    for ev in iter_events():
        if ev.get("event") == "buy" and ev.get("position_id") == position_id:
            return ev
    return None


def lookup_buy_for_mint(mint: str) -> dict | None:
    """Fallback only when position_id is missing (legacy rows)."""
    if not mint:
        return None
    last = None
    for ev in iter_events():
        if ev.get("event") == "buy" and ev.get("mint") == mint:
            last = ev
    return last


def _paper_liq_5m_seat_missing(mint: str) -> bool:
    """True if paper entry_ok has no open/completed 5m job (repair candidate)."""
    if not mint:
        return False
    with _lock:
        state = _load_follow_state()
        completed = set(state.get("completed") or [])
        if _completed_key(mint, 300) in completed:
            return False
        for p in state.get("pending") or []:
            if (
                p.get("mint") == mint
                and int(p.get("offset_sec") or 0) == 300
                and not p.get("done")
            ):
                return False
    return True


def _repair_base_ts_for_paper(mint: str, now_ts: float) -> float:
    """Prefer original detect_ts while 5m still inside on_time grace; else new series.

    Evidence phase27: backfill reused detect_ts within *stale* but already past
    on_time grace → 17× abandoned_past_grace once RPM finally claimed them.
    """
    ref = _get_mint_ref(mint)
    if ref and ref.get("detect_ts") is not None:
        cand = float(ref["detect_ts"])
        late_5m = float(now_ts) - (cand + 300.0)
        if late_5m <= float(_on_time_grace(300)):
            return cand
    return float(now_ts)


def record_detect(view: dict | None, score_payload: dict | None = None) -> str | None:
    if not _ENABLED or not view:
        return None
    snap = view_snapshot(view, score_payload)
    ts = time.time()
    detect_id = new_detect_id()
    mint = snap.get("mint")
    pair = snap.get("pair")
    # First mint sighting anchors ref + follow-up series (repeats do not duplicate jobs).
    was_first = bool(mint) and _get_mint_ref(mint) is None
    event = {
        "event": "detect",
        "ts": ts,
        "detect_id": detect_id,
        "decision": "detected",
        "refuse_reason": None,
        **snap,
    }
    _append_event(event)
    _remember_detect_ref(
        mint,
        snap.get("symbol"),
        pair,
        ts,
        snap.get("price_usd"),
        snap.get("liquidity_usd"),
        detect_id=detect_id,
    )
    if mint and pair and was_first:
        _schedule_followups(
            mint,
            snap.get("symbol"),
            pair,
            float(ts),
            ref_price=snap.get("price_usd"),
            ref_liquidity=snap.get("liquidity_usd"),
            detect_id=detect_id,
            source="detect",
        )
    elif mint and not was_first:
        with _lock:
            state = _load_follow_state()
            metrics = _ensure_metrics(state)
            _bump_metric(metrics, "detects_repeat")
            _save_follow_state(state)
        # Evidence 2026-11-20: Banaye liq~98k detect×2 but 0 followups — mint_refs/pending
        # wiped or first schedule lost; repeats never recreated 5m → entry_ok famine.
        try:
            liq_f = float(snap.get("liquidity_usd") or 0)
        except (TypeError, ValueError):
            liq_f = 0.0
        if (
            pair
            and liq_f >= float(PAPER_ENTRY_LIQ_USD)
            and _paper_liq_5m_seat_missing(mint)
        ):
            base_ts = _repair_base_ts_for_paper(mint, ts)
            _schedule_followups(
                mint,
                snap.get("symbol"),
                pair,
                float(base_ts),
                ref_price=snap.get("price_usd"),
                ref_liquidity=snap.get("liquidity_usd"),
                detect_id=detect_id,
                source="detect_repair_paper",
            )
            with _lock:
                state = _load_follow_state()
                metrics = _ensure_metrics(state)
                _bump_metric(metrics, "paper_liq_5m_repair")
                _save_follow_state(state)
    return detect_id


def record_refuse(view: dict | None, reason: str, score_payload: dict | None = None) -> None:
    if not _ENABLED:
        return
    snap = (
        view_snapshot(view, score_payload)
        if view
        else {
            "mint": None,
            "symbol": None,
            "pair": None,
            "score": None,
            "score_label": None,
            "score_breakdown": None,
            "price_usd": None,
            "liquidity_usd": None,
            "price_status": "null",
        }
    )
    ts = time.time()
    event = {
        "event": "refuse",
        "ts": ts,
        "decision": "refused",
        "refuse_reason": str(reason or "autre"),
        **snap,
    }
    _append_event(event)
    mint = snap.get("mint")
    pair = snap.get("pair")
    with _lock:
        state = _load_follow_state()
        metrics = _ensure_metrics(state)
        _bump_metric(metrics, "tokens_refused")
        _save_follow_state(state)
    if mint and pair:
        ref = _get_mint_ref(mint)
        # Horizons from first detection timestamp (fallback: refuse ts if no detect).
        base_ts = float(ref["detect_ts"]) if ref and ref.get("detect_ts") is not None else ts
        detect_id = (ref or {}).get("detect_id") or (ref or {}).get("latest_detect_id")
        if ref is None:
            _remember_detect_ref(
                mint,
                snap.get("symbol"),
                pair,
                base_ts,
                snap.get("price_usd"),
                snap.get("liquidity_usd"),
            )
        # Idempotent: keeps observation if detect already scheduled; covers refuse-only path.
        _schedule_followups(
            mint,
            snap.get("symbol"),
            pair,
            base_ts,
            ref_price=_safe_float((ref or {}).get("price_usd"), snap.get("price_usd")),
            ref_liquidity=_safe_float((ref or {}).get("liquidity_usd"), snap.get("liquidity_usd")),
            detect_id=detect_id,
            source="refuse",
        )


def record_buy(
    view: dict | None,
    pos: dict | None,
    score_payload: dict | None = None,
    quote: dict | None = None,
    sol_usd=None,
) -> str | None:
    if not _ENABLED or not view:
        return None
    snap = view_snapshot(view, score_payload)
    pos = pos or {}
    entry_ts = _safe_float(pos.get("opened_at"), time.time())
    position_id = pos.get("position_id") or new_position_id()
    pos["position_id"] = position_id
    ref = _get_mint_ref(snap.get("mint"))
    detect_id = (ref or {}).get("latest_detect_id") or (ref or {}).get("detect_id")
    econ = estimate_entry_economics(
        view,
        quote,
        pos.get("cost_lamports"),
        pos.get("token_amount_raw"),
        sol_usd=sol_usd,
    )
    _append_event(
        {
            "event": "buy",
            "ts": time.time(),
            "decision": "bought",
            "refuse_reason": None,
            "position_id": position_id,
            "detect_id": detect_id,
            **snap,
            "entry_price_usd": _safe_float(pos.get("entry_price") or view.get("price")),
            "entry_ts": entry_ts,
            "size_usd": _safe_float(pos.get("size_usd")),
            "cost_lamports": pos.get("cost_lamports"),
            "token_amount_raw": pos.get("token_amount_raw"),
            "buy_signature": pos.get("buy_signature"),
            "score_at_entry": snap.get("score"),
            "liquidity_at_entry": snap.get("liquidity_usd"),
            "mode": "demo",
            **econ,
        }
    )
    with _lock:
        state = _load_follow_state()
        metrics = _ensure_metrics(state)
        _bump_metric(metrics, "tokens_accepted")
        _save_follow_state(state)
    # Accepted tokens stay observed (idempotent if detect already scheduled).
    mint = snap.get("mint")
    pair = snap.get("pair")
    if mint and pair:
        base_ts = float((ref or {}).get("detect_ts") or entry_ts or time.time())
        _schedule_followups(
            mint,
            snap.get("symbol"),
            pair,
            base_ts,
            ref_price=_safe_float((ref or {}).get("price_usd"), snap.get("price_usd")),
            ref_liquidity=_safe_float((ref or {}).get("liquidity_usd"), snap.get("liquidity_usd")),
            detect_id=detect_id,
            source="buy",
        )
    return position_id


def record_close(
    pos: dict | None,
    closed: dict | None,
    exit_quote: dict | None = None,
    sol_usd=None,
) -> None:
    if not _ENABLED or not closed:
        return
    pos = pos or {}
    closed = closed or {}
    mint = closed.get("mint") or pos.get("mint")
    position_id = closed.get("position_id") or pos.get("position_id")
    buy = lookup_buy_by_position_id(position_id)
    matched_by = "position_id" if buy else None
    if buy is None and mint:
        # Legacy closes without position_id — last-resort mint match, flagged.
        buy = lookup_buy_for_mint(mint)
        matched_by = "mint_fallback" if buy else None
    cost = _safe_float(closed.get("cost_lamports") or pos.get("cost_lamports"))
    out = _safe_float(closed.get("out_lamports"))
    sol_mult = _safe_float(closed.get("sol_multiple"))
    if sol_mult is None and cost and out is not None and cost > 0:
        sol_mult = out / cost
    score_at_entry = None
    if buy is not None:
        score_at_entry = buy.get("score_at_entry")
        if score_at_entry is None:
            score_at_entry = buy.get("score")
    buy_ok = bool(buy) and (
        (matched_by == "position_id")
        or (matched_by == "mint_fallback" and buy.get("mint") == mint)
    )
    econ = estimate_exit_economics(pos, closed, exit_quote, sol_usd=sol_usd)
    if position_id:
        closed["position_id"] = position_id
    _append_event(
        {
            "event": "close",
            "ts": time.time(),
            "decision": "closed",
            "position_id": position_id,
            "detect_id": (buy or {}).get("detect_id") if buy_ok else None,
            "match_method": matched_by,
            "mint": mint,
            "symbol": closed.get("symbol") or pos.get("symbol"),
            "pair": pos.get("pair") or (buy or {}).get("pair"),
            "entry_price_usd": _safe_float(
                closed.get("entry_price") or pos.get("entry_price") or (buy or {}).get("entry_price_usd")
            ),
            "exit_price_usd": _safe_float(closed.get("exit_price") or pos.get("last_price")),
            "entry_ts": _safe_float(pos.get("opened_at") or (buy or {}).get("entry_ts")),
            "exit_ts": time.time(),
            "exit_reason": closed.get("reason"),
            "size_usd": _safe_float(closed.get("size_usd") or pos.get("size_usd")),
            "cost_lamports": cost,
            "out_lamports": out,
            "sol_multiple": sol_mult,
            "pnl_sol": econ.get("pnl_gross_sol"),
            "listed_multiple": _safe_float(closed.get("listed_multiple")),
            "score_at_entry": score_at_entry if buy_ok else None,
            "buy_signature": (buy or {}).get("buy_signature") if buy_ok else None,
            "buy_event_matched": bool(buy_ok),
            "m5_buys_at_entry": pos.get("m5_buys")
            if pos.get("m5_buys") is not None
            else (buy or {}).get("m5_buys"),
            "m5_sells_at_entry": pos.get("m5_sells")
            if pos.get("m5_sells") is not None
            else (buy or {}).get("m5_sells"),
            "m5_volume_at_entry": pos.get("m5_volume")
            if pos.get("m5_volume") is not None
            else (buy or {}).get("m5_volume_usd"),
            "m5_change_at_entry": pos.get("m5_change")
            if pos.get("m5_change") is not None
            else (buy or {}).get("m5_change_pct"),
            "liquidity_at_entry": (buy or {}).get("liquidity_at_entry") if buy_ok else None,
            "sell_signature": closed.get("sell_signature"),
            "slippage_est_bps": econ.get("slippage_est_bps_exit"),
            "slippage_bps_is_estimate": True,
            "mode": "demo",
            **econ,
        }
    )


# Evidence live ~00:44: 15m past_grace 14 vs exact 2 /10m while due cluster
# minute+2 =12 jobs; 5m/15m jitter was only 0–14s → stampede under RPM~6.
# Wider spread for long-grace horizons; keep 1m/5m modest (grace 90s).
JITTER_SPAN_SEC = {60: 20, 120: 15, 180: 18, 300: 25, 900: 90, 1800: 120}


def _schedule_jitter(mint: str, offset: int) -> float:
    """Spread due times so many mints do not stampede Gecko together."""
    span = int(JITTER_SPAN_SEC.get(int(offset), 30))
    span = max(1, span)
    return float(abs(hash(f"{mint}|{offset}")) % span)


def _job_is_protected(job: dict) -> bool:
    return int(job.get("offset_sec") or 0) in PROTECTED_OFFSETS


def _job_is_reserved(job: dict) -> bool:
    return int(job.get("offset_sec") or 0) in RESERVED_OFFSETS


def _job_is_protected_or_reserved(job: dict) -> bool:
    """5m/15m protected + 30m reserve — not sacrificed for ordinary capacity."""
    return _job_is_protected(job) or _job_is_reserved(job)


def _eviction_rank(job: dict, now: float) -> tuple:
    """Higher rank = more eligible to evict under capacity pressure.

    Prefer evicting unprotected horizons and already-stale / most-late jobs so
    old backlog cannot monopolize the queue at the expense of fresh 5m/15m.
    Fresh 30m reserve jobs rank as protected (not free victims).
    """
    offset = int(job.get("offset_sec") or 0)
    # 0 = hard to evict (protected or reserved); 1 = eligible unprotected.
    protected = 0 if (offset in PROTECTED_OFFSETS or offset in RESERVED_OFFSETS) else 1
    late = _job_lateness_now(job, now)
    late_v = float(late) if late is not None else -1e18
    stale = 1 if _is_job_stale(job, now) else 0
    # Lower FOLLOW_PRIORITY index = more important; invert for eviction.
    prio = int(job.get("priority") or _priority_rank(offset))
    return (protected, stale, late_v, prio, -float(job.get("due_ts") or 0))


def _capacity_eviction_event(job: dict, reason: str, now: float) -> dict:
    """Terminal observation for an evicted job — never a negative performance label."""
    detect_ts = float(job.get("base_ts") or 0)
    offset_sec = int(job.get("offset_sec") or 0)
    target_ts = detect_ts + offset_sec if detect_ts > 0 else None
    lateness = round(now - target_ts, 3) if target_ts is not None else None
    return {
        "event": "followup",
        "ts": now,
        "fetched_ts": now,
        "mint": job.get("mint"),
        "symbol": job.get("symbol"),
        "pair": job.get("pair"),
        "offset_sec": offset_sec,
        "base_ts": job.get("base_ts"),
        "detect_ts": detect_ts if detect_ts > 0 else job.get("base_ts"),
        "detect_id": job.get("detect_id"),
        "target_ts": target_ts,
        "lateness_seconds": lateness,
        "timing_class": "very_late" if lateness is not None else None,
        "decision": "followup_refused",
        "schema_version": job.get("schema_version") or FOLLOW_SCHEMA_VERSION,
        "legacy": bool(job.get("legacy")),
        "ref_price_usd": _safe_float(job.get("ref_price_usd")),
        "price_reference": _safe_float(job.get("ref_price_usd")),
        "price_measured": None,
        "ref_liquidity_usd": _safe_float(job.get("ref_liquidity_usd")),
        "price_change_pct_from_detect": None,
        "liquidity_change_pct_from_detect": None,
        "status": "unavailable",
        "reason": reason,
        "label_quality": "abandoned_queue_capacity",
        "label_exact": False,
        "label_usable": False,
        "attempts": int(job.get("attempts") or 0),
        "price_usd": None,
        "price_status": "unavailable",
        "liquidity_usd": None,
        "liquidity_status": "unavailable",
    }


def _open_counts_by_horizon(open_jobs: list) -> dict[int, int]:
    counts = {int(o): 0 for o in FOLLOW_OFFSETS_SEC}
    for p in open_jobs:
        off = int(p.get("offset_sec") or 0)
        if off in counts:
            counts[off] += 1
    return counts


def _effective_min_keep(offset: int, max_pending: int | None = None) -> int:
    """Scale MIN_KEEP with MAX_PENDING (tests may lower cap temporarily)."""
    mp = int(max_pending if max_pending is not None else MAX_PENDING)
    base = int(HORIZON_MIN_KEEP.get(int(offset), 0))
    soft = int(HORIZON_SOFT_QUOTA.get(int(offset), mp))
    scaled = int(base * mp / 200) if mp > 0 else 0
    # Never reserve more than soft-1 when soft>0.
    if soft > 0:
        scaled = min(scaled, soft - 1)
    return max(0, scaled)


def _effective_soft_quota(offset: int, max_pending: int | None = None) -> int:
    mp = int(max_pending if max_pending is not None else MAX_PENDING)
    soft = int(HORIZON_SOFT_QUOTA.get(int(offset), mp))
    return max(0, int(soft * mp / 200)) if mp != 200 else soft


def _pick_quota_victim(
    open_jobs: list,
    new_offset: int,
    now: float,
) -> tuple[dict | None, str | None]:
    """Pick an eviction victim using soft quotas + MIN_KEEP (never silent).

    Fresh 30m reserve jobs are not sacrificed to admit 5m/15m/1m. Evidence
    (post Opt V1): 30m was mass-evicted as ``evicted_unprotected_for_protected``
    before due_ts → 0 measured_on_time @30m despite open slots.
    """
    counts = _open_counts_by_horizon(open_jobs)
    ranked: list[tuple[tuple, dict]] = []
    for cand in open_jobs:
        if cand.get("claimed") or cand.get("done"):
            continue
        off = int(cand.get("offset_sec") or 0)
        keep = _effective_min_keep(off)
        if counts.get(off, 0) <= keep:
            continue
        stale = 1 if _is_job_stale(cand, now) else 0
        # Reserve guard: keep not-yet-due 30m up to soft quota (including 30m→30m).
        # Over soft quota, protected 5m/15m may reclaim future 30m seats — evidence:
        # open 1800≈89 vs soft 40 starved short-horizon grace fetches.
        # Never sacrifice 30m still within on_time grace.
        if off in RESERVED_OFFSETS and not stale:
            due_ts = float(cand.get("due_ts") or 0)
            soft_r = _effective_soft_quota(off)
            if due_ts > now:
                if counts.get(off, 0) <= soft_r:
                    continue
                if int(new_offset) not in PROTECTED_OFFSETS:
                    continue
            else:
                late = _job_lateness_now(cand, now)
                if late is not None and float(late) <= _on_time_grace(off):
                    continue
                # Overdue past grace but not stale: only another 30m admit may displace.
                if int(new_offset) not in RESERVED_OFFSETS:
                    continue
        soft = _effective_soft_quota(off)
        over = counts.get(off, 0) - soft
        late = float(_job_lateness_now(cand, now) or -1e9)
        # Prefer victims over soft quota; then stale; then most late.
        # Slightly prefer evicting non-reserved/non-protected when overages equal.
        protect = 1 if (off in PROTECTED_OFFSETS or off in RESERVED_OFFSETS) else 0
        ranked.append(((over, stale, late, -protect), cand))
    if not ranked:
        return None, None
    ranked.sort(key=lambda x: x[0], reverse=True)
    best_over, victim = ranked[0][0][0], ranked[0][1]
    v_off = int(victim.get("offset_sec") or 0)
    # Belt: never return under-quota fresh / still-on-time 30m as victim.
    # Over soft quota, protected admits may reclaim future 30m only.
    # Note: negative lateness (not yet due) must NOT count as on_time grace.
    if v_off in RESERVED_OFFSETS and not _is_job_stale(victim, now):
        v_due = float(victim.get("due_ts") or 0)
        v_late = _job_lateness_now(victim, now)
        soft_r = _effective_soft_quota(v_off)
        counts_r = _open_counts_by_horizon(open_jobs)
        if v_due > now:
            if counts_r.get(v_off, 0) <= soft_r or int(new_offset) not in PROTECTED_OFFSETS:
                return None, None
        elif v_late is not None and float(v_late) <= _on_time_grace(v_off):
            return None, None
    if new_offset in RESERVED_OFFSETS:
        return victim, "evicted_for_30m_reserve"
    # Protected may only displace truly unprotected (not 30m reserve).
    if new_offset in PROTECTED_OFFSETS and v_off not in PROTECTED_OFFSETS and v_off not in RESERVED_OFFSETS:
        return victim, "evicted_unprotected_for_protected"
    if new_offset in PROTECTED_OFFSETS and v_off in RESERVED_OFFSETS and _is_job_stale(victim, now):
        return victim, "evicted_stale_reserved_for_protected"
    if best_over > 0:
        return victim, "evicted_over_quota_for_balance"
    if _is_job_stale(victim, now):
        return victim, "evicted_stale_protected_for_fresh"
    return victim, "evicted_for_capacity"


def _admit_job_with_capacity(
    pending: list,
    completed: set,
    job: dict,
    metrics: dict,
    now: float,
) -> tuple[bool, dict | None]:
    """Try to admit one job. Returns (admitted, eviction_event_or_None).

    Never silently deletes: refusals/evictions are counted with an explicit reason.
    Soft quotas + MIN_KEEP balance 1m/5m/15m/30m; MAX_PENDING unchanged.
    """
    offset = int(job.get("offset_sec") or 0)
    key = _completed_key(job.get("mint") or "", offset)
    if key in completed:
        return False, None
    if any(
        p.get("mint") == job.get("mint") and int(p.get("offset_sec") or 0) == offset
        for p in pending
    ):
        return False, None

    open_jobs = [p for p in pending if not p.get("done")]
    counts_open = _open_counts_by_horizon(open_jobs)
    soft_here = _effective_soft_quota(offset)
    # Hard soft for 30m even under MAX_PENDING — replaces proactive 30m trim.
    # Evidence: trim@40 abandoned ~24/15m futures while 30m TRAIN gap stayed largest.
    if offset in RESERVED_OFFSETS and counts_open.get(offset, 0) >= soft_here:
        _bump_metric(metrics, "followups_refused")
        _bump_reason(metrics, "queue_horizon_quota")
        _bump_horizon(metrics, "jobs_refused_by_horizon", offset)
        _bump_metric(metrics, "jobs_refused_horizon_quota")
        return False, None
    if len(open_jobs) < MAX_PENDING:
        pending.append(job)
        return True, None

    protected_new = offset in PROTECTED_OFFSETS
    reserved_new = offset in RESERVED_OFFSETS
    victim = None
    reason = None

    # Quota-aware eviction for protected, reserved (30m), or any over-quota rebalance.
    if protected_new or reserved_new:
        victim, reason = _pick_quota_victim(open_jobs, offset, now)
        if victim is None and protected_new:
            # Legacy fallback: displace unprotected / stale protected.
            # Never take fresh 30m reserve seats here.
            victims = sorted(open_jobs, key=lambda p: _eviction_rank(p, now), reverse=True)
            for cand in victims:
                if cand.get("claimed"):
                    continue
                counts = _open_counts_by_horizon(open_jobs)
                coff = int(cand.get("offset_sec") or 0)
                if counts.get(coff, 0) <= _effective_min_keep(coff):
                    continue
                if _job_is_reserved(cand) and not _is_job_stale(cand, now):
                    continue
                if not _job_is_protected_or_reserved(cand):
                    victim = cand
                    reason = "evicted_unprotected_for_protected"
                    break
            if victim is None:
                for cand in victims:
                    if cand.get("claimed"):
                        continue
                    if _is_job_stale(cand, now):
                        counts = _open_counts_by_horizon(open_jobs)
                        coff = int(cand.get("offset_sec") or 0)
                        if counts.get(coff, 0) <= _effective_min_keep(coff):
                            continue
                        victim = cand
                        reason = "evicted_stale_protected_for_fresh"
                        break

    if victim is not None:
        v_off = int(victim.get("offset_sec") or 0)
        # Absolute safety: never delete under-quota fresh / still-on-time 30m.
        # Over soft quota, protected may reclaim future 30m (see _pick_quota_victim).
        if v_off in RESERVED_OFFSETS and not _is_job_stale(victim, now):
            due_ts = float(victim.get("due_ts") or 0)
            late = _job_lateness_now(victim, now)
            soft_r = _effective_soft_quota(v_off)
            counts_r = _open_counts_by_horizon(open_jobs)
            if due_ts > now and (
                counts_r.get(v_off, 0) <= soft_r or offset not in PROTECTED_OFFSETS
            ):
                victim = None
                reason = None
            elif due_ts <= now and late is not None and float(late) <= _on_time_grace(v_off):
                victim = None
                reason = None

    if victim is None:
        refuse_reason = (
            "queue_full_protected"
            if protected_new
            else ("queue_full_reserved_30m" if reserved_new else "queue_full_unprotected")
        )
        counts = _open_counts_by_horizon(open_jobs)
        soft = _effective_soft_quota(offset)
        if counts.get(offset, 0) >= soft:
            refuse_reason = "queue_horizon_quota"
            _bump_metric(metrics, "jobs_refused_horizon_quota")
        _bump_metric(metrics, "followups_refused")
        _bump_reason(metrics, refuse_reason)
        _bump_horizon(metrics, "jobs_refused_by_horizon", offset)
        return False, None

    pending.remove(victim)
    completed.add(_completed_key(victim.get("mint") or "", int(victim.get("offset_sec") or 0)))
    _bump_metric(metrics, "followups_refused")
    _bump_reason(metrics, reason or "evicted_for_capacity")
    _bump_horizon(metrics, "jobs_refused_by_horizon", int(victim.get("offset_sec") or 0))
    _bump_metric(metrics, "jobs_abandoned")
    _bump_metric(metrics, "jobs_abandoned_queue_capacity")
    if reason == "evicted_for_30m_reserve":
        _bump_metric(metrics, "jobs_evicted_for_30m_reserve")
    if reason == "evicted_over_quota_for_balance":
        _bump_metric(metrics, "jobs_evicted_over_quota")
    pending.append(job)
    return True, _capacity_eviction_event(victim, reason or "evicted_for_capacity", now)


def _grace_due_count_from_pending(pending: list, now: float) -> int:
    """In-grace due ready jobs from an already-loaded pending list (no I/O lock)."""
    n = 0
    for job in pending:
        if job.get("done") or job.get("claimed"):
            continue
        if float(job.get("due_ts") or 0) > now:
            continue
        if float(job.get("next_attempt_ts") or 0) > now:
            continue
        if _within_on_time_grace(job, now):
            n += 1
    return n


def _min_grace_remaining_from_pending(pending: list, now: float) -> float | None:
    """Shortest on_time grace remaining among ready in-grace jobs (no _lock)."""
    best: float | None = None
    for job in pending:
        if job.get("done") or job.get("claimed"):
            continue
        if float(job.get("due_ts") or 0) > now:
            continue
        if float(job.get("next_attempt_ts") or 0) > now:
            continue
        if not _within_on_time_grace(job, now):
            continue
        rem = _grace_remaining_sec(job, now)
        if rem is None or rem >= 1e17:
            continue
        if best is None or float(rem) < best:
            best = float(rem)
    return best


def _hard_yield_from_pending_locked(pending: list, now: float) -> bool:
    """Mirror `label_salvage_pressure(now) >= 2` without re-taking `_lock`."""
    grace_n = _grace_due_count_from_pending(pending, now)
    if grace_n < int(GRACE_BURST_MIN):
        return False
    min_rem = _min_grace_remaining_from_pending(pending, now)
    with _http_lock:
        starved = float(_last_429_ts or 0) > 0 and float(_last_429_ts) >= float(
            _last_ok_ts or 0
        )
        if now < _cooldown_until:
            rate_rem = 0
        else:
            _prune_req_window(now)
            cap = int(
                max(ADAPTIVE_MIN_RPM, min(float(MAX_REQ_PER_MIN), _adaptive_target_rpm))
            )
            cap = max(1, min(MAX_REQ_PER_MIN, cap))
            rate_rem = max(0, cap - len(_req_times))
    if grace_n >= int(PAUSE_ADMIT_GRACE_MIN) and starved:
        return True
    if (
        min_rem is not None
        and 0.0 < float(min_rem) < float(DYING_GRACE_SETTLE_REM_SEC)
    ):
        return True
    if rate_rem <= 0:
        return True
    return False


def _pause_new_admits_for_salvage_locked(pending: list, now: float) -> bool:
    """True → skip scheduling new followups so RPM drains current grace.

    Caller must hold `_lock`. Aligned with scan hard yield — evidence: adaptive
    11–12 + grace≥8 starved still admitted while page1 was skipped.
    """
    return _hard_yield_from_pending_locked(pending, now)


def _schedule_followups(
    mint: str,
    symbol,
    pair: str,
    base_ts: float,
    ref_price=None,
    ref_liquidity=None,
    detect_id: str | None = None,
    source: str = "detect",
) -> dict:
    """At most one job per (mint, offset). Horizons from detect base_ts.

    Capacity: protect 5m/15m; count every refusal/eviction with an explicit reason.
    """
    created = 0
    refused = 0
    eviction_events: list[dict] = []
    now = time.time()
    with _lock:
        state = _load_follow_state()
        metrics = _ensure_metrics(state)
        pending = state.get("pending") or []
        completed = set(state.get("completed") or [])
        if source == "detect":
            _bump_metric(metrics, "detects_eligible")
            _bump_metric(metrics, "detects_first")
            _bump_metric(metrics, "scheduled_from_detect")
        elif source == "refuse":
            _bump_metric(metrics, "scheduled_from_refuse")
        elif source == "buy":
            _bump_metric(metrics, "scheduled_from_buy")

        # Haute liq (≥ paper MIN_LIQ): densifier 5m entry_ok — skip 15m/30m qui
        # consomment RPM/soft seats (evidence: hi-liq NO_FU 60/112 sur 300 detects
        # alors que pending dilué 1m/5m/15m/30m). Path 120/180 kept for MTM marks.
        try:
            ref_liq_f = float(ref_liquidity) if ref_liquidity is not None else 0.0
        except (TypeError, ValueError):
            ref_liq_f = 0.0
        paper_liq = ref_liq_f >= float(PAPER_ENTRY_LIQ_USD)

        # Detect: label+path horizons. Refuse: optional documented skip of 1m (sampling).
        schedule_offsets = list(FOLLOW_OFFSETS_SEC)
        if source == "refuse" and SAMPLE_REFUSE_SKIP_1M:
            schedule_offsets = [o for o in schedule_offsets if int(o) != 60]
            _bump_metric(metrics, "sample_refuse_skip_1m")
        if paper_liq:
            schedule_offsets = [
                o for o in schedule_offsets if int(o) in (60, 120, 180, 300)
            ]
            _bump_metric(metrics, "paper_liq_skip_long_horizons")

        # Salvage pause blocks new admits, but never starves 5m (IA pro) then 1m
        # below MIN_KEEP — paper edge + SHORT_CAPABLE target 5m/1m exacts.
        # Path 120/180 (2026-11-21): under pause keep MIN_KEEP seats; paper_liq
        # also tries path (parity with 5m) so dual/Y43 detects get marks while
        # short labels land. Soft quota still caps via _admit_job_with_capacity.
        # Grace/windows unchanged (no dishonest on_time widening).
        pause_salvage = _pause_new_admits_for_salvage_locked(pending, now)
        open_1m = sum(
            1
            for p in pending
            if not p.get("done") and int(p.get("offset_sec") or 0) == 60
        )
        open_5m = sum(
            1
            for p in pending
            if not p.get("done") and int(p.get("offset_sec") or 0) == 300
        )
        open_120 = sum(
            1
            for p in pending
            if not p.get("done") and int(p.get("offset_sec") or 0) == 120
        )
        open_180 = sum(
            1
            for p in pending
            if not p.get("done") and int(p.get("offset_sec") or 0) == 180
        )
        allow_1m_under_pause = open_1m < int(_effective_min_keep(60))
        allow_5m_under_pause = open_5m < int(_effective_min_keep(300))
        allow_120_under_pause = open_120 < int(_effective_min_keep(120))
        allow_180_under_pause = open_180 < int(_effective_min_keep(180))
        # Haute liq: toujours tenter un siège 5m (+ path) même sous salvage pause.
        allow_5m_paper_liq = paper_liq
        allow_path_paper_liq = paper_liq

        for offset in schedule_offsets:
            key = _completed_key(mint, offset)
            if key in completed:
                continue
            if any(
                p.get("mint") == mint and int(p.get("offset_sec") or 0) == int(offset)
                for p in pending
            ):
                continue
            if pause_salvage and not (
                (
                    int(offset) == 300
                    and (allow_5m_under_pause or allow_5m_paper_liq)
                )
                or (int(offset) == 60 and allow_1m_under_pause)
                or (
                    int(offset) == 120
                    and (allow_120_under_pause or allow_path_paper_liq)
                )
                or (
                    int(offset) == 180
                    and (allow_180_under_pause or allow_path_paper_liq)
                )
            ):
                refused += 1
                _bump_metric(metrics, "followups_refused")
                _bump_reason(metrics, "salvage_pause_new_admits")
                _bump_horizon(metrics, "jobs_refused_by_horizon", offset)
                continue
            due = float(base_ts) + int(offset) + _schedule_jitter(mint, int(offset))
            job = {
                "mint": mint,
                "symbol": symbol,
                "pair": pair,
                "offset_sec": int(offset),
                "due_ts": due,
                "base_ts": float(base_ts),
                "ref_price_usd": _safe_float(ref_price),
                "ref_liquidity_usd": _safe_float(ref_liquidity),
                "schema_version": FOLLOW_SCHEMA_VERSION,
                "legacy": False,
                "done": False,
                "attempts": 0,
                "detect_id": detect_id,
                "source": source,
                "opt_version": COLLECTION_OPT_VERSION,
                "priority": FOLLOW_PRIORITY.index(int(offset))
                if int(offset) in FOLLOW_PRIORITY
                else 99,
            }
            admitted, ev_event = _admit_job_with_capacity(
                pending, completed, job, metrics, now
            )
            if admitted:
                created += 1
                _bump_metric(metrics, "followups_created")
                _bump_horizon(metrics, "jobs_created_by_horizon", offset)
                if int(offset) == 60:
                    allow_1m_under_pause = False  # one 1m seat per mint; refresh keep next call
                if int(offset) == 300:
                    allow_5m_under_pause = False
                if int(offset) == 120:
                    allow_120_under_pause = False
                if int(offset) == 180:
                    allow_180_under_pause = False
                if ev_event is not None:
                    eviction_events.append(ev_event)
                    refused += 1
            else:
                # Duplicate/completed already skipped above; here = capacity refuse.
                if key not in completed and not any(
                    p.get("mint") == mint and int(p.get("offset_sec") or 0) == int(offset)
                    for p in pending
                ):
                    refused += 1

        # Drop finished jobs promptly (events already written); keep a small tail.
        open_only = [p for p in pending if not p.get("done")]
        done_only = [p for p in pending if p.get("done")]
        done_only.sort(key=lambda p: float(p.get("due_ts") or 0), reverse=True)
        pending = open_only + done_only[:40]
        state["pending"] = pending
        state["completed"] = list(completed)
        if len(state["completed"]) > 2000:
            state["completed"] = state["completed"][-2000:]
        metrics["jobs_pending_last"] = len([p for p in pending if not p.get("done")])
        _save_follow_state(state)

    for ev in eviction_events:
        _append_event(ev)
        # Mark completed key already added inside lock; ensure finish path consistency.
    return {"created": created, "refused": refused, "evictions": len(eviction_events)}


def _demo_gecko_cooldown_cap(seconds: float) -> float:
    """Démo rentabilité: pin idle/grace ne doit pas remonter le cd au-delà du cap."""
    if (os.getenv("DEMO") or "").strip().lower() not in {"1", "yes", "true"}:
        return float(seconds)
    raw = (os.getenv("DEMO_GECKO_COOLDOWN_MAX_SEC") or "").strip()
    if not raw or raw.lower() in {"off", "no", "false"}:
        return float(seconds)
    try:
        return min(float(seconds), max(5.0, float(raw)))
    except ValueError:
        return float(seconds)


def _set_cooldown(seconds: float) -> None:
    global _cooldown_until
    seconds = _demo_gecko_cooldown_cap(seconds)
    with _http_lock:
        _cooldown_until = max(_cooldown_until, time.time() + float(seconds))


def http_cooldown_remaining(now: float | None = None) -> float:
    """Seconds left on Gecko HTTP cooldown after 429 (0 if clear)."""
    now = float(now if now is not None else time.time())
    with _http_lock:
        return max(0.0, float(_cooldown_until) - now)


def _prune_req_window(now: float | None = None) -> None:
    """Keep only timestamps inside the last 60 seconds (caller holds _http_lock)."""
    now = float(now if now is not None else time.time())
    while _req_times and now - _req_times[0] > 60.0:
        _req_times.pop(0)


def _effective_rpm_cap() -> int:
    """Adaptive target, hard-capped at MAX_REQ_PER_MIN."""
    with _http_lock:
        cap = int(max(ADAPTIVE_MIN_RPM, min(float(MAX_REQ_PER_MIN), _adaptive_target_rpm)))
        return max(1, min(MAX_REQ_PER_MIN, cap))


def _rate_window_count() -> int:
    now = time.time()
    with _http_lock:
        _prune_req_window(now)
        return len(_req_times)


def _rate_remaining() -> int:
    """Slots left in the sliding 60s window under the adaptive cap."""
    now = time.time()
    with _http_lock:
        if now < _cooldown_until:
            return 0
        _prune_req_window(now)
        cap = int(max(ADAPTIVE_MIN_RPM, min(float(MAX_REQ_PER_MIN), _adaptive_target_rpm)))
        cap = max(1, min(MAX_REQ_PER_MIN, cap))
        return max(0, cap - len(_req_times))


def _absolute_rate_remaining(now: float | None = None) -> int:
    """Slots left under MAX_REQ_PER_MIN (ignores adaptive + cooldown)."""
    now = float(now if now is not None else time.time())
    with _http_lock:
        _prune_req_window(now)
        return max(0, int(MAX_REQ_PER_MIN) - len(_req_times))


def _rate_allow_salvage() -> bool:
    """One probe over adaptive rem for in-grace salvage claims.

    Evidence @08:04: rem=0 zeroed burst. @08:13: cooldown-only bypass when
    dying still left p50 at grace edge. @08:16 salvage1c: grace_due=5, rem=0,
    cd~10s, late~25–30 (not yet dying) → 0 HTTP for >90s. Salvage therefore
    ignores cooldown and only honors absolute MAX_REQ_PER_MIN.
    """
    global _http_deferred_count
    now = time.time()
    with _http_lock:
        _prune_req_window(now)
        if len(_req_times) >= int(MAX_REQ_PER_MIN):
            _http_deferred_count += 1
            return False
        _req_times.append(now)
        return True


def _claim_fetch_budget(grace_ready: int, now: float) -> int:
    """How many due jobs to claim this tick (grace salvage aware)."""
    rem = int(_rate_remaining())
    abs_rem = int(_absolute_rate_remaining(now))
    with _http_lock:
        last_429 = float(_last_429_ts or 0)
        last_ok = float(_last_ok_ts or 0)
    post_429 = last_429 > 0 and last_429 >= last_ok
    grace_n = int(grace_ready)
    if post_429 and grace_n >= int(GRACE_BURST_MIN):
        burst = int(_effective_grace_burst_fetch_cap(grace_ready, now))
        if rem > 0:
            return min(int(MAX_FETCH_PER_TICK), rem, burst)
        # rem=0 would previously zero the whole burst; allow 1 under absolute ceil.
        return 1 if abs_rem > 0 else 0
    # Evidence @08:07: grace_due=4 < BURST_MIN=5 → salvage never armed, 1m_n=0.
    # Single in-grace seat still deserves one absolute-ceiling probe.
    if post_429 and grace_n >= 1 and rem <= 0 and abs_rem > 0:
        return 1
    if post_429:
        return min(1, rem, int(MAX_FETCH_PER_TICK))
    # Evidence 2026-11-20 phase27: backfill paper-liq 5m overdue 19× attempts=0 —
    # adaptive rem=0 (scan ate RPM) returned claim budget 0 even with abs_rem>0
    # and in-grace paper seats → entry_ok famine despite backfill.
    if rem <= 0 and abs_rem > 0 and grace_n >= 1:
        return 1
    return min(int(MAX_FETCH_PER_TICK), rem)


def _rate_allow() -> bool:
    """Consume one slot if under adaptive cap on a real 60s sliding window."""
    global _http_deferred_count
    now = time.time()
    bumped = _maybe_idle_recover_rpm(now)
    if bumped:
        # Evidence: bump 5→6 then immediate Gecko 429 halved back to floor forever.
        # Exception: grace empty — deferring here stalls detect scan (entry_ok famine)
        # while nothing is salvageable. Climb and proceed.
        try:
            grace_n = int(count_grace_due(now))
        except Exception:
            grace_n = 0
        if grace_n > 0:
            _set_cooldown(float(ADAPTIVE_IDLE_SETTLE_SEC))
            _http_deferred_count += 1
            return False
    with _http_lock:
        if now < _cooldown_until:
            _http_deferred_count += 1
            return False
        _prune_req_window(now)
        cap = int(max(ADAPTIVE_MIN_RPM, min(float(MAX_REQ_PER_MIN), _adaptive_target_rpm)))
        cap = max(1, min(MAX_REQ_PER_MIN, cap))
        # Absolute hard stop even if adaptive miscomputed.
        hard = min(cap, MAX_REQ_PER_MIN)
        if len(_req_times) >= hard:
            _http_deferred_count += 1
            return False
        _req_times.append(now)
        return True


def _note_http_429() -> None:
    """Adaptive slowdown after 429 — never invents a performance label."""
    global _adaptive_target_rpm, _ok_streak, _last_429_ts, _http_429_count

    now = time.time()
    with _http_lock:
        _http_429_count += 1
        _ok_streak = 0
        _last_429_ts = now
        # First probe right after an idle climb: cooldown only (don't undo +1).
        recent_idle = (
            _last_idle_recover_ts > 0
            and (now - float(_last_idle_recover_ts))
            < (float(ADAPTIVE_IDLE_SETTLE_SEC) + 5.0)
        )
        if not recent_idle:
            # Evidence: at low RPM, *0.5 snaps 6→3→floor5 and traps oscillation 5↔6.
            # Soft −1 below 10 preserves climb progress.
            if float(_adaptive_target_rpm) <= 10.0:
                _adaptive_target_rpm = max(
                    ADAPTIVE_MIN_RPM, float(_adaptive_target_rpm) - 1.0
                )
            else:
                _adaptive_target_rpm = max(ADAPTIVE_MIN_RPM, _adaptive_target_rpm * 0.5)
        target = _adaptive_target_rpm
    # Cooldown scales with reduced target (more severe when target already low).
    wait = min(60.0, max(15.0, 45.0 / max(target, 1.0)))
    # Cap démo appliqué dans _set_cooldown (après bumps grace/idle).
    # Low-band: full idle settle avoids 5↔6 thrash — BUT not when many in-grace
    # jobs are waiting (evidence: 13×15m grace + cd~40s → past_grace 15 vs on_time 2
    # in w15 under v1_burst_keeps_urgency). Salvage uses 20s floor instead.
    if float(target) <= float(ADAPTIVE_LOWBAND_RPM) + 0.01:
        try:
            grace_n = int(count_grace_due())
        except Exception:
            grace_n = 0
        if grace_n >= int(GRACE_BURST_MIN):
            wait = max(wait, 20.0)
            # Distinct from short-settle: when seats die before the 20s floor,
            # leave room for one more probe (still ≥ dying floor).
            try:
                min_rem = min_grace_remaining_due(now)
            except Exception:
                min_rem = None
            if (
                min_rem is not None
                and 0.0 < float(min_rem) < float(DYING_GRACE_SETTLE_REM_SEC)
            ):
                compressed = max(
                    float(DYING_GRACE_SETTLE_FLOOR_SEC),
                    float(min_rem) - 5.0,
                )
                wait = max(
                    float(DYING_GRACE_SETTLE_FLOOR_SEC),
                    min(float(wait), compressed),
                )
        elif grace_n <= 0:
            # No in-grace jobs: full idle-recover pin (45s) starved detect scan
            # (deferred_shared_rate loops, entry_ok flat). Keep short settle only.
            wait = max(wait, 12.0)
        else:
            wait = max(wait, float(ADAPTIVE_IDLE_RECOVER_SEC))
    _set_cooldown(wait)


def _note_http_ok() -> None:
    """Progressive recovery toward MAX_REQ_PER_MIN after clean successes."""
    global _adaptive_target_rpm, _ok_streak, _http_ok_count, _last_ok_ts
    with _http_lock:
        _http_ok_count += 1
        _last_ok_ts = time.time()
        _ok_streak += 1
        if _ok_streak >= ADAPTIVE_OK_STREAK_FOR_BUMP:
            _adaptive_target_rpm = min(float(MAX_REQ_PER_MIN), _adaptive_target_rpm + 1.0)
            _ok_streak = 0


def count_grace_due(now: float | None = None) -> int:
    """Open in-grace due jobs (ready to become measured_on_time)."""
    now = float(now if now is not None else time.time())
    with _lock:
        state = _load_follow_state()
        pending = state.get("pending") or []
        n = 0
        for job in pending:
            if job.get("done") or job.get("claimed"):
                continue
            if float(job.get("due_ts") or 0) > now:
                continue
            if float(job.get("next_attempt_ts") or 0) > now:
                continue
            if _within_on_time_grace(job, now):
                n += 1
        return n


def min_grace_remaining_due(now: float | None = None) -> float | None:
    """Shortest remaining on_time grace among ready due jobs, or None."""
    now = float(now if now is not None else time.time())
    with _lock:
        state = _load_follow_state()
        pending = state.get("pending") or []
        best: float | None = None
        for job in pending:
            if job.get("done") or job.get("claimed"):
                continue
            if float(job.get("due_ts") or 0) > now:
                continue
            if float(job.get("next_attempt_ts") or 0) > now:
                continue
            if not _within_on_time_grace(job, now):
                continue
            rem = _grace_remaining_sec(job, now)
            if rem is None or rem >= 1e17:
                continue
            if best is None or float(rem) < best:
                best = float(rem)
        return best


def label_salvage_pressure(now: float | None = None) -> int:
    """How hard detect/scan should yield Gecko HTTP to label salvage.

    0 = normal scan (pages 1+2)
    1 = soft yield (page 1 only)
    2 = hard yield (skip new_pools this cycle)

    Evidence (v1_single_flight_until_ok ~5min): follow ok_rt=0 / 429_rt=9 while
    demo.log showed scan page1 HTTP 200 + page2 HTTP 429 outside this limiter;
    15m/30m grace due ~9+15 waiting; w15 15m past_grace 44 / on_time 0.
    """
    now = float(now if now is not None else time.time())
    grace_n = count_grace_due(now)
    try:
        min_rem = min_grace_remaining_due(now)
    except Exception:
        min_rem = None
    with _http_lock:
        lowband = float(_adaptive_target_rpm) <= float(ADAPTIVE_LOWBAND_RPM) + 0.01
        starved = float(_last_429_ts or 0) > 0 and float(_last_429_ts) >= float(
            _last_ok_ts or 0
        )
    # Evidence ~00:55: adaptive climbed to 11–12 (not lowband) while follow
    # ok_rt=0 / 429_rt≥2 and grace≥8 — old `lowband and starved` kept pressure=1
    # so scan page1 HTTP 200 stole Gecko quota outside the obs limiter.
    if grace_n >= 8 and starved:
        return 2
    # Evidence ~00:49: 15m rem~8.7s while scan still "page 1 only" after an OK
    # (pressure stayed 1 because not 429-starved) — page1 stole the dying seat.
    if (
        grace_n >= int(GRACE_BURST_MIN)
        and min_rem is not None
        and 0.0 < float(min_rem) < float(DYING_GRACE_SETTLE_REM_SEC)
    ):
        return 2
    # No followup slots left this minute — don't let scan burn the next window.
    if grace_n >= int(GRACE_BURST_MIN) and int(_rate_remaining()) <= 0:
        return 2
    # Soft yield only when there is something to salvage. Evidence 2026-11-20:
    # pending=0 / grace_n=0 but lowband+starved kept pressure=1 → scan page1-only
    # + deferred_shared_rate forever → zero new detects → entry_ok famine.
    if grace_n >= 5:
        return 1
    if lowband and starved and grace_n >= 1:
        return 1
    return 0


def _effective_grace_burst_fetch_cap(
    grace_ready: int,
    now: float,
    *,
    salvage_pressure: int | None = None,
) -> int:
    """Claim cap while 429 single-flight is lifted for grace jobs.

    Never call label_salvage_pressure while holding `_lock` (deadlock).
    Pass salvage_pressure when already under lock.
    """
    cap = int(GRACE_BURST_FETCH)
    if not GRACE_BURST_CONDITIONAL:
        return cap
    pressure = (
        int(salvage_pressure)
        if salvage_pressure is not None
        else int(label_salvage_pressure(now))
    )
    return int(
        effective_grace_burst_fetch(
            pressure,
            grace_ready=int(grace_ready),
            rate_remaining=int(_rate_remaining()),
            base=cap,
        )
    )


def should_yield_http_to_labels(now: float | None = None) -> bool:
    """True when detect scan should reduce/skip Gecko new_pools calls."""
    return int(label_salvage_pressure(now)) >= 1


def _maybe_idle_recover_rpm(now: float | None = None) -> bool:
    """If no 429 for ADAPTIVE_IDLE_RECOVER_SEC, climb +1 RPM (capped at 20).

    Evidence: post Opt V1, adaptive stuck at MIN=5 while 429s interrupt 8-ok streaks,
    starving exact labels. Idle recovery is additive to streak recovery.
    """
    global _adaptive_target_rpm, _last_idle_recover_ts
    now = float(now if now is not None else time.time())
    with _http_lock:
        if _adaptive_target_rpm >= float(MAX_REQ_PER_MIN):
            return False
        if _last_429_ts <= 0:
            return False
        if (now - _last_429_ts) < float(ADAPTIVE_IDLE_RECOVER_SEC):
            return False
        if _last_idle_recover_ts and (now - _last_idle_recover_ts) < float(ADAPTIVE_IDLE_RECOVER_SEC):
            return False
        _adaptive_target_rpm = min(float(MAX_REQ_PER_MIN), float(_adaptive_target_rpm) + 1.0)
        _last_idle_recover_ts = now
        return True


def _cache_get(pair: str):
    with _http_lock:
        row = _cache.get(pair)
        if not row:
            return None, False
        ts, payload = row
        if time.time() - ts > CACHE_TTL_SEC:
            return None, False
        return payload, True


def _cache_set(pair: str, payload) -> None:
    with _http_lock:
        _cache[pair] = (time.time(), payload)
        while len(_cache) > 128:
            _cache.popitem(last=False)


def clear_http_cache() -> None:
    global _cooldown_until, _adaptive_target_rpm, _ok_streak, _last_429_ts, _last_ok_ts
    global _last_idle_recover_ts, _http_429_count, _http_ok_count, _http_deferred_count
    with _http_lock:
        _cache.clear()
        _req_times.clear()
        _cooldown_until = 0.0
        _adaptive_target_rpm = float(MAX_REQ_PER_MIN)
        _ok_streak = 0
        _last_429_ts = 0.0
        _last_ok_ts = 0.0
        _last_idle_recover_ts = 0.0
        _http_429_count = 0
        _http_ok_count = 0
        _http_deferred_count = 0


def _empty_snap(status: str, reason: str, http=None, retryable: bool = False) -> dict:
    payload = {
        "status": status,
        "reason": reason,
        "retryable": bool(retryable),
        "price_usd": None,
        "price_status": "unavailable",
        "liquidity_usd": None,
        "liquidity_status": "unavailable",
        "label_quality": reason,
    }
    if http is not None:
        payload["http"] = http
    return payload


def _on_time_grace(offset_sec: int) -> float:
    """Max lateness still labeled measured_on_time.

    Evidence: under adaptive≈5 + 45s floor cooldown, a 30m job needs several
    probe attempts; the old 180s cap expelled salvageable 30m from on_time /
    pin-first before any HTTP 200 succeeded.

    Short horizons: floor 90s (was 60). Evidence post single-flight: one 429 +
    cooldown often ≥15–45s burned the entire 5m/1m on_time window → past_grace
    / stale abandon dominates measured_on_time in the 1h quality mix.
    1m: 150s (was 120) — post refuse1m @07:57 lateness p50≈123s > grace 120
    → 2/3 very_late; keep margin under 429.
    5m: 150s (was 120) — evidence 2026-11-20: 262/272 hi-liq 5m past_grace
    had lateness 120–130s (drain right after grace); paper entry_ok starved.
    15m: floor 240s (was 180) — w15 exact≈2 while 5m≈5 under same RPM.
    """
    off = float(offset_sec or 0)
    if off >= 1800:
        return max(180.0, min(360.0, 0.2 * off))  # 30m → 360s
    if off >= 900:
        return max(240.0, min(360.0, 0.2 * off))  # 15m → 240s
    if off <= 60:
        return 150.0  # 1m — above live lateness p50≈123s
    # Path 120/180: EXP-Y36 — 38/38 abandoned_past_grace (sample late≈154 > 150).
    # Wider window so MTM marks survive 429/cooldown without starving 5m (path still unprotected).
    if int(offset_sec or 0) in PATH_OFFSETS:
        return 210.0
    if off <= 300:
        return 150.0  # 5m — capture near-miss past_grace 120–130s (entry_ok)
    return max(90.0, min(180.0, 0.2 * off))


def _timing_class(lateness_sec: float, offset_sec: int) -> str:
    """on_time / late / very_late vs theoretical detect_ts + offset."""
    grace = _on_time_grace(offset_sec)
    if float(lateness_sec) <= grace:
        return "on_time"
    if float(lateness_sec) <= float(offset_sec or 0):
        return "late"
    return "very_late"


def _classify_label_quality(
    snap: dict,
    price_change,
    timing: str | None = None,
    *,
    ref_missing: bool = False,
) -> str:
    """Explicit label state — never invent performance from missing data.

    A late fetch is never labeled as an exact on-horizon measure.
    Gecko OK + missing detect ref → missing_ref_price (not price_null).
    """
    if snap.get("cache_hit") and snap.get("status") == "ok":
        # Still a real measured price if present (cache is not invention).
        pass
    status = snap.get("status")
    reason = snap.get("reason") or ""
    price_status = snap.get("price_status")
    if status == "ok" and price_status == "ok" and price_change is not None:
        if timing == "on_time":
            return "measured_on_time"
        if timing == "late":
            return "measured_late"
        if timing == "very_late":
            return "measured_very_late"
        # Fallback for callers without timing context (tests / legacy path).
        return "measured"
    if status == "ok" and price_status == "ok" and ref_missing:
        return "missing_ref_price"
    if status == "ok" and price_status == "null":
        return "price_null"
    if status == "ok" and price_change is None:
        # Prefer missing_ref over generic null when gecko price is present.
        if snap.get("price_usd") is not None and ref_missing:
            return "missing_ref_price"
        return "price_null"
    if reason == "not_found" or reason == "no_pair":
        return "pool_inaccessible"
    if reason == "http_429" or reason == "rate_limit":
        return "http_error_429"
    if str(reason).startswith("http_"):
        return "http_error"
    if reason in ("Timeout", "ConnectionError", "ConnectTimeout", "ReadTimeout", "no_response"):
        return "http_error"
    if status == "deferred":
        return "deferred"
    if reason:
        return f"unavailable_{reason}"
    return "unavailable"


def fetch_pool_snapshot(pair: str, *, already_allowed: bool = False) -> dict:
    """Gecko pool snapshot. Missing/unavailable → explicit status, no invented price.

    Collection Opt V1: one HTTP attempt per call (no busy inner 429 retry loop).
    Job-level backoff + adaptive RPM handle retries — 429 is never a neg label.
    already_allowed: caller consumed a rate slot (e.g. grace salvage under absolute
    ceiling while adaptive rem=0).
    """
    if not pair or pair == "pair":
        return _empty_snap("unavailable", "no_pair", retryable=False)
    cached, hit = _cache_get(pair)
    if hit:
        out = dict(cached or {})
        out["cache_hit"] = True
        return out
    if not already_allowed and not _rate_allow():
        return _empty_snap("deferred", "rate_limit", retryable=True)
    url = GECKO_POOL.format(address=pair)
    http_start_ts = None
    http_elapsed = 0.0
    try:
        t0 = time.time()
        http_start_ts = t0
        response = _session.get(
            url,
            headers={"accept": "application/json"},
            timeout=HTTP_TIMEOUT,
        )
        http_elapsed = time.time() - t0

        def _with_http(payload: dict) -> dict:
            if http_start_ts is not None:
                payload["http_start_ts"] = http_start_ts
                payload["http_duration_ms"] = round(http_elapsed * 1000.0, 3)
            return payload

        if response is None:
            return _with_http(_empty_snap("unavailable", "no_response", retryable=True))
        if response.status_code == 429:
            _note_http_429()
            payload = _with_http(
                _empty_snap("unavailable", "http_429", http=429, retryable=True)
            )
            payload["rate_adapt_noted"] = True
            # Evidence ~00:59: caching 429 for CACHE_TTL=45s made every later tick
            # return cache_hit http_429 → abort_http_tick with ok_rt=0 while grace
            # died (past_grace_drain). Cooldown + single-flight already stop
            # same-tick re-hits; do not poison the pair cache with 429.
            return payload
        if response.status_code == 404:
            payload = _empty_snap("unavailable", "not_found", http=404, retryable=False)
            payload["label_quality"] = "pool_inaccessible"
            _cache_set(pair, payload)
            return _with_http(payload)
        if response.status_code != 200:
            retryable = int(response.status_code) >= 500
            return _with_http(
                _empty_snap(
                    "unavailable",
                    f"http_{response.status_code}",
                    http=response.status_code,
                    retryable=retryable,
                )
            )
        data = (response.json() or {}).get("data") or {}
        attrs = data.get("attributes") or {}
        volume = attrs.get("volume_usd") or {}
        tx = attrs.get("transactions") or {}
        m5_tx = tx.get("m5") or {}
        m1_tx = tx.get("m1") or {}
        changes = attrs.get("price_change_percentage") or {}
        price = _safe_float(attrs.get("base_token_price_usd"))
        liq = _safe_float(attrs.get("reserve_in_usd"))
        price_status = "ok" if price is not None else "null"
        payload = {
            "status": "ok",
            "reason": None,
            "retryable": False,
            "price_usd": price,
            "price_status": price_status,
            "liquidity_usd": liq,
            "liquidity_status": "ok" if liq is not None else "null",
            "m1_volume_usd": _safe_float(volume.get("m1")) if isinstance(volume, dict) else None,
            "m5_volume_usd": _safe_float(volume.get("m5")) if isinstance(volume, dict) else None,
            "m5_buys": int(m5_tx.get("buys") or 0) if isinstance(m5_tx, dict) else None,
            "m5_sells": int(m5_tx.get("sells") or 0) if isinstance(m5_tx, dict) else None,
            "m1_buys": int(m1_tx.get("buys") or 0) if isinstance(m1_tx, dict) else None,
            "m1_sells": int(m1_tx.get("sells") or 0) if isinstance(m1_tx, dict) else None,
            "m5_change_pct": _safe_float(changes.get("m5")),
            "m15_change_pct": _safe_float(changes.get("m15")),
            "m30_change_pct": _safe_float(changes.get("m30")),
            "http": 200,
            "label_quality": "measured" if price is not None else "price_null",
        }
        _note_http_ok()
        _cache_set(pair, payload)
        return _with_http(payload)
    except requests.RequestException as exc:
        name = type(exc).__name__
        payload = _empty_snap("unavailable", name, retryable=True)
        if http_start_ts is not None:
            payload["http_start_ts"] = http_start_ts
            payload["http_duration_ms"] = round(http_elapsed * 1000.0, 3)
        return payload
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        payload = _empty_snap("unavailable", type(exc).__name__, retryable=False)
        if http_start_ts is not None:
            payload["http_start_ts"] = http_start_ts
            payload["http_duration_ms"] = round(http_elapsed * 1000.0, 3)
        return payload


def _followup_trace_fields(job: dict, snap: dict, fetched_ts: float) -> dict:
    """Build claim/http latency fields. Missing historical values stay absent (never invented)."""
    claim_ts = job.get("claim_ts")
    if claim_ts is None:
        claim_ts = job.get("claimed_at")
    claim_ts = float(claim_ts) if claim_ts is not None else None
    http_start_ts = snap.get("http_start_ts")
    http_start_ts = float(http_start_ts) if http_start_ts is not None else None
    http_duration_ms = snap.get("http_duration_ms")
    out = {
        "claim_ts": claim_ts,
        "http_start_ts": http_start_ts,
        "fetched_ts": fetched_ts,
    }
    if claim_ts is not None and http_start_ts is not None:
        out["claim_to_http_ms"] = round((http_start_ts - claim_ts) * 1000.0, 3)
    if http_duration_ms is not None:
        try:
            out["http_duration_ms"] = float(http_duration_ms)
        except (TypeError, ValueError):
            pass
    return out


def write_opt_metrics_snapshot() -> dict:
    """Persist collection-opt runtime gauges (observation only)."""
    now = time.time()
    with _lock:
        state = _load_follow_state()
        metrics = _ensure_metrics(state)
        pending = state.get("pending") or []
        open_jobs = [p for p in pending if not p.get("done")]
        counts = _open_counts_by_horizon(open_jobs)
        waits = []
        for p in open_jobs:
            due = float(p.get("due_ts") or 0)
            if due and due < now:
                waits.append(now - due)
        waits_s = sorted(waits)
        metrics["adaptive_target_rpm_last"] = float(_effective_rpm_cap())
        metrics["rate_window_peak"] = max(
            int(metrics.get("rate_window_peak") or 0), _rate_window_count()
        )
        metrics["jobs_pending_last"] = len(open_jobs)
        metrics_copy = dict(metrics)
        open_n = len(open_jobs)
        counts_copy = dict(counts)
        _save_follow_state(state)
    with _http_lock:
        cooldown_left = max(0.0, float(_cooldown_until) - now)
        last_429_age = (now - float(_last_429_ts)) if _last_429_ts else None
    payload = {
        "opt_version": COLLECTION_OPT_VERSION,
        "opt_patch": COLLECTION_OPT_PATCH,
        "ts": now,
        "max_req_per_min_absolute": MAX_REQ_PER_MIN,
        "adaptive_target_rpm": _effective_rpm_cap(),
        "rate_window_count": _rate_window_count(),
        "rate_remaining": _rate_remaining(),
        "cooldown_left_sec": round(cooldown_left, 2),
        "last_429_age_sec": None if last_429_age is None else round(last_429_age, 2),
        "follow_priority": list(FOLLOW_PRIORITY),
        "max_fetch_per_tick": MAX_FETCH_PER_TICK,
        "tick_interval_sec": TICK_INTERVAL_SEC,
        "max_pending": MAX_PENDING,
        "pending_open": open_n,
        "open_by_horizon": {str(k): v for k, v in counts_copy.items()},
        "horizon_soft_quota": {str(k): v for k, v in HORIZON_SOFT_QUOTA.items()},
        "sample_config": SAMPLE_CONFIG,
        "queue_wait_sec": {
            "n_overdue": len(waits_s),
            "p50": waits_s[len(waits_s) // 2] if waits_s else None,
            "p90": waits_s[int(len(waits_s) * 0.9)] if waits_s else None,
            "max": waits_s[-1] if waits_s else None,
        },
        "http_429_count_runtime": _http_429_count,
        "http_ok_count_runtime": _http_ok_count,
        "http_deferred_count_runtime": _http_deferred_count,
        "metrics": metrics_copy,
    }
    try:
        OPT_METRICS_PATH.parent.mkdir(parents=True, exist_ok=True)
        OPT_METRICS_PATH.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
    except OSError:
        pass
    return payload


def _follow_loop() -> None:
    ticks = 0
    while not _stop.is_set():
        try:
            _process_due_followups()
            ticks += 1
            if ticks % 12 == 0:
                write_summary()
            if ticks % 6 == 0:
                try:
                    write_opt_metrics_snapshot()
                except Exception:
                    pass
            # Label yield monitor (~5 min) — read-only AI artifact, no trading.
            if ticks % 60 == 7:
                try:
                    from memecoin_ai.label_yield_monitor import run_label_yield_monitor

                    run_label_yield_monitor()
                except Exception:
                    pass
            # Sliding quality windows (15/30/60m). Observation only.
            if ticks % 24 == 2:
                try:
                    from obs_quality_report import write_quality_reports

                    write_quality_reports()
                except Exception:
                    pass
            # Read-only daily report (UTC). Never influences trading.
            if ticks % 60 == 1:
                try:
                    from obs_daily_report import maybe_write_daily_report

                    maybe_write_daily_report(force=False)
                except Exception:
                    pass
        except Exception:
            pass
        _stop.wait(float(TICK_INTERVAL_SEC))


def _job_match(p: dict, job: dict) -> bool:
    return (
        p.get("mint") == job.get("mint")
        and int(p.get("offset_sec") or 0) == int(job.get("offset_sec") or 0)
        and abs(float(p.get("due_ts") or 0) - float(job.get("due_ts") or 0)) < 1e-9
    )


def _priority_rank(offset: int) -> int:
    try:
        return FOLLOW_PRIORITY.index(int(offset))
    except ValueError:
        return 99


def _job_ref_liq(job: dict) -> float:
    try:
        return float(job.get("ref_liquidity_usd") or 0)
    except (TypeError, ValueError):
        return 0.0


def _is_paper_liq_5m(job: dict) -> bool:
    """5m job with liq ≥ paper entry floor — densifie entry_ok exacts."""
    return int(job.get("offset_sec") or 0) == 300 and _job_ref_liq(job) >= float(
        PAPER_ENTRY_LIQ_USD
    )


_select_rotate = 0


def _within_on_time_grace(job: dict, now: float | None = None) -> bool:
    """True if a fetch now could still yield measured_on_time."""
    now = float(now if now is not None else time.time())
    late = _job_lateness_now(job, now)
    if late is None:
        return True
    offset = int(job.get("offset_sec") or 0)
    return float(late) <= _on_time_grace(offset)


def _grace_remaining_sec(job: dict, now: float | None = None) -> float:
    """Seconds left before on_time grace expires (large if unknown)."""
    now = float(now if now is not None else time.time())
    late = _job_lateness_now(job, now)
    if late is None:
        return 1e18
    offset = int(job.get("offset_sec") or 0)
    return float(_on_time_grace(offset)) - float(late)


# Under scarce fetch, switch to urgency-first when any grace job is deep into
# its window (rem < 120s AND rem/grace < 0.5). Absolute alone would fire on
# fresh 5m (grace 90, rem 85). Evidence: 15m med lateness ~166 (rem ~74/240).
URGENCY_GRACE_REMAINING_SEC = 120.0
URGENCY_GRACE_REMAINING_FRAC = 0.5


def _scarce_urgency_needed(candidates: list, now: float, limit: int) -> bool:
    # Evidence: grace burst sets limit=3; old `limit > 2` disabled urgency exactly
    # when 10×15m grace needed dying-first order (rotate/pin stole the burst).
    grace_ready = sum(1 for j in candidates if _within_on_time_grace(j, now))
    burst_ceiling = _effective_grace_burst_fetch_cap(grace_ready, now)
    if int(limit) > max(2, burst_ceiling):
        return False
    for j in candidates:
        rem = _grace_remaining_sec(j, now)
        if rem >= float(URGENCY_GRACE_REMAINING_SEC):
            continue
        late = _job_lateness_now(j, now)
        if late is None:
            continue
        grace = float(_on_time_grace(int(j.get("offset_sec") or 0)))
        if grace <= 0:
            continue
        if (rem / grace) < float(URGENCY_GRACE_REMAINING_FRAC):
            return True
    return False


def _defer_backoff_sec(job: dict, *, after_429: bool, now: float | None = None) -> float:
    """Backoff after abort/rate-limit — keep in-grace jobs retryable inside grace.

    Evidence: 20s deferred_after_429 burned 5m/15m on_time windows (grace 60/180)
    while dozens sat deferred_after_429 in the due queue.
    """
    now = float(now if now is not None else time.time())
    if _within_on_time_grace(job, now):
        return 3.0 if after_429 else 2.0
    return 20.0 if after_429 else 5.0


def _should_preclaim_grace_jobs(now: float | None = None) -> bool:
    """True when followups should claim slightly before due_ts (still on_time).

    Mirrors label salvage pressure — no extra HTTP when RPM is healthy.
    """
    return int(label_salvage_pressure(now)) >= 1


def _select_past_grace_drain(
    candidates: list,
    *,
    now: float,
    limit: int = MAX_PAST_GRACE_FINALIZE_PER_TICK,
) -> list:
    """Finalize past-grace jobs (no HTTP) — they cannot become exacts.

    Prefer draining when in-grace jobs compete for soft seats (15m ~42 late / 6
    grace). Also drain when grace queue is empty: post-reboot 9×30m stayed open
    ~1755s overdue with grace_due=0 until stale@3600 (evidence 04:14).
    """
    past = [j for j in candidates if not _within_on_time_grace(j, now)]
    if not past:
        return []
    past.sort(
        key=lambda j: (
            _job_lateness_now(j, now) if _job_lateness_now(j, now) is not None else -1e18
        ),
        reverse=True,
    )
    return past[: max(0, int(limit))]


def _select_over_quota_future_trim(
    pending: list,
    now: float,
    limit: int = MAX_TRIM_OVER_QUOTA_PER_TICK,
) -> list:
    """Drop furthest-future seats for horizons over soft quota.

    Evidence: 1800 ballooned to ~100 vs soft 40; after 30m trim, 900 hit ~90 vs
    soft 60 and starved balanced exact growth. Never trims due / stale / below
    MIN_KEEP. Prefer trimming 1800 before 900 when both over soft.
    """
    open_jobs = [
        p
        for p in pending
        if not p.get("done") and not p.get("claimed")
    ]
    counts = _open_counts_by_horizon(open_jobs)
    selected: list = []
    remaining = int(limit)
    for offset in TRIM_SOFT_OFFSETS[::-1]:  # 1800 then 900
        if remaining <= 0:
            break
        soft = _effective_soft_quota(offset)
        keep = _effective_min_keep(offset)
        n_open = int(counts.get(offset, 0))
        excess = max(0, n_open - soft)
        if excess <= 0:
            continue
        victims = []
        for p in open_jobs:
            if int(p.get("offset_sec") or 0) != offset:
                continue
            if float(p.get("due_ts") or 0) <= now:
                continue
            if _is_job_stale(p, now):
                continue
            if p in selected:
                continue
            victims.append(p)
        victims.sort(key=lambda p: float(p.get("due_ts") or 0), reverse=True)
        cap = min(remaining, excess, max(0, n_open - keep))
        chunk = victims[:cap]
        selected.extend(chunk)
        remaining -= len(chunk)
    return selected


# Back-compat alias for tests / callers.
def _select_over_quota_future_30m(
    pending: list,
    now: float,
    limit: int = MAX_TRIM_OVER_QUOTA_PER_TICK,
) -> list:
    return [
        j
        for j in _select_over_quota_future_trim(pending, now, limit=limit)
        if int(j.get("offset_sec") or 0) == 1800
    ]


def _select_due_jobs(
    candidates: list,
    limit: int = MAX_FETCH_PER_TICK,
    now: float | None = None,
) -> list:
    """Claim up to `limit` due jobs without starving lower-priority horizons.

    Pass 1: one job per horizon band (rotated) so a 5m backlog cannot monopolize
    every tick and 30m is not permanently skipped when limit < 4 bands.
    Pass 2: fill remaining slots in base FOLLOW_PRIORITY order.
    Within a band, least-late jobs win (newest échéance first) so stale backlog
    cannot monopolize salvageable slots.

    When any due job is still within on_time grace, fetch ONLY grace jobs this
    tick (late burns scarce RPM for non-exact labels). Evidence: 5m had 4 grace
    + 14 late while adaptive≈7 — late fetches stole exact slots.

    When salvageable 30m is due: pin 1800 first, but still fill remaining slots
    with 5m/15m (evidence: exclusive mode starved exact_10m to only 1800).
    """
    global _select_rotate
    now = float(now if now is not None else time.time())
    # Require known lateness (valid base_ts) so legacy/tests with base_ts=0
    # do not trigger 30m pin-first.
    salvage_30 = []
    for j in candidates:
        if int(j.get("offset_sec") or 0) != 1800:
            continue
        late = _job_lateness_now(j, now)
        if late is None:
            continue
        if float(late) <= _on_time_grace(1800):
            salvage_30.append(j)
    grace_only = [j for j in candidates if _within_on_time_grace(j, now)]
    grace_only_active = bool(grace_only)
    if grace_only_active:
        candidates = grace_only
    # Scarce budget + dying grace seats: pick least remaining grace first.
    # Keeps pin/rotate path when everyone still has comfortable remaining time.
    if _scarce_urgency_needed(candidates, now, limit):
        ranked = sorted(
            candidates,
            key=lambda j: (
                0 if _is_paper_liq_5m(j) else 1,
                _grace_remaining_sec(j, now),
                _priority_rank(int(j.get("offset_sec") or 0)),
                -_job_ref_liq(j),
                float(j.get("due_ts") or 0),
            ),
        )
        # Evidence ~00:52: urgency burst picked 3×15m rem~4.7 and starved
        # 5m (10m window: 13 past_grace / 2 exact @5m). Diversify horizons
        # on pass 1 so one 429 abort doesn't burn the whole burst on one band.
        selected: list = []
        seen_off: set[int] = set()
        # Always seat paper-liq 5m first when present (entry_ok densification).
        for j in ranked:
            if _is_paper_liq_5m(j):
                selected.append(j)
                seen_off.add(300)
                break
        for j in ranked:
            off = int(j.get("offset_sec") or 0)
            if j in selected or off in seen_off:
                continue
            selected.append(j)
            seen_off.add(off)
            if len(selected) >= int(limit):
                break
        if len(selected) < int(limit):
            for j in ranked:
                if j in selected:
                    continue
                selected.append(j)
                if len(selected) >= int(limit):
                    break
        _select_rotate += 1
        return selected[: max(0, int(limit))]

    by_off: dict[int, list] = {}
    for job in candidates:
        off = int(job.get("offset_sec") or 0)
        by_off.setdefault(off, []).append(job)
    for off, rows in by_off.items():
        if grace_only_active:
            # Evidence last 1h: 68/109 past_grace had attempts=0 — smallest-lateness
            # favored fresh-overdue seats while dying grace never got HTTP @limit=6.
            # 5m: among equal urgency, prefer paper-liq (≥5500) for entry_ok yield.
            rows.sort(
                key=lambda j: (
                    _grace_remaining_sec(j, now),
                    0 if (off == 300 and _is_paper_liq_5m(j)) else 1,
                    -_job_ref_liq(j) if off == 300 else 0.0,
                    int(j.get("attempts") or 0),
                    float(j.get("due_ts") or 0),
                )
            )
        else:
            # Prefer smallest lateness (closest to target); fall back to newest due_ts.
            rows.sort(
                key=lambda j: (
                    _job_lateness_now(j, now)
                    if _job_lateness_now(j, now) is not None
                    else 1e18,
                    -_job_ref_liq(j) if off == 300 else 0.0,
                    -float(j.get("due_ts") or 0),
                )
            )

    # Rotate pass-1 order so each horizon regularly gets a first slot.
    # Pin 30m at most every 3rd tick (was every 2nd). Evidence under
    # single-flight+adaptive≈6: 15m had 12 grace vs 30m 8, but alternate pin
    # gave ~50% scarce slots to 30m → w15 past_grace@15m 26 vs exact 7.
    pin_30m = bool(salvage_30) and ((_select_rotate % 3) == 0)
    base_order = list(FOLLOW_PRIORITY)
    if base_order:
        rot = _select_rotate % len(base_order)
        _select_rotate += 1
        pass1_order = base_order[rot:] + base_order[:rot]
    else:
        pass1_order = base_order
    if pin_30m:
        # Evidence: under adaptive≈5 (limit≈1), permanent 30m-first starved
        # exact growth on 5m/15m while 30m climbed alone.
        pass1_order = [1800] + [o for o in pass1_order if o != 1800]

    selected: list = []
    for off in pass1_order:
        if len(selected) >= limit:
            break
        bucket = by_off.get(off) or []
        if bucket:
            selected.append(bucket.pop(0))

    while len(selected) < limit:
        progressed = False
        for off in FOLLOW_PRIORITY:
            bucket = by_off.get(off) or []
            if not bucket:
                continue
            selected.append(bucket.pop(0))
            progressed = True
            if len(selected) >= limit:
                break
        if not progressed:
            break

    if len(selected) < limit:
        leftovers = []
        for bucket in by_off.values():
            leftovers.extend(bucket)
        leftovers.sort(
            key=lambda j: (
                _priority_rank(int(j.get("offset_sec") or 0)),
                float(j.get("due_ts") or 0),
            )
        )
        for job in leftovers:
            if len(selected) >= limit:
                break
            selected.append(job)
    return selected


def _release_claim(job: dict, *, attempts_delta: int = 1, backoff_sec: float = 0.0, reason: str | None = None) -> None:
    """Unclaim a job and optionally push next_attempt_ts (retryable path)."""
    with _lock:
        state = _load_follow_state()
        for p in state.get("pending") or []:
            if not _job_match(p, job):
                continue
            p["claimed"] = False
            p["attempts"] = int(p.get("attempts") or 0) + int(attempts_delta)
            if backoff_sec > 0:
                p["next_attempt_ts"] = time.time() + float(backoff_sec)
            if reason:
                p["last_reason"] = reason
        _save_follow_state(state)


def _process_due_followups() -> None:
    now = time.time()
    # Climb RPM during pure cooldown ticks (otherwise only _rate_allow could recover,
    # and cooldown kept fetch_budget at 0 so idle never ran).
    if _maybe_idle_recover_rpm(now):
        _set_cooldown(float(ADAPTIVE_IDLE_SETTLE_SEC))
    preclaim_grace = _should_preclaim_grace_jobs(now)
    with _lock:
        state = _load_follow_state()
        pending = state.get("pending") or []
        completed_set = set(state.get("completed") or [])
        # Recover stale claims (crash/restart mid-flight).
        for job in pending:
            if job.get("claimed") and not job.get("done"):
                claimed_at = float(job.get("claimed_at") or 0)
                if claimed_at <= 0 or now - claimed_at > 120:
                    job["claimed"] = False
                    job.pop("claimed_at", None)
        # Claim due jobs under lock so a restarted thread cannot double-fire.
        candidates = []
        stale_due = []
        for job in pending:
            if job.get("done"):
                continue
            if job.get("claimed"):
                continue
            due_ts = float(job.get("due_ts") or 0)
            if due_ts > now:
                if not (
                    preclaim_grace
                    and due_ts - now <= float(GRACE_PRECLAIM_SEC)
                    and _within_on_time_grace(job, now)
                ):
                    continue
            if float(job.get("next_attempt_ts") or 0) > now:
                continue
            key = _completed_key(job.get("mint") or "", int(job.get("offset_sec") or 0))
            if key in completed_set:
                job["done"] = True
                continue
            if _is_job_stale(job, now):
                stale_due.append(job)
                continue
            candidates.append(job)
        # Finalize a bounded batch of stale jobs without HTTP (free the queue).
        # Evidence: 5m had ~110 due / 0 in_grace / ~85 stale — 40/tick was too slow.
        stale_cap = int(MAX_STALE_FINALIZE_PER_TICK)
        if len(stale_due) >= 60:
            stale_cap = min(120, max(stale_cap, len(stale_due) // 2))
        elif len(stale_due) >= 30:
            stale_cap = min(80, max(stale_cap, 60))
        stale_batch = stale_due[:stale_cap]
        for job in stale_batch:
            job["claimed"] = True
            job["claimed_at"] = now
            job["claim_ts"] = now
        # Past-grace drain when grace exists (cannot become exact; frees soft seats).
        past_grace_batch = _select_past_grace_drain(candidates, now=now)
        past_ids = {id(j) for j in past_grace_batch}
        if past_grace_batch:
            candidates = [j for j in candidates if id(j) not in past_ids]
        for job in past_grace_batch:
            job["claimed"] = True
            job["claimed_at"] = now
            job["claim_ts"] = now
        trim_batch = _select_over_quota_future_trim(pending, now)
        for job in trim_batch:
            job["claimed"] = True
            job["claimed_at"] = now
            job["claim_ts"] = now
        # Prefer salvageable least-late jobs; rotate horizons to avoid famine.
        # Cap claims by adaptive rem; grace salvage may claim 1 under absolute 20
        # when rem=0 (see _claim_fetch_budget).
        grace_ready = sum(1 for j in candidates if _within_on_time_grace(j, now))
        fetch_budget = _claim_fetch_budget(grace_ready, now)
        select_pool = candidates
        # Evidence @08:26 salvage1e: 2×1m in_grace deferred_after_429 att=0 for
        # >3min (0 HTTP) — single salvage slot was burned by other horizons'
        # 429 abort. Pin salvage rem=0 slot to in-grace 1m when present.
        if int(fetch_budget) == 1 and int(_rate_remaining()) <= 0:
            # IA pro: pin scarce salvage slot to in-grace 5m first, else 1m.
            # Path MTM (2026-11-21): under rem=0 pin, 120/180 died at rem~10s with
            # attempts=0 while non-dying 5m kept the only slot → on_time stall <30.
            # Prefer dying path (rem<45, att=0) over non-dying 5m/1m; else 5m→1m→path.
            fives = [
                j
                for j in candidates
                if int(j.get("offset_sec") or 0) == 300
                and _within_on_time_grace(j, now)
            ]
            ones = [
                j
                for j in candidates
                if int(j.get("offset_sec") or 0) == 60
                and _within_on_time_grace(j, now)
            ]

            def _dying_att0(pool: list) -> list:
                out = []
                for j in pool:
                    rem = _grace_remaining_sec(j, now)
                    if rem is None or rem >= 1e17:
                        continue
                    if float(rem) >= float(DYING_GRACE_SETTLE_REM_SEC):
                        continue
                    if int(j.get("attempts") or 0) != 0:
                        continue
                    out.append(j)
                return out

            paths = [
                j
                for j in candidates
                if int(j.get("offset_sec") or 0) in PATH_OFFSETS
                and _within_on_time_grace(j, now)
            ]
            dying_path = _dying_att0(paths)
            dying_fives = _dying_att0(fives)
            dying_ones = _dying_att0(ones)
            if dying_fives:
                select_pool = dying_fives
            elif dying_path:
                select_pool = dying_path
            elif dying_ones:
                select_pool = dying_ones
            elif fives:
                select_pool = fives
            elif ones:
                select_pool = ones
            elif paths:
                select_pool = paths
        due = []
        for job in _select_due_jobs(select_pool, max(0, fetch_budget), now=now):
            job["claimed"] = True
            job["claimed_at"] = now
            job["claim_ts"] = now
            due.append(job)
        state["pending"] = pending
        _save_follow_state(state)

    if not due and not stale_batch and not trim_batch and not past_grace_batch:
        return

    finished_keys = []
    abandoned_events = []

    # Past-grace: terminal non-exact (no HTTP) so soft seats recycle to fresh detects.
    for job in past_grace_batch:
        fetched_ts = time.time()
        detect_ts = float(job.get("base_ts") or 0)
        offset_sec = int(job.get("offset_sec") or 0)
        target_ts = detect_ts + offset_sec if detect_ts > 0 else None
        lateness_seconds = (
            round(fetched_ts - target_ts, 3) if target_ts is not None else None
        )
        event = {
            "event": "followup",
            "ts": fetched_ts,
            "fetched_ts": fetched_ts,
            "mint": job.get("mint"),
            "symbol": job.get("symbol"),
            "pair": job.get("pair"),
            "offset_sec": offset_sec,
            "base_ts": job.get("base_ts"),
            "detect_ts": detect_ts if detect_ts > 0 else job.get("base_ts"),
            "detect_id": job.get("detect_id"),
            "target_ts": target_ts,
            "lateness_seconds": lateness_seconds,
            "timing_class": "very_late",
            "decision": "followup_refused",
            "schema_version": job.get("schema_version"),
            "legacy": bool(job.get("legacy")),
            "ref_price_usd": _safe_float(job.get("ref_price_usd")),
            "price_reference": _safe_float(job.get("ref_price_usd")),
            "price_measured": None,
            "ref_liquidity_usd": _safe_float(job.get("ref_liquidity_usd")),
            "price_change_pct_from_detect": None,
            "liquidity_change_pct_from_detect": None,
            "status": "unavailable",
            "reason": "past_grace_drain",
            "label_quality": "abandoned_past_grace",
            "label_exact": False,
            "label_usable": False,
            "attempts": int(job.get("attempts") or 0),
            "price_usd": None,
            "price_status": "unavailable",
            "liquidity_usd": None,
            "liquidity_status": "unavailable",
            **_followup_trace_fields(job, {}, fetched_ts),
        }
        _append_event(event)
        finished_keys.append(
            (
                job.get("mint"),
                offset_sec,
                float(job.get("due_ts") or 0),
                "abandoned_past_grace",
            )
        )

    # Over-quota future seats: free capacity (no HTTP, not a neg label).
    for job in trim_batch:
        event = _capacity_eviction_event(
            job, "evicted_over_quota_proactive", time.time()
        )
        _append_event(event)
        finished_keys.append(
            (
                job.get("mint"),
                int(job.get("offset_sec") or 0),
                float(job.get("due_ts") or 0),
                "abandoned_queue_capacity",
            )
        )

    # Stale jobs: explicit terminal label, no HTTP, no invented performance / no neg label.
    for job in stale_batch:
        fetched_ts = time.time()
        detect_ts = float(job.get("base_ts") or 0)
        offset_sec = int(job.get("offset_sec") or 0)
        target_ts = detect_ts + offset_sec if detect_ts > 0 else None
        lateness_seconds = (
            round(fetched_ts - target_ts, 3) if target_ts is not None else None
        )
        event = {
            "event": "followup",
            "ts": fetched_ts,
            "fetched_ts": fetched_ts,
            "mint": job.get("mint"),
            "symbol": job.get("symbol"),
            "pair": job.get("pair"),
            "offset_sec": offset_sec,
            "base_ts": job.get("base_ts"),
            "detect_ts": detect_ts if detect_ts > 0 else job.get("base_ts"),
            "detect_id": job.get("detect_id"),
            "target_ts": target_ts,
            "lateness_seconds": lateness_seconds,
            "timing_class": "very_late",
            "decision": "followup_refused",
            "schema_version": job.get("schema_version"),
            "legacy": bool(job.get("legacy")),
            "ref_price_usd": _safe_float(job.get("ref_price_usd")),
            "price_reference": _safe_float(job.get("ref_price_usd")),
            "price_measured": None,
            "ref_liquidity_usd": _safe_float(job.get("ref_liquidity_usd")),
            "price_change_pct_from_detect": None,
            "liquidity_change_pct_from_detect": None,
            "status": "unavailable",
            "reason": "stale_overdue",
            "label_quality": "abandoned_stale",
            "label_exact": False,
            "label_usable": False,
            "attempts": int(job.get("attempts") or 0),
            "stale_threshold_sec": _stale_threshold(offset_sec),
            "price_usd": None,
            "price_status": "unavailable",
            "liquidity_usd": None,
            "liquidity_status": "unavailable",
            **_followup_trace_fields(job, {}, fetched_ts),
        }
        _append_event(event)
        finished_keys.append(
            (
                job.get("mint"),
                offset_sec,
                float(job.get("due_ts") or 0),
                "abandoned_stale",
            )
        )

    abort_http_tick = False
    for job in due:
        # After a 429 this tick, do not burn more HTTP — release remaining claims.
        # Exception: in-grace 1m keeps the seat without backoff so the next tick
        # can salvage it (TRAIN_GO bottleneck) instead of deferred_after_429 loops.
        if abort_http_tick:
            if int(job.get("offset_sec") or 0) == 60 and _within_on_time_grace(job):
                # Keep seat hot — no backoff (unlike deferred_after_429).
                _release_claim(
                    job, attempts_delta=0, backoff_sec=0.0, reason="abort_keep_1m"
                )
                continue
            _release_claim(
                job,
                attempts_delta=0,
                backoff_sec=_defer_backoff_sec(job, after_429=True),
                reason="deferred_after_429",
            )
            continue
        already_allowed = False
        if _rate_remaining() <= 0:
            # Adaptive rem empty: salvage one in-grace probe under absolute ceiling
            # (claim budget already gated). Else defer without HTTP.
            if _within_on_time_grace(job) and _rate_allow_salvage():
                already_allowed = True
            else:
                _release_claim(
                    job,
                    attempts_delta=0,
                    backoff_sec=_defer_backoff_sec(job, after_429=False),
                    reason="rate_limit",
                )
                continue
        snap = fetch_pool_snapshot(
            job.get("pair") or "", already_allowed=already_allowed
        )
        # Mirror 429 metric path: count real HTTP 200 for adaptive recovery visibility.
        if (
            snap.get("status") == "ok"
            and int(snap.get("http") or 0) == 200
            and not snap.get("cache_hit")
        ):
            with _lock:
                st = _load_follow_state()
                m = _ensure_metrics(st)
                _bump_metric(m, "http_ok_noted")
                m["adaptive_target_rpm_last"] = float(_effective_rpm_cap())
                _save_follow_state(st)
        reason = snap.get("reason") or ""
        retryable = (
            bool(snap.get("retryable"))
            or reason in _RETRYABLE
            or snap.get("status") == "deferred"
        )
        attempts_now = int(job.get("attempts") or 0) + 1

        if retryable:
            paper_grace = _is_paper_liq_5m(job) and _within_on_time_grace(job)
            # 429/rate_limit must not burn attempt budget on paper-liq 5m in-grace.
            # Evidence post maxatt-hold: hi-liq still abandoned_max_attempts on_time
            # (BPCATE att=30, Titan att=10) — budget burned before exact fetch.
            rate_burn = reason in ("http_429", "rate_limit") or snap.get("status") == "deferred"
            skip_attempt_burn = bool(paper_grace and rate_burn)
            if attempts_now >= MAX_FOLLOW_ATTEMPTS and not paper_grace:
                abandoned_events.append((job, snap, attempts_now))
                finished_keys.append(
                    (
                        job.get("mint"),
                        int(job.get("offset_sec") or 0),
                        float(job.get("due_ts") or 0),
                        "abandoned",
                    )
                )
                continue
            backoff = min(300.0, 5.0 * (2 ** min(max(attempts_now, 1) - 1, 5)))
            if reason == "http_429":
                # Ensure cooldown even when fetch is mocked/bypassed.
                # In-grace: keep short so 5m/15m can still hit measured_on_time.
                if _within_on_time_grace(job):
                    backoff = max(min(backoff, 5.0), 3.0)
                else:
                    backoff = max(backoff, 20.0)
                abort_http_tick = True
                # Real fetch already adapted; cache hits must NOT re-half RPM /
                # refresh _last_429_ts or idle recover can never climb.
                if not snap.get("rate_adapt_noted") and not snap.get("cache_hit"):
                    _note_http_429()
                with _lock:
                    st = _load_follow_state()
                    m = _ensure_metrics(st)
                    _bump_metric(m, "http_429_noted")
                    if skip_attempt_burn:
                        _bump_metric(m, "paper_liq_429_no_burn")
                    m["adaptive_target_rpm_last"] = float(_effective_rpm_cap())
                    _save_follow_state(st)
            elif reason == "rate_limit":
                backoff = max(backoff, 5.0)
            _release_claim(
                job,
                attempts_delta=0 if skip_attempt_burn else 1,
                backoff_sec=backoff,
                reason=reason or "retryable",
            )
            continue

        resolved = _resolve_ref_price(job.get("mint") or "", job)
        ref_price = resolved.get("price_usd")
        ref_liq = resolved.get("liquidity_usd")
        if ref_liq is None:
            ref_liq = _safe_float(job.get("ref_liquidity_usd"))
        ref_source = resolved.get("source")
        ref_missing = ref_price is None
        # Persist backfill onto job for later ticks / audit (in-memory + next save via finish).
        if not ref_missing and job.get("ref_price_usd") is None:
            job["ref_price_usd"] = ref_price
            job["ref_liquidity_usd"] = ref_liq
            job["ref_source"] = ref_source

        price_now = snap.get("price_usd") if snap.get("status") == "ok" else None
        liq_now = snap.get("liquidity_usd") if snap.get("status") == "ok" else None
        if snap.get("status") != "ok":
            price_change = None
            liq_change = None
        else:
            price_change = _pct_change(ref_price, price_now)
            liq_change = _pct_change(ref_liq, liq_now)

        fetched_ts = time.time()
        detect_ts = float(job.get("base_ts") or 0)
        offset_sec = int(job.get("offset_sec") or 0)
        target_ts = detect_ts + offset_sec if detect_ts > 0 else None
        lateness_seconds = (
            round(fetched_ts - target_ts, 3) if target_ts is not None else None
        )
        timing = (
            _timing_class(lateness_seconds, offset_sec)
            if lateness_seconds is not None
            else None
        )
        label_quality = _classify_label_quality(
            snap, price_change, timing=timing, ref_missing=ref_missing
        )
        label_exact = label_quality == "measured_on_time"
        label_usable = label_quality in ("measured_on_time", "measured_late")
        snap_body = {
            k: v
            for k, v in snap.items()
            if k not in ("label_quality", "http_start_ts", "http_duration_ms")
        }
        event = {
            "event": "followup",
            "ts": fetched_ts,
            "mint": job.get("mint"),
            "symbol": job.get("symbol"),
            "pair": job.get("pair"),
            "offset_sec": offset_sec,
            "base_ts": job.get("base_ts"),
            "detect_ts": detect_ts if detect_ts > 0 else job.get("base_ts"),
            "target_ts": target_ts,
            "lateness_seconds": lateness_seconds,
            "timing_class": timing,
            "decision": "followup_refused",
            "schema_version": job.get("schema_version"),
            "legacy": bool(job.get("legacy")),
            "ref_price_usd": ref_price,
            "price_reference": ref_price,
            "price_measured": price_now,
            "ref_liquidity_usd": ref_liq,
            "ref_source": ref_source,
            "price_change_pct_from_detect": price_change,
            "liquidity_change_pct_from_detect": liq_change,
            "label_quality": label_quality,
            "label_exact": label_exact,
            "label_usable": label_usable,
            "attempts": attempts_now,
            **snap_body,
            **_followup_trace_fields(job, snap, fetched_ts),
        }
        _append_event(event)
        finished_keys.append(
            (
                job.get("mint"),
                offset_sec,
                float(job.get("due_ts") or 0),
                label_quality or "done",
            )
        )

    for job, snap, attempts_now in abandoned_events:
        reason = snap.get("reason") or "max_attempts"
        fetched_ts = time.time()
        detect_ts = float(job.get("base_ts") or 0)
        offset_sec = int(job.get("offset_sec") or 0)
        target_ts = detect_ts + offset_sec if detect_ts > 0 else None
        lateness_seconds = (
            round(fetched_ts - target_ts, 3) if target_ts is not None else None
        )
        event = {
            "event": "followup",
            "ts": fetched_ts,
            "fetched_ts": fetched_ts,
            "mint": job.get("mint"),
            "symbol": job.get("symbol"),
            "pair": job.get("pair"),
            "offset_sec": offset_sec,
            "base_ts": job.get("base_ts"),
            "detect_ts": detect_ts if detect_ts > 0 else job.get("base_ts"),
            "target_ts": target_ts,
            "lateness_seconds": lateness_seconds,
            "timing_class": (
                _timing_class(lateness_seconds, offset_sec)
                if lateness_seconds is not None
                else None
            ),
            "decision": "followup_refused",
            "schema_version": job.get("schema_version"),
            "legacy": bool(job.get("legacy")),
            "ref_price_usd": _safe_float(job.get("ref_price_usd")),
            "price_reference": _safe_float(job.get("ref_price_usd")),
            "price_measured": None,
            "ref_liquidity_usd": _safe_float(job.get("ref_liquidity_usd")),
            "price_change_pct_from_detect": None,
            "liquidity_change_pct_from_detect": None,
            "status": "unavailable",
            "reason": reason,
            "label_quality": "abandoned_max_attempts",
            "label_exact": False,
            "label_usable": False,
            "attempts": attempts_now,
            "price_usd": None,
            "price_status": "unavailable",
            "liquidity_usd": None,
            "liquidity_status": "unavailable",
            **_followup_trace_fields(job, snap, fetched_ts),
        }
        _append_event(event)

    if not finished_keys:
        return

    with _lock:
        state = _load_follow_state()
        metrics = _ensure_metrics(state)
        completed = set(state.get("completed") or [])
        pending = state.get("pending") or []
        for mint, offset, due_ts, kind in finished_keys:
            completed.add(_completed_key(mint or "", offset))
            for p in pending:
                if (
                    p.get("mint") == mint
                    and int(p.get("offset_sec") or 0) == offset
                    and abs(float(p.get("due_ts") or 0) - due_ts) < 1e-9
                ):
                    p["done"] = True
                    p["claimed"] = False
                    p["attempts"] = int(p.get("attempts") or 0) + 1
                    p.pop("claimed_at", None)
            if kind == "abandoned_stale":
                _bump_metric(metrics, "jobs_abandoned")
                _bump_metric(metrics, "jobs_abandoned_stale")
            elif kind == "abandoned_past_grace":
                _bump_metric(metrics, "jobs_abandoned")
                _bump_metric(metrics, "jobs_abandoned_past_grace")
            elif kind == "abandoned_queue_capacity":
                _bump_metric(metrics, "jobs_abandoned")
                _bump_metric(metrics, "jobs_abandoned_queue_capacity")
                _bump_metric(metrics, "jobs_evicted_over_quota")
            elif kind in ("abandoned", "abandoned_max_attempts"):
                _bump_metric(metrics, "jobs_abandoned")
            elif kind in (
                "measured",
                "measured_on_time",
                "measured_late",
                "measured_very_late",
            ):
                _bump_metric(metrics, "jobs_measured")
                if kind == "measured_on_time":
                    _bump_metric(metrics, "jobs_measured_on_time")
        # Keep completed keys bounded
        completed_list = list(completed)
        if len(completed_list) > 2000:
            completed_list = completed_list[-2000:]
        state["completed"] = completed_list
        # Drop done promptly (events already persisted); keep a small debug tail.
        open_only = [p for p in pending if not p.get("done")]
        done_only = [p for p in pending if p.get("done")]
        done_only.sort(key=lambda p: float(p.get("due_ts") or 0), reverse=True)
        kept = open_only + done_only[:40]
        state["pending"] = kept
        metrics["jobs_pending_last"] = len(open_only)
        _save_follow_state(state)


def iter_events():
    if not EVENTS_PATH.exists():
        return
    with EVENTS_PATH.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip():
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def build_summary() -> dict:
    counts = {
        "observed": 0,
        "bought": 0,
        "refused": 0,
        "closed": 0,
        "followups": 0,
        "followups_ok": 0,
        "followups_unavailable": 0,
        "labels_measured": 0,
        "labels_measured_on_time": 0,
        "labels_measured_late": 0,
        "labels_measured_very_late": 0,
        "labels_price_null": 0,
        "labels_missing_ref_price": 0,
        "labels_http_429": 0,
        "labels_abandoned": 0,
        "labels_abandoned_stale": 0,
        "labels_pool_inaccessible": 0,
        "labels_http_error": 0,
    }
    unique_mints = set()
    follow_by_offset = {str(o): [] for o in FOLLOW_OFFSETS_SEC}
    quality_counts: dict[str, int] = {}
    score_buckets = {
        "<50": {"n": 0, "bought": 0, "refused": 0},
        "50-69": {"n": 0, "bought": 0, "refused": 0},
        "70-84": {"n": 0, "bought": 0, "refused": 0},
        ">=85": {"n": 0, "bought": 0, "refused": 0},
    }

    def bucket(score):
        if score is None:
            return None
        try:
            s = float(score)
        except (TypeError, ValueError):
            return None
        if s < 50:
            return "<50"
        if s < 70:
            return "50-69"
        if s < 85:
            return "70-84"
        return ">=85"

    for ev in iter_events():
        kind = ev.get("event")
        mint = ev.get("mint")
        if mint:
            unique_mints.add(mint)
        if kind == "detect":
            counts["observed"] += 1
            b = bucket(ev.get("score"))
            if b:
                score_buckets[b]["n"] += 1
        elif kind == "buy":
            counts["bought"] += 1
            b = bucket(ev.get("score"))
            if b:
                score_buckets[b]["bought"] += 1
        elif kind == "refuse":
            counts["refused"] += 1
            b = bucket(ev.get("score"))
            if b:
                score_buckets[b]["refused"] += 1
        elif kind == "close":
            counts["closed"] += 1
        elif kind == "followup":
            counts["followups"] += 1
            if ev.get("legacy"):
                counts["followups_legacy"] = int(counts.get("followups_legacy") or 0) + 1
            lq = ev.get("label_quality")
            if not lq:
                # Backfill quality for older events (never treat missing as measured).
                if ev.get("status") == "ok" and ev.get("price_change_pct_from_detect") is not None:
                    lq = "measured"
                elif ev.get("status") == "ok":
                    lq = "price_null"
                elif ev.get("reason") == "http_429":
                    lq = "http_error_429"
                elif ev.get("reason") in ("not_found", "no_pair"):
                    lq = "pool_inaccessible"
                else:
                    lq = "unavailable"
            quality_counts[lq] = int(quality_counts.get(lq) or 0) + 1
            if lq in ("measured", "measured_on_time", "measured_late", "measured_very_late"):
                counts["labels_measured"] += 1
            if lq == "measured_on_time":
                counts["labels_measured_on_time"] += 1
            elif lq == "measured_late":
                counts["labels_measured_late"] += 1
            elif lq == "measured_very_late":
                counts["labels_measured_very_late"] += 1
            elif lq == "price_null":
                counts["labels_price_null"] += 1
            elif lq == "missing_ref_price":
                counts["labels_missing_ref_price"] += 1
            elif lq in ("http_error_429",) or ev.get("reason") == "http_429":
                counts["labels_http_429"] += 1
            elif lq == "abandoned_stale":
                counts["labels_abandoned_stale"] += 1
                counts["labels_abandoned"] += 1
            elif str(lq).startswith("abandoned"):
                counts["labels_abandoned"] += 1
            elif lq == "pool_inaccessible":
                counts["labels_pool_inaccessible"] += 1
            elif "http" in str(lq):
                counts["labels_http_error"] += 1
            if ev.get("status") == "ok":
                counts["followups_ok"] += 1
                # Exact on-horizon averages only — late must not look like échéance exacte.
                exact = ev.get("label_exact")
                if exact is None:
                    exact = lq in ("measured_on_time",)
                if exact and not ev.get("legacy"):
                    off = str(int(ev.get("offset_sec") or 0))
                    chg = ev.get("price_change_pct_from_detect")
                    if chg is not None and off in follow_by_offset:
                        try:
                            follow_by_offset[off].append(float(chg))
                        except (TypeError, ValueError):
                            pass
            else:
                counts["followups_unavailable"] += 1

    def avg(xs):
        return round(sum(xs) / len(xs), 4) if xs else None

    with _lock:
        state = _load_follow_state()
        pending_rows = state.get("pending") or []
        pending_n = len([p for p in pending_rows if not p.get("done")])
        legacy_pending = len(
            [p for p in pending_rows if not p.get("done") and p.get("legacy")]
        )
        metrics = dict(_ensure_metrics(state))
        pending_by_h = {str(o): 0 for o in FOLLOW_OFFSETS_SEC}
        for p in pending_rows:
            if p.get("done"):
                continue
            pending_by_h[str(int(p.get("offset_sec") or 0))] = (
                int(pending_by_h.get(str(int(p.get("offset_sec") or 0))) or 0) + 1
            )

    created_by_h = metrics.get("jobs_created_by_horizon") or {}
    eligible = max(int(metrics.get("detects_eligible") or 0), 1)
    creation_rate = {
        "1m": round(int(created_by_h.get("60") or 0) / eligible, 4),
        "5m": round(int(created_by_h.get("300") or 0) / eligible, 4),
        "15m": round(int(created_by_h.get("900") or 0) / eligible, 4),
        "30m": round(int(created_by_h.get("1800") or 0) / eligible, 4),
        "note": "jobs_created_by_horizon / detects_eligible (first detects that scheduled)",
    }

    counts.setdefault("followups_legacy", 0)
    return {
        "updated_at": time.time(),
        "unique_mints": len(unique_mints),
        "counts": counts,
        "label_quality": quality_counts,
        "avg_followup_change_pct": {
            "1m": avg(follow_by_offset["60"]),
            "5m": avg(follow_by_offset["300"]),
            "15m": avg(follow_by_offset["900"]),
            "30m": avg(follow_by_offset["1800"]),
            "n_1m": len(follow_by_offset["60"]),
            "n_5m": len(follow_by_offset["300"]),
            "n_15m": len(follow_by_offset["900"]),
            "n_30m": len(follow_by_offset["1800"]),
            "note": "averages use measured_on_time (exact) only; late/very_late/legacy/unavailable excluded",
        },
        "score_buckets": score_buckets,
        "pending_followups": pending_n,
        "pending_by_horizon": pending_by_h,
        "legacy_followups_pending": legacy_pending,
        "collection_metrics": metrics,
        "job_creation_rate_by_horizon": creation_rate,
        "events_path": str(EVENTS_PATH),
    }


def write_summary() -> dict:
    summary = build_summary()
    SUMMARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    SUMMARY_PATH.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
