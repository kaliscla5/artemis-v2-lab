"""Shared paper rules for the simulation and the backtest.

No wallet, no signature, no transaction. Prices are public market data.
"""

import math

SIM_MIN_LIQUIDITY_USD = 5_000.0
SIM_MIN_VOLUME_USD = 5_000.0
SIM_MAX_AGE_SECONDS = 172_800  # 48 hours
PROFIT_TARGET = 1.2
STOP_LOSS = 0.8
PAPER_CAPITAL_USD = 100.0
PAPER_TRADE_USD = 10.0
# base_real stake (same as paper size for the secured demo path).
BASE_TRADE_USD = 10.0

# Pump.fun launches: enter in the first minutes, leave before the dump.
PUMP_DEXES = {"pump-fun", "pumpswap", "pumpfun"}
PUMP_MAX_AGE_SECONDS = 25 * 60
PUMP_MIN_LIQUIDITY_USD = 1_500.0
PUMP_HARD_STOP = 0.90  # -10% — used by chain / listed paper path
# Previous lock (+35%). Restore by setting PUMP_TAKE_PROFIT = PUMP_TAKE_PROFIT_PREVIOUS.
PUMP_TAKE_PROFIT_PREVIOUS = 1.35
# +50%: best realized PnL on the 14-launch paper sample. Same stop and trailing.
PUMP_TAKE_PROFIT = 1.50
PUMP_TRAIL_ARM = 1.10  # arm the exit only after +10%
PUMP_TRAIL_DROP = 0.12  # leave if price gives back 12% from the peak

# base_real live exits: no fixed TP, safety stop -35%, trail after +40%.
BASE_HARD_STOP = 0.65
BASE_TRAIL_ARM = 1.40
BASE_TRAIL_DROP = 0.22
BASE_TAKE_PROFIT = None

# Public address only, noted so the cap has a wallet to point at.
# This is not a key. Nothing here signs or sends.
NOTED_PUBLIC_WALLET = "7pGyrdEAGBy9bEecNgCMwPSQ5suih5cEkZtvUNDYGQZt"
# None = pas de plafond de dépenses cumulées (décision 19 nov 2026).
REAL_SPEND_CAP_USD = None


def allow_real_buy(already_spent_usd, next_buy_usd):
    """Allow a buy. With REAL_SPEND_CAP_USD=None there is no lifetime spend ceiling.

    When a numeric cap is set, `already_spent_usd` is cumulative buys — it must
    not shrink on sells. Does not sign or send.
    """
    try:
        spent = float(already_spent_usd)
        buy = float(next_buy_usd)
    except (TypeError, ValueError):
        return False
    if buy <= 0 or spent < 0:
        return False
    if REAL_SPEND_CAP_USD is None:
        return True
    return spent + buy <= float(REAL_SPEND_CAP_USD) + 1e-9


def opportunity_score(view):
    """Score 0–100 for observation only. Never gates buys by itself.

    Uses only fields present on a Gecko/pump view. Missing data lowers the
    score instead of inventing accumulation or organic flow.
    """
    breakdown = {}
    try:
        liq = float(view.get("liquidity") or 0)
    except (TypeError, ValueError):
        liq = 0.0
    try:
        age = float(view.get("age") or 0)
    except (TypeError, ValueError):
        age = 0.0
    try:
        buys = float(view.get("m5_buys") or 0)
        sells = float(view.get("m5_sells") or 0)
        vol = float(view.get("m5_volume") or 0)
        chg = float(view.get("m5_change") or 0)
    except (TypeError, ValueError):
        buys = sells = vol = chg = 0.0

    # Liquidity 0–15
    if liq >= 10_000:
        breakdown["liquidity"] = 15
    elif liq >= 3_000:
        breakdown["liquidity"] = 10
    elif liq >= 1_500:
        breakdown["liquidity"] = 6
    else:
        breakdown["liquidity"] = 0

    # Age 0–10 (prefer fresh but not newborn-empty)
    if 60 <= age <= 900:
        breakdown["age"] = 10
    elif age <= 1500:
        breakdown["age"] = 6
    else:
        breakdown["age"] = 2

    # Buy pressure 0–20
    flow = buys + sells
    if flow <= 0:
        breakdown["buy_pressure"] = 0
    else:
        ratio = buys / flow
        breakdown["buy_pressure"] = int(max(0, min(20, round(ratio * 20))))

    # Volume 0–15
    if vol >= 20_000:
        breakdown["volume"] = 15
    elif vol >= 5_000:
        breakdown["volume"] = 10
    elif vol >= 1_000:
        breakdown["volume"] = 5
    else:
        breakdown["volume"] = 1

    # Price move 0–15 (reward mild up, penalize already extended)
    if chg >= 80:
        breakdown["price"] = 2  # likely late
    elif chg >= 25:
        breakdown["price"] = 12
    elif chg >= 5:
        breakdown["price"] = 15
    elif chg >= -5:
        breakdown["price"] = 8
    else:
        breakdown["price"] = 3

    # Activity 0–10
    if buys >= 40:
        breakdown["activity"] = 10
    elif buys >= 15:
        breakdown["activity"] = 7
    elif buys >= 5:
        breakdown["activity"] = 4
    else:
        breakdown["activity"] = 1

    # Holders / concentration placeholder 0–10 (unknown → mid-low, not claimed organic)
    share = view.get("holder_share")
    try:
        share = float(share) if share is not None else None
    except (TypeError, ValueError):
        share = None
    if share is None:
        breakdown["holders"] = 4
    elif share <= 0.35:
        breakdown["holders"] = 10
    elif share <= 0.55:
        breakdown["holders"] = 6
    else:
        breakdown["holders"] = 1

    # Resale known? 0–5 (set by caller when probed)
    if view.get("resale_ok") is True:
        breakdown["resale"] = 5
    elif view.get("resale_ok") is False:
        breakdown["resale"] = 0
    else:
        breakdown["resale"] = 2

    total = int(sum(breakdown.values()))
    total = max(0, min(100, total))
    if total >= 70 and chg < 80 and buys > sells:
        label = "acceleration_acheteur"
    elif total >= 55 and buys >= sells:
        label = "accumulation_possible"
    elif flow < 8 or vol < 500:
        label = "peu_actif"
    elif share is not None and share > 0.55:
        label = "dangereux_concentration"
    elif chg >= 80:
        label = "hausse_avancee"
    else:
        label = "neutre"
    return {"score": total, "label": label, "breakdown": breakdown}


def evaluate_pair(pair, now, min_liquidity, min_volume, max_age):
    liquidity = float((pair.get("liquidity") or {}).get("usd") or 0)
    volume = float((pair.get("volume") or {}).get("h24") or 0)
    created = pair.get("pairCreatedAt") or 0
    try:
        created = float(created)
    except (TypeError, ValueError):
        created = 0
    age = (now - (created / 1000.0)) if created else None
    reasons = []
    if liquidity < min_liquidity:
        reasons.append("liquidité")
    if volume < min_volume:
        reasons.append("volume")
    if age is None or age > max_age:
        reasons.append("âge")
    raw_price = pair.get("priceUsd")
    try:
        price = float(raw_price) if raw_price not in (None, "") else None
    except (TypeError, ValueError):
        price = None
    base = pair.get("baseToken") or {}
    return {
        "symbol": base.get("symbol") or "?",
        "mint": base.get("address") or "",
        "pair": pair.get("pairAddress") or "",
        "dex": pair.get("dexId") or "",
        "price": price,
        "liquidity": liquidity,
        "volume": volume,
        "age": age,
        "created": created or None,
        "ok": not reasons,
        "reasons": reasons,
    }


# The coins that paid several times were already running, with more buyers than
# sellers. A flat passer and a candle that has already doubled are not that trade.
RUNNER_MIN_CHANGE = 10.0
RUNNER_MAX_CHANGE = 60.0
RUNNER_MIN_BUYS = 12
RUNNER_MIN_VOLUME = 2_000.0


def runner_score(view):
    """Score a live runner. None means this coin is not bought.

    The window is +10% to +60% over five minutes, at least twice as many buys
    as sells, and at least 2 000 USD of volume. The highest score on the board
    is the only buy.
    """
    try:
        buys = int(view.get("m5_buys") or 0)
        sells = int(view.get("m5_sells") or 0)
        volume = float(view.get("m5_volume") or 0)
        change = float(view.get("m5_change") or 0)
    except (TypeError, ValueError):
        return None
    if buys < RUNNER_MIN_BUYS or volume < RUNNER_MIN_VOLUME:
        return None
    if buys < sells * 2:
        return None
    if change < RUNNER_MIN_CHANGE or change > RUNNER_MAX_CHANGE:
        return None
    share = buys / (buys + sells) if buys + sells else 0.0
    return change * share * math.log10(volume)


def on_chain_candidate(view):
    """A fresh pool the chain burst is allowed to judge.

    A missing gecko buyer count does not block it. A pool that is already down
    10%, too old, or too thin does. OG and PEARLMAS were bought in that window.
    """
    if not view.get("mint") or not view.get("price"):
        return False
    blocked = {"âge", "liquidité", "pas pump.fun", "prix", "trop baissier", "stats"}
    reasons = set(view.get("reasons") or [])
    if reasons & blocked:
        return False
    if view.get("ok"):
        return True
    return bool(reasons)


def pump_runner_reasons(view):
    """Keep a new pool only when buyers are present and the price is not already down 10%."""
    try:
        buys = int(view.get("m5_buys") or 0)
        sells = int(view.get("m5_sells") or 0)
        volume = float(view.get("m5_volume") or 0)
        change = float(view.get("m5_change") or 0)
        change_15 = float(view.get("m15_change") or 0)
    except (TypeError, ValueError):
        return ["stats"]
    reasons = []
    if buys < 8:
        reasons.append("peu d'acheteurs")
    if buys <= sells:
        reasons.append("plus de ventes")
    if volume < 500:
        reasons.append("volume")
    if change <= -10 or change_15 <= -10:
        reasons.append("trop baissier")
    return reasons


def evaluate_pump_entry(pair, now):
    """Brand-new Pump.fun pair. Paper entry only, at the start of the market."""
    view = evaluate_pair(pair, now, PUMP_MIN_LIQUIDITY_USD, 0.0, PUMP_MAX_AGE_SECONDS)
    for key in ("m5_buys", "m5_sells", "m5_volume", "m5_change", "m15_change"):
        view[key] = pair.get(key) or 0
    # Optional 1m volume when Gecko provides it (observation / logging only).
    view["m1_volume"] = pair.get("m1_volume")
    reasons = []
    dex = (view.get("dex") or "").lower()
    if dex not in PUMP_DEXES:
        reasons.append("pas pump.fun")
    if view["liquidity"] < PUMP_MIN_LIQUIDITY_USD:
        reasons.append("liquidité")
    if view["age"] is None or view["age"] < 0 or view["age"] > PUMP_MAX_AGE_SECONDS:
        reasons.append("âge")
    if not view.get("price"):
        reasons.append("prix")
    reasons.extend(pump_runner_reasons(view))
    view["ok"] = not reasons
    view["reasons"] = reasons
    view["rule"] = "pump.fun entrée"
    return view


def fresh_paper():
    return {
        "capital_usd": PAPER_CAPITAL_USD,
        "trade_usd": PAPER_TRADE_USD,
        "cash_usd": PAPER_CAPITAL_USD,
        "realized_pnl_usd": 0.0,
        "positions": [],
        "closed": [],
    }


def _pnl(size, entry, exit_price):
    if not entry:
        return 0.0
    return size * ((exit_price / entry) - 1.0)


def mark_and_maybe_close(state, views, profit_target, stop_loss):
    """Update open paper positions. A position is never closed on its entry tick.

    Several pools can share a mint. The mark uses the pool with the most
    liquidity, so a dust price cannot force a paper stop.
    """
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
    still_open = []
    closed_now = []
    for pos in state["positions"]:
        price = prices.get(pos["mint"]) or pos.get("last_price") or pos["entry_price"]
        pos["last_price"] = price
        peak = pos.get("peak_price") or pos["entry_price"]
        if price > peak:
            peak = price
        pos["peak_price"] = peak
        multiple = price / pos["entry_price"] if pos["entry_price"] else 1.0
        trail_on = peak >= pos["entry_price"] * PUMP_TRAIL_ARM
        trail_hit = trail_on and price <= peak * (1.0 - PUMP_TRAIL_DROP)
        hit_stop = multiple <= stop_loss
        hit_profit = multiple >= profit_target
        if hit_stop or hit_profit or trail_hit:
            if hit_stop:
                reason = "stop"
                exit_price = pos["entry_price"] * stop_loss
            elif trail_hit:
                reason = "repli"
                exit_price = price
            else:
                reason = "profit"
                exit_price = pos["entry_price"] * profit_target
            pnl = _pnl(pos["size_usd"], pos["entry_price"], exit_price)
            state["cash_usd"] += pos["size_usd"] + pnl
            state["realized_pnl_usd"] += pnl
            closed = {
                "symbol": pos["symbol"],
                "mint": pos["mint"],
                "pair": pos["pair"],
                "entry_price": pos["entry_price"],
                "exit_price": exit_price,
                "size_usd": pos["size_usd"],
                "pnl_usd": pnl,
                "reason": reason,
            }
            state["closed"].append(closed)
            closed_now.append(closed)
        else:
            pos["unrealized_pnl_usd"] = _pnl(pos["size_usd"], pos["entry_price"], price)
            still_open.append(pos)
    state["positions"] = still_open
    return closed_now


def open_new_positions(state, views, now):
    """Buy paper size for pairs that pass. One open position per mint.

    If several pools of the same mint pass, the deepest one sets the entry.
    Nominal cash does not block a new buy. It can go below zero. Each
    position still uses the paper stake, and PnL stays on the positions.
    """
    best = {}
    for view in views:
        if not view["ok"] or not view.get("price") or view["price"] <= 0 or not view.get("mint"):
            continue
        current = best.get(view["mint"])
        if current is None or (view.get("liquidity") or 0) > (current.get("liquidity") or 0):
            best[view["mint"]] = view
    opened = []
    held = {pos["mint"] for pos in state["positions"]}
    newest_first = sorted(
        best.values(),
        key=lambda view: view["age"] if view.get("age") is not None else 10**12,
    )
    for view in newest_first:
        if view["mint"] in held:
            continue
        pos = {
            "symbol": view["symbol"],
            "mint": view["mint"],
            "pair": view["pair"],
            "entry_price": view["price"],
            "last_price": view["price"],
            "peak_price": view["price"],
            "size_usd": state["trade_usd"],
            "opened_at": now,
            "unrealized_pnl_usd": 0.0,
        }
        state["cash_usd"] -= state["trade_usd"]
        state["positions"].append(pos)
        held.add(view["mint"])
        opened.append(pos)
    return opened


def paper_totals(state):
    position_unrealized = sum(pos.get("unrealized_pnl_usd") or 0.0 for pos in state["positions"])
    carried = float(state.get("carried_unrealized_usd") or 0.0)
    unrealized = position_unrealized + carried
    open_value = sum(
        pos["size_usd"] + (pos.get("unrealized_pnl_usd") or 0.0) for pos in state["positions"]
    )
    equity = state["cash_usd"] + open_value + carried
    return {
        "cash_usd": state["cash_usd"],
        "realized_pnl_usd": state["realized_pnl_usd"],
        "unrealized_pnl_usd": unrealized,
        "carried_unrealized_usd": carried,
        "equity_usd": equity,
        "open_count": len(state["positions"]),
        "closed_count": len(state["closed"]),
    }


def walk_candles(candles, size, profit_target, stop_loss):
    """Enter at the first close. Later candles only. Stop is checked before target.

    candles are [timestamp, open, high, low, close, volume], oldest first.
    Returns a trade dict, or None when the series has no bar after the entry.
    """
    ordered = sorted(candles, key=lambda row: row[0])
    if len(ordered) < 2:
        return None
    entry = float(ordered[0][4])
    if entry <= 0:
        return None
    entry_ts = ordered[0][0]
    for row in ordered[1:]:
        high = float(row[2])
        low = float(row[3])
        close = float(row[4])
        if low <= entry * stop_loss:
            exit_price = entry * stop_loss
            return _trade(entry, exit_price, size, "stop", entry_ts, row[0], False)
        if high >= entry * profit_target:
            exit_price = entry * profit_target
            return _trade(entry, exit_price, size, "profit", entry_ts, row[0], False)
        last_close = close
        last_ts = row[0]
    return _trade(entry, last_close, size, "ouvert", entry_ts, last_ts, True)


def _trade(entry, exit_price, size, reason, entry_ts, exit_ts, still_open):
    pnl = _pnl(size, entry, exit_price)
    return {
        "entry_price": entry,
        "exit_price": exit_price,
        "size_usd": size,
        "pnl_usd": pnl,
        "reason": reason,
        "entry_ts": entry_ts,
        "exit_ts": exit_ts,
        "open": still_open,
    }
