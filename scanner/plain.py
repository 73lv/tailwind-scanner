"""Plain-English layer for the UI and alerts: friendly labels, a one-line coin story (max ~120 chars) and the short detail sections
(The story / Why it could run / Risks / When to get out / Sources). Pure functions over data the scanner already has; the JSON/API
fields keep their internal codes, this adds readable fields next to them. No LLM, nothing invented."""
from __future__ import annotations
import re
from .explain import money, age
from . import mcap as mc
from . import hints
from . import lore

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
    """One plain sentence, max ~120 chars: what the coin is + the one thing that is happening now. Uses the CoinGecko description, else the
    Narrative watch story (if a hint matched), else a sketch from real data (name meaning, theme, holders, buyer flow, copycats, launch age)."""
    what = n.get("what") or {}
    conf = n.get("confirmation") or {}
    hint = t.get("hint") or {}
    news = next((s for s in conf.get("sources") or [] if s["kind"] == "news"), None)
    hg, att = n.get("holders") or {}, n.get("attention") or []
    chg, ah = t.get("chg_h1"), t.get("age_h")
    m = t.get("metrics") or {}
    if what.get("source") == "coingecko" and what.get("description"):
        who = _cut(re.split(r"(?<=[.!?])\s", re.sub(r"\s+", " ", what["description"]).strip())[0], 70)
    elif what.get("source") == "hint":
        who = _cut(what["hint"]["story"], 70)
    elif what.get("concept"):
        who = f"{what['concept']['phrase'][0].upper()}{what['concept']['phrase'][1:]} coin (guessed from the name)"
    elif (n.get("theme") or {}).get("theme") and not re.match(r"other|unthemed", (n["theme"]["theme"] or ""), re.I):
        who = f"{n['theme']['theme']} coin, no description yet"
    else:
        who = "New coin, no description yet"
    if hint.get("level") == "strong" and hint.get("risk") and not hint.get("faded"):
        now = f"Narrative watch: {hint['label'].lower()}" + (f": {_cut(hint['reason_short'], 48)}" if hint.get("reason_short") and hint["type"] == "SKIPPED" else "")
    elif hint.get("confirms"):
        now = f"Narrative watch {hint['label'].lower()}" + (f" {hint['age_h']:.0f}h ago" if hint.get("age_h") is not None and hint["age_h"] >= 1 else "")
    elif news:
        now = f"in the news: “{_cut(news['title'], 42)}” ({_cut(news['source'] or '', 16)})"
    else:
        bits = []
        if chg is not None and abs(chg) >= 10:
            bits.append(f"{'up' if chg > 0 else 'down'} {abs(chg):.0f}% in the last hour")
        if hg.get("now"):
            bits.append(f"{hg['now']:,} holders" + (f" ({hg['delta_first']:+,})" if hg.get("span_min", 0) >= 20 and hg.get("delta_first") else ""))
        b15 = m.get("buy_ratio_15m")
        if b15 is not None and (b15 >= 0.62 or b15 <= 0.4):
            bits.append(f"{b15 * 100:.0f}% buyers")
        if any(a["kind"] == "copycats" for a in att):
            bits.append("has copycats")
        if ah is not None and ah < 48 and len(bits) < 3:
            bits.append(f"launched {age(ah)} ago")
        now = ", ".join(bits[:3]) or "trading steadily"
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

    hint = t.get("hint") or {}
    story = []
    if what.get("source") == "hint":
        story.append(_cut(what["text"], 200))
        story.append("No project description on CoinGecko.")
    elif what.get("source") == "coingecko":
        story.append(re.sub(r"\s*\(per CoinGecko token info\)$", "", what["text"]) + " (from CoinGecko)")
    else:
        story.append("No project description on CoinGecko.")
        if what.get("concept"):
            story.append(f"The name hints at {what['concept']['phrase']}. This is a guess from the name only.")
    if what.get("ticker_note"):
        story.append(what["ticker_note"].replace(" (inferred from the name)", " (a guess)"))
    if hint.get("level") == "strong" and hint.get("story") and what.get("source") != "hint":
        story.append(f"Narrative watch ({hint['label'].lower()}): {_cut(hint['story'], 170)}")
    if hint.get("level") == "weak" and hint.get("story"):
        story.append(hint["story"] + ".")
    elif hint.get("gist"):
        story.append(f"Narrative watch notes: {hint['gist']}.")
    if what.get("source") in ("none", "inferred") and not hint:
        nm = nv.get("name") or t.get("name") or ""
        if nm and nm.lower() != (t.get("symbol") or "").lower():
            story.append(f"Ticker {t.get('symbol')} stands for “{nm}”.")
        th_ = (nv.get("theme") or {}).get("theme")
        if th_ and not re.match(r"other|unthemed", th_, re.I):
            story.append(f"By its name it belongs to the {th_} theme.")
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
    if hint.get("confirms") and hint.get("story"):
        why.append(f"Narrative watch ({hint['label'].lower()}" + (f", {hint['age_h']:.0f}h ago" if hint.get("age_h") is not None and hint["age_h"] >= 1 else "") + f"): {_cut(hint['story'], 130)}")
    if hint.get("metas"):
        why.append(f"It matches an active meta: {_cut(hint['metas'][0], 80)}.")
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
    cs, cap, ck = t.get("cap_status"), t.get("cap_usd"), t.get("cap_kind")
    if cs == "early":
        why.insert(0, f"Early: {mc.label(ck)} is only {mc.fmt(cap)}, under the {mc.fmt(mc.caps()[1])} sweet spot.")
    if (e.get("gt_score") or 0) >= 60:
        why.append(f"GeckoTerminal trust score is {e['gt_score']:.0f}/100.")
    if str(e.get("mint_authority")).lower() in ("no", "false") and str(e.get("freeze_authority")).lower() in ("no", "false"):
        why.append("The creator cannot print more coins or freeze your wallet.")
    if not why:
        why.append("Nothing strong yet. It is on the board, but no single signal stands out.")

    risks = []
    if hint.get("level") == "strong" and hint.get("risk_text"):
        risks.append(_cut(hint["risk_text"], 170))
    for f in flags:
        if f in FLAG_PLAIN and f not in ("OVEREXTENDED",):
            risks.append(FLAG_PLAIN[f])
    if t.get("stage") == "EXTENDED" or "OVEREXTENDED" in flags:
        risks.append(f"Already pumped{f' ({chg:+.0f}% in the last hour)' if chg else ''}. Late buyers carry the most risk.")
    if t.get("stage") == "FADING":
        risks.append("Losing steam: the move seems to be fading.")
    if cs == "above":
        risks.insert(0, f"Not early any more: {mc.label(ck)} {mc.fmt(cap)} is a {mc.tier_label(mc.tier(cap)).lower()}, above the {mc.fmt(mc.caps()[0])} early range.")
    elif cs == "unknown":
        risks.insert(0, "Market cap is unknown, so we cannot tell how early this is.")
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
    return {"story": story[:5], "why": why[:5], "risks": rk[:5], "hint": hint_card(hint), "exit": exit_, "sources": srcs, "context": ctx,
            "sources_note": ("No outside sources found yet." if not srcs else f"{len(srcs)} found.") + (f" Checked: {', '.join(tried)}." if tried else " Not checked yet."),
            "unavailable": conf.get("failed") or {}}


def hint_card(h: dict | None) -> dict | None:
    """Small, UI-ready summary of a narrative hint (or None)."""
    if not h:
        return None
    return {"level": h["level"], "type": h["type"], "label": h["label"], "risk": bool(h.get("risk")), "confirms": bool(h.get("confirms")), "faded": bool(h.get("faded")),
            "text": _cut((h.get("risk_text") if h.get("risk") else h.get("story")) or "", 150), "story": _cut(h.get("story") or "", 200), "age_h": h.get("age_h"),
            "mc": h.get("mc"), "urls": h.get("urls") or [], "metas": (h.get("metas") or [])[:3], "reason": h.get("reason"), "gist": h.get("gist"),
            "history": h.get("history") or []}


def hot_now(score: float, stage: str, conviction: str, strength: str | None = None) -> bool:
    return score >= 50 and stage in ("EARLY", "BUILDING") and conviction != "AVOID" and strength != "NONE"      # no story, no 'to watch' 


def rank_score(score: float, stage: str, conviction: str, status: str, cap_status: str | None = None, hint_boost: float = 0.0,
               strength: str | None = None) -> float:
    """Best-first ordering: the score, plus a bonus for outside confirmation and for Early market cap (under EARLY_MCAP_USD), minus a penalty for
    already-pumped / fading, Avoid last. Coins above the cap (shown only on request) sort after every pick."""
    r = score + {"CONFIRMED": 8, "PARTIAL": 4}.get(status, 0) - {"EXTENDED": 10, "FADING": 15}.get(stage, 0) + mc.boost(cap_status or "") + hint_boost
    r += lore.RANK_BOOST.get(strength or "", 0.0)                 # the story is the edge: Strong +25 ... No clear story -30
    return round(r - (100 if conviction == "AVOID" else 0) - (200 if cap_status == "unknown" else 0), 1)


def card_fields(s: dict, nv: dict, th_conv: str) -> dict:
    status = (nv.get("confirmation") or {}).get("status") or "UNKNOWN"
    cs = s.get("cap_status") or mc.status(s.get("cap_usd")) if "cap_usd" in s else None
    return {"conviction": CONV.get(th_conv, th_conv), "conviction_code": th_conv, "confirm": CONF_SHORT.get(status, status), "confirm_code": status,
            "stage": STAGE.get(s["stage"], s["stage"]), "line": story_line(nv, s),
            "rank": rank_score(s["score"], s["stage"], th_conv, status, cs, hints.rank_boost(s.get("hint")) if s.get("hint") else 0.0, s.get("narr_strength")),
            "hot": hot_now(s["score"], s["stage"], th_conv, s.get("narr_strength")),
            "strength": s.get("narr_strength"), "strength_label": lore.LABEL.get(s.get("narr_strength") or ""), "lore": s.get("lore_view"),
            "new": (s.get("age_h") is not None and s["age_h"] < 6), "theme": s.get("theme"),
            "cap": mc.fmt(s.get("cap_usd")), "cap_label": mc.label(s.get("cap_kind")) if s.get("cap_kind") else "MCap", "cap_status": cs,
            "early": cs == "early", "tier": mc.tier(s.get("cap_usd")) if "cap_usd" in s else None, "tier_label": mc.tier_label(mc.tier(s.get("cap_usd"))) if s.get("cap_usd") else "", "hint": hint_card(s.get("hint"))}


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


def age_badge(age_h) -> str:
    """Compact age for headers: '⏱ 3m', '⏱ 38h', '⏱ 55d' ('' when unknown)."""
    if age_h is None:
        return ""
    return "⏱ " + (f"{max(1, round(age_h * 60))}m" if age_h < 1 else f"{round(age_h)}h" if age_h < 48 else f"{round(age_h / 24)}d")
