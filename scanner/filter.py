"""Junk-coin filter and default ranking for the dashboard list and alerts.

A coin is junk when the data we already have shows a hard fault: bundled or
insider-heavy wallets on RugCheck, an active mint or freeze authority,
concentrated holders, or no clear story. Missing data (RugCheck down, unknown
authorities, no holder breakdown) is not junk by itself.

Liquidity floors follow the cap tier: junk when liquidity is under $3K in Low ($2K-$20K), $10K in Average ($20K-$150K)
or $25K in Higher ($150K-$500K); env JUNK_MIN_LIQ (Low, the original knob), JUNK_MIN_LIQ_AVG, JUNK_MIN_LIQ_HIGH. Missing liquidity is not junk.

Cap tiers (market cap, else FDV): low $2K-$20K, average $20K-$150K, higher $150K-$500K (env LOW_CAP_MIN/MAX, AVG_CAP_MIN/MAX,
HIGH_CAP_MIN/MAX). Coins in any gap between tiers (none by default since Low ends where Average starts) or outside the whole range are excluded entirely (not junk-flagged) with reason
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
BAND_DEFAULTS = {"low": (2_000.0, 20_000.0), "average": (20_000.0, 150_000.0), "higher": (150_000.0, 500_000.0)}
BAND_ENV = {"low": ("LOW_CAP_MIN", "LOW_CAP_MAX"), "average": ("AVG_CAP_MIN", "AVG_CAP_MAX"), "higher": ("HIGH_CAP_MIN", "HIGH_CAP_MAX")}
BAND_LABEL = {"low": "Low", "average": "Average", "higher": "Higher"}
LOW_CAP_MIN, LOW_CAP_MAX = BAND_DEFAULTS["low"]
JUNK_MIN_LIQ = 3_000.0                                                   # Low tier floor (env JUNK_MIN_LIQ)
BAND_MIN_LIQ = {"low": JUNK_MIN_LIQ, "average": 10_000.0, "higher": 25_000.0}
BAND_LIQ_ENV = {"low": "JUNK_MIN_LIQ", "average": "JUNK_MIN_LIQ_AVG", "higher": "JUNK_MIN_LIQ_HIGH"}
REASON_LOW_LIQ = "liquidity under $3K"
REASON_CAP_LOW = "cap_low"
REASON_CAP_HIGH = "cap_high"
REASON_CAP_GAP = "cap_gap"                                               # between two tiers (only possible with env overrides)


def reason_low_liq(floor: float) -> str:
    k = floor / 1000.0
    return f"liquidity under ${k:.0f}K" if abs(k - round(k)) < 1e-9 else f"liquidity under ${k:.1f}K"


REASON_BUNDLED = "bundled wallets"
REASON_INSIDERS = "high insider share"
REASON_MINT = "mint authority not revoked"
REASON_FREEZE = "freeze authority not revoked"
REASON_TOP10 = "top 10 holders too concentrated"
# P0 safety (SAFETY_V2): hard cuts from RugCheck creator history, Token-2022 extensions, Jupiter holder stats, wash trading and vamps
TOP10_BAND = {"low": 40.0, "average": 35.0, "higher": 30.0}     # holders (pools / LP / locker accounts excluded) may hold at most this share, per cap tier
DEV_MAX_PCT = 15.0
DEAD_LAUNCHES_MIN, DEAD_LAUNCH_CAP = 3, 15_000.0                # 3+ earlier launches by the same dev that never got past $15K
LP_LAUNCHPADS = frozenset({"pump_fun", "meteora_dbc", "raydium_launchlab"})   # bonding-curve style launchpads: unlocked LP is normal there
WASH_TXN_PER_TRADER, WASH_MIN_TRADERS = 10.0, 10
REASON_CREATOR_RUG = "dev has rugged before"
REASON_DEAD_LAUNCHES = "dev has several dead launches"
REASON_T22 = "risky token extensions"
REASON_DEV = "dev holds too much"
REASON_LP_UNLOCKED = "liquidity not locked"
REASON_WASH = "wash trading"
REASON_DIVERGENCE = "holders leaving while volume spikes"
REASON_FAKE_LIQ = "liquidity larger than market cap"
REASON_DUMP = "dumping"
REASON_OLD = "old pool"
REASON_VAMP = "copy of an earlier coin"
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
        wa = src.get("wu_args") if isinstance(src, dict) else None
        if isinstance(wa, dict) and isinstance(wa.get("rug"), dict):      # lore_view keeps the cached RugCheck summary under wu_args
            return wa["rug"]
    return None



def _sub(row: dict, key: str):
    """First dict under row[key], or under the lore holders of a row (lore / lore_view / lore_rec / card.lore, and lore_view's wu_args for jup / rug)."""
    if not isinstance(row, dict):
        return None
    if isinstance(row.get(key), dict):
        return row[key]
    for k in ("lore", "lore_view", "lore_rec"):
        src = row.get(k)
        if isinstance(src, dict):
            if isinstance(src.get(key), dict):
                return src[key]
            wa = src.get("wu_args")
            if isinstance(wa, dict) and isinstance(wa.get(key), dict):
                return wa[key]
    card = row.get("card")
    lore = card.get("lore") if isinstance(card, dict) else None
    if isinstance(lore, dict) and isinstance(lore.get(key), dict):
        return lore[key]
    return None


def jup_from(row: dict) -> dict | None:
    """Pull the Jupiter token view (lore._jup_view: holder_change_1h, traders_1h, audit...) off a scan row, lore cache record, or lore_view."""
    return _sub(row, "jup")


def vamp_from(row: dict) -> dict | None:
    """Pull the vamp / OG verdict (vamp.detect + 'displaced') off a scan row, lore_view, or the card's lore."""
    return _sub(row, "vamp")


def safety_v2(env=None) -> bool:
    """P0 safety cuts are on unless SAFETY_V2 is 0 / false / no / off (a one-line rollback)."""
    env = os.environ if env is None else env
    return str(env.get("SAFETY_V2", "1")).strip().lower() not in ("0", "false", "no", "off")


def _flags(coin: dict) -> set:
    sig = coin.get("sig") if isinstance(coin.get("sig"), dict) else {}
    fl = coin.get("flags") or sig.get("flags") or []
    if isinstance(fl, str):
        fl = fl.split(",")
    return {str(x) for x in fl}


def _metric(coin: dict, key: str):
    for m in (coin.get("metrics"), (coin.get("sig") or {}).get("metrics") if isinstance(coin.get("sig"), dict) else None):
        if isinstance(m, dict) and _num(m.get(key)) is not None:
            return _num(m.get(key))
    return None


def _traders_h1(coin: dict, jup: dict | None):
    t = _num(coin.get("traders_h1"))
    if t is None and isinstance(coin.get("traders"), dict):
        t = _num(coin["traders"].get("h1"))
    if t is None and isinstance(jup, dict):
        t = _num(jup.get("traders_1h"))
    return t


def safety_reasons(coin: dict, rug: dict | None, jup: dict | None, vm: dict | None, band: str) -> list[str]:
    """The P0 hard cuts. Every input is optional: missing rug / jup / vamp / metric never rejects a coin. Jupiter's dev_mints is deliberately unused (shared deployers report hundreds of thousands)."""
    out: list[str] = []
    r = rug if isinstance(rug, dict) else {}
    if r.get("creator_rug"):
        out.append(REASON_CREATOR_RUG)
    n_ct, max_ct = _num(r.get("creator_tokens_n")), _num(r.get("creator_tokens_max_cap"))
    if n_ct is not None and n_ct >= DEAD_LAUNCHES_MIN and max_ct is not None and max_ct < DEAD_LAUNCH_CAP:
        out.append(REASON_DEAD_LAUNCHES)
    if isinstance(r.get("t22_flags"), (list, tuple)) and r["t22_flags"]:
        out.append(REASON_T22)
    dev = _num(r.get("dev_pct"))
    if dev is not None and dev > DEV_MAX_PCT:
        out.append(REASON_DEV)
    if r.get("lp_unlocked") and r.get("launchpad") not in LP_LAUNCHPADS:
        out.append(REASON_LP_UNLOCKED)
    t10 = _num(r.get("top10_ex_infra"))
    if t10 is not None and t10 > TOP10_BAND.get(band, TOP10_BAND["low"]):
        out.append(REASON_TOP10)

    flags = _flags(coin)
    tpt, traders = _metric(coin, "txn_per_trader_1h"), _traders_h1(coin, jup)
    if tpt is not None and tpt > WASH_TXN_PER_TRADER and ((traders is not None and traders >= WASH_MIN_TRADERS) or (traders is None and "BOT_LIKE" in flags)):
        out.append(REASON_WASH)
    hc = _num((jup or {}).get("holder_change_1h")) if isinstance(jup, dict) else None
    acc = _metric(coin, "vol_accel_15m_vs_1h")
    if hc is not None and acc is not None and hc <= -20 and acc >= 1.5:
        out.append(REASON_DIVERGENCE)
    cap, _k = cap_of(coin)
    liq = _num(coin.get("liq"))
    if cap is not None and cap > 0 and liq is not None and liq / cap > 1.5:
        out.append(REASON_FAKE_LIQ)
    c1 = _num(coin.get("chg_h1"))
    if c1 is None:
        c1 = _num((coin.get("chg") or {}).get("h1")) if isinstance(coin.get("chg"), dict) else None
    if c1 is not None and c1 <= -30:
        out.append(REASON_DUMP)
    if "OLD_POOL" in flags:
        out.append(REASON_OLD)
    if isinstance(vm, dict) and vm.get("role") == "vamp" and not vm.get("displaced"):
        out.append(REASON_VAMP)
    return out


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
    for i, b in enumerate(BANDS):
        lo, hi = lim[b]
        nxt = BANDS[i + 1] if i + 1 < len(BANDS) else None
        shared = nxt is not None and hi == lim[nxt][0]          # the next tier starts where this one ends: that value belongs to the next tier
        if lo <= v < hi or (v == hi and not shared):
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


# Low-tier post-mortem gates (alpha-bot post-mortem, 14 Dec 2026). Low tier ($2K-$20K) only; missing data is never junk.
# 1) sellers in control: buys are under LOW_SELLERS_M5_MAX of trades in the last 5 min (CoinGecko onchain m5 counts).
#    The post-mortem rule was last-1-min < 0.40 OR last-5-min < 0.50. Tailwind has no 1-min window, so only the 5-min leg is used.
#    Rows saved before the m5 counts were stored fall back to the stored 15-min buy share (metrics.buy_ratio_15m) < LOW_SELLERS_M15_MAX.
# 2) already dumped: price at or under LOW_DUMPED_MAX_OF_HIGH of the highest price Tailwind has recorded for the coin (high since first seen,
#    one price per scan; not the true since-launch high, and never fires on a coin's first sighting).
# Each gate: env LOW_SELLERS_GATE / LOW_DUMPED_GATE = gate (default, marks junk) | flag (record only, in low_flags) | off.
LOW_SELLERS_M5_MAX = 0.50
LOW_SELLERS_M15_MAX = 0.50         # fallback only, for rows without m5 counts
LOW_SELLERS_MIN_TXNS = 5           # fewer trades than this in the 5-min window: the share is noise, window ignored
LOW_DUMPED_MAX_OF_HIGH = 0.50
REASON_SELLERS = "sellers in control"
REASON_DUMPED = "already dumped"


def low_gate_mode(key: str, env=None) -> str:
    """'gate' (default), 'flag' or 'off' from an env var."""
    env = os.environ if env is None else env
    v = str(env.get(key, "gate")).strip().lower()
    if v in ("0", "false", "no", "off"):
        return "off"
    if v in ("flag", "soft", "warn"):
        return "flag"
    return "gate"


def _win(coin: dict, side: str, w: str):
    """Buy or sell count for window w: scan rows carry coin['buys'][w]; dashboard rows carry coin['buys_m5'] etc. None when not stored."""
    d = coin.get(side)
    if isinstance(d, dict) and d.get(w) is not None:
        return _num(d.get(w))
    return _num(coin.get(f"{side}_{w}"))


def sellers_in_control(coin: dict, env=None) -> bool:
    env = os.environ if env is None else env
    b, s_ = _win(coin, "buys", "m5"), _win(coin, "sells", "m5")
    if b is not None and s_ is not None:
        t = b + s_
        if t < _env_num(env, "LOW_SELLERS_MIN_TXNS", LOW_SELLERS_MIN_TXNS):
            return False
        return b / t < _env_num(env, "LOW_SELLERS_M5_MAX", LOW_SELLERS_M5_MAX)
    r = _metric(coin, "buy_ratio_15m")              # fallback: stored 15m share, rounded to 2 dp; its trade count is not stored
    return r is not None and r < _env_num(env, "LOW_SELLERS_M15_MAX", LOW_SELLERS_M15_MAX)


def already_dumped(coin: dict, env=None) -> bool:
    env = os.environ if env is None else env
    price = _num(coin.get("price"))
    if price is None:
        price = _num(coin.get("price_usd"))
    high = _num(coin.get("high_seen"))
    if price is None or high is None or price <= 0 or high <= 0:
        return False
    return price / high <= _env_num(env, "LOW_DUMPED_MAX_OF_HIGH", LOW_DUMPED_MAX_OF_HIGH)


def low_postmortem_flags(coin: dict, env=None) -> tuple[list[str], list[str]]:
    """(hard junk reasons, soft flags) from the two Low-tier post-mortem gates. Empty for other tiers."""
    env = os.environ if env is None else env
    if (band_of(coin, env) or "low") != "low":
        return [], []
    hard, soft = [], []
    for key, fn, why in (("LOW_SELLERS_GATE", sellers_in_control, REASON_SELLERS), ("LOW_DUMPED_GATE", already_dumped, REASON_DUMPED)):
        mode = low_gate_mode(key, env)
        if mode != "off" and fn(coin, env):
            (hard if mode == "gate" else soft).append(why)
    return hard, soft


def classify(coin: dict, rug: dict | None = None, jup: dict | None = None, vamp: dict | None = None) -> dict:
    """Return {junk, junk_reasons} for one coin. Does not mutate the coin. rug / jup / vamp default to what the row carries (rug_from / jup_from / vamp_from)."""
    reasons: list[str] = []
    liq = _num(coin.get("liq"))
    band = band_of(coin) or "low"
    floor = junk_min_liq(band=band)                                  # the floor follows the cap tier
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

    if safety_v2():
        jup = jup if isinstance(jup, dict) else jup_from(coin)
        vm = vamp if isinstance(vamp, dict) else vamp_from(coin)
        for why in safety_reasons(coin, rug, jup, vm, band):
            if why not in reasons:
                reasons.append(why)

    from . import smartwallets as _sw
    if _sw.is_dump(coin.get("smart")):             # no smart-wallet data is neutral, never junk
        reasons.append(REASON_SMART_SOLD)

    low_hard, low_soft = low_postmortem_flags(coin)
    for why in low_hard:
        if why not in reasons:
            reasons.append(why)

    strength = coin.get("narr_strength") or coin.get("strength")
    srcs = set(coin.get("sources") or [])
    # a fast-lane or X-search find is shown even before a story is written (the honest line still appears)
    if (strength in ("NONE", "No clear story") or coin.get("strength_label") == "No clear story") and not (srcs & {"fast", "x_search"}):
        reasons.append(REASON_NO_STORY)

    out = {"junk": bool(reasons), "junk_reasons": reasons}
    if low_soft:
        out["low_flags"] = low_soft                  # gates set to 'flag': recorded, not junk
    return out


def apply(coin: dict, rug: dict | None = None, jup: dict | None = None, vamp: dict | None = None) -> dict:
    """Set coin['junk'] and coin['junk_reasons']; return the same classify dict."""
    out = classify(coin, rug, jup, vamp)
    coin["junk"], coin["junk_reasons"] = out["junk"], out["junk_reasons"]
    if out.get("low_flags"):
        coin["low_flags"] = list(out["low_flags"])
    else:
        coin.pop("low_flags", None)
    return out


def stamp(coin: dict, rug: dict | None = None, jup: dict | None = None, vamp: dict | None = None) -> dict:
    """Apply flags and copy them onto coin['card'] (and coin['hidden']) so the UI can hide drop-in."""
    out = apply(coin, rug, jup, vamp)
    coin["hidden"] = out["junk"]
    card = coin.get("card")
    if isinstance(card, dict):
        card["junk"] = out["junk"]
        card["junk_reasons"] = list(out["junk_reasons"])
        card["hidden"] = out["junk"]
    return out


def is_junk(coin: dict, rug: dict | None = None, jup: dict | None = None, vamp: dict | None = None) -> bool:
    if "junk" in coin and rug is None and jup is None and vamp is None:
        return bool(coin["junk"])
    return classify(coin, rug, jup, vamp)["junk"]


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
