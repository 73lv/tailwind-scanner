"""The COIN NARRATIVE: the story of one specific coin (what it is, why now, who is paying attention, how it got here),
with its theme demoted to a small tag. Built deterministically from real fields only: CoinGecko token info (description, website,
socials, categories), the scan row, the stored scan snapshots of this token (story arc, holder growth) and the off-chain
confirmation layer (scanner/confirm.py). No LLM. Nothing is invented: a concept is inferred from a name only when the name
literally contains a known word, and every such sentence says it is an inference. Missing data is said to be missing."""
from __future__ import annotations
import re
from datetime import datetime, timezone, timedelta
from .explain import money, age
from .confirm import PROVIDER_LABEL

LAGOS = timezone(timedelta(hours=1))
DISCLAIMER = "Not financial advice. Paper trade first. A narrative is a summary of public data, not a prediction."

# Words that LITERALLY name something. (phrase to show, is it a real-world named thing worth a news search)
CONCEPTS = {
    "santa": ("Santa Claus / a Christmas character", False), "claus": ("Santa Claus / a Christmas character", False),
    "xmas": ("Christmas", False), "christmas": ("Christmas", False), "grinch": ("the Grinch (Christmas character)", False),
    "elf": ("a Christmas elf", False), "reindeer": ("Christmas reindeer", False), "snowman": ("a snowman (winter / Christmas)", False),
    "halloween": ("Halloween", False), "pumpkin": ("a pumpkin (Halloween / autumn)", False), "easter": ("Easter", False),
    "valentine": ("Valentine's Day", False), "cupid": ("Cupid (Valentine's Day)", False), "thanksgiving": ("Thanksgiving", False),
    "doge": ("the Doge / Shiba Inu meme", False), "shiba": ("the Shiba Inu dog breed / Shiba meme", False), "inu": ("a Shiba Inu / dog-meme style name", False),
    "pepe": ("Pepe the Frog", False), "frog": ("a frog", False), "cat": ("a cat", False), "kitty": ("a cat", False), "dog": ("a dog", False),
    "bonk": ("the BONK dog meme", False), "wif": ("the 'dogwifhat' style dog meme", False), "hippo": ("a hippo (Moo Deng style animal meme)", False),
    "hamster": ("a hamster", False), "capybara": ("a capybara", False), "penguin": ("a penguin", False), "duck": ("a duck", False),
    "trump": ("Donald Trump", True), "maga": ("the MAGA political movement", True), "biden": ("Joe Biden", True), "melania": ("Melania Trump", True),
    "elon": ("Elon Musk", True), "musk": ("Elon Musk", True), "kanye": ("Kanye West", True), "messi": ("Lionel Messi", True), "ronaldo": ("Cristiano Ronaldo", True),
    "mrbeast": ("MrBeast", True), "drake": ("Drake", True), "taylor": ("Taylor Swift (if 'Swift')", False), "kamala": ("Kamala Harris", True),
    "anthropic": ("Anthropic (AI company)", True), "openai": ("OpenAI", True), "deepseek": ("DeepSeek (AI company)", True), "grok": ("Grok (xAI chatbot)", True),
    "claude": ("Claude (Anthropic's AI assistant)", True), "gpt": ("GPT language models", True), "nvidia": ("Nvidia", True), "tesla": ("Tesla", True),
    "buffett": ("Warren Buffett", True), "buffet": ("Warren Buffett (or a food buffet)", False), "pokemon": ("Pokémon", True), "mario": ("Mario (Nintendo)", True),
    "gta": ("Grand Theft Auto", True), "minecraft": ("Minecraft", True), "roblox": ("Roblox", True), "wojak": ("the Wojak meme", False),
    "chad": ("the 'Chad' meme archetype", False), "troll": ("the troll-face meme", False), "npc": ("the NPC meme", False),
    "ai": ("artificial intelligence", False), "agent": ("AI agents", False), "moon": ("'to the moon' crypto slang", False),
    "gold": ("gold", False), "stonk": ("'stonks' meme / stock trading", False), "stonks": ("'stonks' meme / stock trading", False),
}


def concept_of(name, symbol, evidence=None) -> dict | None:
    """Clearly literal concept in the NAME (not ticker, not categories). -> {word, phrase, news, query} or None."""
    text = f"{name or ''}".lower()
    found = []
    for w in CONCEPTS:
        if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", text) or (len(w) >= 5 and re.search(rf"(?<![a-z0-9]){re.escape(w)}", text)):
            found.append(w)
    if not found:
        return None
    w = sorted(found, key=lambda x: (-len(x), x))[0]
    phrase, news = CONCEPTS[w]
    return {"word": w, "phrase": phrase, "news": news, "query": f'"{phrase.split(" (")[0].split(" / ")[0]}"' if news else None}


def _initials(name: str) -> str:
    return "".join(w[0] for w in re.findall(r"[A-Za-z0-9]+", name or "")).upper()


def _first_sentence(txt: str, limit: int, join_short: bool = True) -> str:
    """First sentence of a description (plus the second when the first is very short), cut at `limit` characters."""
    txt = re.sub(r"\s+", " ", txt or "").strip()
    sents = re.findall(r".+?(?:(?<!\b[A-Z])(?<!\b[A-Z]\.[A-Z])[.!?](?=\s|$)|$)", txt)
    s = sents[0].strip() if sents else txt
    if join_short and len(s) < 60 and len(sents) > 1:
        s = (s + " " + sents[1].strip()).strip()
    if len(s) > limit:
        s = s[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return s


def _ago(dt: datetime, now: datetime) -> str:
    s = (now - dt).total_seconds()
    return "just now" if s < 90 else f"{int(s // 60)}m ago" if s < 5400 else f"{s / 3600:.1f}h ago" if s < 172800 else f"{s / 86400:.1f}d ago"


def _dt(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except Exception:
        return None


def _stage_chain(stages: list[str]) -> str:
    if len(stages) <= 3:
        return " → ".join(stages)
    return f"{stages[0]} → … → {stages[-1]} ({len(stages) - 1} stage changes)"


def _cut(t: str, n: int) -> str:
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"


def _p(x):
    return "unknown" if x is None else (f"${x:.2e}" if x < 0.0001 else f"${x:.6f}".rstrip("0") if x < 1 else f"${x:,.2f}")


def holder_growth(snaps: list[dict], now_holders, now: datetime) -> dict | None:
    series = [(_dt(s["ts"]), s["holders"]) for s in snaps if s.get("holders") is not None and _dt(s["ts"])]
    if now_holders is not None and not any(abs((t - now).total_seconds()) < 60 for t, _ in series):
        series.append((now, now_holders))
    if now_holders is None or not series:
        return None
    first_t, first_h = series[0]
    span_min = (now - first_t).total_seconds() / 60
    old = [(t, h) for t, h in series if 25 <= (now - t).total_seconds() / 60 <= 90]
    d30 = (now_holders - old[-1][1], round((now - old[-1][0]).total_seconds() / 60)) if old else None
    return {"now": now_holders, "first": first_h, "first_ts": first_t.isoformat(), "span_min": round(span_min), "delta_first": now_holders - first_h,
            "delta_recent": d30[0] if d30 else None, "recent_min": d30[1] if d30 else None}


def build_story(t: dict, history: list[dict] | None = None, copycats: list[dict] | None = None, theme_ctx: dict | None = None,
                now: datetime | None = None) -> dict:
    """t: token, symbol, name, score, stage, age_h, liq, vol_h1, chg_h1, price, fdv, flags, metrics, enrich, theme, theme_evidence,
    cg_categories, sources, n_pools, confirmation, scan_id. history: stored snapshots oldest first (Store.token_history).
    copycats: other rows in the same scan with the same symbol [{token, symbol, liq, score}]. theme_ctx: {name, rank, of, label}."""
    now = now or datetime.now(timezone.utc)
    sym, name, ca = t["symbol"], (t.get("name") or t["symbol"]), t.get("token")
    e, m = t.get("enrich") or {}, t.get("metrics") or {}
    conf = t.get("confirmation") or {}
    hist = [s for s in (history or [])]
    cur = {"scan": t.get("scan_id"), "ts": now.isoformat(), "score": t["score"], "stage": t["stage"], "liq": t.get("liq"), "price": t.get("price"),
           "fdv": t.get("fdv"), "holders": e.get("holder_count")}
    if not hist or hist[-1].get("scan") != t.get("scan_id") or t.get("scan_id") is None:
        hist = hist + [cur]
    inferred, missing = [], []

    # ---- WHAT IT IS --------------------------------------------------------------------------------------------------
    desc = e.get("description") if e.get("_v", 1) >= 3 else None
    cw = concept_of(name, sym, t.get("theme_evidence"))
    prof_stale = bool(e) and e.get("_v", 1) < 3
    what = {"source": "none", "inferred": False, "description": None, "concept": None, "ticker_note": None}
    if desc:
        what.update(source="coingecko", description=desc, text=_first_sentence(desc, 220) + " (per CoinGecko token info)")
    else:
        what["text"] = "No project description on CoinGecko." if not prof_stale else "No project description available (profile data was stored before descriptions were collected)."
        missing.append("project description")
    if cw:
        note = f"The name contains “{cw['word']}”, which points to {cw['phrase']} (inferred from the name only; the project does not say so)."
        what["concept"] = {"word": cw["word"], "phrase": cw["phrase"], "inferred": True, "note": note}
        if not desc:
            what.update(source="inferred", inferred=True)
            what["text"] += " " + note
        inferred.append(note)
    hint = t.get("hint")
    hs = (hint or {}).get("story") if (hint or {}).get("type") != "META" or (hint or {}).get("level") == "weak" else None
    if hint and hs:
        ago = f", {hint['age_h']:.0f}h ago" if hint.get("age_h") is not None and hint["age_h"] >= 1 else ""
        what["hint"] = {"label": hint["label"], "story": hs, "level": hint["level"], "risk": hint.get("risk", False)}
        if not desc and hint["level"] == "strong":
            what.update(source="hint", inferred=False, text=f"{hs} (per Narrative watch{ago}; not from CoinGecko)")
            if "project description" in missing:
                missing.remove("project description")
        elif not desc:
            what["text"] += f" {hs}."
    ini = _initials(name)
    if len(sym) >= 2 and len(name.split()) >= 2 and sym.upper() == ini:
        what["ticker_note"] = f"The ticker {sym} matches the initials of “{name}” (inferred from the name)."
        inferred.append(what["ticker_note"])
    elif _initials(sym) == sym.upper() and name.lower().replace(" ", "") == sym.lower().replace(" ", "").replace("-", ""):
        pass

    # ---- ATTENTION ---------------------------------------------------------------------------------------------------
    socials = {"website": (e.get("websites") or [None])[0], "x": e.get("twitter"), "telegram": e.get("telegram"), "discord": e.get("discord_url")}
    if prof_stale or not e:
        soc_known = False
    else:
        soc_known = True
    present = [k for k, v in socials.items() if v]
    hg = holder_growth(hist, e.get("holder_count"), now)
    att = []
    if soc_known:
        if present:
            att.append({"kind": "socials", "text": "Project links on CoinGecko: " + ", ".join(present) + (f" (missing: {', '.join(k for k in socials if not socials[k])})" if len(present) < 4 else "")})
        else:
            att.append({"kind": "socials", "risk": True, "text": "No website or socials listed on CoinGecko (a risk: nothing to verify the project against)."})
            missing.append("website and socials")
        if e.get("twitter_malformed"):
            att.append({"kind": "socials", "risk": True, "text": "CoinGecko lists a malformed X handle."})
    elif e:
        missing.append("socials (stored before profile data was collected)")
    if hg:
        txt = f"{hg['now']:,} holders"
        if hg["span_min"] >= 20 and hg["delta_first"]:
            txt += f", {hg['delta_first']:+,} since first seen {hg['span_min']} min ago"
        if hg.get("delta_recent") is not None and hg["delta_recent"]:
            txt += f" ({hg['delta_recent']:+,} in the last {hg['recent_min']} min)"
        att.append({"kind": "holders", "text": txt + ". CoinGecko refreshes holder counts about hourly."})
    else:
        missing.append("holder count")
    if hint and hint.get("risk_text") and hint["level"] == "strong":
        att.insert(0, {"kind": "hint", "risk": True, "text": hint["risk_text"]})
    npl = t.get("n_pools")
    if npl and npl > 1:
        att.append({"kind": "pools", "text": f"{npl} pools for this token were on the board this scan (liquidity is spread across venues)."})
    elif npl == 1:
        att.append({"kind": "pools", "text": "1 pool seen this scan."})
    cc = [c for c in (copycats or []) if c.get("token") != ca]
    if cc:
        big = max(cc, key=lambda c: c.get("liq") or 0)
        rel = "more" if (big.get("liq") or 0) > (t.get("liq") or 0) else "less"
        att.append({"kind": "copycats", "risk": True, "text": f"{len(cc)} other mint{'s' if len(cc) > 1 else ''} also trade{'' if len(cc) > 1 else 's'} as {sym} (largest has {rel} liquidity: {money(big.get('liq'))}, mint …{big['token'][-4:]}). "
                                                              f"Copycats split attention and are a risk: verify the mint address before buying."})

    # ---- WHY NOW -----------------------------------------------------------------------------------------------------
    why = []
    if hint and hint.get("confirms") and hint.get("story"):
        ago = f", {hint['age_h']:.0f}h ago" if hint.get("age_h") is not None and hint["age_h"] >= 1 else ""
        why.append({"kind": "hint", "text": f"Narrative watch ({hint['label'].lower()}{ago}): {hint['story']}", "url": (hint.get("urls") or [None])[0]})
    elif hint and hint["level"] == "weak" and hint.get("story"):
        why.append({"kind": "hint", "text": hint["story"]})
    if hint and hint.get("metas") and hint["type"] != "META":
        why.append({"kind": "hint", "text": f"Matches an active meta: {hint['metas'][0][:90]}"})
    ah = t.get("age_h")
    if ah is not None and ah < 48:
        why.append({"kind": "launch", "text": f"Launched {age(ah)} ago" + (" (still inside its first hour)" if ah < 1 else "")})
    elif t["stage"] == "REVIVAL":
        why.append({"kind": "launch", "text": f"An older pool ({age(ah)}) that is re-igniting"})
    chg, vol = t.get("chg_h1"), t.get("vol_h1")
    if chg is not None and vol:
        acc = m.get("vol_accel_15m_vs_1h")
        why.append({"kind": "surge", "text": f"Price {chg:+.0f}% in the last hour on {money(vol)} of volume" + (f" ({acc:.1f}x its 1-hour pace over the last 15 minutes)" if acc is not None and (ah or 1) >= 0.25 else "")})
    b = m.get("buy_ratio_15m")
    if b is not None:
        why.append({"kind": "flow", "text": f"{b * 100:.0f}% of trades in the last 15 minutes are buys"})
    if hg and hg["span_min"] >= 20 and hg["delta_first"] > 0:
        why.append({"kind": "holders", "text": f"Holders grew by {hg['delta_first']:,} since first seen ({hg['first']:,} → {hg['now']:,})"})
    first = hist[0]
    if len(hist) > 1 and first.get("liq") and t.get("liq") and abs(t["liq"] / first["liq"] - 1) >= 0.10:
        why.append({"kind": "liquidity", "text": f"Liquidity went from {money(first['liq'])} to {money(t['liq'])} ({(t['liq'] / first['liq'] - 1) * 100:+.0f}%) since first seen"})
    elif t.get("liq"):
        why.append({"kind": "liquidity", "text": f"Liquidity {money(t['liq'])}"})
    on = conf.get("onchain") or {}
    if on.get("trending"):
        why.append({"kind": "trending", "text": f"On CoinGecko's onchain trending pools list ({', '.join(on['trending'])} windows)"})
    elif on.get("new_pool"):
        why.append({"kind": "trending", "text": "On CoinGecko's new-pools list"})
    if on.get("categories"):
        why.append({"kind": "trending", "text": f"Pulled in through the CoinGecko onchain category {', '.join(on['categories'][:2])}"})
    tc = theme_ctx
    if tc and (tc.get("label") == "RISING" or (tc.get("rank") or 99) <= 3 and tc.get("label") != "COOLING"):
        why.append({"kind": "theme", "text": f"Riding a hot theme: {tc['name']} is #{tc['rank']} of {tc['of']}" + (f" and {tc['label']}" if tc.get("label") else "")})
    for s in conf.get("sources", []):
        if s["kind"] == "news":
            why.append({"kind": "news", "text": f"Riding news: “{s['title']}” ({s['source']}{', ' + s['ago'] if s.get('ago') else ''})", "url": s.get("url")})

    # ---- STORY ARC ---------------------------------------------------------------------------------------------------
    arc = {"scans": len(hist), "first_seen": None, "now": {"price": t.get("price"), "liq": t.get("liq"), "fdv": t.get("fdv"), "stage": t["stage"], "score": t["score"]},
           "stages": [], "peak_score": max([s["score"] for s in hist if s.get("score") is not None] + [t["score"]]), "text": ""}
    stages = []
    for s in hist:
        if s.get("stage") and (not stages or stages[-1] != s["stage"]):
            stages.append(s["stage"])
    arc["stages"] = stages
    if len(hist) > 1:
        ft = _dt(first["ts"])
        arc["first_seen"] = {"scan": first.get("scan"), "ts": first["ts"], "price": first.get("price"), "liq": first.get("liq"), "fdv": first.get("fdv"),
                             "stage": first.get("stage"), "score": first.get("score")}
        pc = (t["price"] / first["price"] - 1) * 100 if first.get("price") and t.get("price") else None
        lag = ft.astimezone(LAGOS).strftime("%H:%M") if ft else "?"
        arc["price_change_pct"] = pc
        arc["text"] = (f"First seen by Tailwind at scan #{first.get('scan')} ({lag} Lagos, {_ago(ft, now) if ft else '?'}) at {_p(first.get('price'))}, {money(first.get('liq'))} liquidity"
                       + (f", {money(first['fdv'])} FDV" if first.get("fdv") else "") + f", stage {first.get('stage')}, score {first.get('score', 0):.0f}; "
                       f"now {_p(t.get('price'))}" + (f" ({pc:+.0f}%)" if pc is not None else "") + f", {money(t.get('liq'))} liquidity"
                       + (f", {money(t['fdv'])} FDV" if t.get("fdv") else "") + f", stage {t['stage']}, score {t['score']:.0f} (peak {arc['peak_score']:.0f}); "
                       f"seen in {len(hist)} scans" + (f", stages {_stage_chain(stages)}" if len(stages) > 1 else f", stage unchanged ({stages[0]})" if stages else "") + ".")
    else:
        arc["text"] = f"First time on the board (this scan, stage {t['stage']}, score {t['score']:.0f}); there is no earlier snapshot to compare with."

    # ---- CONFIRMATION text -------------------------------------------------------------------------------------------
    status = conf.get("status") or "UNKNOWN"
    srcs = conf.get("sources", [])
    if not conf:
        conf_line = "Off-chain confirmation has not been checked yet for this coin."
    elif status == "UNKNOWN":
        conf_line = "No off-chain source could be reached, so this story is not confirmed."
    elif status == "UNCONFIRMED":
        conf_line = "No news or social mentions were found in the sources checked, so this story is on-chain only (UNCONFIRMED)."
    else:
        bits = []
        for s in srcs[:3]:
            if s["kind"] == "news":
                bits.append(f"“{_cut(s['title'], 90)}” ({s['source']}{', ' + s['ago'] if s.get('ago') else ''})")
            elif s["kind"] == "boost":
                bits.append("an active DexScreener boost (paid promotion)")
            elif s["kind"] == "profile":
                bits.append("a DexScreener profile")
            elif s["kind"] == "trending":
                bits.append("CoinGecko's trending coins")
            else:
                bits.append(f"{s['label']}: “{_cut(s['title'], 80)}”")
        names = ", ".join(PROVIDER_LABEL.get(x, x) for x in conf.get("providers", []))
        head = f"{status.capitalize()} by {len(conf.get('providers', []))} independent source{'s' if len(conf.get('providers', [])) != 1 else ''} ({names})"
        news = next((s for s in srcs if s["kind"] == "news"), None)
        if news:
            conf_line = f"Riding news: “{_cut(news['title'], 110)}” ({news['source']}{', ' + news['ago'] if news.get('ago') else ''}). {head}."
        else:
            conf_line = f"{head}: " + "; ".join(bits) + "."

    # ---- PARAGRAPH + HOOK --------------------------------------------------------------------------------------------
    s1 = f"{name} ({sym}): " + (_first_sentence(desc, 200) if desc else what["text"].replace("No project description on CoinGecko.", "No project description on CoinGecko.").strip())
    facts = [w["text"] for w in why if w["kind"] in ("hint", "launch", "surge", "holders", "liquidity")][:3]
    s2 = "Why now: " + "; ".join(facts[:3]) + "." if facts else ""
    s3 = conf_line
    s4 = (f"Since first seen: price {arc['price_change_pct']:+.0f}%" + (f", stages {_stage_chain(stages)}" if len(stages) > 1 else "") + ".") if arc.get("first_seen") and arc.get("price_change_pct") is not None else ""
    paragraph = " ".join(x for x in (s1, s2, s3, s4) if x)

    if desc:
        wshort = _first_sentence(desc, 70, False)
    elif what["source"] == "hint":
        wshort = _cut(what["hint"]["story"], 70) + " (Narrative watch)"
    elif cw:
        wshort = f"{cw['phrase']} (inferred from the name)"
    else:
        wshort = "No project description on CoinGecko"
    bits = []
    if ah is not None and ah < 48:
        bits.append(f"launched {age(ah)} ago")
    if chg is not None:
        bits.append(f"{chg:+.0f}% 1h")
    if hg:
        bits.append(f"{hg['now']:,} holders" + (f" ({hg['delta_first']:+,})" if hg["span_min"] >= 20 and hg["delta_first"] else ""))
    nws = next((s for s in srcs if s["kind"] == "news"), None)
    if nws:
        bits = [f"news: “{_cut(nws['title'], 55)}” ({nws['source']})"] + bits[:2]
    elif status in ("CONFIRMED", "PARTIAL"):
        bits.append("seen on " + ", ".join(sorted({s["label"] for s in srcs})))
    hook = f"{wshort} · " + " · ".join(bits[:4])

    theme_tag = {"theme": t.get("theme"), "rank": (tc or {}).get("rank"), "of": (tc or {}).get("of"), "label": (tc or {}).get("label")}
    theme_line = (f"Theme: {t.get('theme')}" + (f" (#{tc['rank']} of {tc['of']}" + (f", {tc['label']}" if tc.get("label") else "") + ")" if tc and tc.get("rank") else "")) if t.get("theme") else "Theme: none matched"
    return {"ca": ca, "symbol": sym, "name": name, "hook": hook, "paragraph": paragraph, "what": what, "why_now": why, "attention": att,
            "holders": hg, "arc": arc, "confirmation": {k: conf.get(k) for k in ("status", "count", "providers", "sources", "context", "onchain", "failed", "skipped", "answered", "checked_at")} if conf else
            {"status": "UNKNOWN", "count": 0, "providers": [], "sources": [], "context": [], "onchain": {}, "failed": {}, "skipped": {}, "answered": [], "checked_at": None},
            "confirmation_text": conf_line, "theme": theme_tag, "theme_line": theme_line, "inferred": inferred, "missing": missing,
            "short": [_cut(s1, 200), ("Why now: " + "; ".join(facts[:2]) + ".") if facts else _cut(conf_line, 200)], "disclaimer": DISCLAIMER}


def story_text(n: dict) -> str:
    L = [f"NARRATIVE · {n['name']} ({n['symbol']})  [{n['confirmation']['status']}]", n["paragraph"], "",
         "  What it is: " + n["what"]["text"]]
    if n["what"].get("ticker_note"):
        L.append("  " + n["what"]["ticker_note"])
    L += ["  Why now:"] + [f"    - {w['text']}" for w in n["why_now"]]
    L += ["  Attention:"] + [f"    - {a['text']}" + ("  [RISK]" if a.get("risk") else "") for a in n["attention"]]
    L += ["  Story arc: " + n["arc"]["text"], "  Confirmation: " + n["confirmation_text"]]
    for s in (n["confirmation"].get("sources") or []):
        L.append(f"    · {s['label']} [{s['kind']}] {s['title']} ({s['source']}) {s['url']}")
    for s in (n["confirmation"].get("context") or []):
        L.append(f"    · context: {s['title']} ({s['source']}) {s['url']}")
    if n["missing"]:
        L.append("  Not available: " + ", ".join(n["missing"]))
    L.append("  " + n["theme_line"])
    return "\n".join(L)
