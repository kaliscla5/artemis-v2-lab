"""Stamp new trades only with supplied fields. Never backfill unknowns."""

from __future__ import annotations

from typing import Any, Mapping

ENV_WHITELIST = (
    "DEMO",
    "SIMULATION",
    "REAL_ORDERS",
    "BOT_STRATEGY",
    "DEMO_ENTRY_COMBO",
    "DEMO_P_MIN",
    "DEMO_P_HI",
    "DEMO_STAKE_LO",
    "DEMO_STAKE_HI",
    "DEMO_STAKE_WARMUP",
    "DEMO_KILL_DAILY_LOSS_USD",
    "DEMO_KILL_SESSION_DD_USD",
    "DEMO_KILL_LOSS_STREAK",
    "DEMO_TAKE_PROFIT",
    "DEMO_TRAIL_ARM",
    "DEMO_TRAIL_DROP",
)

PROVENANCE_KEYS = (
    "era_id",
    "git_head",
    "module_sha256",
    "strategy",
    "entry_combo",
    "size_usd",
    "opened_at",
    "closed_at",
    "entry_reason",
    "exit_reason",
    "quote_source",
    "quote_status",
    "quote_ts",
    "p",
    "stake_env_hi",
    "stake_env_lo",
    "p_hi",
    "p_min",
)


class MissingProvenance(ValueError):
    """New trade missing a required supplied field — do not default it."""


def _whitelist_env(env: Mapping[str, str] | None) -> dict[str, str]:
    if not env:
        return {}
    out = {}
    allowed = set(ENV_WHITELIST)
    for key, val in env.items():
        if key in allowed and val is not None:
            out[key] = str(val)
    return out


def stamp_trade(
    row: Mapping[str, Any],
    pin: Mapping[str, Any] | None,
    env_whitelist: Mapping[str, str] | None = None,
    *,
    historical: bool = False,
) -> dict[str, Any]:
    """Copy row; add provenance keys only when present on the input or pin.

    historical=True: leave era_id / git_head / module_sha256 absent if missing.
    historical=False: require era_id, git_head, module_sha256 from the *call*
    (pin or row). Do not invent HEAD as the engine commit.
    """
    out = dict(row)
    env = _whitelist_env(env_whitelist)
    pin = pin or {}

    def take(name: str, *sources: Any) -> None:
        for src in sources:
            if isinstance(src, Mapping) and src.get(name) is not None:
                out[name] = src[name]
                return

    if historical:
        take("era_id", row)
        take("git_head", row)
        take("module_sha256", row)
        # Do not copy pin era onto old rows.
    else:
        era = row.get("era_id")
        if not era:
            raise MissingProvenance("era_id")
        out["era_id"] = era
        git_head = row.get("git_head") or pin.get("git_head")
        modules = row.get("module_sha256") or pin.get("module_sha256")
        if not git_head:
            raise MissingProvenance("git_head")
        if not modules:
            raise MissingProvenance("module_sha256")
        out["git_head"] = git_head
        out["module_sha256"] = modules

    take("size_usd", row)
    take("opened_at", row)
    take("closed_at", row)
    take("p", row)
    take("quote_status", row)
    take("quote_ts", row)
    if row.get("quote_source"):
        out["quote_source"] = row["quote_source"]
    elif not historical and row.get("out_lamports") is not None:
        out["quote_source"] = "jupiter_quote"

    if env.get("BOT_STRATEGY"):
        out.setdefault("strategy", env["BOT_STRATEGY"])
    if row.get("strategy"):
        out["strategy"] = row["strategy"]
    combo = row.get("entry_combo") or env.get("DEMO_ENTRY_COMBO")
    if combo and (not historical or row.get("entry_combo") is not None):
        if not historical:
            out["entry_combo"] = combo
        elif row.get("entry_combo") is not None:
            out["entry_combo"] = row["entry_combo"]
    if not historical:
        if env.get("DEMO_STAKE_HI"):
            out.setdefault("stake_env_hi", env["DEMO_STAKE_HI"])
        if env.get("DEMO_STAKE_LO"):
            out.setdefault("stake_env_lo", env["DEMO_STAKE_LO"])
        if env.get("DEMO_P_HI"):
            out.setdefault("p_hi", env["DEMO_P_HI"])
        if env.get("DEMO_P_MIN"):
            out.setdefault("p_min", env["DEMO_P_MIN"])
        take("entry_reason", row)
        take("exit_reason", row)
        take("reason", row)
        if row.get("reason") and "exit_reason" not in out:
            out["exit_reason"] = row["reason"]
    return out
