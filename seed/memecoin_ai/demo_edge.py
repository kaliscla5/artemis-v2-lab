"""Ensemble paper → DÉMO : entry_gate + antipump + dual-stake (scoreur logistic).

Même famille que le paper +53 € (vs ~+26 flat). Démo only.
Ne touche pas au réel / Phase 9.

EXP-Y43 path_skip (entrée différée) : voir `demo_path_skip.py` —
flag DEMO_PATH_SKIP OFF ; wire serving **parked** (ne pas brancher ici).

EXP-Y45-wire : forward-only `DEMO_SKIP_NO_PAPER_P` — ne plus ouvrir si
p / paper_scorer unavailable (`no_paper_p`). Opens legacy inchangés (pas evict).

EXP-Y47 : filtre t0 `liq_usd / age_min >= DEMO_LIQ_AGE_MIN` (défaut off si
env vide ; lancer_demo peut setdefault ~5600). ≠ entrée différée Y43/Y46.

Combo entrée v1 (paper) : DEMO_P_MIN + DEMO_M5_SELLS_MAX + DEMO_LIQ_AGE_MAX
+ DEMO_M5_BUYS_MAX — caps only ; sortie / trail / kill inchangés.

Bags no_ml_p (Y45 capacity) : `DEMO_BAG_NO_ML_P` **OFF** par défaut tant que
sample live dual < DEMO_BAG_NO_ML_P_MIN_CLOSED (10). Activer :
  DEMO_BAG_NO_ML_P=yes  (+ optionnel MAX / REPLACE). Limite concurrent sans p
  et/ou remplace un bag no_p par un candidat scoré — pas un filtre d'entrée.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional, Tuple

from .paper_scorer import ensure_paper_scorer, score_p5
from .pro_entry_filters import antipump_ok, entry_gate
from .pro_thr import load_antipump_params, load_sizing_params

# Process counter (tests + logs) ; live refuse_counts["no_paper_p"] reste la métrique bag.
_SKIP_NO_PAPER_P_COUNT = 0


def demo_edge_active() -> bool:
    """True seulement en démo explicite, jamais si REAL_ORDERS=yes."""
    demo = os.getenv("DEMO", "").strip().lower() in {"1", "yes", "true"}
    edge = os.getenv("DEMO_EDGE", "yes").strip().lower() in {"1", "yes", "true", ""}
    real = os.getenv("REAL_ORDERS", "").strip().lower() in {"1", "yes", "true"}
    return bool(demo and edge and not real)


def demo_skip_no_paper_p_active() -> bool:
    """Forward-only gate: skip new opens when paper p unavailable.

    Défaut ON sous démo edge (env vide / yes) ; OFF hors démo ou si
    DEMO_SKIP_NO_PAPER_P=no. Ne touche pas aux positions déjà ouvertes.
    """
    if not demo_edge_active():
        return False
    raw = (os.getenv("DEMO_SKIP_NO_PAPER_P") or "yes").strip().lower()
    return raw in {"1", "yes", "true", "on", ""}


def skip_no_paper_p_count() -> int:
    """Compteur process des skips no_paper_p (resettable en tests)."""
    return int(_SKIP_NO_PAPER_P_COUNT)


def reset_skip_no_paper_p_count() -> None:
    global _SKIP_NO_PAPER_P_COUNT
    _SKIP_NO_PAPER_P_COUNT = 0


def _bag_no_ml_p_min_closed() -> int:
    raw = (os.getenv("DEMO_BAG_NO_ML_P_MIN_CLOSED") or "10").strip()
    try:
        return max(1, int(float(raw)))
    except ValueError:
        return 10


def _dual_closed_sample(closed) -> int:
    """Count closed with paper_logistic / scored demo_edge (live dual sample)."""
    n = 0
    for row in closed or []:
        de = row.get("demo_edge") if isinstance(row, dict) else None
        if not isinstance(de, dict):
            continue
        src = str(de.get("source") or "")
        if src == "paper_logistic" or de.get("p") is not None:
            n += 1
    return n


def demo_closed_mean_sol_m(closed=None) -> float | None:
    """Mean sol_multiple on closed (ignore listed). None if empty."""
    rows = list(closed or [])
    vals = []
    for c in rows:
        try:
            sm = c.get("sol_multiple")
            if sm is None:
                continue
            vals.append(float(sm))
        except (TypeError, ValueError):
            continue
    if not vals:
        return None
    return float(sum(vals) / len(vals))


def demo_stake_warmup_active(
    n_closed: int = 0, *, mean_sol_m: float | None = None
) -> bool:
    """Cap stake_hi → stake_lo until dual sample healthy (capital protect).

    DEMO_STAKE_WARMUP default yes under démo edge. Not an entry filter — sizing
    only. Unlock when BOTH:
      - n_closed ≥ DEMO_STAKE_WARMUP_MIN_CLOSED (default 10)
      - mean sol_m ≥ DEMO_STAKE_WARMUP_MEAN_FLOOR (default 1.0) when mean known
    Evidence: PEPE/NVIDIA/JENSEN dust @22 right after n≥10 unlock while mean≪1.
    """
    if not demo_edge_active():
        return False
    raw = (os.getenv("DEMO_STAKE_WARMUP") or "yes").strip().lower()
    if raw not in {"1", "yes", "true", "on", ""}:
        return False
    try:
        min_c = int(float((os.getenv("DEMO_STAKE_WARMUP_MIN_CLOSED") or "10").strip()))
    except ValueError:
        min_c = 10
    if int(n_closed or 0) < max(1, min_c):
        return True
    try:
        floor = float((os.getenv("DEMO_STAKE_WARMUP_MEAN_FLOOR") or "1.0").strip())
    except ValueError:
        floor = 1.0
    if mean_sol_m is None:
        return False
    return float(mean_sol_m) < float(floor)


def demo_apply_stake_warmup(
    stake: float,
    meta: Dict[str, Any],
    *,
    n_closed: int = 0,
    stake_lo: float = 10.0,
    mean_sol_m: float | None = None,
) -> Tuple[float, Dict[str, Any]]:
    """If warmup active and stake > lo, clamp to lo and tag meta."""
    out = dict(meta or {})
    if not demo_stake_warmup_active(n_closed, mean_sol_m=mean_sol_m):
        return float(stake), out
    lo = float(stake_lo)
    if float(stake) <= lo + 1e-9:
        return float(stake), out
    out = {
        **out,
        "stake": lo,
        "warmup_capped": True,
        "warmup_n_closed": int(n_closed),
        "warmup_mean_sol_m": mean_sol_m,
        "source": out.get("source") or "paper_logistic",
    }
    return lo, out


def demo_bag_no_ml_p_active(*, closed=None) -> bool:
    """Y45 bags capacity — OFF by default; requires live sample ≥ min_closed.

    Activate: DEMO_BAG_NO_ML_P=yes when dual closed sample ≥ 10 (or override
    DEMO_BAG_NO_ML_P_MIN_CLOSED). Never arms hors démo / REAL_ORDERS.
    """
    if not demo_edge_active():
        return False
    raw = (os.getenv("DEMO_BAG_NO_ML_P") or "no").strip().lower()
    if raw not in {"1", "yes", "true", "on"}:
        return False
    sample = _dual_closed_sample(closed)
    return sample >= _bag_no_ml_p_min_closed()


def demo_bag_no_ml_p_max() -> int:
    """Max concurrent opens without paper_p when bag policy ON (default 2)."""
    raw = (os.getenv("DEMO_BAG_NO_ML_P_MAX") or "2").strip()
    try:
        return max(0, int(float(raw)))
    except ValueError:
        return 2


def demo_bag_no_ml_p_replace_active() -> bool:
    """When ON (default under bag policy), free a no_p bag for a scored candidate."""
    raw = (os.getenv("DEMO_BAG_NO_ML_P_REPLACE") or "yes").strip().lower()
    return raw not in {"0", "no", "false", "off"}


def position_is_no_ml_p(pos: Dict[str, Any]) -> bool:
    """True if open bag has no usable paper_p (legacy no_ml_p / no_paper_p)."""
    if not isinstance(pos, dict):
        return False
    de = pos.get("demo_edge")
    if not isinstance(de, dict):
        return True
    if de.get("p") is not None:
        try:
            float(de["p"])
            return False
        except (TypeError, ValueError):
            pass
    src = str(de.get("source") or "")
    return src in {"no_paper_p", "no_ml_p", "default", ""}


def count_no_ml_p_opens(positions) -> int:
    return sum(1 for p in (positions or []) if position_is_no_ml_p(p))


def pick_no_ml_p_to_replace(positions):
    """Pick weakest no_ml_p bag (lowest sol_multiple, then oldest). None if none."""
    choice = None
    choice_key = None
    for pos in positions or []:
        if not position_is_no_ml_p(pos):
            continue
        if pos.get("unsellable"):
            continue
        try:
            sol_m = float(pos.get("sol_multiple") if pos.get("sol_multiple") is not None else 1.0)
        except (TypeError, ValueError):
            sol_m = 1.0
        try:
            opened = float(pos.get("opened_at") or 0)
        except (TypeError, ValueError):
            opened = 0.0
        key = (sol_m, opened)
        if choice is None or key < choice_key:
            choice = pos
            choice_key = key
    return choice


def view_to_feats(view: Dict[str, Any]) -> Dict[str, Any]:
    """Mappe un view Gecko/pump vers features paper (entry_gate / antipump / scoreur)."""
    try:
        buys = float(view.get("m5_buys") or 0)
    except (TypeError, ValueError):
        buys = 0.0
    try:
        sells = float(view.get("m5_sells") or 0)
    except (TypeError, ValueError):
        sells = 0.0
    try:
        m5 = float(view.get("m5_change") or view.get("m5_change_pct") or 0)
    except (TypeError, ValueError):
        m5 = 0.0
    try:
        liq = float(view.get("liquidity") or view.get("liquidity_usd") or 0)
    except (TypeError, ValueError):
        liq = 0.0
    try:
        age = float(view.get("age") or view.get("age_seconds") or 0)
    except (TypeError, ValueError):
        age = 0.0
    try:
        vol = float(view.get("m5_volume") or view.get("m5_volume_usd") or 0)
    except (TypeError, ValueError):
        vol = 0.0
    flow = buys + sells
    return {
        "m5_change_pct": m5,
        "m5_sells": sells,
        "m5_buys": buys,
        "liquidity_usd": liq,
        "age_seconds": age,
        "m5_volume_usd": vol,
        "buy_sell_ratio": (buys / flow) if flow > 0 else None,
        "vol_over_liq": (vol / liq) if liq > 0 else 0.0,
        "mint": view.get("mint"),
        "symbol": view.get("symbol"),
        "price_usd": view.get("price") or view.get("price_usd"),
        "score": view.get("score"),
        "score_breakdown": view.get("score_breakdown"),
    }


def _demo_paper_min_liq() -> float:
    """Plancher liq démo (EXP-Y27/Y28). Défaut 3000 — antipump inchangé. Pas Phase 9."""
    raw = (os.getenv("DEMO_PAPER_MIN_LIQ") or "3000").strip()
    try:
        return float(raw)
    except ValueError:
        return 3000.0


def _env_float_pos(name: str) -> Optional[float]:
    raw = (os.getenv(name) or "").strip()
    if not raw or raw.lower() in {"0", "no", "off", "false"}:
        return None
    try:
        v = float(raw)
    except ValueError:
        return None
    return v if v > 0 else None


def _demo_liq_age_min() -> Optional[float]:
    """EXP-Y47 : plancher liq_usd/age_minutes. None = filtre off."""
    return _env_float_pos("DEMO_LIQ_AGE_MIN")


def _demo_liq_age_max() -> Optional[float]:
    """Combo v1 : plafond LAR (liq/age_min). None = off."""
    return _env_float_pos("DEMO_LIQ_AGE_MAX")


def demo_liq_age_ok(view: Dict[str, Any], *, thr: Optional[float] = None) -> Tuple[bool, str]:
    """True si pas de filtre floor/plafond, ou LAR dans la bande."""
    min_lar = _demo_liq_age_min() if thr is None else thr
    max_lar = _demo_liq_age_max()
    if min_lar is None and max_lar is None:
        return True, "liq_age_off"
    feats = view_to_feats(view)
    liq = float(feats.get("liquidity_usd") or 0.0)
    age_sec = float(feats.get("age_seconds") or 0.0)
    age_min = age_sec / 60.0 if age_sec > 0 else 0.0
    if age_min <= 0:
        return False, "liq_age_no_age"
    lar = liq / age_min
    if min_lar is not None and lar < float(min_lar):
        return False, "liq_age_low"
    if max_lar is not None and lar > float(max_lar):
        return False, "liq_age_high"
    return True, "liq_age_ok"


def _demo_entry_caps_ok(feats: Dict[str, Any]) -> Tuple[bool, str]:
    """Combo v1 : plafonds m5_sells / m5_buys (entrée only)."""
    max_sells = _env_float_pos("DEMO_M5_SELLS_MAX")
    max_buys = _env_float_pos("DEMO_M5_BUYS_MAX")
    if max_sells is None and max_buys is None:
        return True, "entry_caps_off"
    try:
        sells = float(feats.get("m5_sells") or 0)
    except (TypeError, ValueError):
        sells = 0.0
    try:
        buys = float(feats.get("m5_buys") or 0)
    except (TypeError, ValueError):
        buys = 0.0
    if max_sells is not None and sells > float(max_sells):
        return False, "sells_cap"
    if max_buys is not None and buys > float(max_buys):
        return False, "buys_cap"
    return True, "entry_caps_ok"


def _demo_sells_floor_ok(feats: Dict[str, Any]) -> Tuple[bool, str]:
    """P3 entrée : floor m5_sells ≥ DEMO_M5_SELLS_MIN **ou** sells_ratio ≥ DEMO_SELLS_RATIO_MIN.

    Off si les deux env sont vides. Skip seulement si les deux conditions échouent.
    Sortie / stop / trail inchangés.
    """
    raw_sells = (os.getenv("DEMO_M5_SELLS_MIN") or "").strip()
    raw_ratio = (os.getenv("DEMO_SELLS_RATIO_MIN") or "").strip()
    if not raw_sells and not raw_ratio:
        return True, "sells_floor_off"
    try:
        sells = float(feats.get("m5_sells") or 0)
    except (TypeError, ValueError):
        sells = 0.0
    try:
        buys = float(feats.get("m5_buys") or 0)
    except (TypeError, ValueError):
        buys = 0.0
    tot = buys + sells
    ratio = (sells / tot) if tot > 0 else 0.0
    min_sells = None
    min_ratio = None
    if raw_sells:
        try:
            min_sells = float(raw_sells)
        except ValueError:
            min_sells = None
    if raw_ratio:
        try:
            min_ratio = float(raw_ratio)
        except ValueError:
            min_ratio = None
    ok_sells = min_sells is not None and sells >= min_sells
    ok_ratio = min_ratio is not None and ratio >= min_ratio
    # Si un seul seuil est configuré : l'exiger. Si les deux : OR (spec P3).
    if min_sells is not None and min_ratio is not None:
        if ok_sells or ok_ratio:
            return True, "sells_floor_ok"
        return False, "sells_floor"
    if min_sells is not None:
        return (True, "sells_floor_ok") if ok_sells else (False, "sells_floor")
    if min_ratio is not None:
        return (True, "sells_floor_ok") if ok_ratio else (False, "sells_floor")
    return True, "sells_floor_off"


def demo_paper_allows(view: Dict[str, Any]) -> Tuple[bool, str]:
    """Ensemble entrée paper : entry_gate puis antipump. (ok, reason).

    EXP-Y27 : si seul refus = liq_low mais liq ≥ DEMO_PAPER_MIN_LIQ, re-teste
    entry_gate avec liq artificiellement au plancher pro (autres règles intactes).
    """
    if not demo_edge_active():
        return True, "edge_off"
    feats = view_to_feats(view)
    ok, why = entry_gate(feats)
    if not ok and why == "liq_low":
        try:
            liq = float(feats.get("liquidity_usd") or 0)
        except (TypeError, ValueError):
            liq = 0.0
        min_liq = _demo_paper_min_liq()
        if liq >= min_liq:
            # Satisfaire le plancher pro sans changer les autres contraintes.
            from .pro_entry_filters import MIN_LIQ as _PRO_MIN_LIQ

            feats2 = dict(feats)
            feats2["liquidity_usd"] = max(liq, float(_PRO_MIN_LIQ))
            ok, why = entry_gate(feats2)
    if not ok:
        return False, why or "entry_gate"
    m5_thr, min_sells, enabled = load_antipump_params()
    if enabled and not antipump_ok(feats, m5_thr=m5_thr, min_sells=min_sells):
        return False, "antipump"
    ok_floor, why_floor = _demo_sells_floor_ok(feats)
    if not ok_floor:
        return False, why_floor
    ok_caps, why_caps = _demo_entry_caps_ok(feats)
    if not ok_caps:
        return False, why_caps
    ok_lar, why_lar = demo_liq_age_ok(view)
    if not ok_lar:
        return False, why_lar
    return True, "ok"


def demo_antipump_allows(view: Dict[str, Any]) -> Tuple[bool, str]:
    """Compat : délègue à l'ensemble paper (entry_gate + antipump)."""
    return demo_paper_allows(view)


def _paper_p5(view: Dict[str, Any], artifact=None) -> Optional[float]:
    """P paper dual-stake (logistic). Artifact optionnel = 0 I/O dans la boucle."""
    try:
        return score_p5(view, artifact=artifact)
    except Exception:
        return None


def _demo_sizing_override(sizing: Dict[str, Any]) -> Dict[str, Any]:
    """EXP-Y29/Y31 : seuils dual démo (pool liq≥3000). Artefact mature 0.39 inchangé."""
    out = dict(sizing or {})
    raw_p = (os.getenv("DEMO_P_HI") or "").strip()
    raw_hi = (os.getenv("DEMO_STAKE_HI") or "").strip()
    raw_lo = (os.getenv("DEMO_STAKE_LO") or "").strip()
    raw_min = (os.getenv("DEMO_P_MIN") or "").strip()
    if raw_p:
        try:
            out["p_hi"] = float(raw_p)
        except ValueError:
            pass
    if raw_hi:
        try:
            out["stake_hi"] = float(raw_hi)
        except ValueError:
            pass
    if raw_lo:
        try:
            out["stake_lo"] = float(raw_lo)
        except ValueError:
            pass
    if raw_min:
        try:
            out["p_min"] = float(raw_min)
        except ValueError:
            pass
    return out


def demo_recommended_stake(
    view: Dict[str, Any],
    *,
    default_stake: float = 10.0,
    artifact=None,
    sizing: Optional[Dict[str, Any]] = None,
) -> Tuple[float, Dict[str, Any]]:
    """Stake démo dual sizing (paper_logistic @ p≥p_hi) ou default.

    EXP-Y31 : si DEMO_P_MIN et p < p_min → stake 0 (skip cohort stake_lo perdante).
    """
    meta: Dict[str, Any] = {
        "sizing_enabled": False,
        "p": None,
        "stake": float(default_stake),
        "source": "default",
    }
    if not demo_edge_active():
        return float(default_stake), meta
    sizing = sizing if sizing is not None else load_sizing_params()
    sizing = _demo_sizing_override(sizing)
    if not sizing.get("enabled"):
        return float(default_stake), meta
    p = _paper_p5(view, artifact=artifact)
    if p is None:
        # Forward-only (Y45-wire): refuse new open if scorer/p unavailable.
        # Legacy bag stays; we never close/evict here.
        if demo_skip_no_paper_p_active():
            global _SKIP_NO_PAPER_P_COUNT
            _SKIP_NO_PAPER_P_COUNT += 1
            return 0.0, {
                **meta,
                "stake": 0.0,
                "source": "no_paper_p",
                "skip_no_paper_p": True,
            }
        return float(default_stake), {**meta, "source": "no_paper_p"}
    meta["source"] = "paper_logistic"
    meta["p"] = round(float(p), 4)
    meta["sizing_enabled"] = True
    # Y75 : snapshot t0 compact pour audit live↔paper (pas de gate).
    try:
        feats = view_to_feats(view)
        br = feats.get("score_breakdown") or view.get("score_breakdown")
        meta["feat_snapshot"] = {
            "liq": feats.get("liquidity_usd"),
            "age_s": feats.get("age_seconds"),
            "m5": feats.get("m5_change_pct"),
            "buys": feats.get("m5_buys"),
            "sells": feats.get("m5_sells"),
            "vol": feats.get("m5_volume_usd"),
            "score": feats.get("score") or view.get("score"),
            "bsr": feats.get("buy_sell_ratio"),
            "has_br": isinstance(br, dict),
            "sb_liq": (br or {}).get("liquidity") if isinstance(br, dict) else None,
        }
    except Exception:
        pass
    p_hi = float(sizing.get("p_hi") or 0.39)
    lo = float(sizing.get("stake_lo") or default_stake)
    hi = float(sizing.get("stake_hi") or default_stake)
    p_min = sizing.get("p_min")
    if p_min is not None and float(p) < float(p_min):
        meta["stake"] = 0.0
        meta["p_hi"] = p_hi
        meta["p_min"] = float(p_min)
        meta["stake_hi"] = hi
        meta["source"] = "p_min_skip"
        return 0.0, meta
    stake = hi if float(p) >= p_hi else lo
    meta["stake"] = stake
    meta["p_hi"] = p_hi
    meta["stake_hi"] = hi
    if p_min is not None:
        meta["p_min"] = float(p_min)
    return stake, meta


def demo_prepare_cycle(
    candidates: list,
    *,
    default_stake: float = 10.0,
) -> Tuple[list, list]:
    """Symbiose bot↔IA — court : filtre → p → size → sort. Pas de re-fit.

    Retourne (accepted_views, rejected[(reason, view)]).
    """
    from .paper_scorer import load_paper_scorer

    accepted: list = []
    rejected: list = []
    if not demo_edge_active():
        return list(candidates or []), rejected
    # 1× au début du cycle (cache mémoire) — pas de fit dans le hot path.
    ok_scorer, _why = ensure_paper_scorer(allow_fit=False)
    artifact = load_paper_scorer() if ok_scorer else None
    sizing = _demo_sizing_override(load_sizing_params())
    for view in candidates or []:
        if not isinstance(view, dict):
            continue
        ok, why = demo_paper_allows(view)
        if not ok:
            rejected.append((why or "paper_gate", view))
            continue
        stake, meta = demo_recommended_stake(
            view,
            default_stake=float(default_stake),
            artifact=artifact,
            sizing=sizing,
        )
        if float(stake) <= 0:
            rejected.append((meta.get("source") or "p_min", view))
            continue
        view["demo_edge_stake"] = float(stake)
        view["demo_edge_meta"] = meta
        view["demo_edge_p"] = meta.get("p")
        accepted.append(view)
    accepted.sort(
        key=lambda v: (
            float(v.get("demo_edge_p") or 0.0),
            float(v.get("demo_edge_stake") or 0.0),
        ),
        reverse=True,
    )
    return accepted, rejected
