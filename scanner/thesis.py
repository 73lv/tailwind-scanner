"""Per-token THESIS and NARRATIVE context, built deterministically from real scan fields only
(no LLM, no external calls, nothing invented). Every sentence quotes a number or a flag from the scan or from
CoinGecko token info; when a field is missing the thesis says it is missing."""
from __future__ import annotations
from .explain import FLAG_TEXT, SEVERE, money, age
from .themes import classify, OTHER, INFO
from . import mcap as mc

DISCLAIMER = "Not financial advice. Paper trade first. A thesis is a checklist built from the data, not a prediction."
CONV_SEVERE = ["MINT_AUTH", "FREEZE_AUTH", "HOLDER_CONC", "WHALE>10%", "LOW_LIQ", "SELL_PRESSURE", "DEV_HOLD>10%"]
LEVELS = ["LOW", "MEDIUM", "HIGH"]


def _pct(x):
    return f"{x*100:.0f}%"


def theme_of(t: dict) -> tuple[str, list[str]]:
    """(primary theme, evidence) of a token view; classified on the fly when the caller did not provide it."""
    if t.get("theme"):
        return t["theme"], list(t.get("theme_evidence") or [])
    e = t.get("enrich") or {}
    c = classify(t.get("name"), t.get("symbol"), e.get("category_ids"), e.get("categories"))
    return c["theme"], c["evidence"]


def real_themes(narratives: list[dict] | None) -> list[dict]:
    """Ranked narratives: 'Other / Unthemed' is a bucket, not a narrative, so it is never ranked."""
    return [n for n in (narratives or []) if not n.get("unthemed") and n["narrative"] != OTHER]


def _vel_text(v) -> tuple[str | None, str]:
    """(label, sentence) for a narrative velocity dict; None label when there is no history yet."""
    if not v:
        return None, "narrative velocity is still collecting history"
    if v.get("new"):
        return "NEW", "it was not on the board 30 minutes ago"
    vp = v.get("vol_pct")
    return v["label"], f"{v['label'].lower()} ({v['score_delta']:+.0f} pts" + (f", volume {vp:+.0f}%" if vp is not None else "") + " vs 30 minutes ago)"


def profile_view(t: dict) -> dict:
    e = t.get("enrich") or {}
    missing = []
    if not e:
        return {"name": t.get("name"), "symbol": t.get("symbol"), "description": None, "websites": [], "twitter": None, "telegram": None,
                "discord": None, "categories": [], "gt_score": None, "gt_verified": None, "token_info": False,
                "missing": ["token info (this token was not enriched in the scan)"]}
    stale = e.get("_v", 1) < 3
    if stale:
        missing.append("profile fields (stored before profile data was collected)")
    else:
        if not e.get("description"):
            missing.append("description")
        if not e.get("websites"):
            missing.append("website")
        if not (e.get("twitter") or e.get("telegram") or e.get("discord_url")):
            missing.append("socials")
        if e.get("twitter_malformed"):
            missing.append("valid X handle (CoinGecko lists a malformed one)")
    cats = list(t.get("cg_categories") or [])
    return {"name": t.get("name"), "symbol": t.get("symbol"), "description": e.get("description"), "websites": e.get("websites") or [],
            "twitter": e.get("twitter"), "telegram": e.get("telegram"), "discord": e.get("discord_url"), "categories": cats,
            "gt_score": e.get("gt_score"), "gt_verified": e.get("gt_verified"), "token_info": True, "missing": missing}


def narrative_view(t: dict, narratives: list[dict]) -> dict:
    """Theme-level context: the coin's ONE primary theme with rank, score, velocity and sibling tokens."""
    theme, evidence = theme_of(t)
    ranked = real_themes(narratives)
    n = next(((i, x) for i, x in enumerate(ranked, 1) if x["narrative"] == theme), None)
    if theme == OTHER or not n:
        why = INFO[OTHER] if theme == OTHER else f"theme {theme} is not on the board in this scan"
        return {"theme": theme, "evidence": evidence, "primary": None, "siblings": [],
                "text": f"Theme: {OTHER}. No broad theme matched its name or CoinGecko categories, so there is no narrative tailwind to measure." if theme == OTHER
                else f"Theme: {theme}, but {why}."}
    rank, p = n
    label, vtxt = _vel_text(p.get("velocity"))
    sibs = [{"token": x.get("token"), "symbol": x["symbol"] + (f" (other mint …{x['token'][-4:]})" if x["symbol"] == t.get("symbol") and x.get("token") else ""),
             "score": x["score"], "stage": x["stage"]}
            for x in sorted(p.get("tokens") or [], key=lambda x: -x["score"]) if x.get("token") != t.get("token")][:4]
    prim = {"name": theme, "rank": rank, "of": len(ranked), "score": p["score"], "members": p["members"], "vol_h1": p["vol_h1"],
            "vol_accel": p["vol_accel"], "early_share": p.get("early_share"), "velocity": p.get("velocity"), "label": label,
            "description": INFO.get(theme)}
    txt = f"Theme: {theme}" + (f" (matched by {', '.join(evidence)})" if evidence else "") + \
          f", ranked #{rank} of {len(ranked)} themes by score ({p['score']:.0f}), {p['members']} tokens, {money(p['vol_h1'])} volume in the last hour; {vtxt}."
    if sibs:
        txt += " Siblings: " + ", ".join(f"{x['symbol']} ({x['score']:.0f}, {x['stage'].lower()})" for x in sibs) + "."
    else:
        txt += " It is the only token in this theme right now."
    return {"theme": theme, "evidence": evidence, "primary": prim, "siblings": sibs, "text": txt}


def thesis_view(r: dict) -> dict:
    """Adapt a scanner row (scan.py) to the flat shape build_thesis expects."""
    return {"token": r["token"], "symbol": r["symbol"], "name": r.get("name"), "score": r["sig"]["score"], "stage": r["sig"]["stage"],
            "age_h": r["age_h"], "liq": r["liq"], "vol_h1": r["vol"]["h1"], "chg_h1": r["chg"]["h1"], "flags": r["sig"]["flags"],
            "metrics": r["sig"]["metrics"], "enrich": r.get("enrich") or {}, "theme": r.get("theme"), "theme_evidence": r.get("theme_evidence") or [],
            "cg_categories": r.get("cg_categories") or [], "velocity": r.get("velocity"),
            "confirmation": r.get("confirmation"), "hint": r.get("hint"), "price": r.get("price_usd"), "fdv": r.get("fdv"), "cap_usd": r.get("cap_usd"), "cap_kind": r.get("cap_kind"),
            "cap_status": r.get("cap_status"), "sources": r.get("sources"), "n_pools": r.get("n_pools"),
            "narr_strength": r.get("narr_strength"), "pool": r.get("pool"), "smart": r.get("smart"),
            "dex_id": r.get("dex_id"), "chg_m5": (r.get("chg") or {}).get("m5"), "buys_h1": (r.get("buys") or {}).get("h1"), "sells_h1": (r.get("sells") or {}).get("h1")}


def conviction(t: dict) -> tuple[str, list[str]]:
    flags, e = t.get("flags") or [], t.get("enrich") or {}
    score, stage = t["score"], t["stage"]
    if "HONEYPOT" in flags:
        return "AVOID", ["flagged as a possible honeypot"]
    if "DUMPING" in flags:
        return "AVOID", ["price fell 30%+ in the last hour"]
    if stage == "FADING":
        return "AVOID", ["stage is FADING (momentum dying)"]
    lvl = 2 if score >= 60 else (1 if score >= 45 else 0)
    basis = [f"score {score:.1f} ({'60 or more' if lvl == 2 else '45-59' if lvl == 1 else 'under 45'})"]
    ns = t.get("narr_strength")                           # from scanner/lore.py: how strong the coin-specific story is (None = not assessed)
    if ns == "STRONG" and lvl < 2 and score >= 35:
        lvl += 1
        basis.append("+1: strong story (a fresh, sourced catalyst)")
    sev = [f for f in flags if f in CONV_SEVERE]
    if sev:
        lvl -= 1
        basis.append("-1 for " + ", ".join(sev[:3]))
    if len(sev) >= 3 or stage == "EXTENDED" or "OVEREXTENDED" in flags:
        lvl -= 1
        basis.append("-1 for " + ("3+ severe flags" if len(sev) >= 3 else "already extended"))
    if e.get("top10_pct_ex_lp") is None and lvl > 1:
        lvl = 1
        basis.append("capped at MEDIUM because holder concentration is unknown")
    cstat = (t.get("confirmation") or {}).get("status") or "UNKNOWN"
    if cstat in ("UNCONFIRMED", "UNKNOWN") and lvl > 1 and ns != "STRONG":
        lvl = 1
        basis.append("capped at MEDIUM: no off-chain confirmation (" + ("on-chain only, no news or social mentions found" if cstat == "UNCONFIRMED" else "sources not checked or unreachable") + ")")
    elif cstat in ("CONFIRMED", "PARTIAL"):
        k = (t.get("confirmation") or {}).get("count", 0)
        basis.append(f"off-chain: {cstat.lower()} by {k} source{'s' if k != 1 else ''}")
    if ns == "NONE":
        lvl = min(lvl, 0)
        basis.append("capped at LOW: no clear story found for this coin")
    elif ns == "THIN":
        lvl = min(lvl, 1)
        basis.append("capped at MEDIUM: the story is thin (no fresh catalyst)")
    h = t.get("hint")
    if h and h.get("level") == "strong" and h.get("risk") and not h.get("faded"):
        if h["type"] == "THESIS_BROKEN":
            lvl = min(lvl, 0)
            basis.append("capped at LOW: Narrative watch says the thesis broke")
        else:
            lvl -= 1
            basis.append(f"-1: Narrative watch flagged a risk ({h['label'].lower()})")
    elif h and h.get("confirms"):
        basis.append(f"Narrative watch: {h['label'].lower()}" + (f" {h['age_h']:.0f}h ago" if h.get("age_h") is not None else ""))
    return LEVELS[max(lvl, 0)], basis


def build_thesis(t: dict, narratives: list[dict] | None = None) -> dict:
    """t: token, symbol, name, score, stage, age_h, liq, vol_h1, chg_h1, flags, metrics, enrich, theme, theme_evidence, cg_categories, velocity.
    narratives: this scan's theme-level narratives sorted by score (each with velocity and tokens), or None."""
    m, e, flags = t.get("metrics") or {}, t.get("enrich") or {}, t.get("flags") or []
    age_h = t.get("age_h") or 0
    va = m.get("vol_accel_15m_vs_1h") if age_h >= 0.25 else None   # pace ratio is meaningless for a pool under 15 min old
    b15, liq, sym = m.get("buy_ratio_15m"), t.get("liq"), t["symbol"]
    prof, nv = profile_view(t), narrative_view(t, narratives or [])
    prim = nv["primary"]
    conv, basis = conviction(t)
    tv = t.get("velocity")
    t10 = e.get("top10_pct_ex_lp")

    bull, bear, confirm, inval = [], [], [], []
    # ---- bull case -----------------------------------------------------
    if prim:
        pl = prim["label"]
        if pl == "RISING" or (prim["rank"] <= 3 and pl != "COOLING"):
            bull.append(f"Narrative heat: {prim['name']} is #{prim['rank']} of {prim['of']} (score {prim['score']:.0f})"
                        + ((" and just appeared on the board" if pl == "NEW" else f" and {pl.lower()}") if pl else "") + f", with {prim['members']} tokens and {money(prim['vol_h1'])} volume in the last hour.")
    h = t.get("hint")
    if h and h["level"] == "strong" and h.get("confirms"):
        bull.append(f"Narrative watch ({h['label'].lower()}" + (f", {h['age_h']:.0f}h ago" if h.get("age_h") is not None else "") + f"): {h['story']}")
    elif h and h["level"] == "weak" and h["type"] == "META" and h.get("story"):
        bull.append(h["story"] + ".")
    if h and h.get("metas"):
        bull.append(f"Matches an active meta tracked by Narrative watch: {h['metas'][0][:90]}")
    cap, ck = t.get("cap_usd"), t.get("cap_kind")
    cst = t.get("cap_status") or (mc.status(cap) if "cap_usd" in t else None)
    mx, ea = mc.caps()
    if cst == "early":
        bull.append(f"Early: {mc.label(ck)} is only {mc.fmt(cap)}, under the {mc.fmt(ea)} sweet spot, so there is room to run before it is big.")
    elif cst == "under":
        bull.append(f"Size: {mc.label(ck)} is {mc.fmt(cap)}, under the {mc.fmt(mx)} cap for early picks.")
    if t["stage"] in ("EARLY", "BUILDING"):
        bull.append(f"Stage is {t['stage']}: " + ("young pool, accelerating, buyers in control." if t["stage"] == "EARLY" else "momentum is healthy."))
    if va is not None and va >= 1.3:
        bull.append(f"Volume acceleration: the last 15 minutes trade at {va:.1f}x the 1-hour volume pace.")
    if b15 is not None and b15 >= 0.55:
        bull.append(f"Buy pressure: {_pct(b15)} of the last 15 minutes of trades are buys.")
    if t10 is not None and t10 <= 25:
        bull.append(f"Holder spread: the top-10 non-LP holders own only {t10:.0f}%.")
    if liq is not None and liq >= 25_000:
        bull.append(f"Liquidity: {money(liq)}" + (" (deep enough for small paper-size entries)." if liq >= 50_000 else "."))
    if tv and not tv.get("new") and (tv.get("score_delta") or 0) >= 3:
        bull.append(f"Momentum in the score: {tv['score_delta']:+.0f} points versus 30 minutes ago.")
    if e.get("gt_score") is not None and e["gt_score"] >= 60:
        bull.append(f"GeckoTerminal trust score is {e['gt_score']:.0f}/100.")
    if str(e.get("mint_authority")).lower() == "no" and str(e.get("freeze_authority")).lower() == "no":
        bull.append("Mint and freeze authority are both disabled.")
    if not bull:
        bull.append("No strong bull factor stands out in the data right now.")

    # ---- bear case / risks ---------------------------------------------
    for f in sorted(flags, key=lambda f: SEVERE.index(f) if f in SEVERE else 99):
        bear.append(f"{f}: {FLAG_TEXT.get(f, f)}.")
    if t10 is not None and t10 > 25 and not any(f.startswith("HOLDER") for f in flags):
        bear.append(f"Top-10 non-LP holders own {t10:.0f}%.")
    if t10 is None and e:
        bear.append("Holder concentration is unknown (CoinGecko has no holder percentages for this token yet).")
    if not e:
        bear.append("No CoinGecko token info for this token in the scan: authorities, holders and profile are unchecked.")
    elif any(str(e.get(k)).lower() not in ("yes", "no") for k in ("mint_authority", "freeze_authority")):
        bear.append("Mint or freeze authority status is unknown.")
    if h and h["level"] == "strong" and h.get("risk_text"):
        bear.append(h["risk_text"])
    if cst == "above":
        bear.append(f"Not early: {mc.label(ck)} {mc.fmt(cap)} is above the {mc.fmt(mx)} cap Tailwind uses for early picks.")
    elif cst == "unknown":
        bear.append("Market cap is unknown (CoinGecko has no market cap or FDV for this pool), so its size cannot be checked.")
    if prim and prim["label"] == "COOLING":
        bear.append(f"Its narrative ({prim['name']}) is cooling versus 30 minutes ago.")
    if prim and not nv["siblings"]:
        bear.append(f"No sibling tokens: it is the only {prim['name']} token on the board, so the theme is not confirming it.")
    if not prim:
        bear.append("No narrative tailwind: no broad theme matched its name or CoinGecko categories.")
    if t["stage"] in ("EXTENDED", "FADING"):
        bear.append(f"Stage is {t['stage']}: " + ("it has already run, so late entries carry poor risk/reward." if t["stage"] == "EXTENDED" else "momentum is dying."))
    if (t.get("chg_h1") or 0) >= 100 and "OVEREXTENDED" not in flags:
        bear.append(f"Price is already {t['chg_h1']:+.0f}% over 1 hour.")
    if prof["token_info"] and e.get("_v", 1) >= 3 and not prof["websites"] and not (prof["twitter"] or prof["telegram"] or prof["discord"]):
        bear.append("No website or social links are listed in CoinGecko token info.")
    if age_h < 1 and "BRAND_NEW" not in flags:
        bear.append(f"The pool is only {age(age_h)} old, so there is little history.")
    bear.append("Onchain tokens like this can go to zero regardless of the score.")

    # ---- confirm / invalidate (thresholds are Tailwind rules of thumb, anchored to today's numbers) ----
    if va is not None:
        confirm.append(f"15-minute volume stays at or above the 1-hour pace (now {va:.1f}x).")
    if b15 is not None:
        confirm.append(f"Buy share of recent trades stays above 50% (now {_pct(b15)}).")
    if liq:
        confirm.append(f"Liquidity holds above {money(liq*0.8)} (now {money(liq)}).")
    if prim:
        if prim["label"] == "COOLING":
            confirm.append(f"{prim['name']} stops cooling: its score stops falling versus 30 minutes ago (now cooling).")
        else:
            confirm.append(f"{prim['name']} stays on the board and is not cooling" + (f" (now {prim['label'].lower()})." if prim["label"] else "."))
    confirm.append(f"Score holds at {max(round(t['score'] - 10), 40)} or more (now {t['score']:.0f}).")
    if t10 is None and e:
        confirm.append("Holder data appears and the top-10 non-LP share is under 25%.")

    if liq:
        inval.append(f"Liquidity drops below {money(liq*0.6)} (60% of today's {money(liq)}), or is pulled in one scan.")
    if va is not None:
        inval.append(f"15-minute volume falls below half of its 1-hour pace (now {va:.1f}x).")
    inval.append("Buy share drops under 45% and stays there for two scans.")
    if prim:
        inval.append(f"{prim['name']} " + ("keeps cooling" if prim["label"] == "COOLING" else "turns COOLING") + " (score down 5+ points in 30 minutes) or drops off the board.")
    inval.append("Price falls 30%+ in an hour (the DUMPING flag), or a HONEYPOT / mint-authority flag appears.")
    inval.append("Score falls below 40.")

    # ---- one-liner -----------------------------------------------------
    bits = [conv, t["stage"]]
    if prim:
        bits.append(f"{prim['name']} #{prim['rank']}/{prim['of']}" + (f" {prim['label']}" if prim["label"] else ""))
    if not prim:
        bits.append(nv["theme"])
    mom = []
    if va is not None:
        mom.append(f"{va:.1f}x vol pace")
    if b15 is not None:
        mom.append(f"{_pct(b15)} buys")
    if mom:
        bits.append(", ".join(mom))
    bits.append("risks: " + ", ".join(flags[:2]) if flags else "no flags")

    return {"token": t.get("token"), "ca": t.get("token"), "symbol": sym, "headline": " · ".join(bits), "conviction": conv, "conviction_basis": basis,
            "market_cap": {"usd": cap, "kind": ck, "label": mc.label(ck) if ck else None, "status": cst, "max": None if mx == float("inf") else mx, "early": ea},
            "profile": prof, "theme_context": nv, "bull": bull, "bear": bear, "confirm": confirm, "invalidate": inval,
            "inputs": {"score": t["score"], "stage": t["stage"], "age_h": age_h, "liq": liq, "vol_accel_15m_vs_1h": va, "buy_ratio_15m": b15,
                       "top10_pct_ex_lp": t10, "flags": flags},
            "disclaimer": DISCLAIMER}


def thesis_text(th: dict) -> str:
    """Plain-text block (CLI --explain and the markdown report)."""
    p = th["profile"]
    mk = th.get("market_cap") or {}
    L = [f"{th['symbol']}: {th['headline']}", f"  CA (token mint): {th.get('ca') or 'unknown'}",
         f"  {mk.get('label') or 'Market cap'}: {mc.fmt(mk.get('usd'))}" + (" (FDV: supply x price; for pump.fun-style coins about the market cap)" if mk.get("kind") == "FDV" else "")
         + (f" · {mk['status']} cap" if mk.get("status") in ("early", "under", "above") else ""), f"  What it is: {p.get('name') or th['symbol']}"
         + (f" - {p['description']}" if p.get("description") else " - no description in CoinGecko token info")
         + (f" | {', '.join(p['websites'])}" if p.get("websites") else "")
         + (f" | X @{p['twitter']}" if p.get("twitter") else "") + (f" | Telegram @{p['telegram']}" if p.get("telegram") else "")
         + (f" | categories: {', '.join(p['categories'])}" if p.get("categories") else "")
         + (f" | not available: {', '.join(p['missing'])}" if p.get("missing") else ""),
         "  Theme context: " + th["theme_context"]["text"],
         f"  Conviction: {th['conviction']} ({'; '.join(th['conviction_basis'])})"]
    for title, k in (("Bull case", "bull"), ("Bear case / risks", "bear"), ("Confirms", "confirm"), ("Invalidates", "invalidate")):
        L.append(f"  {title}:")
        L += [f"    - {x}" for x in th[k]]
    return "\n".join(L)
