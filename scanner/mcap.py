"""Market cap helpers. Adam's rule: an early-narrative pick should be under ~$100K market cap (sweet spot under $50K).

Number shown = GeckoTerminal `market_cap_usd`; when that is missing (it usually is for fresh Solana pools) the pool's `fdv_usd`
is used and labelled "FDV". For pump.fun style coins the whole supply is in circulation, so FDV is about the market cap.
A coin with neither number gets NO value (never a made-up one): it is shown as "?" and is not treated as under the cap.

TIERS: Low cap ($10K-$100K: the default view; under EARLY_MCAP_USD = $50K also tagged Early), Mid cap ($100K-$500K), High cap (above $500K).
Coins under MIN_MCAP_USD ($10K) are stored but never listed or alerted. A coin with no number has no tier ('unknown') and is never listed.

Config (env / .env):  MAX_MCAP_USD=100000   upper end of the Low tier (alias TIER_LOW_MAX_USD); 0 = no cap
                      TIER_MID_MAX_USD=500000   upper end of the Mid tier
                      MIN_MCAP_USD=10000        floor: smaller coins are stored but not listed / alerted
                      EARLY_MCAP_USD=50000  under this a coin gets the Early tag and a ranking boost"""
from __future__ import annotations
import os

DEFAULT_MAX, DEFAULT_EARLY = 100_000.0, 50_000.0
EARLY_BOOST = 8.0                      # ranking points (the 0-100 score itself is never changed)
NOTE_FDV = "FDV = market cap if every coin were in circulation. For pump.fun-style coins the whole supply is already circulating, so it is about the market cap."


def _f(x):
    try:
        v = float(x)
        return v if v > 0 else None
    except (TypeError, ValueError):
        return None


def caps(env=None) -> tuple[float, float]:
    """(max_mcap, early_mcap) from MAX_MCAP_USD / EARLY_MCAP_USD. max 0 means 'no cap' (returned as inf)."""
    env = os.environ if env is None else env
    mx = _f(env.get("MAX_MCAP_USD")) if str(env.get("MAX_MCAP_USD", "")).strip() not in ("",) else DEFAULT_MAX
    if str(env.get("MAX_MCAP_USD", "")).strip() == "0":
        mx = float("inf")
    mx = mx if mx is not None else DEFAULT_MAX
    ea = _f(env.get("EARLY_MCAP_USD")) or DEFAULT_EARLY
    return mx, min(ea, mx)


TIERS = ("low", "mid", "high")
TIER_LABEL = {"low": "Low cap", "mid": "Mid cap", "high": "High cap", "micro": "Under $10K"}
DEFAULT_MID = 500_000.0
DEFAULT_MIN = 2_000.0  # aligned with LOW_CAP_MIN; smaller coins are stored but not listed


def tier_limits(env=None) -> tuple[float, float]:
    """(low_max, mid_max) in USD. mid_max is never below low_max."""
    env = os.environ if env is None else env
    lo = caps({**env, "MAX_MCAP_USD": env.get("TIER_LOW_MAX_USD") or env.get("MAX_MCAP_USD") or ""})[0]
    mid = _f(env.get("TIER_MID_MAX_USD")) or DEFAULT_MID
    return lo, max(mid, lo)


def floor(env=None) -> float:
    """MIN_MCAP_USD (default $2K, aligned with LOW_CAP_MIN): coins below this are stored but not listed / alerted."""
    env = os.environ if env is None else env
    v = env.get("MIN_MCAP_USD")
    return DEFAULT_MIN if v in (None, "") else (_f(v) or 0.0)


def tier(value, env=None) -> str | None:
    """'low' ($10K-$100K) | 'mid' ($100K-$500K) | 'high' (above) | 'micro' (under the $10K floor); None when unknown (never guessed)."""
    if value is None:
        return None
    if value < floor(env):
        return "micro"
    lo, mid = tier_limits(env)
    return "low" if value <= lo else "mid" if value <= mid else "high"


def tier_label(t) -> str:
    return TIER_LABEL.get(t, "Unknown cap")


def parse_tiers(s, default=("low",)) -> tuple[str, ...]:
    """'low,mid' / list -> tuple of valid tiers in order; falls back to the default when nothing valid."""
    items = s.split(",") if isinstance(s, str) else list(s or [])
    out = tuple(t for t in TIERS if t in {str(x).strip().lower() for x in items})
    return out or tuple(default)


def pick(mcap, fdv) -> tuple[float | None, str | None]:
    """-> (value, kind): market_cap_usd as 'MCap', else fdv_usd as 'FDV', else (None, None)."""
    m, f = _f(mcap), _f(fdv)
    return (m, "MCap") if m else ((f, "FDV") if f else (None, None))


def of_detail(d: dict) -> tuple[float | None, str | None]:
    """From a stored signal's detail JSON (scans stored before market cap existed only have 'fdv')."""
    if d.get("cap_usd"):
        return _f(d["cap_usd"]), d.get("cap_kind") or "FDV"
    return pick(d.get("mcap"), d.get("fdv"))


def status(value, max_mcap=None, early_mcap=None) -> str:
    """'micro' (under the floor), 'early' (< early cap), 'under' (<= max), 'above', or 'unknown' (no number)."""
    mx, ea = caps() if max_mcap is None else (max_mcap if max_mcap else float("inf"), early_mcap or DEFAULT_EARLY)
    if value is None:
        return "unknown"
    if value < floor():
        return "micro"
    if value > mx:
        return "above"
    return "early" if value < min(ea, mx) else "under"


def is_pick(r: dict) -> bool:
    """A scanner row under the configured MAX_MCAP_USD (or unknown). The live $2K–$50K window is applied later in scanner.filter."""
    return r.get("cap_status", "under") in ("early", "under", "unknown")


def boost(r_or_status) -> float:
    s = r_or_status if isinstance(r_or_status, str) else r_or_status.get("cap_status")
    return EARLY_BOOST if s == "early" else 0.0


def mark(rows: list[dict], max_mcap=None, early_mcap=None) -> dict:
    """Set cap_usd / cap_kind / cap_status on scanner rows; returns counts."""
    n = {"early": 0, "under": 0, "above": 0, "unknown": 0, "micro": 0}
    for r in rows:
        r["cap_usd"], r["cap_kind"] = pick(r.get("mcap"), r.get("fdv"))
        r["cap_status"] = status(r["cap_usd"], max_mcap, early_mcap)
        r["cap_tier"] = tier(r["cap_usd"])
        n[r["cap_status"]] += 1
    return n


def rank_key(r: dict) -> float:
    """Sort key for picks: score plus the Early boost; coins not eligible sort after every pick."""
    s = r["sig"]["score"] + boost(r)
    return s if is_pick(r) else s - 1000


def fmt(v, kind=None) -> str:
    """'$48K' / '$1.2M' (+ ' FDV' when kind is FDV); '?' when unknown."""
    if v is None:
        return "?"
    t = f"${v/1e9:.1f}B" if v >= 1e9 else f"${v/1e6:.1f}M" if v >= 1e6 else f"${v/1e3:.0f}K" if v >= 1e4 else f"${v/1e3:.1f}K" if v >= 1e3 else f"${v:.0f}"
    return t


def label(kind) -> str:
    return "FDV" if kind == "FDV" else "MCap"
