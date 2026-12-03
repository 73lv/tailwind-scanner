"""Plain-English layer for the UI and alerts: friendly labels, a one-line coin story (max ~120 chars) and the short detail sections
(The story / Why it could run / Risks / When to get out / Sources). Pure functions over data the scanner already has; the JSON/API
fields keep their internal codes, this adds readable fields next to them. No LLM, nothing invented."""
from __future__ import annotations
import re
from .explain import money, age

CONV = {"HIGH": "Strong", "MEDIUM": "Watch", "LOW": "Weak", "AVOID": "Avoid"}
CONV_ICON = {"HIGH": "🟢", "MEDIUM": "🟡", "LOW": "⚪", "AVOID": "🔴"}
STAGE = {"EARLY": "Just starting", "BUILDING": "Gaining momentum", "EXTENDED": "Already pumped", "FADING": "Losing steam",
         "MATURE": "Settled", "REVIVAL": "Waking up again"}
CONF = {"CONFIRMED": "✅ Confirmed", "PARTIAL": "◐ Partial", "UNCONFIRMED": "— Unconfirmed", "UNKNOWN": "— Not checked"}
CONF_SHORT = {"CONFIRMED": "✅ Confirmed", "PARTIAL": "◐ Partial", "UNCONFIRMED": "— Unconfirmed", "UNKNOWN": "— Unconfirmed"}
THEME_ARROW = {"RISING": "↑", "COOLING": "↓", "STEADY": "→", "NEW": "↑"}
FLAG_PLAIN = {
    "LOW_LIQ": "Very little money backs this coin (under $10K), so prices can swing wildly.",
    "THIN_LIQ": "Not much money backs this coin (under $25K), so it is hard to sell without moving the price.",
    "SELL_PRESSURE": "More people are selling than buying right now.",
    "BOT_LIKE": "Trading looks automated (bots), not real people.",
    "DUMPING": "The price fell 30%+ in the last hour.",
    "OVEREXTENDED": "It has already made a huge move, so late buyers carry the most risk.",
    "BRAND_NEW": "The coin is under 15 minutes old.",
    "FDV>>LIQ": "The coin's total value is far bigger than the money backing it.",
    "FEW_TRADERS": "Very few people are trading it.",
    "LOW_ACTIVITY": "Very little trading in the last hour.",
    "OLD_POOL": "This coin is over a week old, so it is not an early find.",
    "HONEYPOT": "Possible honeypot: you may not be able to sell.",
    "MINT_AUTH": "The creator can still print more coins.",
    "FREEZE_AUTH": "The creator can still freeze wallets.",
    "HOLDER_CONC": "A few wallets own over 40% of the coin.",
    "HOLDERS_TOP10>25%": "The top 10 wallets own over 25% of the coin.",
    "WHALE>10%": "One wallet owns over 10% of the coin.",
    "DEV_HOLD>10%": "The developer owns over 10% of the coin.",
    "LOW_GT_SCORE": "GeckoTerminal gives this coin a low trust score.",
}
_WORDS = {**{k: v for k, v in STAGE.items()}, "HIGH conviction": "Strong", "MEDIUM conviction": "Watch", "LOW conviction": "Weak"}


def plain_text(s: str | None) -> str:
    """Replace internal codes in a sentence (stage names, conviction names) with the plain words."""
    if not s:
        return s or ""
    for k, v in STAGE.items():
        s = re.sub(rf"\b{k}\b", v.lower() if not s.startswith(k) else v, s)
    for k, v in (("HIGH", "Strong"), ("MEDIUM", "Watch"), ("LOW", "Weak")):
        s = re.sub(rf"\b{k}\b(?= conviction)", v, s)
    return s


def _cut(t: str, n: int) -> str:
    t = re.sub(r"\s+", " ", t or "").strip()
    return t if len(t) <= n else t[:n - 1].rsplit(" ", 1)[0].rstrip(" ,;:-.") + "…"


def story_line(n: dict, t: dict) -> str:
    """One plain sentence, max ~120 chars: what the coin is + the one thing that is happening now."""
    what = n.get("what") or {}
    conf = n.get("confirmation") or {}
    news = next((s for s in conf.get("sources") or [] if s["kind"] == "news"), None)
    if what.get("source") == "coingecko" and what.get("description"):
        who = _cut(re.split(r"(?<=[.!?])\s", re.sub(r"\s+", " ", what["description"]).strip())[0], 70)
    elif what.get("concept"):
        who = f"{what['concept']['phrase'][0].upper()}{what['concept']['phrase'][1:]} coin (guessed from the name)"
    else:
        who = "No project description yet"
    chg, ah = t.get("chg_h1"), t.get("age_h")
    if news:
        now = f"in the news: “{_cut(news['title'], 42)}” ({_cut(news['source'] or '', 16)})"
    elif chg is not None and abs(chg) >= 10:
        now = f"{'up' if chg > 0 else 'down'} {abs(chg):.0f}% in the last hour"
    elif ah is not None and ah < 48:
        now = f"launched {age(ah)} ago"
    else:
        now = "trading steadily"
    who = who.rstrip(".!?")
    return _cut(f"{who} · {now}", 120)


def plain_view(nv: dict, th: dict, t: dict) -> dict:
    """Short sections for the detail panel. nv = coin narrative, th = thesis, t = flat token view (price, liq, metrics, flags, enrich...)."""
    m, e, flags = t.get("metrics") or {}, t.get("enrich") or {}, t.get("flags") or []
    conf = nv.get("confirmation") or {}
    st = conf.get("status") or "UNKNOWN"
    liq, ah, chg = t.get("liq"), t.get("age_h"), t.get("chg_h1")
    hg = nv.get("holders") or {}
    what = nv.get("what") or {}

    story = []
    if what.get("source") == "coingecko":
        story.append(re.sub(r"\s*\(per CoinGecko token info\)$", "", what["text"]) + " (from CoinGecko)")
    else:
        story.append("No project description on CoinGecko.")
        if what.get("concept"):
            story.append(f"The name hints at {what['concept']['phrase']}. This is a guess from the name only.")
    if what.get("ticker_note"):
        story.append(what["ticker_note"].replace(" (inferred from the name)", " (a guess)"))
    bits = []
    if ah is not None and ah < 48:
        bits.append(f"Launched {age(ah)} ago.")
    if chg is not None:
        bits.append(f"Price {'up' if chg >= 0 else 'down'} {abs(chg):.0f}% in the last hour.")
    arc = nv.get("arc") or {}
    if arc.get("first_seen") and arc.get("price_change_pct") is not None:
        bits.append(f"Since we first saw it: {arc['price_change_pct']:+.0f}%.")
    story += bits
    news = [s for s in conf.get("sources") or [] if s["kind"] == "news"]
    if news:
        story.append(f"In the news: “{_cut(news[0]['title'], 100)}” ({news[0]['source']}{', ' + news[0]['ago'] if news[0].get('ago') else ''}).")

    why = []
    b15 = m.get("buy_ratio_15m")
    if b15 is not None and b15 >= 0.55:
        why.append(f"Buyers are in control: {b15 * 100:.0f}% of recent trades are buys.")
    acc = m.get("vol_accel_15m_vs_1h")
    if acc is not None and acc >= 1.2 and (ah or 1) >= 0.25:
        why.append("Trading is speeding up: the last 15 minutes are busier than the last hour.")
    if t.get("vol_h1") and t["vol_h1"] >= 50_000:
        why.append(f"{money(t['vol_h1'])} was traded in the last hour.")
    if hg.get("span_min", 0) >= 20 and hg.get("delta_first", 0) > 0:
        why.append(f"More people are holding it: +{hg['delta_first']:,} holders since we first saw it.")
    first = (arc.get("first_seen") or {})
    if first.get("liq") and liq and liq / first["liq"] >= 1.2:
        why.append(f"More money is backing it: liquidity grew {(liq / first['liq'] - 1) * 100:.0f}%.")
    tc = nv.get("theme") or {}
    if tc.get("label") == "RISING" and tc.get("theme"):
        why.append(f"Its theme ({tc['theme']}) is heating up.")
    if st == "CONFIRMED":
        why.append(f"Outside sources back the story ({len(conf.get('providers', []))} of them).")
    elif st == "PARTIAL":
        why.append("One outside source backs the story.")
    if (e.get("gt_score") or 0) >= 60:
        why.append(f"GeckoTerminal trust score is {e['gt_score']:.0f}/100.")
    if str(e.get("mint_authority")).lower() in ("no", "false") and str(e.get("freeze_authority")).lower() in ("no", "false"):
        why.append("The creator cannot print more coins or freeze your wallet.")
    if not why:
        why.append("Nothing strong yet. It is on the board, but no single signal stands out.")

    risks = []
    for f in flags:
        if f in FLAG_PLAIN and f not in ("OVEREXTENDED",):
            risks.append(FLAG_PLAIN[f])
    if t.get("stage") == "EXTENDED" or "OVEREXTENDED" in flags:
        risks.append(f"Already pumped{f' (+{chg:.0f}% in an hour)' if chg else ''}. Late buyers carry the most risk.")
    if t.get("stage") == "FADING":
        risks.append("Losing steam: the move seems to be fading.")
    if st in ("UNCONFIRMED", "UNKNOWN"):
        risks.append("No news or social mentions found. The story is only on-chain.")
    t10 = e.get("top10_pct_ex_lp")
    if t10 is None:
        risks.append("We cannot see yet how concentrated the holders are.")
    if any(a["kind"] == "copycats" for a in nv.get("attention") or []):
        risks.append("Other coins use the same ticker. Check the address before buying.")
    if "project description" in (nv.get("missing") or []) and not any("socials" in x for x in nv.get("missing") or []):
        pass
    if any("No website or socials" in a["text"] for a in nv.get("attention") or []):
        risks.append("No website or socials listed.")
    if ah is not None and ah < 1:
        risks.append("Under an hour old, so there is very little history.")
    risks.append("Coins like this can go to zero.")
    seen, rk = set(), []
    for r in risks:
        if r not in seen:
            seen.add(r)
            rk.append(r)
    exit_ = []
    if liq:
        exit_.append(f"Liquidity falls below {money(liq * 0.6)} (60% of today's {money(liq)}), or is pulled.")
    exit_ += ["The price drops 30% or more in an hour.", "Buyers fall under 45% of trades and stay there.", "The coin turns Weak (score under 40)."]

    srcs = []
    for s in conf.get("sources") or []:
        srcs.append({"label": s["label"], "title": s["title"], "url": s["url"], "source": s["source"], "ago": s.get("ago"), "paid": s.get("paid", False), "kind": s["kind"]})
    ctx = [{"label": s["label"], "title": s["title"], "url": s["url"], "source": s["source"], "ago": s.get("ago"), "kind": s["kind"]} for s in conf.get("context") or []]
    tried = [x.replace("_", " ") for x in conf.get("answered") or []]
    return {"story": story[:5], "why": why[:5], "risks": rk[:5], "exit": exit_, "sources": srcs, "context": ctx,
            "sources_note": ("No outside sources found yet." if not srcs else f"{len(srcs)} found.") + (f" Checked: {', '.join(tried)}." if tried else " Not checked yet."),
            "unavailable": conf.get("failed") or {}}


def hot_now(score: float, stage: str, conviction: str) -> bool:
    return score >= 50 and stage in ("EARLY", "BUILDING") and conviction != "AVOID"


def rank_score(score: float, stage: str, conviction: str, status: str) -> float:
    """Best-first ordering: the score, plus a bonus for outside confirmation, minus a penalty for already-pumped / fading, Avoid last."""
    r = score + {"CONFIRMED": 8, "PARTIAL": 4}.get(status, 0) - {"EXTENDED": 10, "FADING": 15}.get(stage, 0)
    return round(r - (100 if conviction == "AVOID" else 0), 1)


def card_fields(s: dict, nv: dict, th_conv: str) -> dict:
    status = (nv.get("confirmation") or {}).get("status") or "UNKNOWN"
    return {"conviction": CONV.get(th_conv, th_conv), "conviction_code": th_conv, "confirm": CONF_SHORT.get(status, status), "confirm_code": status,
            "stage": STAGE.get(s["stage"], s["stage"]), "line": story_line(nv, s),
            "rank": rank_score(s["score"], s["stage"], th_conv, status), "hot": hot_now(s["score"], s["stage"], th_conv),
            "new": (s.get("age_h") is not None and s["age_h"] < 6), "theme": s.get("theme")}


def headline(signals: list[dict], narratives: list[dict]) -> dict:
    """The one sentence under the logo: which theme is heating up and how many coins are worth a look."""
    hot = [s for s in signals if s.get("card", {}).get("hot")]
    rising = [n for n in narratives if (n.get("velocity") or {}).get("label") == "RISING" and not (n.get("velocity") or {}).get("new")]
    rising.sort(key=lambda n: -(n["velocity"].get("score_delta") or 0))
    if rising:
        th = rising[0]["narrative"]
        k = len(hot)
        txt = f"{th} is heating up · " + (f"{k} coin{'s' if k != 1 else ''} to watch" if k else "no coin is ready yet")
        return {"text": txt, "theme": th, "coins": k}
    if hot:
        return {"text": f"No theme is clearly heating up · {len(hot)} coin{'s' if len(hot) != 1 else ''} to watch", "theme": None, "coins": len(hot)}
    return {"text": "Quiet market · nothing stands out right now", "theme": None, "coins": 0}
