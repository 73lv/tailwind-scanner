"""Junk-coin filter and default ranking for the dashboard list and alerts.

A coin is junk when the data we already have shows a hard fault: bundled or
insider-heavy wallets on RugCheck, an active mint or freeze authority,
concentrated holders, or no clear story. Missing data (RugCheck down, unknown
authorities, no holder breakdown) is not junk by itself.

Liquidity floors follow the cap tier: junk when liquidity is under $3K in Low ($2K-$15K), $10K in Average ($50K-$150K)
or $25K in Higher ($150K-$500K); env JUNK_MIN_LIQ (Low, the original knob), JUNK_MIN_LIQ_AVG, JUNK_MIN_LIQ_HIGH. Missing liquidity is not junk.

Cap tiers (market cap, else FDV): low $2K-$15K, average $50K-$150K, higher $150K-$500K (env LOW_CAP_MIN/MAX, AVG_CAP_MIN/MAX,
HIGH_CAP_MIN/MAX). Coins in the gaps ($15K-$50K) or outside the whole range are excluded entirely (not junk-flagged) with reason
'cap_low', 'cap_gap' or 'cap_high'. A coin with no cap data is kept and counts as Low.

Default list: in-range, non-junk only, sorted Strong > Emerging > Thin, then 1h volume desc.
Pass show_all=1 to include junk (cap-excluded coins stay out). Alerts never fire for junk or cap-excluded coins.
"""
from __future__ import annotations
import os

TOP10_MAX = 50.0
INSIDER_HIGH = 20          # same count the write-up already treats as "may be bundled"

# Cap tiers (USD). A coin with no cap (and no FDV) is kept and counts as Low.
BANDS = ("low", "average", "higher")
BAND_DEFAULTS = {"low": (2_000.0, 15_000.0), "average": (50_000.0, 150_000.0), "higher": (150_000.0, 500_000.0)}
BAND_ENV = {"low": ("LOW_CAP_MIN", "LOW_CAP_MAX"), "average": ("AVG_CAP_MIN", "AVG_CAP_MAX"), "higher": ("HIGH_CAP_MIN", "HIGH_CAP_MAX")}
BAND_LABEL = {"low": "Low", "average": "Average", "higher": "Higher"}
LOW_CAP_MIN, LOW_CAP_MAX = BAND_DEFAULTS["low"]
JUNK_MIN_LIQ = 3_000.0                                                   # Low tier floor (env JUNK_MIN_LIQ)
BAND_MIN_LIQ = {"low": JUNK_MIN_LIQ, "average": 10_000.0, "higher": 25_000.0}
BAND_LIQ_ENV = {"low": "JUNK_MIN_LIQ", "average": "JUNK_MIN_LIQ_AVG", "higher": "JUNK_MIN_LIQ_HIGH"}
REASON_LOW_LIQ = "liquidity under $3K"
REASON_CAP_LOW = "cap_low"
REASON_CAP_HIGH = "cap_high"
REASON_CAP_GAP = "cap_gap"                                               # between two tiers ($15K-$50K)


def reason_low_liq(floor: float) -> str:
    k = floor / 1000.0
    return f"liquidity under ${k:.0f}K" if abs(k - round(k)) < 1e-9 else f"liquidity under ${k:.1f}K"


REASON_BUNDLED = "bundled wallets"
REASON_INSIDERS = "high insider share"
REASON_MINT = "mint authority not revoked"
REASON_FREEZE = "freeze authority not revoked"
REASON_TOP10 = "top 10 holders over 50%"
REASON_NO_STORY = "no clear story"
REASON_SMART_SOLD = "smart wallets sold"          # tracked smart wallets sold most of their position (scanner/smartwallets.py)
SMART_BOOST = 0.5                                  # sort lift inside a strength tier: smart money in

STRENGTH_RANK = {"STRONG": 3, "EMERGING": 2, "THIN": 1, "NONE": 0}


def _num(v):
    if v is None or v is False:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _yes(v) -> bool:
    return str(v).lower() in ("yes", "true", "1")


def _top10(enrich: dict | None):
    e = enrich or {}
    for k in ("top10_pct_ex_lp", "top10_pct_incl_lp"):
        n = _num(e.get(k))
        if n is not None:
            return n
    return None


def _vol_h1(coin: dict) -> float:
    n = _num(coin.get("vol_h1"))
    if n is not None:
        return n
    return _num((coin.get("vol") or {}).get("h1")) or 0.0


def _authority_active(rug: dict | None, revoked_key: str, enrich_value) -> bool:
    """True only when a source explicitly says the authority is still active."""
    if isinstance(rug, dict) and revoked_key in rug and rug[revoked_key] is not None:
        return rug[revoked_key] is False
    return _yes(enrich_value)


def rug_from(row: dict) -> dict | None:
    """Pull a RugCheck summary off a scan row, lore cache record, or lore_view."""
    if not isinstance(row, dict):
        return None
    if isinstance(row.get("rug"), dict):
        return row["rug"]
    for key in ("lore", "lore_view", "lore_rec"):
        src = row.get(key)
        if isinstance(src, dict) and isinstance(src.get("rug"), dict):
            return src["rug"]
    return None



def _env_num(env, key, default):
    raw = env.get(key)
    if raw is None or str(raw).strip() == "":
        return default
    n = _num(raw)
    return n if n is not None else default


def junk_min_liq(env=None, band: str | None = None) -> float:
    """Liquidity floor for the junk flag in one cap tier (default Low): $3K Low (JUNK_MIN_LIQ), $10K Average (JUNK_MIN_LIQ_AVG), $25K Higher (JUNK_MIN_LIQ_HIGH)."""
    env = os.environ if env is None else env
    band = band if band in BANDS else "low"
    return _env_num(env, BAND_LIQ_ENV[band], BAND_MIN_LIQ[band])


def band_limits(env=None) -> dict:
    """{'low': (min, max), 'average': (min, max), 'higher': (min, max)} in USD, from the env overrides or the defaults."""
    env = os.environ if env is None else env
    out = {}
    for b in BANDS:
        d_lo, d_hi = BAND_DEFAULTS[b]
        lo, hi = _env_num(env, BAND_ENV[b][0], d_lo), _env_num(env, BAND_ENV[b][1], d_hi)
        out[b] = (hi, lo) if hi < lo else (lo, hi)
    return out


def cap_limits(env=None) -> tuple[float, float]:
    """The whole live window: (lowest tier min, highest tier max). Coins in the gaps between tiers are still excluded (see band_of)."""
    lim = band_limits(env)
    return min(v[0] for v in lim.values()), max(v[1] for v in lim.values())


def band_of_cap(v, env=None) -> str | None:
    """'low' | 'average' | 'higher' for a cap value; None when it sits in a gap or outside every tier. Boundaries: each tier includes its minimum;
    Average stops just under its maximum (that value is Higher's minimum). An unknown cap (None) is Low."""
    if v is None:
        return "low"
    lim = band_limits(env)
    for b in BANDS:
        lo, hi = lim[b]
        if lo <= v < hi or (v == hi and (b != "average" or hi != lim["higher"][0])):
            return b
    return None


def cap_of(coin: dict) -> tuple[float | None, str | None]:
    """Market cap, else FDV. Prefers already-resolved cap_usd / cap_kind."""
    v = _num(coin.get("cap_usd"))
    if v is not None:
        return v, coin.get("cap_kind") or "MCap"
    m = _num(coin.get("mcap"))
    if m is not None:
        return m, "MCap"
    f = _num(coin.get("fdv"))
    if f is not None:
        return f, "FDV"
    return None, None


def band_of(coin: dict, env=None) -> str | None:
    """The cap tier of a coin (market cap, else FDV); Low when it has no cap data; None when it is excluded."""
    v, _ = cap_of(coin)
    return band_of_cap(v, env)


def cap_reason(coin: dict, env=None) -> str | None:
    """'cap_low' / 'cap_gap' / 'cap_high' when the coin is outside every tier; None if it should be kept (including unknown cap)."""
    v, _ = cap_of(coin)
    if v is None or band_of_cap(v, env) is not None:
        return None
    lo, hi = cap_limits(env)
    if v < lo:
        return REASON_CAP_LOW
    if v > hi:
        return REASON_CAP_HIGH
    return REASON_CAP_GAP


def cap_exclusion(coin: dict, env=None) -> dict | None:
    reason = cap_reason(coin, env)
    if not reason:
        return None
    v, kind = cap_of(coin)
    return {"token": coin.get("token") or coin.get("ca"), "symbol": coin.get("symbol"),
            "reason": reason, "cap": v, "cap_kind": kind}


def partition(coins: list[dict], env=None) -> tuple[list[dict], list[dict]]:
    """Split into (kept, excluded). Excluded entries are cap_exclusion dicts."""
    kept, excluded = [], []
    for c in coins:
        rec = cap_exclusion(c, env)
        if rec:
            excluded.append(rec)
        else:
            kept.append(c)
    return kept, excluded


def classify(coin: dict, rug: dict | None = None) -> dict:
    """Return {junk, junk_reasons} for one coin. Does not mutate the coin."""
    reasons: list[str] = []
    liq = _num(coin.get("liq"))
    floor = junk_min_liq(band=band_of(coin) or "low")                # the floor follows the cap tier
    if liq is not None and liq < floor:
        reasons.append(reason_low_liq(floor))

    rug = rug if isinstance(rug, dict) else rug_from(coin)
    if isinstance(rug, dict):
        risks = [str(x).lower() for x in (rug.get("risks") or [])]
        if any("bundl" in x for x in risks):
            reasons.append(REASON_BUNDLED)
        ins = _num(rug.get("insiders"))
        if ins is not None and ins >= INSIDER_HIGH:
            reasons.append(REASON_INSIDERS)

    enrich = coin.get("enrich") or {}
    if _authority_active(rug, "mint_revoked", enrich.get("mint_authority")):
        reasons.append(REASON_MINT)
    if _authority_active(rug, "freeze_revoked", enrich.get("freeze_authority")):
        reasons.append(REASON_FREEZE)

    t10 = _top10(enrich)
    if t10 is not None and t10 > TOP10_MAX:
        reasons.append(REASON_TOP10)

    from . import smartwallets as _sw
    if _sw.is_dump(coin.get("smart")):             # no smart-wallet data is neutral, never junk
        reasons.append(REASON_SMART_SOLD)

    strength = coin.get("narr_strength") or coin.get("strength")
    srcs = set(coin.get("sources") or [])
    # a fast-lane or X-search find is shown even before a story is written (the honest line still appears)
    if (strength in ("NONE", "No clear story") or coin.get("strength_label") == "No clear story") and not (srcs & {"fast", "x_search"}):
        reasons.append(REASON_NO_STORY)

    return {"junk": bool(reasons), "junk_reasons": reasons}


def apply(coin: dict, rug: dict | None = None) -> dict:
    """Set coin['junk'] and coin['junk_reasons']; return the same classify dict."""
    out = classify(coin, rug)
    coin["junk"], coin["junk_reasons"] = out["junk"], out["junk_reasons"]
    return out


def stamp(coin: dict, rug: dict | None = None) -> dict:
    """Apply flags and copy them onto coin['card'] (and coin['hidden']) so the UI can hide drop-in."""
    out = apply(coin, rug)
    coin["hidden"] = out["junk"]
    card = coin.get("card")
    if isinstance(card, dict):
        card["junk"] = out["junk"]
        card["junk_reasons"] = list(out["junk_reasons"])
        card["hidden"] = out["junk"]
    return out


def is_junk(coin: dict, rug: dict | None = None) -> bool:
    if "junk" in coin and rug is None:
        return bool(coin["junk"])
    return classify(coin, rug)["junk"]


def sort_key(coin: dict):
    """Default list order: Strong > Emerging > Thin > no story, then 1h volume desc."""
    st = coin.get("narr_strength") or coin.get("strength") or ""
    from . import smartwallets as _sw
    return (-(STRENGTH_RANK.get(st, 0) + (SMART_BOOST if _sw.is_boost(coin.get("smart")) else 0.0)), -_vol_h1(coin))


def counts(assessed: list[dict], shown: list[dict], show_all: bool = False, excluded: list[dict] | None = None) -> dict:
    """shown vs hidden, plus cap exclusions (always dropped, even when show_all)."""
    junk_n = sum(1 for c in assessed if c.get("junk"))
    hidden_in_shown = sum(1 for c in shown if c.get("junk"))
    excluded = list(excluded or [])
    by = {}
    for e in excluded:
        by[e.get("reason") or "cap"] = by.get(e.get("reason") or "cap", 0) + 1
    return {
        "show_all": bool(show_all),
        "shown": len(shown),
        "hidden": hidden_in_shown if show_all else junk_n,   # 'N hidden' for the UI, whether or not junk is in the list
        "junk": junk_n,
        "clean": len(assessed) - junk_n,
        "excluded": excluded,
        "excluded_n": len(excluded),
        "excluded_by": by,
    }


def select(coins: list[dict], show_all: bool = False, top: int | None = None, env=None) -> tuple[list[dict], dict]:
    """Drop coins outside the cap window (always), sort, drop junk unless show_all, optionally cut to `top`."""
    kept, excluded = partition(list(coins), env)
    assessed = kept
    for c in assessed:
        if "junk" not in c or (c.get("card") and "junk" not in (c.get("card") or {})):
            stamp(c)
        else:
            c["hidden"] = bool(c["junk"])
            card = c.get("card")
            if isinstance(card, dict):
                card.setdefault("junk", c["junk"])
                card.setdefault("junk_reasons", list(c.get("junk_reasons") or []))
                card["hidden"] = c["junk"]
    assessed.sort(key=sort_key)
    shown = assessed if show_all else [c for c in assessed if not c["junk"]]
    if top is not None:
        shown = shown[:top]
    return shown, counts(assessed, shown, show_all, excluded)


def in_range(coin: dict, env=None) -> bool:
    """True when the coin belongs on the list (in the cap window, or no cap data)."""
    return cap_reason(coin, env) is None
