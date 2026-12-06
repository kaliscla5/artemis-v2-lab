"""Meme coin scanner. Simulation is the default and never signs.

DEMO=yes runs the live rules on a virtual wallet and sends nothing.
Real orders run only when SIMULATION is off, REAL_ORDERS=yes, the code cap
is 100 USD, and the local .env holds the wallet key. The key is not printed.
"""

import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

from sim_rules import (
    PAPER_CAPITAL_USD,
    PAPER_TRADE_USD,
    PUMP_DEXES,
    PUMP_HARD_STOP,
    PUMP_MAX_AGE_SECONDS,
    PUMP_MIN_LIQUIDITY_USD,
    PUMP_TAKE_PROFIT,
    PUMP_TAKE_PROFIT_PREVIOUS,
    PUMP_TRAIL_ARM,
    PUMP_TRAIL_DROP,
    REAL_SPEND_CAP_USD,
    allow_real_buy,
    evaluate_pump_entry,
    fresh_paper,
    mark_and_maybe_close,
    open_new_positions,
    paper_totals,
)

ROOT = Path(__file__).resolve().parent
LOG_PATH = ROOT / "logs" / "simulation.log"
JSON_PATH = ROOT / "logs" / "simulation.json"
SAMPLE_PATH = ROOT / "logs" / "sample-pairs.json"
ENV_PATH = ROOT / ".env"

SOL_MINT = "So11111111111111111111111111111111111111112"
REPO_PAIRS_URL = "https://api.dexscreener.com/latest/dex/chains/solana"
BOOSTS_URL = "https://api.dexscreener.com/token-boosts/latest/v1"
GECKO_NEW_POOLS = "https://api.geckoterminal.com/api/v2/networks/solana/new_pools"
JUPITER_V4_QUOTE = "https://quote-api.jup.ag/v4/quote"
JUPITER_LITE_QUOTE = "https://lite-api.jup.ag/swap/v1/quote"
X_RECENT_SEARCH = "https://api.twitter.com/2/tweets/search/recent"
PAPER_LAMPORTS = 1_000_000
MAX_BOOST_TOKENS = 6
HTTP_TIMEOUT = 20
QUOTE_LIMIT = 3


def env_flag(name, default):
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def env_int(name, default):
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    token = str(raw).split("#", 1)[0].strip()
    return int(token)


def env_float(name, default):
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    token = str(raw).split("#", 1)[0].strip().strip('"').strip("'")
    return float(token)


def emit(line, handle):
    print(line, flush=True)
    handle.write(line + "\n")
    handle.flush()


def try_postgres():
    """Report whether Postgres accepts the existing settings. Never changes them."""
    try:
        import psycopg2
    except Exception:
        return "module psycopg2 absent"
    try:
        conn = psycopg2.connect(
            host=os.getenv("DB_HOST") or "localhost",
            port=os.getenv("DB_PORT") or "5432",
            dbname=os.getenv("DB_NAME") or "meme_bot",
            user=os.getenv("DB_USER") or "postgres",
            password=os.getenv("DB_PASSWORD") or "",
            connect_timeout=3,
        )
        conn.close()
        return "joignable, non utilisé pour des ordres"
    except Exception as exc:
        return f"indisponible ({type(exc).__name__}), journal fichier"


def _iso_ms(value):
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return int(stamp.replace(tzinfo=stamp.tzinfo or timezone.utc).timestamp() * 1000)


def fetch_pump_pairs():
    """Newest Pump.fun pools from the public GeckoTerminal list. No key."""
    notes = []
    pairs = []
    seen = set()
    pump_seen = 0
    # Yield Gecko RPM to obs followup labels when grace salvage is starving.
    # Evidence: follow ok_rt=0 while scan page1=200 / page2=429 outside obs limiter.
    pages = (1, 2)
    try:
        import obs_collect

        pressure = int(obs_collect.label_salvage_pressure())
        demo = (os.getenv("DEMO") or "").strip().lower() in {"1", "yes", "true"}
        if pressure >= 2:
            # Démo fresh dual : ne pas couper 100 % le scan (sinon 0 fill pendant
            # salvage prolongé). Hors démo / réel : yield hard inchangé.
            if demo:
                notes.append(
                    "scan_yield_to_labels: demo soft — page 1 only (pressure>=2)"
                )
                pages = (1,)
            else:
                notes.append("scan_yield_to_labels: skip all new_pools pages")
                pages = ()
        elif pressure >= 1:
            notes.append("scan_yield_to_labels: page 1 only")
            pages = (1,)
    except Exception as exc:
        notes.append(f"scan_yield_check: {type(exc).__name__}")
    demo = (os.getenv("DEMO") or "").strip().lower() in {"1", "yes", "true"}
    # Démo + OBS_FOLLOWUPS=no → pressure souvent 0 → pages=(1,2). Page2 après
    # page1 HTTP 200 déclenche 429 et colle le CD (~45s) → famine fills. Ops
    # densité sample combo (pas re-grille entrée).
    if demo and pages and tuple(pages) != (1,):
        notes.append("demo: force pages=(1,) — avoid page2 429 after page1 OK")
        pages = (1,)
    force_p1 = (os.getenv("DEMO_SCAN_FORCE_PAGE1") or "yes").strip().lower() in {
        "1",
        "yes",
        "true",
        "on",
        "",
    }
    for page in pages:
        # Share obs Gecko budget so scan cannot starve followup labels.
        # Démo: soft page1 was a no-op when _rate_allow always False (429 cooldown
        # + pressure≥2) → deferred_shared_rate forever, 0 fills. Force page1 once
        # per cycle so dual sample can accumulate (labels obs-only; Phase 9 off).
        try:
            import obs_collect

            if not obs_collect._rate_allow():
                # Force page1 only bypasses shared-budget defer — never 429 cooldown
                # (hammering while cd active → HTTP 429 every cycle).
                cd_left = 0.0
                try:
                    cd_left = float(obs_collect.http_cooldown_remaining())
                except Exception:
                    cd_left = 0.0
                if demo and force_p1 and int(page) == 1 and cd_left <= 0.0:
                    notes.append(
                        "gecko new_pools page 1: demo_force_page1 (bypass defer)"
                    )
                elif demo and force_p1 and int(page) == 1 and cd_left > 0.0:
                    notes.append(
                        f"gecko new_pools page 1: deferred_cooldown "
                        f"({cd_left:.0f}s)"
                    )
                    break
                else:
                    notes.append(f"gecko new_pools page {page}: deferred_shared_rate")
                    break
        except Exception:
            pass
        response = None
        for attempt in range(3):
            try:
                response = requests.get(
                    GECKO_NEW_POOLS,
                    params={"page": page},
                    headers={"accept": "application/json"},
                    timeout=HTTP_TIMEOUT,
                )
            except requests.RequestException as exc:
                notes.append(f"gecko new_pools page {page}: {type(exc).__name__}")
                response = None
                break
            if response.status_code != 429:
                break
            # Progressive backoff on rate limits — do not hammer the API.
            time.sleep(1.5 * (attempt + 1))
        if response is None:
            continue
        notes.append(f"gecko new_pools page {page}: HTTP {response.status_code}")
        if response.status_code == 429:
            try:
                import obs_collect

                obs_collect._note_http_429()
            except Exception:
                pass
            break
        if response.status_code != 200:
            continue
        for row in response.json().get("data") or []:
            rel = row.get("relationships") or {}
            dex = ((rel.get("dex") or {}).get("data") or {}).get("id") or ""
            if dex not in PUMP_DEXES:
                continue
            pump_seen += 1
            attrs = row.get("attributes") or {}
            address = attrs.get("address")
            if not address or address in seen:
                continue
            seen.add(address)
            token_id = ((rel.get("base_token") or {}).get("data") or {}).get("id") or ""
            mint = token_id.split("_", 1)[1] if "_" in token_id else ""
            name = attrs.get("name") or "?"
            volume = attrs.get("volume_usd") or {}
            try:
                h24 = float(volume.get("h24") or 0) if isinstance(volume, dict) else float(volume or 0)
            except (TypeError, ValueError):
                h24 = 0.0
            m5_tx = ((attrs.get("transactions") or {}).get("m5") or {})
            changes = attrs.get("price_change_percentage") or {}
            m5_change = changes.get("m5")
            m15_change = changes.get("m15")
            try:
                m5_volume = float(volume.get("m5") or 0) if isinstance(volume, dict) else 0.0
                m1_volume = float(volume.get("m1") or 0) if isinstance(volume, dict) and volume.get("m1") is not None else None
                m5_change = float(m5_change or 0)
                m15_change = float(m15_change or 0)
            except (TypeError, ValueError):
                m5_volume = 0.0
                m1_volume = None
                m5_change = 0.0
                m15_change = 0.0
            pairs.append(
                {
                    "chainId": "solana",
                    "dexId": dex,
                    "pairAddress": address,
                    "baseToken": {"symbol": name.split(" / ")[0].strip() or "?", "address": mint},
                    "priceUsd": attrs.get("base_token_price_usd"),
                    "liquidity": {"usd": attrs.get("reserve_in_usd")},
                    "volume": {"h24": h24},
                    "pairCreatedAt": _iso_ms(attrs.get("pool_created_at")),
                    "m5_buys": int(m5_tx.get("buys") or 0),
                    "m5_sells": int(m5_tx.get("sells") or 0),
                    "m5_volume": m5_volume,
                    "m1_volume": m1_volume,
                    "m5_change": m5_change,
                    "m15_change": m15_change,
                }
            )
    notes.append(f"Pump.fun vus: {pump_seen}, paires gardées: {len(pairs)}")
    return pairs, "GeckoTerminal nouveaux pools Pump.fun, sans clé", notes


def fetch_pairs():
    """Scan DEX Screener. Keep the repo URL, then a public no-key fallback."""
    notes = []
    try:
        response = requests.get(REPO_PAIRS_URL, timeout=HTTP_TIMEOUT)
        notes.append(f"URL du dépôt: HTTP {response.status_code}")
        if response.status_code == 200:
            payload = response.json()
            pairs = payload.get("pairs") or []
            if pairs:
                return pairs, "URL du dépôt", notes
            notes.append("URL du dépôt: aucune paire")
    except Exception as exc:
        notes.append(f"URL du dépôt: {type(exc).__name__}")

    response = requests.get(BOOSTS_URL, timeout=HTTP_TIMEOUT)
    notes.append(f"secours public token-boosts: HTTP {response.status_code}")
    response.raise_for_status()
    tokens = []
    for item in response.json():
        if item.get("chainId") != "solana":
            continue
        address = item.get("tokenAddress")
        if address and address not in tokens:
            tokens.append(address)
        if len(tokens) >= MAX_BOOST_TOKENS:
            break

    pairs = []
    seen = set()
    for address in tokens:
        pair_url = f"https://api.dexscreener.com/token-pairs/v1/solana/{address}"
        pair_response = requests.get(pair_url, timeout=HTTP_TIMEOUT)
        if pair_response.status_code != 200:
            notes.append(f"token-pairs HTTP {pair_response.status_code}")
            continue
        rows = pair_response.json()
        if isinstance(rows, dict):
            rows = rows.get("pairs") or []
        for pair in rows:
            if pair.get("chainId") != "solana":
                continue
            key = pair.get("pairAddress") or id(pair)
            if key in seen:
                continue
            seen.add(key)
            pairs.append(pair)
    notes.append(f"secours: {len(tokens)} jetons Solana, {len(pairs)} paires")
    return pairs, "DEX Screener public, sans clé", notes


def public_quote(output_mint):
    """Ask a public quote endpoint. Never posts a swap and never returns a transaction."""
    params = {
        "inputMint": SOL_MINT,
        "outputMint": output_mint,
        "amount": str(PAPER_LAMPORTS),
    }
    attempts = []
    for name, url in (("v4", JUPITER_V4_QUOTE), ("lite", JUPITER_LITE_QUOTE)):
        try:
            response = requests.get(url, params=params, timeout=HTTP_TIMEOUT)
        except Exception as exc:
            attempts.append(f"{name} {type(exc).__name__}")
            continue
        if response.status_code != 200:
            attempts.append(f"{name} HTTP {response.status_code}")
            continue
        payload = response.json()
        row = payload
        nested = payload.get("data") if isinstance(payload, dict) else None
        if isinstance(nested, list) and nested:
            row = nested[0]
        if not isinstance(row, dict) or "outAmount" not in row:
            attempts.append(f"{name} sans outAmount")
            continue
        return {
            "source": name,
            "inAmount": row.get("inAmount"),
            "outAmount": row.get("outAmount"),
            "priceImpactPct": row.get("priceImpactPct"),
        }, None
    return None, ", ".join(attempts) or "aucun devis"


def format_age(age):
    if age is None:
        return "inconnu"
    return str(int(age))


def round_price(value):
    if value is None:
        return None
    return float(f"{value:.8g}")


def public_view(view):
    return {
        "symbol": view["symbol"],
        "pair": view["pair"],
        "dex": view["dex"],
        "price": round_price(view["price"]),
        "liquidity": round_price(view["liquidity"]),
        "volume": round_price(view["volume"]),
        "age_seconds": None if view["age"] is None else int(view["age"]),
        "ok": view["ok"],
        "reasons": view["reasons"],
    }


def write_state(payload):
    JSON_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _x_term(view):
    symbol = (view.get("symbol") or "").strip()
    if len(symbol) >= 3 and re.fullmatch(r"[A-Za-z0-9]{3,15}", symbol):
        return symbol
    return None


def _cited(text, view):
    mint = view.get("mint") or ""
    if mint and len(mint) >= 20 and mint in text:
        return True
    symbol = (view.get("symbol") or "").strip()
    if len(symbol) >= 3 and re.search(rf"(?<!\w){re.escape(symbol)}(?!\w)", text, re.IGNORECASE):
        return True
    if len(symbol) >= 2 and re.search(rf"\${re.escape(symbol)}(?!\w)", text, re.IGNORECASE):
        return True
    return False


def x_signal(passed):
    """Paper-only mention check. Never invents posts and never returns the token."""
    token = (os.environ.get("X_BEARER_TOKEN") or "").strip()
    info = {
        "configured": bool(token),
        "posts": 0,
        "confirmed": [],
        "status": "",
    }
    if not passed:
        info["status"] = "aucune paire éligible"
        return info
    if not token:
        info["status"] = (
            "X_BEARER_TOKEN absent. Le flux public ne renvoie pas les posts. "
            "X exige un jeton. Aucun post inventé."
        )
        return info
    terms = []
    for view in passed:
        term = _x_term(view)
        mint = view.get("mint") or ""
        if term and term not in terms:
            terms.append(term)
        if len(mint) >= 20 and mint not in terms:
            terms.append(mint)
        if len(terms) >= 8:
            break
    if not terms:
        info["status"] = "aucun nom ou adresse cherchable"
        return info
    try:
        response = requests.get(
            X_RECENT_SEARCH,
            params={"query": " OR ".join(terms), "max_results": 10, "tweet.fields": "text"},
            headers={"Authorization": f"Bearer {token}"},
            timeout=HTTP_TIMEOUT,
        )
    except requests.RequestException:
        info["status"] = "lecture X impossible. Aucun post inventé."
        return info
    if response.status_code != 200:
        info["status"] = f"lecture X HTTP {response.status_code}. Aucun post inventé."
        return info
    tweets = (response.json() or {}).get("data") or []
    info["posts"] = len(tweets)
    confirmed = []
    for view in passed:
        symbol = view.get("symbol") or "?"
        if symbol in confirmed:
            continue
        if any(_cited(tweet.get("text") or "", view) for tweet in tweets):
            confirmed.append(symbol)
    info["confirmed"] = confirmed
    if confirmed:
        info["status"] = f"confirmée X ({', '.join(confirmed)})"
    else:
        info["status"] = f"{len(tweets)} post(s) lu(s), aucune correspondance"
    return info


def real_spend_blocked(already_spent_usd, next_buy_usd):
    """Refuse a real buy from this process (never sends).

    If a numeric spend cap is configured and already reached, that is the reason.
    Otherwise the buy is still refused: this process does not send.
    """
    if not allow_real_buy(already_spent_usd, next_buy_usd):
        cap = "illimité" if REAL_SPEND_CAP_USD is None else f"{float(REAL_SPEND_CAP_USD):.0f} USD"
        return True, f"plafond {cap} atteint"
    return True, "aucun envoi réel"


def run_cycle(handle, thresholds, paper, cycle_index, history):
    now = time.time()
    pairs, source, notes = fetch_pump_pairs()
    views = [evaluate_pump_entry(pair, now) for pair in pairs]
    passed = [view for view in views if view["ok"]]
    closed_now = mark_and_maybe_close(
        paper, views, thresholds["profit_target"], thresholds["stop_loss"]
    )
    cash_before = paper["cash_usd"]
    opened = open_new_positions(paper, views, now)
    totals = paper_totals(paper)
    signal = x_signal(passed)
    confirmed = signal["confirmed"]

    emit(f"Source: {source}", handle)
    for note in notes:
        emit(f"Scan: {note}", handle)
    emit(f"Paires vues: {len(views)}", handle)
    emit(
        "Règle Pump.fun: "
        f"âge<={thresholds['max_age_seconds']}s, "
        f"liquidité>={thresholds['min_liquidity_usd']:.0f} USD, "
        f"sortie stop x{thresholds['stop_loss']}, "
        f"objectif x{thresholds['profit_target']}, "
        f"repli -{thresholds['trail_drop'] * 100:.0f}% du plus haut "
        f"après +{(thresholds['trail_arm'] - 1) * 100:.0f}%.",
        handle,
    )
    emit(f"Paires retenues: {len(passed)}", handle)
    if views and not passed:
        counts = {}
        for view in views:
            for reason in view["reasons"]:
                counts[reason] = counts.get(reason, 0) + 1
        summary = ", ".join(f"{name} {count}" for name, count in sorted(counts.items()))
        emit(f"Rejets: {summary}", handle)
        emit("Décision: rien ne passe", handle)
    elif opened:
        names = ", ".join(pos["symbol"] for pos in opened)
        mark = f", confirmée X ({', '.join(confirmed)})" if confirmed else ""
        emit(
            f"Décision: achat simulé ({len(opened)} paire(s): {names}){mark}, aucun ordre envoyé",
            handle,
        )
        if cash_before < paper["trade_usd"]:
            emit(
                f"Achat papier après cash épuisé: cash avant {cash_before:.2f} USD, "
                f"{len(opened)} nouvelle(s) position(s). Le plafond ne bloque plus.",
                handle,
            )
    elif passed:
        mark = f", confirmée X ({', '.join(confirmed)})" if confirmed else ""
        emit(
            "Décision: paires retenues, déjà en position. Le cash ne bloque pas"
            f"{mark}. Aucun ordre.",
            handle,
        )
    else:
        emit("Décision: rien ne passe", handle)
    emit(f"Signal X: {signal['status'].rstrip('.')}. Simulation continue.", handle)

    for view in views[:8]:
        state = "retenue" if view["ok"] else "rejetée (" + ", ".join(view["reasons"]) + ")"
        emit(
            f"Paire {view['symbol']}: liquidité {view['liquidity']:.6g} "
            f"volume {view['volume']:.6g} âge {format_age(view['age'])}s {state}",
            handle,
        )
    if len(views) > 8:
        emit(f"Autres paires non détaillées: {len(views) - 8}", handle)

    quotes = []
    for pos in opened[:QUOTE_LIMIT]:
        if not pos["mint"] or pos["mint"] == SOL_MINT:
            continue
        quote, error = public_quote(pos["mint"])
        if quote:
            quotes.append({"symbol": pos["symbol"], **quote})
            emit(
                f"Devis Jupiter {pos['symbol']} ({quote['source']}, sans clé, papier "
                f"{PAPER_LAMPORTS} lamports): in {quote['inAmount']} out {quote['outAmount']} "
                f"impact {quote['priceImpactPct']}. Aucun ordre.",
                handle,
            )
        else:
            emit(f"Devis Jupiter {pos['symbol']}: indisponible ({error}). Achat papier conservé, aucun ordre.", handle)
    for pos in opened:
        emit(
            f"Position papier {pos['symbol']}: entrée {pos['entry_price']:.8g} "
            f"taille {pos['size_usd']:.0f} USD",
            handle,
        )
    for trade in closed_now:
        emit(
            f"Sortie papier {trade['symbol']}: {trade['reason']} "
            f"PnL {trade['pnl_usd']:.4f} USD",
            handle,
        )
    emit(
        "PnL papier: "
        f"réalisé {totals['realized_pnl_usd']:.4f} USD, "
        f"latent {totals['unrealized_pnl_usd']:.4f} USD, "
        f"equity {totals['equity_usd']:.4f} USD, "
        f"cash {totals['cash_usd']:.4f} USD, "
        f"positions {totals['open_count']}",
        handle,
    )
    emit("send_transaction: non appelé. Signature: non. PRIVATE_KEY: non lu.", handle)

    cycle = {
        "index": cycle_index,
        "source": source,
        "notes": notes,
        "pairs_seen": len(views),
        "retained": len(passed),
        "opened": [pos["symbol"] for pos in opened],
        "closed": [trade["symbol"] for trade in closed_now],
        "decision": (
            ("achat simulé" if opened else ("rien ne passe" if not passed else "deja en position"))
            + (" confirmée X" if confirmed else "")
        ),
        "x_confirmed": confirmed,
    }
    history.append(cycle)
    payload = {
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
        "mode": "simulation",
        "thresholds": thresholds,
        "x": {
            "configured": signal["configured"],
            "posts": signal["posts"],
            "confirmed": confirmed,
            "status": signal["status"],
        },
        "cycles": history,
        "last_pairs": [public_view(view) for view in views],
        "quotes": quotes,
        "paper": {
            **totals,
            "positions": [
                {
                    "symbol": pos["symbol"],
                    "entry_price": round_price(pos["entry_price"]),
                    "last_price": round_price(pos["last_price"]),
                    "size_usd": pos["size_usd"],
                    "unrealized_pnl_usd": round(pos.get("unrealized_pnl_usd") or 0.0, 6),
                }
                for pos in paper["positions"]
            ],
            "closed": [
                {
                    "symbol": trade["symbol"],
                    "reason": trade["reason"],
                    "pnl_usd": round(trade["pnl_usd"], 6),
                    "size_usd": trade["size_usd"],
                }
                for trade in paper["closed"]
            ],
        },
    }
    write_state(payload)
    SAMPLE_PATH.write_text(
        json.dumps(
            {
                "saved_at": payload["updated_at"],
                "thresholds": thresholds,
                "pairs": [public_view(view) for view in views],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return opened


def main():
    load_dotenv(ENV_PATH)
    if os.getenv("DEMO", "").strip().lower() in {"1", "yes", "true"}:
        from real_exec import run_demo

        return run_demo(fetch_pump_pairs)
    if not env_flag("SIMULATION", True):
        from real_exec import run_real

        return run_real(fetch_pump_pairs)

    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    raw_cycles = os.getenv("SIMULATION_MAX_CYCLES")
    if raw_cycles is None or not str(raw_cycles).strip():
        cycles = None
    else:
        cycles = max(1, env_int("SIMULATION_MAX_CYCLES", 1))
    pause = max(0, env_int("SIMULATION_CYCLE_SLEEP", 10))
    thresholds = {
        "min_liquidity_usd": PUMP_MIN_LIQUIDITY_USD,
        "min_volume_usd": 0.0,
        "max_age_seconds": PUMP_MAX_AGE_SECONDS,
        "profit_target": PUMP_TAKE_PROFIT,
        "profit_target_previous": PUMP_TAKE_PROFIT_PREVIOUS,
        "stop_loss": PUMP_HARD_STOP,
        "trail_arm": PUMP_TRAIL_ARM,
        "trail_drop": PUMP_TRAIL_DROP,
        "capital_usd": PAPER_CAPITAL_USD,
        "trade_usd": PAPER_TRADE_USD,
        "repo_min_liquidity_usd": env_float("MIN_LIQUIDITY", 5e10),
        "repo_min_volume_usd": env_float("MIN_VOLUME", 1e11),
        "repo_max_age_seconds": env_int("MAX_CONTRACT_AGE", 300),
    }
    state_path = (os.getenv("SIMULATION_STATE") or "").strip()
    if state_path:
        paper = json.loads(Path(state_path).read_text(encoding="utf-8"))
        paper.setdefault("positions", [])
        paper.setdefault("closed", [])
        paper.setdefault("capital_usd", PAPER_CAPITAL_USD)
        paper.setdefault("trade_usd", PAPER_TRADE_USD)
        paper.setdefault("carried_unrealized_usd", 0.0)
    else:
        paper = fresh_paper()
    history = []
    bought = 0

    with LOG_PATH.open("w", encoding="utf-8") as handle:
        emit("Mode: simulation (défaut). Aucun ordre réel.", handle)
        if state_path:
            totals = paper_totals(paper)
            emit(
                f"Etat repris: {state_path}. "
                f"Equity {totals['equity_usd']:.4f} USD, "
                f"réalisé {totals['realized_pnl_usd']:.4f}, "
                f"latent {totals['unrealized_pnl_usd']:.4f}, "
                f"positions {totals['open_count']}, "
                f"fermés {totals['closed_count']}.",
                handle,
            )
        emit(f"Journal: {LOG_PATH}", handle)
        emit(f"Etat: {JSON_PATH}", handle)
        emit(f"Postgres: {try_postgres()}", handle)
        emit(
            "Règle: Pump.fun tout neuf. "
            f"Entrée si âge<={thresholds['max_age_seconds']}s "
            f"et liquidité>={thresholds['min_liquidity_usd']:.0f} USD. "
            "Objectif: prendre le début de hausse.",
            handle,
        )
        emit(
            "Sortie avant la chute: "
            f"stop x{thresholds['stop_loss']} ({(thresholds['stop_loss'] - 1) * 100:.0f}%), "
            f"objectif x{thresholds['profit_target']} (+{(thresholds['profit_target'] - 1) * 100:.0f}%), "
            f"repli de {thresholds['trail_drop'] * 100:.0f}% sous le plus haut "
            f"dès que le prix a fait +{(thresholds['trail_arm'] - 1) * 100:.0f}%.",
            handle,
        )
        emit(
            "Seuils du dépôt, ignorés en simulation: "
            f"liquidité>={thresholds['repo_min_liquidity_usd']:.6g}, "
            f"volume>={thresholds['repo_min_volume_usd']:.6g}, "
            f"âge<={thresholds['repo_max_age_seconds']}s.",
            handle,
        )
        emit(
            f"Capital papier {PAPER_CAPITAL_USD:.0f} USD, mise {PAPER_TRADE_USD:.0f} USD. "
            "Aucun ordre réel.",
            handle,
        )
        emit(
            "Cycles: sans limite, le processus reste en marche."
            if cycles is None
            else f"Cycles: {cycles}, puis arrêt.",
            handle,
        )
        index = 0
        while cycles is None or index < cycles:
            index += 1
            emit(
                f"Cycle {index}" if cycles is None else f"Cycle {index}/{cycles}",
                handle,
            )
            opened = run_cycle(handle, thresholds, paper, index, history)
            bought += len(opened)
            if cycles is None or index < cycles:
                time.sleep(pause)
        if bought:
            emit(f"Achats simulés sur la session: {bought}. Processus arrêté.", handle)
        else:
            emit("Aucun achat simulé. Décision de session: rien ne passe. Processus arrêté.", handle)
        emit("Simulation terminée. Processus arrêté.", handle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
