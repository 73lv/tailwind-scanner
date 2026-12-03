"""Signal scoring. Every sub-score is 0..1; final score 0..100 minus risk penalties.

Weights (sum 100):
  volume acceleration 25 | txn growth 15 | buy pressure 15 | participation 10
  liquidity quality 15   | age sweet-spot 10 | price trend 10
Run-rates are normalised to $/hour using the *effective* window (min(window, pool age)) so a
2-hour-old pool is not unfairly compared against a 24h window it has not lived through.
"""
from __future__ import annotations
import math

W = {"vol_accel": 25, "txn_growth": 15, "buy_pressure": 15, "participation": 10,
     "liquidity": 15, "age": 10, "trend": 10}
EPS = 1e-9


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def ratio_score(x):
    """x=0.5->0, 1->0.33, 2->0.67, >=4->1 (log scale)."""
    if x <= 0:
        return 0.0
    return clamp((math.log2(x) + 1) / 3)


def rates(series: dict, age_h: float):
    """$/hr (or txn/hr) run-rate for m15, h1, h6, h24 using effective window lengths."""
    def r(val, hours):
        return val / max(min(hours, age_h), 0.05)
    return {"m15": r(series["m15"], 0.25), "h1": r(series["h1"], 1), "h6": r(series["h6"], 6), "h24": r(series["h24"], 24)}


def accel(series: dict, age_h: float):
    r = rates(series, age_h)
    short = r["m15"] / max(r["h1"], EPS)
    mid = r["h1"] / max(r["h6"], EPS)
    long_ = r["h6"] / max(r["h24"], EPS) if age_h > 7 else mid
    return short, mid, long_


def score_pool(p: dict) -> dict:
    age = p["age_h"]
    txs = {w: p["buys"][w] + p["sells"][w] for w in p["buys"]}

    vs, vm, vl = accel(p["vol"], age)
    vol_accel = 0.5 * ratio_score(vs) + 0.3 * ratio_score(vm) + 0.2 * ratio_score(vl)
    ts, tm, tl = accel(txs, age)
    txn_growth = 0.5 * ratio_score(ts) + 0.3 * ratio_score(tm) + 0.2 * ratio_score(tl)

    def br(w):
        t = txs[w]
        return p["buys"][w] / t if t else 0.5
    buy15, buy1 = br("m15"), br("h1")
    buyers_vs_sellers = p["buyers"]["h1"] / max(p["buyers"]["h1"] + p["sellers"]["h1"], 1)
    buy_pressure = clamp((0.5 * buy15 + 0.3 * buy1 + 0.2 * buyers_vs_sellers - 0.45) / 0.22) if txs["m15"] >= 5 else 0.0

    tr1 = p["traders"]["h1"]
    txn_per_trader = txs["h1"] / max(tr1, 1)
    breadth = clamp(math.log10(max(tr1, 1)) / math.log10(1500))
    wash = clamp((txn_per_trader - 3) / 7)            # >10 txns per trader -> bot-like
    participation = breadth * (1 - 0.7 * wash)

    liq = p["liq"]
    liq_depth = clamp((math.log10(max(liq, 1)) - math.log10(5_000)) / (math.log10(150_000) - math.log10(5_000)))
    turn = p["vol"]["h24"] / max(liq, 1) if p["vol"]["h24"] else p["vol"]["h1"] * 24 / max(liq, 1)
    turn_ok = 1.0 if 0.3 <= turn <= 25 else (0.5 if turn < 0.3 or turn <= 60 else 0.2)
    liquidity = liq_depth * turn_ok

    if age < 0.25:
        age_s = 0.15
    elif age < 1:
        age_s = 0.6
    elif age <= 36:
        age_s = 1.0
    elif age <= 24 * 7:
        age_s = 1.0 - 0.7 * (age - 36) / (24 * 7 - 36)
    else:
        age_s = 0.15

    c1, c6, c24 = p["chg"]["h1"], p["chg"]["h6"], p["chg"]["h24"]
    if c1 <= -20:
        trend = 0.0
    elif c1 < 0:
        trend = 0.25
    elif c1 <= 120:
        trend = 0.5 + 0.5 * clamp(c1 / 40)           # up-and-to-the-right but not vertical
    else:
        trend = max(0.3, 1 - (c1 - 120) / 400)
    if c6 > 600 or c24 > 1500:                      # already a vertical move
        trend *= 0.5

    sub = {"vol_accel": vol_accel, "txn_growth": txn_growth, "buy_pressure": buy_pressure,
           "participation": participation, "liquidity": liquidity, "age": age_s, "trend": trend}
    base = sum(W[k] * v for k, v in sub.items())

    flags, pen = [], 0.0
    if liq < 10_000:
        flags.append("LOW_LIQ"); pen += 15
    elif liq < 25_000:
        flags.append("THIN_LIQ"); pen += 6
    if txs["m15"] >= 20 and buy15 < 0.4:
        flags.append("SELL_PRESSURE"); pen += 10
    if txn_per_trader > 10 and tr1 >= 10:
        flags.append("BOT_LIKE"); pen += 8
    if c1 <= -30:
        flags.append("DUMPING"); pen += 12
    if c24 > 1000 or c6 > 500:
        flags.append("OVEREXTENDED"); pen += 8
    if age < 0.25:
        flags.append("BRAND_NEW"); pen += 5
    if p["fdv"] and liq and p["fdv"] / liq > 150:
        flags.append("FDV>>LIQ"); pen += 5
    if tr1 < 15 and txs["h1"] > 0:
        flags.append("FEW_TRADERS"); pen += 6
    if p["vol"]["h1"] < 5_000:
        flags.append("LOW_ACTIVITY"); pen += 12
    revival = age > 24 * 7 and vs >= 1.5 and p["vol"]["h1"] >= 20_000 and buy15 >= 0.5
    if age > 24 * 7 and not revival:
        flags.append("OLD_POOL"); pen += 12

    score = clamp((base - pen) / 100) * 100

    # lifecycle stage ("before they peak")
    if "DUMPING" in flags or (vs < 0.6 and c1 < 0):
        stage = "FADING"
    elif revival:
        stage = "REVIVAL"
    elif "OLD_POOL" in flags:
        stage = "MATURE"
    elif c24 > 400 or c6 > 250 or "OVEREXTENDED" in flags:
        stage = "EXTENDED"
    elif vs >= 1.2 and buy15 >= 0.5 and age <= 72 and "LOW_ACTIVITY" not in flags:
        stage = "EARLY"
    else:
        stage = "BUILDING"
    return {"score": round(score, 1), "stage": stage, "flags": flags,
            "sub": {k: round(v, 2) for k, v in sub.items()},
            "metrics": {"vol_accel_15m_vs_1h": round(vs, 2), "vol_accel_1h_vs_6h": round(vm, 2),
                        "txn_accel_15m_vs_1h": round(ts, 2), "buy_ratio_15m": round(buy15, 2),
                        "buy_ratio_1h": round(buy1, 2), "txn_per_trader_1h": round(txn_per_trader, 1),
                        "vol_to_liq_24h": round(turn, 2)}}
