"""Real memecoin orders for the Phantom wallet named in the local .env.

The private key and the RPC URL are read locally and never printed.
A buy is sent only when REAL_ORDERS=yes (no lifetime spend ceiling).
"""

import base64
import json
import os
import time
from pathlib import Path

import requests
from solders.keypair import Keypair
from solders.message import to_bytes_versioned
from solders.transaction import VersionedTransaction

from sim_rules import (
    BASE_HARD_STOP,
    BASE_TAKE_PROFIT,
    BASE_TRADE_USD,
    BASE_TRAIL_ARM,
    BASE_TRAIL_DROP,
    NOTED_PUBLIC_WALLET,
    PAPER_TRADE_USD,
    PUMP_HARD_STOP,
    PUMP_TAKE_PROFIT,
    PUMP_TRAIL_ARM,
    PUMP_TRAIL_DROP,
    REAL_SPEND_CAP_USD,
    allow_real_buy,
    evaluate_pump_entry,
    on_chain_candidate,
    opportunity_score,
    runner_score,
)

ROOT = Path(__file__).resolve().parent
STATE_PATH = ROOT / "logs" / "real_state.json"
LOG_PATH = ROOT / "logs" / "real.log"
SELL_ALL_PATH = ROOT / "logs" / "SELL_ALL"
DEMO_STATE_PATH = ROOT / "logs" / "demo_state.json"
DEMO_LOG_PATH = ROOT / "logs" / "demo.log"
DEMO_SELL_ALL_PATH = ROOT / "logs" / "DEMO_SELL_ALL"
DEMO_RUNNING_PATH = ROOT / "logs" / "demo_running"
DEMO_START_USD = float((os.getenv("DEMO_START_USD") or "100").strip() or "100")
_journal = {"state": STATE_PATH, "sell_all": SELL_ALL_PATH}
SOL_MINT = "So11111111111111111111111111111111111111112"
SOL_PRICE_URL = f"https://api.dexscreener.com/latest/dex/tokens/{SOL_MINT}"
GECKO_TOKEN = "https://api.geckoterminal.com/api/v2/networks/solana/tokens/"
JUPITER_QUOTE = "https://lite-api.jup.ag/swap/v1/quote"
JUPITER_SWAP = "https://lite-api.jup.ag/swap/v1/swap"
SLIPPAGE_BPS = 300
FEE_RESERVE_LAMPORTS = 50_000_000  # 0.05 SOL left so the wallet can still pay fees
MIN_WALLET_LAMPORTS = 150_000_000  # 0.15 SOL floor: below this, buys stop and sells continue
TOP_HOLDER_COUNT = 10
# At the buy, the top wallets held 49.8% of OG and 58.3% of PEARLMAS.
# A 30% cap refuses both. 60% still refuses a coin more concentrated than either.
TOP_HOLDER_SHARE = 0.60
# base_real (journal OG/PEARLMAS): several buys per cycle (lifetime spend uncapped).
# chain: later burst path, one buy per cycle.
MAX_BUYS_PER_CYCLE_BASE = 10
MAX_OPEN_BASE = 10
MAX_BUYS_PER_CYCLE_CHAIN = 1
SCORE_OBS_PATH = ROOT / "logs" / "score_observations.jsonl"
# Y72: mid-hold Jupiter sell probes (size + impact) — observation only, demo-gated.
JUPITER_MIDHOLD_LOG_PATH = ROOT / "logs" / "jupiter_midhold_marks.jsonl"
DEFAULT_MIDHOLD_FRACS = (0.5, 1.0)
# Same ladder as the public momentum bots: bank a slice, leave the runner.
# Only used when STRATEGY_MODE is "chain".
BANK1_MULTIPLE = 1.8
BANK1_FRACTION = 0.40
BANK2_MULTIPLE = 3.0
BANK2_FRACTION = 0.40
RUNNER_TRAIL_ARM = 1.5
RUNNER_TRAIL_DROP = 0.20
# Once the wallet has been 20% above its start, stop buys after a 30% giveback.
GIVEBACK_ARM = 1.20
GIVEBACK_KEEP = 0.70
# The early +80 USD stayed because the 100 USD cap stopped the next buys.
# A fill that returns 1.5x does the same: keep the gain, let open coins finish.
LOCK_MULTIPLE = 1.5
WINNER_REASONS = {"profit", "encaissé"}
BURST_WINDOW_SECONDS = 90
# OG had 45 successes at the buy. A quieter mint is not that entry.
BURST_MIN_OK = 45
BURST_MAX_ERR = 0.20
# The score is the last 90 seconds of signatures. Gecko's newest pool is already
# about three minutes old, so a 90-second age cap measures an empty list.
BURST_POOL_MAX_AGE = 300
BURST_MEASURE_LIMIT = 16
# Journaled OG/PEARLMAS session: gecko pump entry, listed-price exit, no spend cap.
# Set BOT_STRATEGY=chain for the later burst + SOL ladder path.
STRATEGY_MODE = (os.getenv("BOT_STRATEGY") or "base_real").strip().lower()


def strategy_is_base():
    return STRATEGY_MODE in {"base", "base_real", "gecko", "listed"}


def max_buys_per_cycle():
    return MAX_BUYS_PER_CYCLE_BASE if strategy_is_base() else MAX_BUYS_PER_CYCLE_CHAIN
IGNORED_SIGNERS = {
    "11111111111111111111111111111111",
    "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5x",
    "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb",
    "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL",
    "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P",
    "ComputeBudget111111111111111111111111111111",
}
HTTP_TIMEOUT = 20
CONFIRM_TRIES = 20


class Unconfirmed(RuntimeError):
    def __init__(self, signature):
        super().__init__(signature)
        self.signature = signature


def emit(line, handle):
    print(line, flush=True)
    if handle is not None:
        handle.write(line + "\n")
        handle.flush()


def load_keypair(secret_b58):
    secret = (secret_b58 or "").strip()
    if not secret:
        raise ValueError("clé absente")
    return Keypair.from_base58_string(secret)


def sign_swap_transaction(swap_b64, keypair):
    """Sign a Jupiter versioned transaction. Returns base64, no secret."""
    raw = base64.b64decode(swap_b64)
    unsigned = VersionedTransaction.from_bytes(raw)
    message = unsigned.message
    signature = keypair.sign_message(to_bytes_versioned(message))
    signed = VersionedTransaction.populate(message, [signature])
    return base64.b64encode(bytes(signed)).decode("ascii")


def trade_size_usd():
    """Stake per buy: 7 USD on base_real, 10 USD on the chain path."""
    return float(BASE_TRADE_USD if strategy_is_base() else PAPER_TRADE_USD)


def should_exit(entry, price, peak):
    """Same exit order as the paper rules: stop, then trail, then target."""
    if not entry or entry <= 0 or not price or price <= 0:
        return None, peak or entry or 0.0
    peak = peak or entry
    if price > peak:
        peak = price
    multiple = price / entry
    if strategy_is_base():
        reason, _ = should_exit_multiple(
            multiple,
            (peak / entry) if entry else multiple,
            hard_stop=BASE_HARD_STOP,
            trail_arm=BASE_TRAIL_ARM,
            trail_drop=BASE_TRAIL_DROP,
            take_profit=BASE_TAKE_PROFIT,
        )
    else:
        reason, _ = should_exit_multiple(multiple, (peak / entry) if entry else multiple)
    return reason, peak


_TAKE_PROFIT_UNSET = object()


def should_exit_multiple(
    multiple,
    peak_multiple,
    hard_stop=None,
    trail_arm=None,
    trail_drop=None,
    take_profit=_TAKE_PROFIT_UNSET,
):
    """Stop / trail / optional target on a SOL (or listed) multiple."""
    if hard_stop is None:
        hard_stop = PUMP_HARD_STOP
    if trail_arm is None:
        trail_arm = PUMP_TRAIL_ARM
    if trail_drop is None:
        trail_drop = PUMP_TRAIL_DROP
    if take_profit is _TAKE_PROFIT_UNSET:
        take_profit = PUMP_TAKE_PROFIT
    try:
        multiple = float(multiple)
        peak = float(peak_multiple or multiple)
    except (TypeError, ValueError):
        return None, 1.0
    if multiple > peak:
        peak = multiple
    if multiple <= hard_stop:
        return "stop", peak
    if peak >= trail_arm and multiple <= peak * (1.0 - trail_drop):
        return "repli", peak
    if take_profit is not None and multiple >= float(take_profit):
        return "profit", peak
    return None, peak


# After this many closed trades with a SOL multiple, pause buys if mean <= floor.
EXPECTANCY_MIN_CLOSED = 10
EXPECTANCY_FLOOR = 0.9
# Doit rester aligné avec sim_rules.REAL_SPEND_CAP_USD (None = illimité).
HARD_SPEND_CAP_USD = None


def _demo_mode() -> bool:
    return os.getenv("DEMO", "").strip().lower() in {"1", "yes", "true"}


def _expectancy_disabled() -> bool:
    """EXP-Y67 : DEMO_EXPECTANCY_DISABLE=1 coupe le freeze (démo only)."""
    if not _demo_mode():
        return False
    return os.getenv("DEMO_EXPECTANCY_DISABLE", "").strip().lower() in {
        "1",
        "yes",
        "true",
    }


def _expectancy_min_closed() -> int:
    """Demo override DEMO_EXPECTANCY_MIN_CLOSED; else EXPECTANCY_MIN_CLOSED."""
    if _demo_mode():
        raw = (os.getenv("DEMO_EXPECTANCY_MIN_CLOSED") or "").strip()
        if raw:
            try:
                return max(1, int(float(raw)))
            except ValueError:
                pass
    return int(EXPECTANCY_MIN_CLOSED)


def _expectancy_floor() -> float:
    """Demo override DEMO_EXPECTANCY_FLOOR; else EXPECTANCY_FLOOR."""
    if _demo_mode():
        raw = (os.getenv("DEMO_EXPECTANCY_FLOOR") or "").strip()
        if raw:
            try:
                return float(raw)
            except ValueError:
                pass
    return float(EXPECTANCY_FLOOR)


def _base_trail_arm() -> float:
    """base_real trail arm; démo: DEMO_TRAIL_ARM (CATE peak 1.36 sans arm @1.40)."""
    if _demo_mode():
        raw = (os.getenv("DEMO_TRAIL_ARM") or "").strip()
        if raw:
            try:
                return max(1.05, float(raw))
            except ValueError:
                pass
    return float(BASE_TRAIL_ARM)


def _base_trail_drop() -> float:
    """base_real trail drop; démo: DEMO_TRAIL_DROP."""
    if _demo_mode():
        raw = (os.getenv("DEMO_TRAIL_DROP") or "").strip()
        if raw:
            try:
                return min(0.5, max(0.05, float(raw)))
            except ValueError:
                pass
    return float(BASE_TRAIL_DROP)


def _base_take_profit():
    """base_real TP (None=off); démo: DEMO_TAKE_PROFIT default 2.0 (FOMO 3×→0 CF)."""
    if _demo_mode():
        raw = (os.getenv("DEMO_TAKE_PROFIT") or "2.0").strip()
        if raw.lower() in {"off", "no", "false", "none", ""}:
            return BASE_TAKE_PROFIT
        try:
            return max(1.05, float(raw))
        except ValueError:
            return 2.0
    return BASE_TAKE_PROFIT


def _base_trail_drop_for_peak(peak: float) -> float:
    """Tighten giveback once peak is large (FOMO 3×→0 before loose 22% trail fired)."""
    drop = _base_trail_drop()
    if not _demo_mode():
        return drop
    try:
        thr = float((os.getenv("DEMO_TRAIL_TIGHT_PEAK") or "2.0").strip())
    except ValueError:
        thr = 2.0
    try:
        hot = float((os.getenv("DEMO_TRAIL_DROP_HOT") or "0.12").strip())
    except ValueError:
        hot = 0.12
    hot = min(0.5, max(0.05, hot))
    try:
        pk = float(peak or 0)
    except (TypeError, ValueError):
        pk = 0.0
    if pk >= thr:
        return min(drop, hot)
    return drop


def _positions_trail_hot(state) -> bool:
    """True if any open bag already armed the trail (needs fast exit polls)."""
    arm = _base_trail_arm()
    for pos in (state or {}).get("positions") or []:
        try:
            if float(pos.get("peak_multiple") or 0) >= float(arm):
                return True
        except (TypeError, ValueError):
            continue
    return False


def spend_cap_label(cap=REAL_SPEND_CAP_USD) -> str:
    if cap is None:
        return "illimité"
    return f"{float(cap):.0f} USD"


def mean_sol_multiple(closed):
    """Average realized SOL multiple on fully measured closes. None if too few.

    Zero is a valid total-loss outcome and must count (rugs @0). Only skip
    missing / non-numeric / negative junk — not measured 0.0.
    """
    paid = []
    for row in closed or []:
        try:
            value = float(row.get("sol_multiple"))
        except (TypeError, ValueError):
            continue
        if value >= 0:
            paid.append(value)
    if len(paid) < _expectancy_min_closed():
        return None
    return sum(paid) / len(paid)


def expectancy_blocks_buys(state):
    """True when measured SOL expectancy is at or below the floor — stop new risk."""
    if _expectancy_disabled():
        return False
    mean = mean_sol_multiple(state.get("closed") if state else None)
    return mean is not None and mean <= _expectancy_floor()


def _kill_switch_enabled() -> bool:
    """Demo capital kill-switch master. Named — not a silent spend cap.

    DEMO_KILL_SWITCH default yes in demo via lancer_demo setdefault.
    Off outside demo / if REAL_ORDERS=yes / if explicitly no.
    """
    if not _demo_mode():
        return False
    if os.getenv("REAL_ORDERS", "").strip().lower() in {"1", "yes", "true"}:
        return False
    raw = (os.getenv("DEMO_KILL_SWITCH") or "no").strip().lower()
    return raw in {"1", "yes", "true", "on"}


def _env_float(name, default=None):
    raw = (os.getenv(name) or "").strip()
    if not raw or raw.lower() in {"off", "no", "false", "none"}:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name, default=None):
    raw = (os.getenv(name) or "").strip()
    if not raw or raw.lower() in {"off", "no", "false", "none"}:
        return default
    try:
        return int(float(raw))
    except ValueError:
        return default


def _closed_pnl_usd(row):
    """Realized PnL proxy: (sol_multiple - 1) * size_usd. None if unmeasured."""
    try:
        mult = float(row.get("sol_multiple"))
        size = float(row.get("size_usd") or 0)
    except (TypeError, ValueError):
        return None
    if mult < 0 or size <= 0:
        return None
    return (mult - 1.0) * size


def _closed_ts(row):
    for key in ("closed_at", "close_ts", "ts"):
        val = row.get(key)
        if val is None:
            continue
        try:
            return float(val)
        except (TypeError, ValueError):
            continue
    return None


def daily_realized_pnl_usd(closed, now=None):
    """Sum realized PnL for closes in the last 24h (wall clock)."""
    now = time.time() if now is None else float(now)
    cutoff = now - 86400.0
    total = 0.0
    n = 0
    for row in closed or []:
        ts = _closed_ts(row)
        if ts is None or ts < cutoff:
            continue
        pnl = _closed_pnl_usd(row)
        if pnl is None:
            continue
        total += pnl
        n += 1
    return total, n


def session_drawdown_usd(state):
    """Peak session equity − current equity (cash + open size). Updates peak on state."""
    try:
        cash = float((state or {}).get("sol_usd") or 0)
    except (TypeError, ValueError):
        cash = 0.0
    equity = cash + open_exposure_usd((state or {}).get("positions"))
    try:
        peak = float((state or {}).get("kill_peak_equity_usd") or 0)
    except (TypeError, ValueError):
        peak = 0.0
    if equity > peak:
        peak = equity
        if state is not None:
            state["kill_peak_equity_usd"] = round(peak, 2)
    return max(0.0, peak - equity), peak, equity


def loss_streak_count(closed):
    """Consecutive losses from the end of closed (sol_multiple < 1)."""
    streak = 0
    for row in reversed(list(closed or [])):
        try:
            mult = float(row.get("sol_multiple"))
        except (TypeError, ValueError):
            break
        if mult < 1.0:
            streak += 1
        else:
            break
    return streak


def kill_switch_blocks_buys(state, now=None):
    """Capital kill-switch above base_real/DEMO_EDGE — blocks NEW buys only.

    Open positions keep normal exits. Thresholds (any trip → block):
      DEMO_KILL_DAILY_LOSS_USD   — |daily realized PnL| if PnL ≤ −thr
      DEMO_KILL_SESSION_DD_USD   — session drawdown from peak equity
      DEMO_KILL_LOSS_STREAK      — consecutive closed losses
    Returns (blocked: bool, reason: str|None, detail: dict).
    Not a lifetime spend cap (REAL_SPEND_CAP_USD stays None / named separately).
    """
    detail = {"daily_pnl": None, "session_dd": None, "loss_streak": None}
    if not _kill_switch_enabled():
        return False, None, detail
    daily_thr = _env_float("DEMO_KILL_DAILY_LOSS_USD", None)
    dd_thr = _env_float("DEMO_KILL_SESSION_DD_USD", None)
    streak_thr = _env_int("DEMO_KILL_LOSS_STREAK", None)
    closed = (state or {}).get("closed") if state else None
    if daily_thr is not None and daily_thr > 0:
        pnl, _n = daily_realized_pnl_usd(closed, now=now)
        detail["daily_pnl"] = round(pnl, 2)
        if pnl <= -abs(daily_thr):
            return True, "kill_daily_loss", detail
    if dd_thr is not None and dd_thr > 0:
        dd, _peak, _eq = session_drawdown_usd(state)
        detail["session_dd"] = round(dd, 2)
        if dd >= abs(dd_thr):
            return True, "kill_session_dd", detail
    if streak_thr is not None and streak_thr > 0:
        streak = loss_streak_count(closed)
        detail["loss_streak"] = streak
        if streak >= int(streak_thr):
            return True, "kill_loss_streak", detail
    return False, None, detail


def open_exposure_usd(positions):
    """USD still tied in open bags (display only — not the spend cap)."""
    total = 0.0
    for pos in positions or []:
        try:
            total += float(pos.get("size_usd") or 0)
        except (TypeError, ValueError):
            continue
    return total


def lifetime_spent_usd(state):
    """Cumulative buy spend. Never reduced by sells."""
    try:
        return float((state or {}).get("spent_usd") or 0)
    except (TypeError, ValueError):
        return 0.0


def spend_cap_blocks_buy(state, next_buy_usd=None):
    """Lifetime spend ceiling. None = unlimited. Sells never free a numeric cap."""
    if REAL_SPEND_CAP_USD is None and HARD_SPEND_CAP_USD is None:
        return False
    if REAL_SPEND_CAP_USD is None or HARD_SPEND_CAP_USD is None:
        return True  # drift / partial config → fail closed
    if float(REAL_SPEND_CAP_USD) != float(HARD_SPEND_CAP_USD):
        return True
    if next_buy_usd is None:
        next_buy_usd = trade_size_usd()
    return not allow_real_buy(lifetime_spent_usd(state), next_buy_usd)


def note_opportunity_score(view, handle=None, phase="detect"):
    """Append a score observation. Does not affect buy/sell decisions."""
    try:
        payload = opportunity_score(view or {})
        payload.update(
            {
                "phase": phase,
                "symbol": (view or {}).get("symbol"),
                "mint": (view or {}).get("mint"),
                "ts": time.time(),
            }
        )
        # Expose score to demo_edge / paper scorer (sizing dual-stake).
        if isinstance(view, dict):
            view["score"] = payload.get("score")
            view["score_breakdown"] = payload.get("breakdown")
        SCORE_OBS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with SCORE_OBS_PATH.open("a", encoding="utf-8") as row:
            row.write(json.dumps(payload, ensure_ascii=False) + "\n")
        if handle is not None and phase == "detect":
            emit(
                f"Score obs {(view or {}).get('symbol')}: {payload['score']}/100 "
                f"({payload['label']}).",
                handle,
            )
        # Rich observation log (DEMO collector). Never gates trading.
        try:
            import obs_collect

            if obs_collect.is_enabled():
                if phase == "detect":
                    obs_collect.record_detect(view, payload)
                elif phase == "refuse_resale":
                    obs_collect.record_refuse(view, "no_sell_route", payload)
        except Exception:
            pass
        return payload
    except Exception:
        return None


DEV_MAX_SHARE = 0.30  # refuse when creator wallets still hold more than 30%


def dev_has_majority(balance, supply):
    """True when these wallets hold more than half of the minted supply."""
    try:
        held = int(balance)
        total = int(supply)
    except (TypeError, ValueError):
        return False
    return total > 0 and held * 2 > total


def dev_holds_too_much(balance, supply, max_share=DEV_MAX_SHARE):
    """True when creator wallets hold more than max_share of the supply."""
    try:
        held = int(balance)
        total = int(supply)
        limit = float(max_share)
    except (TypeError, ValueError):
        return False
    return total > 0 and held / total > limit


def entry_block_reason(open_count, buys_this_cycle):
    """Stop further buys in the same cycle once the cycle budget is spent."""
    if buys_this_cycle >= max_buys_per_cycle():
        return "cycle"
    return None


def mint_still_controlled(info):
    """True when the mint still lets someone mint, freeze, or tax transfers."""
    if not isinstance(info, dict) or not info:
        return True
    if info.get("mintAuthority") or info.get("freezeAuthority"):
        return True
    hidden = {
        "transferFeeConfig",
        "transferFeeAmount",
        "permanentDelegate",
        "mintCloseAuthority",
        "pausable",
    }
    for ext in info.get("extensions") or []:
        if isinstance(ext, dict) and ext.get("extension") in hidden:
            return True
    return False


def burst_score(rows):
    """Successful signatures in the last 90 seconds, or None when the mint is quiet or flooded with failures.

    On the journaled buys, PEARLMAS had 122 successes and 2 failures in 48 seconds,
    OG 45 and 1 in 35 seconds, ANSEM 71 and 2 in 32 seconds. DIDNT had 972 failures
    in 985 signatures. The score is the success count. A failure share above 20%
    or fewer successes than OG had at its buy is not a buy.
    """
    latest = None
    for row in rows or []:
        if isinstance(row, dict) and row.get("blockTime"):
            latest = int(row["blockTime"])
            break
    if not latest:
        return None
    ok = 0
    bad = 0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        stamp = int(row.get("blockTime") or 0)
        if latest - stamp > BURST_WINDOW_SECONDS:
            break
        if row.get("err"):
            bad += 1
        else:
            ok += 1
    total = ok + bad
    if ok < BURST_MIN_OK or total <= 0 or bad / total > BURST_MAX_ERR:
        return None
    return ok


def holders_too_concentrated(amounts, supply, max_share=TOP_HOLDER_SHARE):
    """True when these user wallets together hold more than max_share of the supply."""
    try:
        total = int(supply)
        held = sum(int(amount) for amount in amounts)
    except (TypeError, ValueError):
        return False
    if total <= 0 or held <= 0:
        return False
    return held / total > max_share


def wallet_can_buy(sol_lamports, sol_usd, trade_usd, reserve=FEE_RESERVE_LAMPORTS):
    """True when one trade still leaves the wallet above the SOL floor."""
    try:
        lamports = int(sol_lamports)
        price = float(sol_usd)
        trade = float(trade_usd)
    except (TypeError, ValueError):
        return False
    if price <= 0 or trade <= 0:
        return False
    trade_lamports = int(trade / price * 1_000_000_000)
    if lamports - trade_lamports < MIN_WALLET_LAMPORTS:
        return False
    free = lamports - int(reserve)
    if free <= 0:
        return False
    return (free / 1_000_000_000) * price + 1e-9 >= trade


def usd_to_lamports(usd, sol_usd):
    if sol_usd is None or sol_usd <= 0 or usd <= 0:
        raise ValueError("prix SOL inutilisable")
    return int(usd / sol_usd * 1_000_000_000)


def fresh_real_state():
    return {
        "spent_usd": 0.0,
        "lifetime_spent_usd": 0.0,
        "positions": [],
        "closed": [],
        "unconfirmed": [],
        "refuse_counts": {},
    }


def note_refuse(state, reason, symbol=None, view=None):
    """Count a refused buy so expectancy can include tokens we skipped."""
    counts = state.setdefault("refuse_counts", {})
    key = str(reason or "autre")
    counts[key] = int(counts.get(key) or 0) + 1
    if symbol:
        recent = state.setdefault("refused_recent", [])
        recent.append({"reason": key, "symbol": str(symbol)})
        if len(recent) > 50:
            del recent[:-50]
    # Observation collector (DEMO). Does not change the refuse decision.
    try:
        import obs_collect

        if obs_collect.is_enabled() and key != "no_sell_route":
            # no_sell_route already logged via note_opportunity_score(refuse_resale)
            obs_collect.record_refuse(view, key)
    except Exception:
        pass


def load_state():
    path = _journal["state"]
    if not path.exists():
        return fresh_real_state()
    state = json.loads(path.read_text(encoding="utf-8"))
    state.setdefault("spent_usd", 0.0)
    state.setdefault("positions", [])
    state.setdefault("closed", [])
    state.setdefault("unconfirmed", [])
    state.setdefault("refuse_counts", {})
    # Migrate: spent_usd is lifetime buys; never shrink to open exposure.
    try:
        spent = float(state.get("spent_usd") or 0)
    except (TypeError, ValueError):
        spent = 0.0
    closed_sum = 0.0
    for row in state.get("closed") or []:
        try:
            closed_sum += float(row.get("size_usd") or 0)
        except (TypeError, ValueError):
            continue
    open_sum = open_exposure_usd(state.get("positions"))
    # Lower bound = buys implied by history (open + closed sizes).
    estimated = closed_sum + open_sum
    if estimated > spent:
        spent = estimated
    state["spent_usd"] = round(spent, 2)
    state["lifetime_spent_usd"] = float(state["spent_usd"])
    return state


def save_state(state):
    path = _journal["state"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def probe_resale(client, mint, buy_lamports):
    """True when the expected tokens can be quoted back to SOL before we buy.

    Avoids honeypots / dead Jupiter routes. A 429 or timeout is not a missing
    route: that case raises so the coin is tried again next cycle.
    """
    buy_lamports = int(buy_lamports)
    if buy_lamports <= 0 or not hasattr(client, "quote"):
        return False, "no_quote"
    buy_quote = client.quote(SOL_MINT, mint, buy_lamports)
    expected = int(buy_quote.get("outAmount") or 0)
    if expected <= 0:
        return False, "no_buy"
    if hasattr(client, "sellable_amount"):
        route = client.sellable_amount(mint, expected)
    else:
        client.quote(mint, SOL_MINT, expected)
        route = expected
    if not route or int(route) < expected // 4:
        return False, "no_sell_route"
    return True, None


def quote_is_missing_route(exc):
    """True only when Jupiter itself says this size cannot be swapped.

    A 429 or a timeout means the quote was not read. The coin stays a candidate.
    """
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status in {429, 500, 502, 503, 504}:
        return False
    if status == 400:
        return True
    text = str(exc).lower()
    if "429" in text or "too many requests" in text or "timeout" in text or "timed out" in text:
        return False
    return "route" in text or "outamount" in text


class JupiterRpc:
    """Public Jupiter quote plus the RPC send. The URL is never logged."""

    def __init__(self, rpc_url, http=requests):
        self.rpc_url = rpc_url
        self.http = http

    def sol_usd(self):
        response = self.http.get(SOL_PRICE_URL, timeout=HTTP_TIMEOUT)
        response.raise_for_status()
        pairs = (response.json() or {}).get("pairs") or []
        priced = [pair for pair in pairs if pair.get("priceUsd")]
        if not priced:
            raise RuntimeError("prix SOL absent")
        best = max(priced, key=lambda pair: float((pair.get("liquidity") or {}).get("usd") or 0))
        return float(best["priceUsd"])

    def token_price_usd(self, mint):
        """Latest pool price, including after the coin leaves the new-pool list."""
        response = self.http.get(
            GECKO_TOKEN + mint,
            headers={"accept": "application/json"},
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        attrs = ((response.json() or {}).get("data") or {}).get("attributes") or {}
        price = attrs.get("price_usd")
        if not price:
            return None
        return float(price)

    def quote(self, input_mint, output_mint, amount_raw, slippage_bps=None):
        response = self.http.get(
            JUPITER_QUOTE,
            params={
                "inputMint": input_mint,
                "outputMint": output_mint,
                "amount": str(int(amount_raw)),
                "slippageBps": str(SLIPPAGE_BPS if slippage_bps is None else slippage_bps),
            },
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "outAmount" not in payload:
            raise RuntimeError("devis Jupiter sans outAmount")
        return payload

    def swap_tx(self, quote, user_pubkey):
        response = self.http.post(
            JUPITER_SWAP,
            json={
                "quoteResponse": quote,
                "userPublicKey": user_pubkey,
                "dynamicComputeUnitLimit": True,
                "wrapAndUnwrapSol": True,
            },
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        raw = (response.json() or {}).get("swapTransaction")
        if not raw:
            raise RuntimeError("Jupiter n'a pas renvoyé de transaction")
        return raw

    def send(self, signed_b64):
        response = self.http.post(
            self.rpc_url,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "sendTransaction",
                "params": [
                    signed_b64,
                    {"encoding": "base64", "skipPreflight": False, "maxRetries": 3},
                ],
            },
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("error"):
            err = payload["error"]
            message = err.get("message") if isinstance(err, dict) else str(err)
            raise RuntimeError(str(message)[:240])
        signature = payload.get("result")
        if not signature:
            raise RuntimeError("RPC sans signature")
        return signature

    def sol_lamports(self, owner):
        response = self.http.post(
            self.rpc_url,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "getBalance",
                "params": [owner],
            },
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        return int(((response.json() or {}).get("result") or {}).get("value") or 0)

    def _rpc(self, method, params):
        response = self.http.post(
            self.rpc_url,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        payload = response.json() or {}
        if payload.get("error"):
            raise RuntimeError("rpc")
        return payload.get("result")

    def dev_bought(self, mint):
        """True when the wallets that created the coin still hold more than 30%."""
        sigs = self._rpc("getSignaturesForAddress", [mint, {"limit": 1000}]) or []
        if not sigs:
            return False
        oldest = sigs[-1]["signature"]
        tx = self._rpc(
            "getTransaction",
            [oldest, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1}],
        )
        if not tx:
            return False
        signers = []
        for key in tx["transaction"]["message"]["accountKeys"]:
            if isinstance(key, dict):
                if key.get("signer") and key.get("pubkey") not in IGNORED_SIGNERS:
                    signers.append(key["pubkey"])
            elif key not in IGNORED_SIGNERS:
                signers.append(key)
        supply_row = self._rpc("getTokenSupply", [mint]) or {}
        supply = int(((supply_row.get("value") or {}).get("amount")) or 0)
        held = 0
        for signer in signers[:3]:
            held += self.token_balance(signer, mint)
        return dev_holds_too_much(held, supply)

    def user_holder_share(self, mint):
        """Share of supply in the top 10 system wallets. None when the mint is unreadable.

        Bonding curves and pool vaults are program-owned, so they are left out.
        """
        largest = self._rpc("getTokenLargestAccounts", [mint]) or {}
        accounts = [
            row.get("address")
            for row in (largest.get("value") or [])
            if row.get("address")
        ][:20]
        if not accounts:
            return None
        parsed = self._rpc(
            "getMultipleAccounts",
            [accounts, {"encoding": "jsonParsed"}],
        ) or {}
        amounts = {}
        for item in parsed.get("value") or []:
            if not item:
                continue
            info = ((item.get("data") or {}).get("parsed") or {}).get("info") or {}
            owner = info.get("owner")
            amount = int((info.get("tokenAmount") or {}).get("amount") or 0)
            if owner and amount > 0:
                amounts[owner] = amounts.get(owner, 0) + amount
        owners = list(amounts)
        if not owners:
            return None
        wallets = self._rpc(
            "getMultipleAccounts",
            [owners, {"encoding": "jsonParsed"}],
        ) or {}
        user_amounts = []
        for owner, item in zip(owners, wallets.get("value") or []):
            if not item or item.get("executable"):
                continue
            if item.get("owner") != "11111111111111111111111111111111":
                continue
            user_amounts.append(amounts[owner])
        user_amounts.sort(reverse=True)
        supply_row = self._rpc("getTokenSupply", [mint]) or {}
        supply = int(((supply_row.get("value") or {}).get("amount")) or 0)
        if supply <= 0:
            return None
        return sum(user_amounts[:TOP_HOLDER_COUNT]) / supply

    def concentrated_holders(self, mint):
        """True when the largest user wallets hold more than the OG and PEARLMAS buys did."""
        share = self.user_holder_share(mint)
        return share is not None and share > TOP_HOLDER_SHARE

    def mint_controlled(self, mint):
        """True when the token account still grants mint, freeze, or a hidden fee."""
        row = self._rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}]) or {}
        value = (row.get("value") or {}) if isinstance(row, dict) else {}
        info = ((value.get("data") or {}).get("parsed") or {}).get("info") or {}
        return mint_still_controlled(info)

    def mint_burst(self, mint):
        """Success count of the last 90 seconds on this mint, or None."""
        rows = self._rpc("getSignaturesForAddress", [mint, {"limit": 200}]) or []
        return burst_score(rows)

    def confirmed(self, signature):
        for _ in range(CONFIRM_TRIES):
            response = self.http.post(
                self.rpc_url,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "getSignatureStatuses",
                    "params": [[signature], {"searchTransactionHistory": True}],
                },
                timeout=HTTP_TIMEOUT,
            )
            response.raise_for_status()
            values = ((response.json() or {}).get("result") or {}).get("value") or [None]
            row = values[0] or {}
            if row.get("err"):
                return False
            if row.get("confirmationStatus") in {"confirmed", "finalized"}:
                return True
            time.sleep(1)
        return False

    def signature_status(self, signature):
        """missing: never landed. failed: rejected. confirmed: on chain. pending: still open."""
        response = self.http.post(
            self.rpc_url,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "getSignatureStatuses",
                "params": [[signature], {"searchTransactionHistory": True}],
            },
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        values = ((response.json() or {}).get("result") or {}).get("value")
        if not values:
            return "missing"
        row = values[0]
        if not row:
            return "missing"
        if row.get("err"):
            return "failed"
        if row.get("confirmationStatus") in {"confirmed", "finalized"}:
            return "confirmed"
        return "pending"

    def token_balance(self, owner, mint):
        response = self.http.post(
            self.rpc_url,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "getTokenAccountsByOwner",
                "params": [owner, {"mint": mint}, {"encoding": "jsonParsed"}],
            },
            timeout=HTTP_TIMEOUT,
        )
        response.raise_for_status()
        values = ((response.json() or {}).get("result") or {}).get("value") or []
        total = 0
        for account in values:
            info = (
                ((account.get("account") or {}).get("data") or {}).get("parsed") or {}
            ).get("info") or {}
            total += int((info.get("tokenAmount") or {}).get("amount") or 0)
        return total

    def sellable_amount(self, mint, balance, slippage_bps=None):
        """Largest amount at or below the balance that Jupiter can route back to SOL.

        A rate limit is not a missing route. It is raised so the buy is tried again
        next cycle instead of skipping the strongest burst.
        """
        amount = int(balance)
        while amount > 0:
            try:
                self.quote(mint, SOL_MINT, amount, slippage_bps)
                return amount
            except Exception as exc:
                if not quote_is_missing_route(exc):
                    raise
                amount //= 2
        return None


class DemoBook:
    """Virtual wallet in front of the live quote and chain reads.

    Buys and sells fill at the Jupiter quote. Nothing is signed or sent.
    Balances of other wallets still come from the chain, so the dev check stays real.
    """

    def __init__(self, inner, lamports, tokens):
        self.inner = inner
        self.lamports = int(lamports)
        self.tokens = {mint: int(amount) for mint, amount in tokens.items()}
        self.demo = True
        self.owner = None
        self._fills = 0

    def bind(self, pubkey):
        self.owner = str(pubkey)

    def sol_lamports(self, owner):
        if self.owner is None or str(owner) == self.owner:
            return self.lamports
        return self.inner.sol_lamports(owner)

    def token_balance(self, owner, mint):
        if self.owner is not None and str(owner) == self.owner:
            return int(self.tokens.get(mint, 0))
        return self.inner.token_balance(owner, mint)

    def paper_fill(self, input_mint, output_mint, amount_in, amount_out):
        amount_in = int(amount_in)
        amount_out = int(amount_out)
        if amount_in <= 0 or amount_out < 0:
            raise RuntimeError("devis démo vide")
        if input_mint == SOL_MINT:
            if amount_in > self.lamports:
                raise RuntimeError("solde démo insuffisant")
            self.lamports -= amount_in
            self.tokens[output_mint] = int(self.tokens.get(output_mint, 0)) + amount_out
        else:
            held = int(self.tokens.get(input_mint, 0))
            if amount_in > held:
                raise RuntimeError("solde jeton démo insuffisant")
            left = held - amount_in
            if left <= 0:
                self.tokens.pop(input_mint, None)
            else:
                self.tokens[input_mint] = left
            self.lamports += amount_out
        self._fills += 1
        return f"demo-{self._fills}"

    def __getattr__(self, name):
        return getattr(self.inner, name)


def execute_order(client, keypair, input_mint, output_mint, amount_raw, slippage_bps=None):
    quote = client.quote(input_mint, output_mint, amount_raw, slippage_bps)
    if getattr(client, "demo", False):
        signature = client.paper_fill(
            input_mint,
            output_mint,
            int(amount_raw),
            int(quote["outAmount"]),
        )
        return signature, quote
    unsigned = client.swap_tx(quote, str(keypair.pubkey()))
    signed = sign_swap_transaction(unsigned, keypair)
    signature = client.send(signed)
    if not client.confirmed(signature):
        raise Unconfirmed(signature)
    return signature, quote


def _quoted_sol_multiple(client, pos, balance):
    """SOL a full (or routable) sale would return, divided by cost. None if unreadable.

    Partial routes (< half the bag) still count: scale the dust quote to the full
    bag. Treating them as unreadable forced a Gecko listed fallback and delayed
    hard-stops on rugs (live Y69: listed still green, SOL fill ≈0).
    """
    try:
        cost = int(pos.get("cost_lamports") or 0)
        balance = int(balance or 0)
    except (TypeError, ValueError):
        return None
    if cost <= 0 or balance <= 0 or not hasattr(client, "quote"):
        return None
    amount = balance
    try:
        if hasattr(client, "sellable_amount"):
            amount = int(client.sellable_amount(pos["mint"], amount) or 0)
        if amount <= 0:
            return None
        quote = client.quote(pos["mint"], SOL_MINT, amount)
        out_mint = quote.get("outputMint")
        if out_mint not in (None, SOL_MINT):
            return None
        out_sol = int(quote["outAmount"])
    except Exception:
        return None
    return (out_sol * (balance / amount)) / cost


def _demo_jupiter_midhold_enabled() -> bool:
    """Y72: mid-hold Jupiter size/impact logs — demo observation only (default ON)."""
    if not _demo_mode():
        return False
    raw = (os.getenv("DEMO_JUPITER_MIDHOLD_LOG") or "yes").strip().lower()
    return raw not in {"0", "no", "false", "off"}


def _demo_jupiter_midhold_exit_enabled() -> bool:
    """Y72→exit: emergency sell on dust/unsellable mid-hold (demo only).

    Default ON in demo after smoke. Set DEMO_JUPITER_MIDHOLD_EXIT=no for log-only
    (Y72 instrumentation without exit). Never arms when DEMO≠yes / REAL_ORDERS=yes.
    Rejected Y71 ideas (prebuy impact, stop 0.85–0.75, max-hold uw) stay OFF.
    """
    if not _demo_mode():
        return False
    if os.getenv("REAL_ORDERS", "").strip().lower() in {"1", "yes", "true"}:
        return False
    raw = (os.getenv("DEMO_JUPITER_MIDHOLD_EXIT") or "yes").strip().lower()
    return raw not in {"0", "no", "false", "off"}


def _midhold_dust_sol_m_thr() -> float:
    """sol_m ≤ thr → dust emergency (default 0.05, well below hard-stop 0.65)."""
    raw = (os.getenv("DEMO_MIDHOLD_DUST_SOL_M") or "0.05").strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 0.05


def _midhold_min_sellable_frac() -> float:
    """sellable_frac ≤ thr → unsellable emergency (default 0.05)."""
    raw = (os.getenv("DEMO_MIDHOLD_MIN_SELLABLE_FRAC") or "0.05").strip()
    try:
        return max(0.0, float(raw))
    except ValueError:
        return 0.05


def _midhold_emergency_reason(snap):
    """Return exit reason if mid-hold mark says dust / invendable / sol_m≈0.

    Uses size+sol_m instrumentation (Y70/Y72). Not an entry filter.
    """
    if not isinstance(snap, dict):
        return None
    dust_thr = _midhold_dust_sol_m_thr()
    sf_thr = _midhold_min_sellable_frac()
    try:
        sf = snap.get("sellable_frac")
        if sf is not None and float(sf) <= sf_thr:
            return "midhold_unsellable"
    except (TypeError, ValueError):
        pass
    marks = snap.get("marks") or {}
    # Prefer full-bag mark; fall back to 0.5.
    for key in ("1", "1.0", "0.5"):
        mark = marks.get(key)
        if not isinstance(mark, dict):
            continue
        reason = mark.get("reason")
        if reason == "unsellable" or (
            mark.get("ok") is False and reason in {"unsellable", "dust"}
        ):
            return "midhold_unsellable"
        sol_m = mark.get("sol_m")
        if sol_m is None:
            continue
        try:
            if float(sol_m) <= dust_thr:
                return "midhold_dust"
        except (TypeError, ValueError):
            continue
    return None


def _quote_price_impact_pct(quote):
    """Extract Jupiter priceImpactPct (or aliases). None if missing/unreadable."""
    if not isinstance(quote, dict):
        return None
    for key in ("priceImpactPct", "priceImpact", "price_impact_pct"):
        if key in quote and quote[key] is not None:
            try:
                return float(quote[key])
            except (TypeError, ValueError):
                return None
    return None


def _jupiter_sell_frac_mark(client, mint, balance, cost_lamports, frac, sellable=None):
    """Quote selling `frac` of the bag → sol_m / impact. Observation only (Y72).

    Caps the quote amount by sellable when provided. Scales dust routes to the
    target frac so sol_m stays comparable across ticks.
    """
    try:
        balance = int(balance or 0)
        cost = int(cost_lamports or 0)
        frac = float(frac)
    except (TypeError, ValueError):
        return None
    if balance <= 0 or cost <= 0 or frac <= 0 or not mint or not hasattr(client, "quote"):
        return None
    target = max(1, int(balance * frac))
    amount = target
    if sellable is not None:
        try:
            sellable_i = int(sellable)
        except (TypeError, ValueError):
            sellable_i = None
        else:
            if sellable_i <= 0:
                return {
                    "frac": frac,
                    "amount": 0,
                    "target": target,
                    "sellable": 0,
                    "out_lamports": None,
                    "sol_m": None,
                    "impact_pct": None,
                    "ok": False,
                    "reason": "unsellable",
                }
            amount = min(amount, sellable_i)
            sellable = sellable_i
    try:
        quote = client.quote(mint, SOL_MINT, amount)
        out_mint = quote.get("outputMint")
        if out_mint not in (None, SOL_MINT):
            return None
        out_sol = int(quote["outAmount"])
        impact = _quote_price_impact_pct(quote)
    except Exception as exc:
        return {
            "frac": frac,
            "amount": amount,
            "target": target,
            "sellable": sellable,
            "out_lamports": None,
            "sol_m": None,
            "impact_pct": None,
            "ok": False,
            "reason": type(exc).__name__,
        }
    if amount <= 0:
        return None
    scaled_out = out_sol * (target / amount)
    sol_m = scaled_out / (cost * frac)
    return {
        "frac": frac,
        "amount": amount,
        "target": target,
        "sellable": sellable,
        "out_lamports": out_sol,
        "sol_m": sol_m,
        "impact_pct": impact,
        "ok": True,
        "reason": None,
    }


def _mid_hold_jupiter_snapshot(client, pos, balance, fracs=DEFAULT_MIDHOLD_FRACS):
    """sellable_frac + per-frac sol_m/impact mid-hold mark (Y72). No exit decisions."""
    try:
        balance = int(balance or 0)
        cost = int((pos or {}).get("cost_lamports") or 0)
        mint = (pos or {}).get("mint")
    except (TypeError, ValueError):
        return None
    if not mint or balance <= 0 or cost <= 0:
        return None
    sellable = None
    if hasattr(client, "sellable_amount"):
        try:
            raw = client.sellable_amount(mint, balance)
            sellable = int(raw) if raw is not None else 0
        except Exception:
            sellable = None
    sellable_frac = None
    if sellable is not None and balance > 0:
        sellable_frac = float(sellable) / float(balance)
    marks = {}
    for f in fracs:
        probe = _jupiter_sell_frac_mark(
            client, mint, balance, cost, f, sellable=sellable
        )
        if probe is None:
            continue
        key = f"{float(f):g}"
        marks[key] = {
            "sol_m": (
                None
                if probe.get("sol_m") is None
                else round(float(probe["sol_m"]), 6)
            ),
            "impact_pct": probe.get("impact_pct"),
            "amount": probe.get("amount"),
            "ok": bool(probe.get("ok")),
            "reason": probe.get("reason"),
        }
    return {
        "ts": time.time(),
        "sellable": sellable,
        "sellable_frac": (
            None if sellable_frac is None else round(float(sellable_frac), 6)
        ),
        "balance": balance,
        "marks": marks,
    }


def _record_mid_hold_jupiter(client, pos, balance):
    """Persist mid-hold Jupiter probe on pos + jsonl (Y72). Exit gated separately."""
    if not _demo_jupiter_midhold_enabled() and not _demo_jupiter_midhold_exit_enabled():
        return None
    try:
        snap = _mid_hold_jupiter_snapshot(client, pos, balance)
        if not snap:
            return None
        pos["jup_midhold"] = snap
        if _demo_jupiter_midhold_enabled():
            row = {
                "ts": snap["ts"],
                "symbol": pos.get("symbol"),
                "mint": pos.get("mint"),
                "size_usd": pos.get("size_usd"),
                "sol_multiple": pos.get("sol_multiple"),
                "peak_multiple": pos.get("peak_multiple"),
                "sellable_frac": snap.get("sellable_frac"),
                "marks": snap.get("marks"),
            }
            JUPITER_MIDHOLD_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with JUPITER_MIDHOLD_LOG_PATH.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return snap
    except Exception:
        return None


def sol_exit_base(client, pos, balance):
    """Base-real exits on the Jupiter SOL multiple (stop / trail), not Gecko.

    Demo mid-hold: if Jupiter size/sol_m says dust or unsellable, fire an
    emergency exit before waiting for the −35 % hard-stop (when EXIT flag ON).
    """
    multiple = _quoted_sol_multiple(client, pos, balance)
    snap = _record_mid_hold_jupiter(client, pos, balance)
    emergency = None
    if _demo_jupiter_midhold_exit_enabled():
        emergency = _midhold_emergency_reason(snap or pos.get("jup_midhold"))
    if multiple is None:
        if emergency:
            pos["sell_fraction"] = 1.0
            pos["pending_banks"] = {}
            return True, emergency
        return False, None
    peak = float(pos.get("peak_multiple") or 1.0)
    reason, peak = should_exit_multiple(
        multiple,
        peak,
        hard_stop=BASE_HARD_STOP,
        trail_arm=_base_trail_arm(),
        trail_drop=_base_trail_drop_for_peak(peak),
        take_profit=_base_take_profit(),
    )
    pos["peak_multiple"] = peak
    pos["sol_multiple"] = multiple
    pos["sell_fraction"] = 1.0
    pos["pending_banks"] = {}
    # Emergency only when normal stop/trail not already firing (salvage residual).
    if emergency and not reason:
        reason = emergency
    return True, reason


def sol_exit(client, pos, balance):
    """Decide from the SOL a sale would actually return.

    The quoted price said OG was a loss while the pool paid about six times
    the stake. When this quote works, that SOL multiple is the exit.
    Returns (priced, reason).
    """
    multiple = _quoted_sol_multiple(client, pos, balance)
    if multiple is None:
        _record_mid_hold_jupiter(client, pos, balance)
        return False, None
    peak = float(pos.get("peak_multiple") or 1.0)
    if multiple > peak:
        peak = multiple
    pos["peak_multiple"] = peak
    pos["sol_multiple"] = multiple
    reason, fraction, banks = sol_sell_plan(
        multiple,
        peak,
        pos.get("bank1"),
        pos.get("bank2"),
    )
    pos["sell_fraction"] = fraction
    pos["pending_banks"] = banks
    _record_mid_hold_jupiter(client, pos, balance)  # Y72 obs only (chain path)
    return True, reason


def bag_to_replace(positions, new_burst):
    """A flat open bag to sell when a stronger burst is waiting and cash is short.

    A coin already quoted at 1x or more stays. So does one that already reached 1.5x.
    """
    try:
        new_burst = int(new_burst)
    except (TypeError, ValueError):
        return None
    choice = None
    choice_burst = None
    for pos in positions or []:
        if pos.get("unsellable"):
            continue
        try:
            current = float(pos.get("sol_multiple"))
            peak = float(pos.get("peak_multiple") or current)
            burst = int(pos.get("burst_score") or 0)
        except (TypeError, ValueError):
            continue
        if current >= 1.0 or peak >= RUNNER_TRAIL_ARM:
            continue
        if new_burst <= burst:
            continue
        if choice is None or burst < choice_burst:
            choice = pos
            choice_burst = burst
    return choice


def sol_sell_plan(multiple, peak, bank1=False, bank2=False):
    """How much of the bag to sell from the SOL multiple.

    A full exit at the first +50% would have cut OG before the pool paid ~6x.
    The public ladder banks 40% at 1.8x and 40% of what remains at 3x, then
    trails the rest once the quote has reached 1.5x. The -10% stop still
    sells everything left.
    """
    try:
        multiple = float(multiple)
        peak = float(peak)
    except (TypeError, ValueError):
        return None, 1.0, {}
    if multiple <= PUMP_HARD_STOP:
        return "stop", 1.0, {}
    if peak >= RUNNER_TRAIL_ARM and multiple <= peak * (1.0 - RUNNER_TRAIL_DROP):
        return "repli", 1.0, {}
    if multiple >= BANK2_MULTIPLE and not bank2:
        if not bank1:
            kept = (1.0 - BANK1_FRACTION) * (1.0 - BANK2_FRACTION)
            return "encaissé", 1.0 - kept, {"bank1": True, "bank2": True}
        return "encaissé", BANK2_FRACTION, {"bank2": True}
    if multiple >= BANK1_MULTIPLE and not bank1:
        return "encaissé", BANK1_FRACTION, {"bank1": True}
    return None, 1.0, {}


def note_sol_high(state, lamports):
    """Remember the wallet high. The start is the first balance seen."""
    try:
        lamports = int(lamports)
    except (TypeError, ValueError):
        return
    if lamports <= 0:
        return
    if not state.get("start_lamports"):
        state["start_lamports"] = lamports
    high = int(state.get("sol_high_lamports") or 0)
    if lamports > high:
        state["sol_high_lamports"] = lamports


def slice_multiple(out_sol, cost_lamports, sold, before):
    """SOL received divided by the cost of the tokens just sold."""
    try:
        out_sol = int(out_sol)
        cost = int(cost_lamports)
        sold = int(sold)
        before = int(before)
    except (TypeError, ValueError):
        return 0.0
    if out_sol <= 0 or cost <= 0 or sold <= 0 or before <= 0:
        return 0.0
    return out_sol / (cost * sold / before)


def note_winner(state, multiple):
    """Remember the best SOL multiple paid by a fill.

    Freezing new buys is decided later by winner_already_banked: a 3x alone
    does not lock while the wallet is still under the 100 USD origin.
    """
    try:
        paid = float(multiple)
    except (TypeError, ValueError):
        return
    best = float(state.get("best_paid") or 0)
    if paid > best:
        state["best_paid"] = paid


def winner_already_banked(state, sol_lamports=None):
    """True once the wallet is 1.5x its origin, or it is back above that origin after a 3x sale.

    A 3x slice while the account is still under its starting capital does not
    stop the search. The 100 to 200 USD stretch kept buying until the SOL was
    actually ahead.
    """
    sol = state.get("sol_lamports") if sol_lamports is None else sol_lamports
    try:
        sol = int(sol or 0)
        origin = int(state.get("origin_lamports") or state.get("start_lamports") or 0)
        best = float(state.get("best_paid") or 0)
    except (TypeError, ValueError):
        return False
    if origin <= 0 or sol <= 0:
        return False
    if sol >= int(origin * LOCK_MULTIPLE):
        return True
    return best >= BANK2_MULTIPLE and sol >= origin


def buys_paused_after_giveback(sol_lamports, start_lamports, high_lamports):
    """True after a real high has given back 30%. The opening buys stay allowed."""
    try:
        sol = int(sol_lamports)
        start = int(start_lamports)
        high = int(high_lamports)
    except (TypeError, ValueError):
        return False
    if start <= 0 or high < int(start * GIVEBACK_ARM):
        return False
    return sol < int(high * GIVEBACK_KEEP)


def _price_by_mint(views):
    prices = {}
    depth = {}
    for view in views:
        mint = view.get("mint")
        price = view.get("price")
        if not mint or not price:
            continue
        liquidity = view.get("liquidity") or 0
        if mint not in prices or liquidity >= depth[mint]:
            prices[mint] = price
            depth[mint] = liquidity
    return prices


def release_dropped(state, client, handle):
    """Drop signatures the chain does not have, or that it rejected."""
    kept = []
    for signature in list(state.get("unconfirmed") or []):
        try:
            status = client.signature_status(signature)
        except Exception as exc:
            emit(f"Vérification impossible ({type(exc).__name__}). Blocage conservé.", handle)
            kept.append(signature)
            continue
        if status in {"missing", "failed"}:
            emit(
                f"Ordre non passé ({status}) {signature}. Le blocage est retiré.",
                handle,
            )
            continue
        kept.append(signature)
        emit(
            f"Ordre encore {status} {signature}. Achats bloqués.",
            handle,
        )
    state["unconfirmed"] = kept
    return bool(kept)


def close_requested():
    return _journal["sell_all"].is_file()


def clear_close_request():
    _journal["sell_all"].unlink(missing_ok=True)


def _order_label(client, sell):
    if getattr(client, "demo", False):
        return "Vente démo" if sell else "Achat démo"
    return "Vente réelle" if sell else "Achat réel"


def free_no_ml_p_bag(state, client, keypair, handle):
    """Demo Y45 bags: sell one no_paper_p / no_ml_p open to free a slot for a scored candidate.

    Only when DEMO_BAG_NO_ML_P is armed (sample ≥ min). Positions with paper_p stay.
    """
    try:
        from memecoin_ai.demo_edge import (
            demo_bag_no_ml_p_active,
            demo_bag_no_ml_p_replace_active,
            pick_no_ml_p_to_replace,
        )
    except Exception:
        return False
    if not demo_bag_no_ml_p_active(closed=state.get("closed")):
        return False
    if not demo_bag_no_ml_p_replace_active():
        return False
    bag = pick_no_ml_p_to_replace(state.get("positions"))
    if bag is None or not bag.get("mint"):
        return False
    balance = int(bag.get("token_amount_raw") or 0)
    if hasattr(client, "token_balance"):
        try:
            held = client.token_balance(str(keypair.pubkey()), bag["mint"])
        except Exception:
            held = None
        if held is not None:
            balance = int(held)
    if balance <= 0:
        return False
    amount = balance
    try:
        if hasattr(client, "sellable_amount"):
            amount = int(client.sellable_amount(bag["mint"], balance) or 0)
        if amount <= 0:
            bag["unsellable"] = True
            emit(
                f"Vente {bag.get('symbol')} (no_ml_p) impossible: aucune route.",
                handle,
            )
            return False
        preview = client.quote(bag["mint"], SOL_MINT, amount)
        out_sol = int(preview.get("outAmount") or 0)
    except Exception as exc:
        if quote_is_missing_route(exc):
            bag["unsellable"] = True
            emit(
                f"Vente {bag.get('symbol')} (no_ml_p) impossible: aucune route.",
                handle,
            )
        else:
            emit(
                f"Vente {bag.get('symbol')} (no_ml_p) illisible "
                f"({type(exc).__name__}).",
                handle,
            )
        return False
    try:
        signature, quote = execute_order(
            client, keypair, bag["mint"], SOL_MINT, amount
        )
    except Exception as exc:
        if quote_is_missing_route(exc):
            bag["unsellable"] = True
        emit(
            f"Vente {bag.get('symbol')} (no_ml_p) échouée ({type(exc).__name__}).",
            handle,
        )
        return False
    emit(
        f"{_order_label(client, True)} {bag.get('symbol')}: bag no_ml_p remplacé "
        f"par candidat scoré, signature {signature}",
        handle,
    )
    out_sol = 0
    try:
        out_sol = int((quote or {}).get("outAmount") or 0)
    except (TypeError, ValueError):
        out_sol = 0
    paid = slice_multiple(out_sol, bag.get("cost_lamports"), balance, balance)
    note_winner(state, paid)
    state["positions"] = [pos for pos in state["positions"] if pos is not bag]
    closed = {
        "symbol": bag.get("symbol"),
        "mint": bag.get("mint"),
        "reason": "replace_no_ml_p",
        "size_usd": bag.get("size_usd"),
        "sell_signature": signature,
        "closed_at": time.time(),
    }
    if paid is not None and float(paid) >= 0:
        closed["sol_multiple"] = round(float(paid), 4)
    if bag.get("demo_edge"):
        closed["demo_edge"] = bag.get("demo_edge")
    state["closed"].append(closed)
    _sync_demo_balance(state, client)
    return True


def free_a_flat_bag(state, client, keypair, handle, new_burst):
    """Sell one underwater bag so a stronger burst can be bought. No real send in demo."""
    bag = bag_to_replace(state.get("positions"), new_burst)
    if bag is None or not bag.get("mint"):
        return False
    balance = int(bag.get("token_amount_raw") or 0)
    if hasattr(client, "token_balance"):
        try:
            held = client.token_balance(str(keypair.pubkey()), bag["mint"])
        except Exception:
            held = None
        if held is not None:
            balance = int(held)
    if balance <= 0:
        return False
    amount = balance
    try:
        if hasattr(client, "sellable_amount"):
            amount = int(client.sellable_amount(bag["mint"], balance) or 0)
        if amount <= 0 or amount * 2 < balance:
            bag["unsellable"] = True
            emit(
                f"Vente {bag['symbol']} impossible: aucune route. "
                "Le bot n'essaiera plus de le vendre.",
                handle,
            )
            return False
        preview = client.quote(bag["mint"], SOL_MINT, amount)
        out_sol = int(preview.get("outAmount") or 0)
    except Exception as exc:
        if quote_is_missing_route(exc):
            bag["unsellable"] = True
            emit(
                f"Vente {bag['symbol']} impossible: aucune route. "
                "Le bot n'essaiera plus de le vendre.",
                handle,
            )
        else:
            emit(
                f"Vente {bag['symbol']} illisible ({type(exc).__name__}). "
                "Position conservée.",
                handle,
            )
        return False
    if hasattr(client, "sol_lamports") and hasattr(client, "sol_usd"):
        future = int(client.sol_lamports(str(keypair.pubkey()))) + out_sol
        if not wallet_can_buy(future, client.sol_usd(), PAPER_TRADE_USD):
            return False
    try:
        signature, quote = execute_order(
            client, keypair, bag["mint"], SOL_MINT, amount
        )
    except Exception as exc:
        if quote_is_missing_route(exc):
            bag["unsellable"] = True
            emit(
                f"Vente {bag['symbol']} impossible: aucune route. "
                "Le bot n'essaiera plus de le vendre.",
                handle,
            )
        else:
            emit(
                f"Vente {bag['symbol']} illisible ({type(exc).__name__}). "
                "Position conservée.",
                handle,
            )
        return False
    emit(
        f"{_order_label(client, True)} {bag['symbol']}: remplacé "
        f"pour un burst plus fort, signature {signature}",
        handle,
    )
    out_sol = 0
    try:
        out_sol = int((quote or {}).get("outAmount") or 0)
    except (TypeError, ValueError):
        out_sol = 0
    note_winner(state, slice_multiple(out_sol, bag.get("cost_lamports"), balance, balance))
    state["positions"] = [pos for pos in state["positions"] if pos is not bag]
    state["closed"].append({
        "symbol": bag.get("symbol"),
        "mint": bag.get("mint"),
        "reason": "remplacé",
        "size_usd": bag.get("size_usd"),
        "sell_signature": signature,
    })
    _sync_demo_balance(state, client)
    return True


def run_real_cycle(state, views, client, keypair, handle, now):
    """Sell positions that hit the exit rule, then buy new Pump.fun pairs."""
    buys_blocked = release_dropped(state, client, handle)
    closing = close_requested()
    if closing:
        emit("Fermeture demandée: vente de toutes les positions. Le SOL reste.", handle)
    if hasattr(client, "sol_lamports") and hasattr(client, "sol_usd"):
        try:
            lamports = client.sol_lamports(str(keypair.pubkey()))
            price = client.sol_usd()
            state["sol_lamports"] = lamports
            state["sol_usd"] = round((lamports / 1_000_000_000) * price, 2)
            emit(
                f"Solde du compte: {lamports / 1_000_000_000:.4f} SOL "
                f"({state['sol_usd']:.2f} USD). Réserve de frais 0.05 SOL.",
                handle,
            )
        except Exception as exc:
            emit(f"Solde du compte illisible ({type(exc).__name__}).", handle)
    prices = _price_by_mint(views)
    still_open = []
    opened = []
    for pos in state["positions"]:
        price = prices.get(pos["mint"])
        if not price and pos.get("mint") and hasattr(client, "token_price_usd"):
            try:
                price = client.token_price_usd(pos["mint"])
            except Exception:
                price = None
        if not price:
            price = pos.get("last_price") or pos["entry_price"]
        pos["last_price"] = price
        held_for_exit = pos.get("token_amount_raw")
        if pos.get("mint") and pos.get("mint") != SOL_MINT and hasattr(client, "token_balance"):
            try:
                chain_balance = client.token_balance(str(keypair.pubkey()), pos["mint"])
            except Exception:
                chain_balance = None
            if chain_balance is not None:
                held_for_exit = chain_balance
        if strategy_is_base():
            # Prefer Jupiter SOL multiple (OG was "stop" on Gecko while the pool paid ~6x).
            # Y69: when SOL is unreadable, do NOT fall back to listed — Gecko stays
            # green on rugs and delayed the hard-stop until the fill was already ~0.
            priced, sol_reason = sol_exit_base(client, pos, held_for_exit)
            if priced:
                reason = sol_reason
                peak = pos.get("peak_price") or price
            else:
                reason, peak = None, (pos.get("peak_price") or price)
        else:
            priced, sol_reason = sol_exit(client, pos, held_for_exit)
            if priced:
                reason, peak = sol_reason, pos.get("peak_price") or price
            else:
                reason, peak = should_exit(pos["entry_price"], price, pos.get("peak_price"))
        pos["peak_price"] = peak
        if closing and pos.get("mint") and pos.get("mint") != SOL_MINT and not pos.get("unsellable"):
            reason = "fermeture"
        if pos.get("mint") and pos.get("mint") != SOL_MINT and hasattr(client, "token_balance"):
            try:
                held_raw = client.token_balance(str(keypair.pubkey()), pos["mint"])
            except Exception:
                held_raw = None
            if held_raw == 0:
                emit(
                    f"Position {pos['symbol']} retirée: plus aucun jeton sur le portefeuille.",
                    handle,
                )
                state["closed"].append({
                    "symbol": pos["symbol"],
                    "mint": pos["mint"],
                    "reason": "solde nul",
                    "size_usd": pos["size_usd"],
                    "sell_signature": "",
                })
                continue
        if pos.get("unsellable"):
            still_open.append(pos)
            continue
        if not reason:
            still_open.append(pos)
            continue
        if pos.get("mint") == SOL_MINT:
            still_open.append(pos)
            continue
        try:
            balance = None
            if hasattr(client, "token_balance"):
                balance = client.token_balance(str(keypair.pubkey()), pos["mint"])
            if balance == 0:
                emit(
                    f"Vente {pos['symbol']}: plus aucun jeton sur le portefeuille. "
                    "Position retirée, le SOL reste.",
                    handle,
                )
                state["closed"].append({
                    "symbol": pos["symbol"],
                    "mint": pos["mint"],
                    "reason": "solde nul",
                    "size_usd": pos["size_usd"],
                    "sell_signature": "",
                })
                continue
            amount = int(pos["token_amount_raw"])
            if balance:
                amount = min(amount, int(balance)) if not closing else int(balance)
            fraction = 1.0 if closing else float(pos.get("sell_fraction") or 1.0)
            if fraction < 0.999:
                partial = int(amount * fraction)
                if partial >= 1 and amount - partial >= 1:
                    amount = partial
            slippage = 5000 if closing else None
            signature = None
            filled_quote = None
            attempt = int(amount)
            last_error = None
            for _ in range(8):
                if hasattr(client, "sellable_amount"):
                    attempt = client.sellable_amount(pos["mint"], attempt, slippage) or 0
                if attempt <= 0:
                    break
                try:
                    signature, filled_quote = execute_order(
                        client,
                        keypair,
                        pos["mint"],
                        SOL_MINT,
                        attempt,
                        slippage,
                    )
                    break
                except Unconfirmed:
                    raise
                except Exception as exc:
                    last_error = exc
                    text = str(exc).lower()
                    if (
                        "0x1788" not in text
                        and "simulation failed" not in text
                        and "route" not in text
                        and "400" not in text
                    ):
                        raise
                    attempt //= 2
                    emit(
                        f"Vente {pos['symbol']} refusée par le pool, essai plus petit.",
                        handle,
                    )
            if signature is None:
                raise RuntimeError(last_error or "aucune route de vente")
        except Unconfirmed as exc:
            state["unconfirmed"].append(exc.signature)
            emit(
                f"Vente {pos['symbol']} envoyée, non confirmée {exc.signature}. "
                "Nouveaux achats bloqués.",
                handle,
            )
            still_open.append(pos)
            continue
        except Exception as exc:
            fails = state.setdefault("sell_fail_counts", {})
            if "aucune route" in str(exc) or "400" in str(exc):
                fails["no_route"] = int(fails.get("no_route") or 0) + 1
                pos["unsellable"] = True
                emit(
                    f"Vente {pos['symbol']} impossible: aucune route. "
                    "Le bot n'essaiera plus de le vendre.",
                    handle,
                )
            else:
                fails["other"] = int(fails.get("other") or 0) + 1
                emit(f"Vente {pos['symbol']} non envoyée ({exc}). Position conservée.", handle)
            still_open.append(pos)
            continue
        before = int(pos.get("token_amount_raw") or 0)
        left = None
        if hasattr(client, "token_balance"):
            try:
                left = client.token_balance(str(keypair.pubkey()), pos["mint"])
            except Exception:
                left = None
        if left is None:
            left = max(0, before - int(attempt))
        banks = pos.pop("pending_banks", None) or {}
        out_sol = 0
        if filled_quote:
            try:
                out_sol = int(filled_quote.get("outAmount") or 0)
            except (TypeError, ValueError):
                out_sol = 0
        sold_now = (before - int(left)) if left else before
        if sold_now <= 0:
            sold_now = int(attempt)
        paid = slice_multiple(out_sol, pos.get("cost_lamports"), sold_now, before)
        note_winner(state, paid)
        share = ""
        if fraction < 0.999:
            share = f" {round(fraction * 100):.0f}%"
        paid_label = f" à x{paid:.2f}" if paid > 0 else ""
        emit(
            f"{_order_label(client, True)} {pos['symbol']}: {reason}{share}{paid_label} signature {signature}",
            handle,
        )
        if left:
            sold = before - int(left)
            if (closing or fraction >= 0.999) and before > 0 and sold * 100 < before:
                pos["unsellable"] = True
                emit(
                    f"Vente {pos['symbol']} arrêtée: le pool ne reprend qu'une poussière.",
                    handle,
                )
                dust = {
                    "symbol": pos["symbol"],
                    "mint": pos["mint"],
                    "reason": "invendable",
                    "size_usd": pos["size_usd"],
                    "sell_signature": signature,
                }
                # Y70: keep exact 0.0 rugs (truthy check dropped sol_multiple=0).
                if pos.get("sol_multiple") is not None:
                    try:
                        dust["sol_multiple"] = round(float(pos.get("sol_multiple")), 4)
                    except (TypeError, ValueError):
                        pass
                if reason:
                    dust["exit_signal"] = reason
                state["closed"].append(dust)
                continue
            if before > 0 and pos.get("cost_lamports"):
                pos["cost_lamports"] = int(int(pos["cost_lamports"]) * int(left) / before)
            pos["token_amount_raw"] = int(left)
            if sold * 2 >= int(amount):
                pos.update(banks)
            emit(f"Vente partielle {pos['symbol']}: il reste des jetons, la vente continue.", handle)
            still_open.append(pos)
            continue
        closed = {
            "symbol": pos["symbol"],
            "mint": pos["mint"],
            "reason": reason,
            "size_usd": pos["size_usd"],
            "sell_signature": signature,
            "entry_price": pos.get("entry_price"),
            "exit_price": pos.get("last_price"),
            "cost_lamports": pos.get("cost_lamports"),
            "out_lamports": out_sol or None,
            "opened_at": pos.get("opened_at"),
            "closed_at": now,
            "m5_change": pos.get("m5_change"),
            "m5_buys": pos.get("m5_buys"),
            "m5_sells": pos.get("m5_sells"),
            "m5_volume": pos.get("m5_volume"),
        }
        try:
            entry = float(pos.get("entry_price") or 0)
            exit_px = float(pos.get("last_price") or 0)
            if entry > 0 and exit_px > 0:
                closed["listed_multiple"] = round(exit_px / entry, 4)
        except (TypeError, ValueError):
            pass
        # Always persist exit multiple when known (incl. exact 0.0 rugs).
        if paid is not None and float(paid) >= 0:
            closed["sol_multiple"] = round(float(paid), 4)
        elif pos.get("sol_multiple") is not None:
            try:
                closed["sol_multiple"] = round(float(pos.get("sol_multiple")), 4)
            except (TypeError, ValueError):
                pass
        if pos.get("peak_multiple") is not None:
            closed["peak_multiple"] = pos.get("peak_multiple")
        if pos.get("position_id"):
            closed["position_id"] = pos.get("position_id")
        # Demo audit: keep dual/paper sizing source on closed (was always MISSING).
        if pos.get("demo_edge"):
            closed["demo_edge"] = pos.get("demo_edge")
        state["closed"].append(closed)
        try:
            import obs_collect

            if obs_collect.is_enabled():
                sol_px = None
                try:
                    sol_px = client.sol_usd() if hasattr(client, "sol_usd") else None
                except Exception:
                    sol_px = None
                obs_collect.record_close(
                    pos, closed, exit_quote=filled_quote, sol_usd=sol_px
                )
        except Exception:
            pass
    if closing:
        kept = []
        for pos in still_open:
            if not pos.get("unsellable"):
                kept.append(pos)
                continue
            emit(
                f"Position {pos['symbol']} retirée: aucune route de vente.",
                handle,
            )
            state["closed"].append({
                "symbol": pos["symbol"],
                "mint": pos["mint"],
                "reason": "invendable",
                "size_usd": pos["size_usd"],
                "sell_signature": "",
            })
        still_open = kept
    state["positions"] = still_open
    if closing and not still_open:
        clear_close_request()
        emit("Toutes les positions sont fermées. Le SOL est resté sur le portefeuille.", handle)
    elif closing and still_open and all(pos.get("unsellable") for pos in still_open):
        clear_close_request()
        emit("Fermeture arrêtée: les positions restantes n'ont pas de route de vente.", handle)
    if buys_blocked or closing:
        _sync_demo_balance(state, client)
        save_state(state)
        return []
    if not strategy_is_base():
        locked = winner_already_banked(state, state.get("sol_lamports"))
        state["profit_locked"] = locked
        if locked:
            emit(
                "Achat refusé: le compte a dépassé son départ après un x3, "
                "ou il est déjà à x1.5. Les ventes continuent.",
                handle,
            )
            _sync_demo_balance(state, client)
            save_state(state)
            return opened
        if hasattr(client, "sol_lamports"):
            try:
                live_sol = client.sol_lamports(str(keypair.pubkey()))
                state["sol_lamports"] = live_sol
                note_sol_high(state, live_sol)
            except Exception:
                live_sol = state.get("sol_lamports")
            reference = state.get("origin_lamports") or state.get("start_lamports")
            if buys_paused_after_giveback(
                live_sol,
                reference,
                state.get("sol_high_lamports"),
            ):
                emit(
                    "Achat refusé: le gain du début a redescendu de 30 %. Les ventes continuent.",
                    handle,
                )
                _sync_demo_balance(state, client)
                save_state(state)
                return opened
    else:
        state["profit_locked"] = False
        if expectancy_blocks_buys(state):
            mean = mean_sol_multiple(state.get("closed"))
            emit(
                f"Achat refusé: espérance SOL mesurée x{mean:.2f} sur "
                f"{_expectancy_min_closed()}+ trades (seuil x{_expectancy_floor():.2f}). "
                "Les ventes continuent.",
                handle,
            )
            _sync_demo_balance(state, client)
            save_state(state)
            return opened
        killed, kill_why, kill_detail = kill_switch_blocks_buys(state, now=now)
        if killed:
            note_refuse(state, kill_why or "kill_switch")
            emit(
                f"Achat refusé: kill-switch capital ({kill_why}) "
                f"detail={kill_detail}. Positions ouvertes gérées normalement "
                "(pas un spend-cap cumulé).",
                handle,
            )
            _sync_demo_balance(state, client)
            save_state(state)
            return opened

    held = {pos["mint"] for pos in state["positions"]}
    seen_names = {
        str(pos.get("symbol") or "").casefold()
        for pos in list(state["positions"]) + list(state.get("closed") or [])
        if pos.get("symbol")
    }
    if strategy_is_base():
        # Journaled OG session: every ok pump.fun pool, several buys until the 100 cap.
        candidates = [
            view for view in views
            if view.get("ok")
            and view.get("mint") not in held
            and str(view.get("symbol") or "").casefold() not in seen_names
        ]
        emit(f"Coins pump.fun gardés: {len(candidates)}.", handle)
        ranked = []
        for view in candidates:
            # Score obs d'abord — nourrit le scoreur paper (symbiose).
            note_opportunity_score(view, handle, phase="detect")
        try:
            from memecoin_ai.demo_edge import demo_edge_active, demo_prepare_cycle

            if demo_edge_active():
                prepared, rejected = demo_prepare_cycle(
                    candidates, default_stake=float(trade_size_usd())
                )
                for why, view in rejected:
                    note_refuse(state, why or "paper_gate", view.get("symbol"), view=view)
                    if why == "antipump":
                        emit(
                            f"Achat refusé {view.get('symbol')}: anti-pump démo "
                            f"(m5 haut + peu de sells).",
                            handle,
                        )
                    else:
                        emit(
                            f"Achat refusé {view.get('symbol')}: filtre paper "
                            f"({why}).",
                            handle,
                        )
                n_hi = sum(
                    1
                    for v in prepared
                    if float((v.get("demo_edge_meta") or {}).get("stake") or 0) >= 20
                )
                top_p = None
                if prepared:
                    top_p = (prepared[0].get("demo_edge_meta") or {}).get("p")
                emit(
                    f"Symbiose IA: {len(prepared)}/{len(candidates)} paper "
                    f"({n_hi}×mise22"
                    + (f", top p={top_p}" if top_p is not None else "")
                    + ").",
                    handle,
                )
                for view in prepared:
                    p = float(view.get("demo_edge_p") or 0.0)
                    ranked.append((p, view))
            else:
                for view in candidates:
                    ranked.append((1, view))
        except Exception as exc:
            emit(
                f"Symbiose IA indisponible ({type(exc).__name__}) — ordre chrono.",
                handle,
            )
            for view in candidates:
                ranked.append((1, view))
        if not ranked:
            emit("Aucun memecoin pump.fun gardé pour une mise.", handle)
            _sync_demo_balance(state, client)
            save_state(state)
            return opened
    else:
        candidates = [
            view for view in views
            if on_chain_candidate(view)
            and view.get("mint") not in held
            and str(view.get("symbol") or "").casefold() not in seen_names
        ]
        measured = hasattr(client, "mint_burst")
        if measured:
            fresh = [
                view for view in candidates
                if view.get("age") is not None and view["age"] <= BURST_POOL_MAX_AGE
            ]
            fresh.sort(key=lambda view: view["age"])
            candidates = fresh[:BURST_MEASURE_LIMIT]
        ranked = []
        for view in candidates:
            if measured:
                try:
                    score = client.mint_burst(view["mint"])
                except Exception as exc:
                    emit(
                        f"Burst {view['symbol']}: illisible ({type(exc).__name__}).",
                        handle,
                    )
                    continue
                if not score:
                    emit(f"Burst {view['symbol']}: trop faible.", handle)
                    continue
                emit(f"Burst {view['symbol']}: {score} transactions réussies.", handle)
            else:
                score = runner_score(view)
                if not score:
                    continue
            view["burst_score"] = score
            ranked.append((score, view))
        ranked.sort(key=lambda item: -item[0])
        label = "Bursts réels" if measured else "Runners assez forts"
        head = "Pools mesurés" if measured else "Coins pas trop baissiers, avec des acheteurs"
        emit(f"{head}: {len(candidates)}. {label}: {len(ranked)}.", handle)
        if not ranked:
            emit(
                "Aucun burst réel sur la chaîne." if measured else "Aucun memecoin assez fort pour une mise.",
                handle,
            )
            _sync_demo_balance(state, client)
            save_state(state)
            return opened
    candidates = [view for _score, view in ranked]
    freed_a_bag = False
    for view in candidates:
        block = entry_block_reason(0, len(opened))
        if block == "cycle":
            note_refuse(state, "cycle", view=view)
            if strategy_is_base():
                emit("Achat refusé: assez de mises pour ce cycle.", handle)
            else:
                emit("Achat refusé: une seule mise par cycle.", handle)
            break
        if hasattr(client, "dev_bought"):
            try:
                taken = client.dev_bought(view["mint"])
            except Exception:
                # Fail-closed: uncertain / RPC error → refuse the buy.
                note_refuse(state, "dev_uncertain", view.get("symbol"), view=view)
                emit(
                    f"Achat refusé {view['symbol']}: vérification du dev "
                    "illisible ou incertaine.",
                    handle,
                )
                continue
            if taken:
                note_refuse(state, "dev_gt_30", view.get("symbol"), view=view)
                emit(
                    f"Achat refusé {view['symbol']}: le dev détient plus de "
                    f"{int(DEV_MAX_SHARE * 100)} % du coin.",
                    handle,
                )
                continue
        if not strategy_is_base() and hasattr(client, "mint_controlled"):
            try:
                hidden = client.mint_controlled(view["mint"])
            except Exception:
                hidden = True
            if hidden:
                note_refuse(state, "mint_controlled", view.get("symbol"), view=view)
                emit(
                    f"Achat refusé {view['symbol']}: le dev peut encore "
                    "créer, geler ou taxer les jetons.",
                    handle,
                )
                continue
        if not strategy_is_base() and hasattr(client, "user_holder_share"):
            try:
                share = client.user_holder_share(view["mint"])
            except Exception:
                share = None
            if share is not None and share > TOP_HOLDER_SHARE:
                note_refuse(state, "holders", view.get("symbol"), view=view)
                emit(
                    f"Achat refusé {view['symbol']}: les plus gros portefeuilles "
                    f"détiennent {round(share * 100)} % du coin.",
                    handle,
                )
                continue
            if share is not None:
                view["holder_share"] = round(share, 4)
        elif not strategy_is_base() and hasattr(client, "concentrated_holders"):
            try:
                crowded = client.concentrated_holders(view["mint"])
            except Exception:
                crowded = False
            if crowded:
                note_refuse(state, "holders", view.get("symbol"), view=view)
                emit(
                    f"Achat refusé {view['symbol']}: les plus gros portefeuilles "
                    "détiennent plus de 60 % du coin.",
                    handle,
                )
                continue
        try:
            live_balance = None
            stake = trade_size_usd()
            # Cap ouvert d'abord — évite antipump/sizing inutiles quand full.
            # Y45 bags: si full + candidat scoré, tenter replace d'un bag no_ml_p.
            if strategy_is_base() and len(state["positions"]) >= MAX_OPEN_BASE:
                replaced = False
                cand_p = view.get("demo_edge_p")
                if cand_p is not None:
                    try:
                        replaced = free_no_ml_p_bag(state, client, keypair, handle)
                    except Exception as exc:
                        emit(
                            f"Replace no_ml_p ignoré ({type(exc).__name__}).",
                            handle,
                        )
                        replaced = False
                if not replaced or len(state["positions"]) >= MAX_OPEN_BASE:
                    note_refuse(state, "max_open", view=view)
                    emit(
                        f"Achat refusé: déjà {MAX_OPEN_BASE} positions ouvertes.",
                        handle,
                    )
                    break
            # Symbiose : sizing déjà posé par demo_prepare_cycle ; sinon fallback.
            try:
                from memecoin_ai.demo_edge import (
                    count_no_ml_p_opens,
                    demo_apply_stake_warmup,
                    demo_bag_no_ml_p_active,
                    demo_bag_no_ml_p_max,
                    demo_closed_mean_sol_m,
                    demo_edge_active,
                    demo_recommended_stake,
                )

                if demo_edge_active():
                    if view.get("demo_edge_stake") is not None:
                        stake = float(view["demo_edge_stake"])
                        size_meta = view.get("demo_edge_meta") or {}
                    else:
                        stake, size_meta = demo_recommended_stake(
                            view, default_stake=float(stake)
                        )
                        view["demo_edge_stake"] = stake
                        view["demo_edge_meta"] = size_meta
                    # Warmup: no stake_hi until dual mean healthy (rugs @22 post-n10).
                    try:
                        lo_cap = float(size_meta.get("stake_lo") or 10.0)
                    except (TypeError, ValueError):
                        lo_cap = 10.0
                    if size_meta.get("stake_lo") is None:
                        try:
                            lo_cap = float(
                                (os.getenv("DEMO_STAKE_LO") or "10").strip() or 10
                            )
                        except ValueError:
                            lo_cap = 10.0
                    closed_rows = state.get("closed") or []
                    stake, size_meta = demo_apply_stake_warmup(
                        stake,
                        size_meta,
                        n_closed=len(closed_rows),
                        stake_lo=lo_cap,
                        mean_sol_m=demo_closed_mean_sol_m(closed_rows),
                    )
                    view["demo_edge_stake"] = stake
                    view["demo_edge_meta"] = size_meta
                    if size_meta.get("sizing_enabled") or size_meta.get("warmup_capped"):
                        emit(
                            f"Sizing démo {view.get('symbol')}: {stake:.0f} USD "
                            f"(p={size_meta.get('p')} · {size_meta.get('source')}"
                            + (
                                " · warmup_cap"
                                if size_meta.get("warmup_capped")
                                else ""
                            )
                            + ").",
                            handle,
                        )
                    if stake <= 0:
                        why_skip = size_meta.get("source") or "p_min"
                        note_refuse(state, why_skip, view=view)
                        if why_skip == "no_paper_p":
                            emit(
                                f"Achat refusé {view.get('symbol')}: "
                                "paper_scorer / p unavailable (no_paper_p) — "
                                "DEMO_SKIP_NO_PAPER_P forward-only.",
                                handle,
                            )
                        else:
                            emit(
                                f"Achat refusé {view.get('symbol')}: p sous DEMO_P_MIN "
                                f"(p={size_meta.get('p')}).",
                                handle,
                            )
                        continue
                    # Concurrent cap on no_ml_p bags (when policy armed).
                    if (
                        demo_bag_no_ml_p_active(closed=state.get("closed"))
                        and size_meta.get("p") is None
                        and count_no_ml_p_opens(state.get("positions"))
                        >= demo_bag_no_ml_p_max()
                    ):
                        note_refuse(state, "bag_no_ml_p_cap", view=view)
                        emit(
                            f"Achat refusé {view.get('symbol')}: plafond concurrent "
                            f"no_ml_p ({demo_bag_no_ml_p_max()}) — DEMO_BAG_NO_ML_P.",
                            handle,
                        )
                        continue
            except Exception as exc:
                emit(
                    f"Demo edge ignoré ({type(exc).__name__}) — mise {stake:.0f} USD.",
                    handle,
                )
            if spend_cap_blocks_buy(state, stake):
                note_refuse(state, "plafond", view=view)
                cap_txt = (
                    "illimité"
                    if HARD_SPEND_CAP_USD is None
                    else f"{float(HARD_SPEND_CAP_USD):.0f} USD"
                )
                emit(
                    f"Achat refusé: plafond cumulé {cap_txt} "
                    f"(déjà dépensé {lifetime_spent_usd(state):.0f}). "
                    "Les reventes ne rouvrent pas le budget.",
                    handle,
                )
                break
            if hasattr(client, "sol_lamports"):
                live_balance = client.sol_lamports(str(keypair.pubkey()))
                price = client.sol_usd()
                state["sol_lamports"] = live_balance
                state["sol_usd"] = round((live_balance / 1_000_000_000) * price, 2)
                lamports = usd_to_lamports(stake, price)
            else:
                price = None
                lamports = usd_to_lamports(stake, client.sol_usd())
            # Always check we can sell back to SOL before buying (base_real included).
            try:
                ok_resale, resale_why = probe_resale(client, view["mint"], lamports)
            except Exception as exc:
                if not quote_is_missing_route(exc):
                    emit(
                        f"Achat {view['symbol']}: devis Jupiter illisible "
                        f"({type(exc).__name__}). Nouvel essai au prochain cycle.",
                        handle,
                    )
                    break
                ok_resale, resale_why = False, "no_sell_route"
            if not ok_resale:
                view["resale_ok"] = False
                note_opportunity_score(view, None, phase="refuse_resale")
                note_refuse(state, resale_why or "no_sell_route", view.get("symbol"), view=view)
                emit(
                    f"Achat refusé {view['symbol']}: pas de route pour revendre en SOL.",
                    handle,
                )
                continue
            view["resale_ok"] = True
            if live_balance is not None:
                if not wallet_can_buy(live_balance, price, stake):
                    if not strategy_is_base() and not freed_a_bag and free_a_flat_bag(
                        state, client, keypair, handle, view.get("burst_score")
                    ):
                        freed_a_bag = True
                        live_balance = client.sol_lamports(str(keypair.pubkey()))
                        price = client.sol_usd()
                        state["sol_lamports"] = live_balance
                        state["sol_usd"] = round((live_balance / 1_000_000_000) * price, 2)
                    if not wallet_can_buy(live_balance, price, stake):
                        needed = usd_to_lamports(stake, price)
                        if live_balance - needed < MIN_WALLET_LAMPORTS:
                            note_refuse(state, "floor_sol", view.get("symbol"), view=view)
                            emit(
                                f"Achat refusé: il resterait moins de 0.15 SOL "
                                f"({state['sol_usd']:.2f} USD sur le compte). Les ventes continuent.",
                                handle,
                            )
                        else:
                            note_refuse(state, "solde", view.get("symbol"), view=view)
                            emit(
                                f"Achat refusé: solde libre insuffisant "
                                f"({state['sol_usd']:.2f} USD sur le compte, réserve 0.05 SOL).",
                                handle,
                            )
                        break
                lamports = min(lamports, live_balance - FEE_RESERVE_LAMPORTS)
            signature, quote = execute_order(
                client, keypair, SOL_MINT, view["mint"], lamports
            )
        except Unconfirmed as exc:
            state["unconfirmed"].append(exc.signature)
            emit(
                f"Achat {view['symbol']} envoyé, non confirmé {exc.signature}. "
                "Nouveaux achats bloqués.",
                handle,
            )
            break
        except Exception as exc:
            emit(f"Achat {view['symbol']} non envoyé ({exc}).", handle)
            continue
        out_amount = int(quote["outAmount"])
        score = runner_score(view)
        pos = {
            "symbol": view["symbol"],
            "mint": view["mint"],
            "pair": view["pair"],
            "entry_price": view["price"],
            "last_price": view["price"],
            "peak_price": view["price"],
            "size_usd": stake,
            "token_amount_raw": out_amount,
            "cost_lamports": int(lamports),
            "opened_at": now,
            "buy_signature": signature,
            "m5_change": view.get("m5_change"),
            "m5_buys": view.get("m5_buys"),
            "m5_sells": view.get("m5_sells"),
            "m5_volume": view.get("m5_volume"),
            "runner_score": None if score is None else round(float(score), 2),
            "burst_score": view.get("burst_score"),
            "holder_share": view.get("holder_share"),
        }
        if view.get("demo_edge_meta"):
            pos["demo_edge"] = view.get("demo_edge_meta")
            pos["size_usd"] = float(stake)
        try:
            import obs_collect

            if obs_collect.is_enabled():
                pos["position_id"] = obs_collect.new_position_id()
        except Exception:
            pass
        state["positions"].append(pos)
        state["spent_usd"] = round(lifetime_spent_usd(state) + float(stake), 2)
        state["lifetime_spent_usd"] = float(state["spent_usd"])
        buy_score = note_opportunity_score(view, None, phase="buy")
        try:
            import obs_collect

            if obs_collect.is_enabled():
                sol_px = None
                try:
                    sol_px = client.sol_usd() if hasattr(client, "sol_usd") else None
                except Exception:
                    sol_px = None
                obs_collect.record_buy(
                    view, pos, buy_score, quote=quote, sol_usd=sol_px
                )
        except Exception:
            pass
        held.add(view["mint"])
        opened.append(pos)
        emit(
            f"{_order_label(client, False)} {view['symbol']}: {stake:.0f} USD "
            f"signature {signature}",
            handle,
        )
    _sync_demo_balance(state, client)
    save_state(state)
    return opened


def _sync_demo_balance(state, client):
    """Keep the demo journal on the virtual wallet. The real wallet is untouched."""
    if not getattr(client, "demo", False):
        return
    state["mode"] = "demo"
    state["sol_lamports"] = int(client.lamports)


def _expected_wallet():
    noted = (os.getenv("WALLET_ADDRESS") or "").strip()
    return noted or NOTED_PUBLIC_WALLET


def run_real(fetch_pairs, http=requests, sleep=time.sleep):
    """Trade until REAL_MAX_CYCLES, or forever when that variable is empty."""
    if os.getenv("REAL_ORDERS", "").strip().lower() != "yes":
        print("REAL_ORDERS n'est pas yes. Aucun envoi.", flush=True)
        return 2
    if (REAL_SPEND_CAP_USD is None) != (HARD_SPEND_CAP_USD is None):
        print("Plafond spend incohérent (sim_rules vs real_exec). Aucun envoi.", flush=True)
        return 2
    if (
        REAL_SPEND_CAP_USD is not None
        and HARD_SPEND_CAP_USD is not None
        and float(REAL_SPEND_CAP_USD) != float(HARD_SPEND_CAP_USD)
    ):
        print("Le plafond du code diverge. Aucun envoi.", flush=True)
        return 2
    secret = os.getenv("PRIVATE_KEY") or ""
    rpc = (os.getenv("SOLANA_RPC_URL") or "").strip()
    if not secret.strip() or not rpc:
        print(
            "PRIVATE_KEY ou SOLANA_RPC_URL absent du .env local. Aucun envoi.",
            flush=True,
        )
        return 2
    try:
        keypair = load_keypair(secret)
    except Exception:
        print("PRIVATE_KEY illisible. Aucun envoi.", flush=True)
        return 2
    expected = _expected_wallet()
    actual = str(keypair.pubkey())
    if actual != expected:
        print(
            "La clé locale ne correspond pas au portefeuille public attendu. "
            f"Attendu {expected}. Lu {actual}. Aucun envoi.",
            flush=True,
        )
        return 2

    raw_cycles = (os.getenv("REAL_MAX_CYCLES") or "").strip()
    cycles = None if not raw_cycles else max(1, int(raw_cycles))
    pause = max(0, int((os.getenv("SIMULATION_CYCLE_SLEEP") or "10").split("#", 1)[0].strip() or "10"))
    state = load_state()
    client = JupiterRpc(rpc, http)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOG_PATH.open("a", encoding="utf-8") as handle:
        emit(
            f"Mode réel. Portefeuille {actual}. Le SOL est déjà sur ce portefeuille. "
            f"Mise {PAPER_TRADE_USD:.0f} USD, plafond cumulé {spend_cap_label()} "
            f"(déjà dépensé {lifetime_spent_usd(state):.0f} USD).",
            handle,
        )
        index = 0
        while cycles is None or index < cycles:
            index += 1
            emit(f"Cycle réel {index}", handle)
            try:
                pairs, source, notes = fetch_pairs()
            except Exception as exc:
                emit(f"Scan impossible ({type(exc).__name__}). Aucun ordre ce cycle.", handle)
                if cycles is None or index < cycles:
                    sleep(pause)
                continue
            now = time.time()
            views = [evaluate_pump_entry(pair, now) for pair in pairs]
            emit(f"Source: {source}. Paires vues: {len(views)}.", handle)
            for note in notes:
                emit(f"Scan: {note}", handle)
            try:
                run_real_cycle(state, views, client, keypair, handle, now)
            except Exception as exc:
                emit(f"Cycle interrompu ({type(exc).__name__}). Etat conservé.", handle)
            if cycles is None or index < cycles:
                sleep(pause)
        emit("Session réelle arrêtée.", handle)
    return 0


def _cycle_pause():
    raw = (os.getenv("SIMULATION_CYCLE_SLEEP") or "10").split("#", 1)[0].strip() or "10"
    return max(0, int(raw))


def _cycle_pause_with_opens(state, base_pause=None):
    """Shorter pause while bags are open — cliffs ~10s killed JIMMY before next mark.

    DEMO_CYCLE_SLEEP_OPEN default 3 (demo only). Does not change entry filters.
    When any bag peak ≥ trail arm (FOMO 3.06→0.09 one-tick), use
    DEMO_CYCLE_SLEEP_HOT default 1 so trail can mark before dust.
    """
    pause = int(base_pause if base_pause is not None else _cycle_pause())
    if not _demo_mode():
        return pause
    positions = (state or {}).get("positions") or []
    if not positions:
        return pause
    raw = (os.getenv("DEMO_CYCLE_SLEEP_OPEN") or "3").strip()
    try:
        open_pause = max(1, int(float(raw)))
    except ValueError:
        open_pause = 3
    arm = _base_trail_arm()
    hot = False
    for pos in positions:
        try:
            if float(pos.get("peak_multiple") or 0) >= float(arm):
                hot = True
                break
        except (TypeError, ValueError):
            continue
    if hot:
        raw_hot = (os.getenv("DEMO_CYCLE_SLEEP_HOT") or "1").strip()
        try:
            open_pause = min(open_pause, max(1, int(float(raw_hot))))
        except ValueError:
            open_pause = min(open_pause, 1)
    return min(pause, open_pause)


def run_demo(fetch_pairs, http=requests, sleep=time.sleep):
    """Same decisions as the live bot, filled on a virtual wallet. No signature is sent."""
    rpc = (os.getenv("SOLANA_RPC_URL") or "").strip()
    if not rpc:
        print(
            "SOLANA_RPC_URL absent du .env local. La démo ne lit pas la chaîne. Aucun ordre.",
            flush=True,
        )
        return 2
    keypair = Keypair()
    raw_cycles = (os.getenv("DEMO_MAX_CYCLES") or "").strip()
    cycles = None if not raw_cycles else max(1, int(raw_cycles))
    pause = _cycle_pause()
    _journal["state"] = DEMO_STATE_PATH
    _journal["sell_all"] = DEMO_SELL_ALL_PATH
    DEMO_RUNNING_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEMO_RUNNING_PATH.write_text("1", encoding="utf-8")
    try:
        try:
            import obs_collect

            # DEMO_OBS_FOLLOWUPS=no : pause worker salvage (libère RPM Gecko pour fills).
            # Labels obs-only ; pas de re-grille entrée. Défaut = on.
            _follow = (os.getenv("DEMO_OBS_FOLLOWUPS") or "yes").strip().lower()
            if _follow not in {"0", "no", "off", "false"}:
                obs_collect.start_worker()
            else:
                print(
                    "Collecte: DEMO_OBS_FOLLOWUPS=no — worker followups OFF (scan fills prioritaire).",
                    flush=True,
                )
        except Exception:
            pass
        state = load_state()
        state["mode"] = "demo"
        fr = (os.getenv("DEMO_FRESH_REASON") or "").strip()
        if fr and not str(state.get("fresh_reason") or "").strip():
            state["fresh_reason"] = fr
            state["fresh_ts"] = time.time()
        inner = JupiterRpc(rpc, http)
        if state.get("sol_lamports") is None:
            price = inner.sol_usd()
            state["sol_lamports"] = usd_to_lamports(DEMO_START_USD, price)
            state["sol_usd"] = round(DEMO_START_USD, 2)
            state["origin_lamports"] = int(state["sol_lamports"])
        elif not state.get("origin_lamports"):
            price = inner.sol_usd()
            state["origin_lamports"] = usd_to_lamports(DEMO_START_USD, price)
        tokens = {}
        for pos in state.get("positions") or []:
            mint = pos.get("mint")
            if mint:
                tokens[mint] = int(pos.get("token_amount_raw") or 0)
        client = DemoBook(inner, int(state["sol_lamports"]), tokens)
        client.bind(keypair.pubkey())
        with DEMO_LOG_PATH.open("a", encoding="utf-8") as handle:
            sol = client.lamports / 1_000_000_000
            emit(
                f"Mode démo. Aucun ordre réel. Portefeuille virtuel {sol:.4f} SOL. "
                f"Mise base {trade_size_usd():.0f} USD"
                + (
                    ", edge démo ON (entry_gate+antipump+sizing paper)"
                    if os.getenv("DEMO", "").strip().lower() in {"1", "yes", "true"}
                    and os.getenv("DEMO_EDGE", "yes").strip().lower()
                    in {"1", "yes", "true", ""}
                    else ""
                )
                + f", plafond cumulé "
                f"{spend_cap_label()} "
                f"(déjà dépensé {lifetime_spent_usd(state):.0f} USD, "
                f"ouvert {open_exposure_usd(state.get('positions')):.0f} USD). "
                + (
                    f"Stop sécu -{round((1 - BASE_HARD_STOP) * 100)}%, "
                    + (
                        f"TP x{_base_take_profit():.2f}, "
                        if _base_take_profit() is not None
                        else "pas de TP fixe, "
                    )
                    + f"trail armé +{round((_base_trail_arm() - 1) * 100)}% / repli "
                    f"{round(_base_trail_drop() * 100)}%. "
                    f"Max {MAX_BUYS_PER_CYCLE_BASE}/cycle. "
                    f"Scores en observation seulement. "
                    f"Refus si le dev > {int(DEV_MAX_SHARE * 100)} % ou check incertain. "
                    f"Refus si pas de route SOL. "
                    f"Les reventes ne rouvrent pas le plafond. "
                    f"Achats stoppés si espérance SOL ≤ x{_expectancy_floor():.2f} "
                    f"après {_expectancy_min_closed()} trades."
                    if strategy_is_base()
                    else (
                        f"Stop -10%. Encaissement 40% à x1.8, 40% du reste à x3, "
                        f"repli 20% après x1.5. "
                        f"Achat du mint avec le plus de transactions réussies sur 90 secondes. "
                        f"Achats gelés à x1.5 du départ, ou au-dessus du départ après un x3."
                    )
                ),
                handle,
            )
            index = 0
            while cycles is None or index < cycles:
                index += 1
                emit(f"Cycle démo {index}", handle)
                try:
                    import obs_collect

                    if obs_collect.reload_worker_from_disk_if_requested():
                        emit(
                            f"Collecte: reload obs_collect ({obs_collect.COLLECTION_OPT_PATCH}).",
                            handle,
                        )
                except Exception:
                    pass
                # Exits BEFORE scan: Gecko 429/defer must not delay stop/midhold
                # (JIMMY cliff 1.22→0 in one ~11s cycle while scan starved).
                # FOMO peak 3.06→0.09: when trail already armed, turbo-poll exits
                # a few times before the (slow) Gecko scan.
                if state.get("positions"):
                    try:
                        run_real_cycle(
                            state, [], client, keypair, handle, time.time()
                        )
                    except Exception as exc:
                        emit(
                            f"Pre-scan exits ({type(exc).__name__}). Etat conservé.",
                            handle,
                        )
                        _sync_demo_balance(state, client)
                        save_state(state)
                    if _positions_trail_hot(state) and state.get("positions"):
                        try:
                            bursts = int(
                                float(
                                    (os.getenv("DEMO_EXIT_TURBO_BURSTS") or "3").strip()
                                )
                            )
                        except ValueError:
                            bursts = 3
                        bursts = max(0, min(8, bursts))
                        for _ in range(bursts):
                            if not state.get("positions"):
                                break
                            sleep(1)
                            try:
                                run_real_cycle(
                                    state, [], client, keypair, handle, time.time()
                                )
                            except Exception as exc:
                                emit(
                                    f"Turbo exits ({type(exc).__name__}). Etat conservé.",
                                    handle,
                                )
                                _sync_demo_balance(state, client)
                                save_state(state)
                                break
                try:
                    pairs, source, notes = fetch_pairs()
                except Exception as exc:
                    emit(f"Scan impossible ({type(exc).__name__}). Aucun ordre ce cycle.", handle)
                    if cycles is None or index < cycles:
                        sleep(_cycle_pause_with_opens(state, pause))
                    continue
                now = time.time()
                views = [evaluate_pump_entry(pair, now) for pair in pairs]
                emit(f"Source: {source}. Paires vues: {len(views)}.", handle)
                for note in notes:
                    emit(f"Scan: {note}", handle)
                try:
                    run_real_cycle(state, views, client, keypair, handle, now)
                except Exception as exc:
                    emit(f"Cycle interrompu ({type(exc).__name__}). Etat conservé.", handle)
                    _sync_demo_balance(state, client)
                    save_state(state)
                if cycles is None or index < cycles:
                    sleep(_cycle_pause_with_opens(state, pause))
            emit("Session démo arrêtée.", handle)
            _sync_demo_balance(state, client)
            save_state(state)
    finally:
        try:
            import obs_collect

            obs_collect.stop_worker()
        except Exception:
            pass
        _journal["state"] = STATE_PATH
        _journal["sell_all"] = SELL_ALL_PATH
        DEMO_RUNNING_PATH.unlink(missing_ok=True)
    return 0
