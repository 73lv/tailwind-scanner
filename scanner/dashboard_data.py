"""Read-side data for the Tailwind dashboard: assembles API payloads from the SQLite store
(+ live pool OHLCV from CoinGecko for the token sparkline). No key ever leaves the server."""
from __future__ import annotations
import json, os, time
from .jupiter import swap_link
from .explain import explain_signal, explain_narrative
from .thesis import build_thesis, narrative_view
from .coinstory import build_story, concept_of
from . import confirm as confirm_mod
from . import plain
from . import lore as lore_mod
from . import writeup as wu_mod
from . import mcap as mc
from . import filter as filt
from . import hints as hn
from . import smartwallets
from . import xwatch
from .enrich import profile
from .themes import classify, category_theme, OTHER, INFO
from datetime import datetime, timezone, timedelta

_OHLCV_CACHE: dict[str, tuple[float, list]] = {}


def _j(s, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def watcher_status(data_dir: str) -> dict:
    try:
        from . import embedded
        if embedded.STATE.get("running"):                 # scan loop inside the web process (TAILWIND_EMBEDDED_WATCHER=1)
            return {"running": True, "pid": os.getpid(), "embedded": True, "last_scan": embedded.STATE.get("last_scan"),
                    "paused_budget": embedded.STATE.get("paused_budget", False)}
    except Exception:
        pass
    pidfile = os.path.join(data_dir, "watch.pid")
    try:
        pid = int(open(pidfile).read().strip())
        os.kill(pid, 0)
        return {"running": True, "pid": pid}
    except Exception:
        return {"running": False, "pid": None}


def _scan_narratives(db, sid) -> list[dict]:
    """Every narrative of a scan (sorted by score), with its member tokens; velocity is added by the caller."""
    return [{"narrative": name, "score": score, "members": members, "vol_h1": vol, "vol_accel": accel,
             "early_share": early, "top": _j(topj, []), "tokens": _j(mj, [])}
            for name, score, members, vol, accel, early, topj, mj in db.execute(
                "SELECT name, score, members, vol_h1, vol_accel, early_share, top, members_json FROM narratives "
                "WHERE scan_id=? ORDER BY score DESC", (sid,))]


def rotation(store, points: int = 60, lookback_min: int = 30) -> dict:
    """Narrative rotation: per-theme score series over the stored scans (newest `points`), plus the score change vs `lookback_min`
    earlier at every point (the heat strip: positive = heating, negative = cooling). Computed from stored data only."""
    db = store.db
    scans = db.execute("SELECT id, ts FROM scans ORDER BY id DESC LIMIT ?", (points,)).fetchall()[::-1]
    if not scans:
        return {"empty": True, "ts": [], "themes": []}
    ids = [s[0] for s in scans]
    stamps = [datetime.fromisoformat(s[1]) for s in scans]
    series: dict[str, dict[int, float]] = {}
    for sid, name, score in db.execute(f"SELECT scan_id, name, score FROM narratives WHERE scan_id IN ({','.join('?' * len(ids))})", ids):
        if name != OTHER:
            series.setdefault(name, {})[sid] = score
    latest = ids[-1]
    names = sorted([n for n in series if latest in series[n]], key=lambda n: -series[n][latest])
    out = []
    for n in names:
        sc = [series[n].get(i) for i in ids]
        deltas = []
        for i, t in enumerate(stamps):
            tgt, best = t - timedelta(minutes=lookback_min), None
            for j in range(i):
                d = abs((stamps[j] - tgt).total_seconds())
                if d <= lookback_min * 60 * 0.4 and (best is None or d < best[1]):
                    best = (j, d)
            deltas.append(None if best is None or sc[i] is None or sc[best[0]] is None else round(sc[i] - sc[best[0]], 1))
        last = deltas[-1]
        label = None if last is None else ("RISING" if last >= 5 else ("COOLING" if last <= -5 else "STEADY"))
        out.append({"name": n, "rank": len(out) + 1, "scores": sc, "deltas": deltas, "label": label, "score": sc[-1], "delta": last})
    return {"empty": False, "ts": [t.isoformat() for t in stamps], "scan_ids": ids, "lookback_min": lookback_min, "themes": out}


def _copycats(db, sid, symbol, token):
    return [{"token": t, "symbol": sy, "liq": lq} for t, sy, lq in db.execute(
        "SELECT token, symbol, liq FROM signals WHERE scan_id=? AND UPPER(symbol)=UPPER(?) AND token<>?", (sid, symbol, token))]


def _tweet_urls(store, token) -> list[str]:
    try:
        return [x["url"] for x in ((store.lore_get(token) or {}).get("tweets") or []) if x.get("url")]
    except Exception:
        return []


def _lore_for(store, t: dict, conf, now, comps, copycats, theme_label, rec=None) -> dict:
    """The narrative + meme-native thesis for one coin, from the cached evidence (store.lore) and the confirmation / hint already on t."""
    return lore_mod.assess(t, rec if rec is not None else store.lore_get(t["token"]), conf, now, comps, copycats=copycats, theme_label=theme_label)


def _lore_row(lv: dict) -> dict:
    """What the coin table needs: strength, the 2-3 narrative lines, clickable sources and the one-line play (the rest is served by /api/token/<addr>)."""
    wu = lv.get("writeup") or {}
    return {"strength": lv["strength"], "label": lv["label"], "points": lv["points"], "story": lv["story"], "sources": lv["sources"][:5],
            "play": lv["thesis"]["play"], "researched": lv["researched"], "first": wu.get("first"),
            "thesis": wu.get("thesis"), "thesis_lines": list(wu.get("thesis_lines") or []), "lead": wu.get("lead"),
            "thesis_source": lv.get("thesis_source") or "template",
            "vamp": {k: (lv.get("vamp") or {}).get(k) for k in ("role", "badge", "og", "copies_n", "line", "displaced")},
            "meta": ((lv.get("wu_args") or {}).get("meta") or {}).get("kw"), "evidence_hits": ((lv.get("evidence_theme") or {}).get("hits") or [])[:6]}



def _profile_links(th: dict) -> dict:
    """Website and X handle from the same thesis.profile the detail panel uses (profLinks)."""
    prof = (th or {}).get("profile") or {}
    sites = [w for w in (prof.get("websites") or []) if isinstance(w, str) and w.lower().startswith(("http://", "https://"))][:2]
    tw = prof.get("twitter")
    tw = tw.strip().lstrip("@") if isinstance(tw, str) and tw.strip() else None
    return {"websites": sites, "twitter": tw or None}


def _story(store, tv, allnarr, sid, now, conf):
    tv = {**tv, "scan_id": sid, "confirmation": conf}
    prim = narrative_view(tv, allnarr)["primary"]
    return build_story(tv, store.token_history(tv["token"]), _copycats(store.db, sid, tv["symbol"], tv["token"]),
                       {"name": prim["name"], "rank": prim["rank"], "of": prim["of"], "label": prim["label"]} if prim else None, now)


def top_pick(store, limit=8):
    """Token mints of the latest scan that are picks (market cap / FDV at or under MAX_MCAP_USD), best first (score + Early boost)."""
    sid = store.db.execute("SELECT MAX(id) FROM scans").fetchone()[0]
    out = []
    for tok, sc, det, stage in store.db.execute("SELECT token,score,detail,stage FROM signals WHERE scan_id=?", (sid,)):
        v, k = mc.of_detail(_j(det, {}))
        st = mc.status(v)
        if st in ("early", "under") and stage not in ("EXTENDED", "FADING"):
            out.append((sc + mc.boost(st), tok))
    return [t for _, t in sorted(out, reverse=True)[:limit]]


def overview(store, data_dir: str, lookback=30, top=25, top_narr=10, tiers=("low",), show_all=True) -> dict:
    """tiers: which market-cap tiers to list ('low' < $100K, 'mid' < $1M, 'high'); default low only. Themes and narratives always count every coin
    of the scan; only the coin list is filtered by market-cap tier. Junk coins (thin liquidity, RugCheck bundled/insiders, mint/freeze still
    active, concentrated holders, or no clear story) are flagged with junk / junk_reasons / hidden on the signal and its card so the UI can
    hide them; they stay in the default payload. Pass show_all=False (or ?show_all=0) to drop them server-side. Default sort is story strength, then 1h volume."""
    tiers = mc.parse_tiers(tiers)
    db = store.db
    sc = db.execute("SELECT id, ts, mode, tokens, api_calls FROM scans ORDER BY id DESC LIMIT 1").fetchone()
    if not sc:
        return {"empty": True, "watcher": watcher_status(data_dir)}
    sid, ts, mode, ntok, calls = sc
    now = datetime.fromisoformat(ts)

    allnarr = _scan_narratives(db, sid)
    hist = store.narrative_velocity(now, allnarr, lookback_min=lookback)
    real = [n for n in allnarr if n["narrative"] != OTHER]
    narr = real[:top_narr]
    unthemed = next(({"members": n["members"], "vol_h1": n["vol_h1"], "top": n["top"][:3]} for n in allnarr if n["narrative"] == OTHER), None)

    mx, ea = mc.caps()
    lo_max, mid_max = mc.tier_limits()
    win_lo, win_hi = filt.cap_limits()
    lore_mod.backdrop(store)
    cand, counts, comps = [], {"low": 0, "mid": 0, "high": 0, "unknown": 0, "early": 0, "micro": 0}, []
    for r in db.execute("SELECT token,pool,symbol,name,score,stage,liq,vol_m15,vol_h1,vol_h24,chg_h1,age_h,price,flags,detail "
                        "FROM signals WHERE scan_id=? ORDER BY score DESC", (sid,)):
        d = _j(r[14], {})
        cv, ck = mc.of_detail(d)
        cs = mc.status(cv, mx, ea)
        tr = mc.tier(cv) or "unknown"
        counts[tr] += 1
        counts["early"] += cs == "early"
        cand.append((r, d, cv, ck, cs, tr))
        comps.append({"symbol": r[2], "cap": cv, "theme": classify(r[3], r[2], (d.get("enrich") or {}).get("category_ids"))["theme"],
                      "token": r[0], "name": r[3], "age_h": r[11], "liq": r[6], "vol_h1": r[8], "tweets": _tweet_urls(store, r[0]),
                      **lore_mod.comp_extra(r[3] or r[2], r[2], store.lore_get(r[0]), store.conf_get(r[0]))})
    # a wider pool than 'top' is assessed per cap tier (story research is cached), then each tier is re-ranked with the story and cut to 'top'
    pool_n = max(top * 2, 45)
    def _row_cap(c):
        r, d, cv, ck, cs, tr = c
        return {"cap_usd": cv, "cap_kind": ck, "mcap": d.get("mcap"), "fdv": d.get("fdv"), "token": r[0], "symbol": r[2]}
    # live window first (before thesis): drop cap_low / cap_high entirely; unknown cap is kept
    in_window = [c for c in cand if filt.in_range(_row_cap(c))]
    band_of = {c[0][0]: filt.band_of(_row_cap(c)) for c in in_window}
    shown = []
    for b in filt.BANDS:                                   # Low / Average / Higher each get their own pool
        shown += sorted([c for c in in_window if band_of[c[0][0]] == b], key=lambda c: -(c[0][4] + mc.boost(c[4])))[:pool_n]
    picks, over = shown, []
    sigs = []
    for r, d, cv, ck, cs, tr in picks + over:
        sigs.append({"token": r[0], "ca": r[0], "pool": r[1], "symbol": r[2], "name": r[3], "score": r[4], "stage": r[5], "liq": r[6],
                     "vol_m15": r[7], "vol_h1": r[8], "vol_h24": r[9], "chg_h1": r[10], "age_h": r[11], "price": r[12],
                     "flags": [f for f in (r[13] or "").split(",") if f], "metrics": d.get("metrics", {}),
                     "enrich": d.get("enrich", {}), "themes": d.get("themes", []), "url": d.get("url"), "vol": d.get("vol", {}),
                     "chg": d.get("chg", {}), "chg_m5": (d.get("chg") or {}).get("m5"), "dex_id": d.get("dex_id"), "buys_h1": d.get("buys_h1"), "sells_h1": d.get("sells_h1"),
                     "buys_m5": d.get("buys_m5"), "sells_m5": d.get("sells_m5"), "buys_m15": d.get("buys_m15"), "sells_m15": d.get("sells_m15"), "high_seen": d.get("high_seen"), "fdv": d.get("fdv"), "mcap": d.get("mcap"), "cap_usd": cv, "cap_kind": ck, "cap_status": cs, "cap_tier": tr,
                     "cg_categories": d.get("cg_categories", []), "image": d.get("image"),
                     "sources": d.get("sources"), "n_pools": d.get("n_pools")})
        sigs[-1]["band"] = band_of[r[0]]
        c = classify(r[3], r[2], (d.get("enrich") or {}).get("category_ids"))     # theme computed on the fly, same rules as the scanner
        sigs[-1]["theme"], sigs[-1]["themes"], sigs[-1]["theme_evidence"] = c["theme"], [c["theme"]], c["evidence"]
    for s_ in sigs:                                       # tiny price history per coin (one point per scan), for the sparkline on each row
        pr = [x[0] for x in db.execute("SELECT price FROM signals WHERE token=? AND scan_id<=? AND price IS NOT NULL ORDER BY scan_id DESC LIMIT 24", (s_["token"], sid))][::-1]
        s_["spark"] = pr if len(pr) >= 3 else []
        if s_.get("high_seen") is None:                   # rows saved before high_seen existed: highest stored scan price for this coin
            hs = db.execute("SELECT MAX(price) FROM signals WHERE token=? AND scan_id<=? AND price IS NOT NULL", (s_["token"], sid)).fetchone()[0]
            vals = [v for v in (hs, s_.get("price")) if isinstance(v, (int, float)) and v > 0]
            s_["high_seen"] = max(vals) if vals else None
    called = xwatch.calls_for(store.db, [s["token"] for s in sigs], now)
    for s in sigs:
        if s["token"] in called:
            s["called"] = called[s["token"]]
    H = hn.current()
    tlab = {n["narrative"]: (n.get("velocity") or {}).get("label") for n in allnarr}
    # token velocity
    rows = [{"token": s["token"], "sig": {"score": s["score"]}} for s in sigs]
    store.token_velocity(now, rows, lookback_min=lookback)
    for s, r in zip(sigs, rows):
        s["velocity"] = r["velocity"]
        s["summary"] = explain_signal(s)
        s["confirmation"] = store.conf_get(s["token"])
        hn.apply(s, H, now)                               # optional narrative feed: s['hint'], and a counted strong hint becomes a 'Narrative watch' source
        conf = s["confirmation"]
        s["smart"] = smartwallets.cached(store, s["token"])            # smart-wallet check from the last scan (no API calls here)
        lv = _lore_for(store, s, conf, now, comps, len(_copycats(db, sid, s["symbol"], s["token"])), tlab.get(s.get("theme")))
        lore_mod.apply_evidence_theme(s, lv["evidence_theme"])         # the story evidence decides the theme; the name is a fallback
        lore_mod.apply_viral(s, lv["viral"])                          # Viral theme: fresh catalyst + trending signals
        s["narr_strength"], s["lore_view"] = lv["strength"], lv       # the story is the edge: it caps conviction, feeds the rank and hides coins with no story
        s["confirmation"] = {"status": (conf or {}).get("status") or "UNKNOWN", "count": (conf or {}).get("count", 0)}
        th = build_thesis({**s, "confirmation": conf}, allnarr)   # full thesis + narrative are served by /api/token/<addr>; the table gets the one-liners
        s["thesis"] = {"headline": th["headline"], "conviction": th["conviction"]}
        lv["thesis"]["conviction"] = th["conviction"]
        lore_mod.finish_writeup(lv, th["conviction"])
        src = xwatch.apply_written(lv, s["token"], store.db, now)     # a real handwritten thesis under THESIS_TTL_H (24) hours old beats the template
        s["thesis_source"] = src
        st_ = _story(store, s, allnarr, sid, now, conf)
        s["narrative"] = {"hook": st_["hook"], "status": st_["confirmation"]["status"], "providers": st_["confirmation"]["providers"],
                          "theme": st_["theme"], "copycats": any(a["kind"] == "copycats" for a in st_["attention"])}
        s["card"] = plain.card_fields(s, st_, th["conviction"])        # plain-English fields for the card UI (the codes above are unchanged)
        s["card"]["lore"] = _lore_row(lv)
        s["card"]["lore"]["thesis_source"] = src
        s["card"]["smart"] = smartwallets.card_view(s["smart"])
        s["card"]["profile"] = _profile_links(th)
        rec = store.lore_get(s["token"]) or {}
        filt.stamp(s, rug=rec.get("rug") if isinstance(rec, dict) else None, jup=rec.get("jup") if isinstance(rec, dict) else None, vamp=lv.get("vamp"))
        s["card"]["more"] = wu_mod.more_payload((s["card"]["lore"] or {}).get("sources"), s.get("smart"), s.get("junk_reasons"))
        s.pop("lore_view", None)
    shown_n = len([s for s in sigs if s["narr_strength"] != "NONE"])
    sigs, filt_counts = filt.select(sigs, show_all=show_all, top=None)
    bands = {}
    kept = []
    def _fresh(s):
        srcs = set(s.get("sources") or [])
        if srcs & {"fast", "x_search"}:
            return True
        c = s.get("called") or {}
        return c.get("age_s") is not None and c["age_s"] < 30 * 60
    for b in filt.BANDS:                                   # the list is cut per tier, so a busy tier never hides another
        inb = [s for s in sigs if s.get("band") == b]
        fresh, rest = [s for s in inb if _fresh(s)], [s for s in inb if not _fresh(s)]
        cut = (fresh + rest)[:top]
        bands[b] = {"shown": len(cut), "total": len(inb), "clean": len([s for s in inb if not s.get("junk")]), "junk": len([s for s in inb if s.get("junk")]),
                    "label": filt.BAND_LABEL[b], "min": filt.band_limits()[b][0], "max": filt.band_limits()[b][1], "min_liq": filt.junk_min_liq(band=b)}
        kept += cut
    sigs = kept
    filt_counts["shown"] = len(sigs)
    dist = {k: len([s for s in sigs if s["narr_strength"] == k]) for k in ("STRONG", "EMERGING", "THIN", "NONE")}
    for i, n in enumerate(narr, 1):
        n["summary"] = explain_narrative(n)
        n["rank"], n["info"] = i, INFO.get(n["narrative"], "")

    cats = [{"id": c[0], "name": c[1], "vol_chg_h1": c[2], "vol_chg_h6": c[3], "h24_volume": c[4], "h24_tx": c[5], "theme": category_theme(c[0], c[1])}
            for c in db.execute("SELECT cat_id,name,vol_chg_h1,vol_chg_h6,h24_volume,h24_tx FROM categories "
                                "WHERE scan_id=? ORDER BY vol_chg_h1 DESC LIMIT 6", (sid,))]
    st = store.stats()
    age_s = (datetime.now(timezone.utc) - now).total_seconds()
    return {"empty": False, "scan": {"id": sid, "ts": ts, "mode": mode, "tokens": ntok, "api_calls": calls, "age_s": round(age_s)},
            "velocity_meta": {**hist, "lookback_min": lookback}, "stats": st, "watcher": watcher_status(data_dir),
            "story": {"counts": {**dist, "hidden": filt_counts["hidden"]}, "hidden_default": filt_counts["hidden"], "total": filt_counts["shown"] + filt_counts["hidden"] + filt_counts.get("excluded_n", 0), "with_story": shown_n},
            "filter": filt_counts,
            "cap": {"tiers": list(tiers), "low_max": None if lo_max == float("inf") else lo_max, "mid_max": mid_max, "early": min(ea, lo_max), "low": counts["low"], "mid": counts["mid"],
                    "high": counts["high"], "unknown": counts["unknown"], "micro": counts["micro"], "min": mc.floor(), "early_n": counts["early"], "shown": len(sigs), "coins": len(cand), "note": mc.NOTE_FDV,
                    "window_min": win_lo, "window_max": win_hi, "window": mc.window_label(), "bands": bands},
            "hints": hn.header(H, sigs), "top_meta": wu_mod.top_meta(comps),
            "headline": plain.headline(sigs, narr), "narratives": narr, "unthemed": unthemed, "signals": sigs, "categories": cats,
            "attribution": "Data by Coingecko API"}


def token_detail(store, client, token: str, live: bool = True) -> dict:
    db = store.db
    r = db.execute("SELECT scan_id,pool,symbol,name,score,stage,liq,vol_h1,price,flags,detail,age_h FROM signals "
                   "WHERE token=? ORDER BY scan_id DESC LIMIT 1", (token,)).fetchone()
    if not r:
        return {"error": "token not found in history"}
    d = _j(r[10], {})
    hist = [{"ts": ts, "score": sc, "price": pr, "vol_h1": v} for ts, sc, pr, v in db.execute(
        "SELECT s.ts, g.score, g.price, g.vol_h1 FROM signals g JOIN scans s ON s.id=g.scan_id "
        "WHERE g.token=? ORDER BY g.scan_id DESC LIMIT 120", (token,))][::-1]
    cached = db.execute("SELECT data FROM token_cache WHERE token=?", (token,)).fetchone()
    enrich = _j(cached[0], {}) if cached else {}
    if enrich.get("_v", 1) < 2:                      # stale cache from older semantics -> use what the scan stored
        enrich = d.get("enrich", {})
    sid, flags = r[0], [f for f in (r[9] or "").split(",") if f]
    ts = db.execute("SELECT ts FROM scans WHERE id=?", (sid,)).fetchone()[0]
    now = datetime.fromisoformat(ts)
    allnarr = _scan_narratives(db, sid)
    store.narrative_velocity(now, allnarr)
    c = classify(r[3], r[2], (d.get("enrich") or {}).get("category_ids"))
    in_narr = [{"narrative": n["narrative"], "score": n["score"]} for n in allnarr if n["narrative"] == c["theme"] and c["theme"] != OTHER]
    trow = [{"token": token, "sig": {"score": r[4]}}]
    store.token_velocity(now, trow)
    lc = client if live else None                       # live=False (public site): no on-demand profile / news lookups, only cached data (+ cached candles)
    if enrich and enrich.get("_v", 1) < 3 and lc is not None and getattr(lc, "mode", "") != "coingecko-keyless":
        try:                                           # stored before profile fields existed: fetch the profile live (1 call)
            resp = lc.token_info(token)
            a = (resp or {}).get("data")
            a = a[0] if isinstance(a, list) and a else a
            a = a.get("attributes", {}) if isinstance(a, dict) else {}
            if a:
                enrich = {**enrich, **profile(a), "_v": 3}
        except Exception:
            pass
    conf = store.conf_get(token)
    if conf is None and lc is not None and os.environ.get("SOURCES_ENABLED", "true").lower() != "false":
        try:                                           # never checked yet: one cached, rate-limited lookup so the drawer is not empty
            cw = concept_of(r[3], r[2])
            conf = confirm_mod.Sources(store, lc).check({
                "token": token, "symbol": r[2], "name": r[3], "theme": c["theme"], "coingecko_coin_id": enrich.get("coingecko_coin_id"),
                "sources": d.get("sources"), "concept_query": cw and cw["query"], "concept_word": cw and cw["word"]})
            store.conf_put(token, sid, conf)
        except Exception:
            conf = None
    if conf is not None and os.environ.get("SIGNALS_ENABLED", "true").lower() not in ("0", "false", "no", "off"):
        try:                                           # Telegram / press / pump.fun come free from the cached shared pages: always show the current ones
            lore_mod.backdrop(store)
            cw_ = concept_of(r[3], r[2])
            conf = confirm_mod.merge_cheap(conf, confirm_mod.Sources(store, lc).check({"token": token, "symbol": r[2], "name": r[3], "theme": c["theme"], "sources": d.get("sources"),
                                                                                      "concept_query": cw_ and cw_["query"], "concept_word": cw_ and cw_["word"],
                                                                                      "dup_symbol": len(_copycats(db, sid, r[2], token)) > 0}, cheap=True))
        except Exception:
            pass
    cap_v, cap_k = mc.of_detail(d)
    tv = {"token": token, "pool": r[1], "symbol": r[2], "name": r[3], "score": r[4], "stage": r[5], "age_h": r[11], "liq": r[6], "vol_h1": r[7],
          "price": r[8], "fdv": d.get("fdv"), "cap_usd": cap_v, "cap_kind": cap_k, "cap_status": mc.status(cap_v), "cap_tier": mc.tier(cap_v), "sources": d.get("sources"), "n_pools": d.get("n_pools"), "confirmation": conf,
          "chg_h1": (d.get("chg") or {}).get("h1"), "chg_m5": (d.get("chg") or {}).get("m5"), "dex_id": d.get("dex_id"), "buys_h1": d.get("buys_h1"), "sells_h1": d.get("sells_h1"), "flags": flags, "metrics": d.get("metrics", {}), "enrich": enrich,
          "theme": c["theme"], "theme_evidence": c["evidence"], "themes": [c["theme"]], "cg_categories": d.get("cg_categories", []), "image": d.get("image"), "velocity": trow[0]["velocity"],
          "smart": smartwallets.cached(store, token)}
    hn.apply(tv, None, now)                            # optional narrative feed (NARRATIVE_HINTS_PATH)
    conf = tv["confirmation"]
    rec = store.lore_get(token)
    if live and lore_mod.needs_refresh(rec, datetime.now(timezone.utc)) and os.environ.get("LORE_ENABLED", "true").lower() not in ("0", "false", "no", "off"):
        try:                                           # not researched yet (or older than the cache): one on-demand, cached lookup, free sources only
            rec = lore_mod.gather({"token": token, "pool": r[1], "symbol": r[2], "name": r[3], "enrich": enrich})
            store.lore_put(token, rec)
        except Exception:
            pass
    lore_mod.backdrop(store)
    comps = [{"symbol": x[0], "cap": mc.of_detail(_j(x[2], {}))[0], "theme": classify(x[1], x[0], (_j(x[2], {}).get("enrich") or {}).get("category_ids"))["theme"],
              "token": x[3], "name": x[1], "age_h": x[4], "liq": x[5], "vol_h1": x[6], "tweets": _tweet_urls(store, x[3]),
              **lore_mod.comp_extra(x[1] or x[0], x[0], store.lore_get(x[3]), store.conf_get(x[3]))}
             for x in db.execute("SELECT symbol,name,detail,token,age_h,liq,vol_h1 FROM signals WHERE scan_id=?", (sid,))]
    tlab = {n["narrative"]: (n.get("velocity") or {}).get("label") for n in allnarr}
    lv = _lore_for(store, tv, conf, now, comps, len(_copycats(db, sid, r[2], token)), tlab.get(c["theme"]), rec=rec or {})
    tv["narr_strength"] = lv["strength"]
    lore_mod.apply_evidence_theme(tv, lv["evidence_theme"])
    if lore_mod.apply_viral(tv, lv["viral"]) or tv["theme"] != c["theme"]:
        c = {**c, "theme": tv["theme"], "evidence": tv["theme_evidence"]}
    nv_, th_ = _story(store, tv, allnarr, sid, now, conf), build_thesis(tv, allnarr)
    lv["thesis"]["conviction"] = th_["conviction"]
    lv["thesis"]["conviction_basis"] = th_["conviction_basis"]
    lore_mod.finish_writeup(lv, th_["conviction"])
    src = xwatch.apply_written(lv, token, store.db, now)
    lv.pop("wu_args", None)
    rec = rec or store.lore_get(token) or {}
    filt.stamp(tv, rug=rec.get("rug") if isinstance(rec, dict) else None, jup=rec.get("jup") if isinstance(rec, dict) else None, vamp=lv.get("vamp"))
    card = plain.card_fields({**tv, "lore_view": lv}, nv_, th_["conviction"])
    card["junk"], card["junk_reasons"], card["hidden"] = tv["junk"], list(tv["junk_reasons"]), tv["junk"]
    card["smart"] = smartwallets.card_view(tv.get("smart"))
    card["profile"] = _profile_links(th_)
    card["more"] = wu_mod.more_payload((lv.get("sources") or []), tv.get("smart"), tv.get("junk_reasons"))
    if isinstance(card.get("lore"), dict):
        card["lore"]["thesis_source"] = src
    return {"token": token, "ca": token, "thesis_source": src, "pool": r[1], "symbol": r[2], "name": r[3], "score": r[4], "stage": r[5], "liq": r[6],
            "vol_h1": r[7], "price": r[8], "flags": flags, "age_h": r[11], "cap_usd": cap_v, "cap_kind": cap_k, "cap_status": tv["cap_status"], "cap_tier": tv["cap_tier"], "image": d.get("image"), "fdv": d.get("fdv"), "mcap": d.get("mcap"), "hint": tv.get("hint"),
            "detail": d, "enrich": enrich, "history": hist, "narratives": in_narr,
            "summary": explain_signal(tv), "narrative": nv_, "plain": plain.plain_view(nv_, th_, tv), "card": card, "thesis": th_, "lore": lv,
            "ohlcv": pool_ohlcv(client, r[1]), "jupiter_link": swap_link(token),
            "junk": tv["junk"], "junk_reasons": tv["junk_reasons"], "hidden": tv["junk"], "attribution": "Data by Coingecko API"}


def pool_ohlcv(client, pool: str, aggregate=5, limit=72) -> list[dict]:
    """5-minute candles for the last ~6h from CoinGecko's pool OHLCV endpoint (cached 60s)."""
    hit = _OHLCV_CACHE.get(pool)
    if hit and time.time() - hit[0] < 60:
        return hit[1]
    resp = client.pool_ohlcv(pool, "minute", aggregate, limit) if client else None
    lst = (((resp or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    out = [{"t": c[0], "o": c[1], "h": c[2], "l": c[3], "c": c[4], "v": c[5]} for c in reversed(lst)]
    if out:
        _OHLCV_CACHE[pool] = (time.time(), out)
    return out
