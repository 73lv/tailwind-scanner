"""Plain-language summaries built deterministically from real fields (no LLM, no external calls).
Every number in a sentence comes straight from the scan; missing data is said to be missing, never guessed."""
from __future__ import annotations

FLAG_TEXT = {
    "LOW_LIQ": "liquidity is under $10K", "THIN_LIQ": "liquidity is thin (under $25K)", "SELL_PRESSURE": "sellers dominate the last 15 minutes",
    "BOT_LIKE": "trading looks bot-driven (many txns per trader)", "DUMPING": "price fell 30%+ in the last hour",
    "OVEREXTENDED": "it has already made a huge move", "BRAND_NEW": "the pool is under 15 minutes old", "FDV>>LIQ": "FDV is over 150x liquidity",
    "FEW_TRADERS": "fewer than 15 traders in the last hour", "LOW_ACTIVITY": "under $5K traded in the last hour", "OLD_POOL": "the pool is over a week old",
    "HONEYPOT": "it is flagged as a possible honeypot", "MINT_AUTH": "mint authority is still enabled", "FREEZE_AUTH": "freeze authority is enabled",
    "HOLDER_CONC": "the top-10 non-LP holders own over 40%", "HOLDERS_TOP10>25%": "the top-10 non-LP holders own over 25%",
    "WHALE>10%": "one wallet holds over 10%", "DEV_HOLD>10%": "the developer holds over 10%", "LOW_GT_SCORE": "its GeckoTerminal trust score is low",
}
SEVERE = ["HONEYPOT", "MINT_AUTH", "FREEZE_AUTH", "DUMPING", "HOLDER_CONC", "WHALE>10%", "LOW_LIQ", "SELL_PRESSURE", "DEV_HOLD>10%"]
STAGE_TEXT = {
    "EARLY": "Early: young pool, accelerating, buyers in control. If paper-trading, wait for buyers to stay in control and liquidity to hold.",
    "BUILDING": "Building: momentum is healthy but not clearly accelerating. Watch whether 15-minute volume pushes above the 1-hour pace.",
    "EXTENDED": "Extended: it has already run hard. Chasing here has poor risk/reward.",
    "FADING": "Fading: momentum is dying. Better to wait than to try to catch it.",
    "REVIVAL": "Revival: an older token re-igniting. Check whether it is news or a single whale.",
    "MATURE": "Mature: an old pool trading flat. Not an early signal.",
}


def money(x):
    if x is None:
        return "unknown"
    for d, s in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(x) >= d:
            return f"${x/d:.1f}{s}"
    return f"${x:.0f}"


def age(h):
    return f"{h*60:.0f} minutes" if h < 1 else (f"{h:.1f} hours" if h < 48 else f"{h/24:.0f} days")


def explain_signal(s: dict) -> str:
    """s: symbol, score, stage, age_h, liq, vol_h1, chg_h1, flags, metrics{...}, enrich{...}, velocity{...}|None."""
    m, e, flags = s.get("metrics") or {}, s.get("enrich") or {}, s.get("flags") or []
    va, b15 = m.get("vol_accel_15m_vs_1h"), m.get("buy_ratio_15m")
    parts = [f"{s['symbol']} scores {s['score']:.0f}/100 ({s['stage'].lower()})."]
    mom = []
    if va is not None and (s.get("age_h") or 0) >= 0.25:     # pace ratio is meaningless for a pool under 15 min old
        mom.append(f"the last 15 minutes are trading at {va:.1f}x its 1-hour volume pace")
    if b15 is not None:
        mom.append(f"{b15*100:.0f}% of recent trades are buys")
    if s.get("chg_h1") is not None:
        mom.append(f"price is {s['chg_h1']:+.0f}% over 1 hour")
    if mom:
        parts.append(mom[0][0].upper() + "; ".join(mom)[1:] + ".")
    if s.get("cap_usd"):
        parts.append(f"Its {'FDV' if s.get('cap_kind') == 'FDV' else 'market cap'} is {money(s['cap_usd'])}" + (" (for pump.fun-style coins about the market cap)." if s.get("cap_kind") == "FDV" else "."))
    parts.append(f"It has {money(s.get('liq'))} of liquidity and {money(s.get('vol_h1'))} of volume in the last hour, and the pool is {age(s.get('age_h') or 0)} old.")
    v = s.get("velocity")
    if v and not v.get("new") and v.get("score_delta") is not None:
        parts.append(f"Its score is {v['score_delta']:+.0f} points versus 30 minutes ago.")
    if e.get("top10_pct_ex_lp") is not None:
        parts.append(f"The top-10 non-LP holders own {e['top10_pct_ex_lp']:.0f}%.")
    risks = sorted(flags, key=lambda f: SEVERE.index(f) if f in SEVERE else 99)
    if risks:
        parts.append("Risk: " + ", ".join(FLAG_TEXT.get(f, f) for f in risks[:3]) + ".")
    else:
        parts.append("No risk flags were raised, but memecoins can still go to zero.")
    parts.append(STAGE_TEXT.get(s["stage"], ""))
    return " ".join(p for p in parts if p)


def explain_narrative(n: dict) -> str:
    """n: narrative, score, members, vol_h1, vol_accel, early_share, top[(sym, score, stage)], velocity|None."""
    lead = ", ".join(f"{t[0]} ({t[1]:.0f})" for t in (n.get("top") or [])[:3])
    parts = [f"{n['narrative']} covers {n['members']} token{'s' if n['members'] != 1 else ''} with {money(n['vol_h1'])} of volume in the last hour."]
    acc = n.get("vol_accel") or 0
    pace = "accelerating" if acc >= 1.3 else ("holding its pace" if acc >= 0.8 else "slowing down")
    parts.append(f"Volume is {pace} ({acc:.1f}x the 1-hour pace), and {n.get('early_share', 0)*100:.0f}% of its tokens are still early or building.")
    v = n.get("velocity")
    if v:
        if v.get("new"):
            parts.append("It was not on the board 30 minutes ago.")
        elif v.get("score_delta") is not None:
            parts.append(f"Versus 30 minutes ago it is {v['label'].lower()} ({v['score_delta']:+.0f} pts, volume {v['vol_pct']:+.0f}%).")
    if lead:
        parts.append(f"Leaders: {lead}.")
    return " ".join(parts)


def signal_view(r: dict) -> dict:
    """Adapt a scanner row (scan.py) to the flat shape explain_signal expects."""
    return {"symbol": r["symbol"], "score": r["sig"]["score"], "stage": r["sig"]["stage"], "age_h": r["age_h"], "liq": r["liq"],
            "vol_h1": r["vol"]["h1"], "chg_h1": r["chg"]["h1"], "flags": r["sig"]["flags"], "metrics": r["sig"]["metrics"],
            "enrich": r.get("enrich") or {}, "velocity": r.get("velocity"), "cap_usd": r.get("cap_usd"), "cap_kind": r.get("cap_kind")}
