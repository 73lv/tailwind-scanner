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


def _story(store, tv, allnarr, sid, now, conf):
    tv = {**tv, "scan_id": sid, "confirmation": conf}
    prim = narrative_view(tv, allnarr)["primary"]
    return build_story(tv, store.token_history(tv["token"]), _copycats(store.db, sid, tv["symbol"], tv["token"]),
                       {"name": prim["name"], "rank": prim["rank"], "of": prim["of"], "label": prim["label"]} if prim else None, now)


def overview(store, data_dir: str, lookback=30, top=25, top_narr=10) -> dict:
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

    sigs = []
    for r in db.execute("SELECT token,pool,symbol,name,score,stage,liq,vol_m15,vol_h1,vol_h24,chg_h1,age_h,price,flags,detail "
                        "FROM signals WHERE scan_id=? ORDER BY score DESC LIMIT ?", (sid, top)):
        d = _j(r[14], {})
        sigs.append({"token": r[0], "ca": r[0], "pool": r[1], "symbol": r[2], "name": r[3], "score": r[4], "stage": r[5], "liq": r[6],
                     "vol_m15": r[7], "vol_h1": r[8], "vol_h24": r[9], "chg_h1": r[10], "age_h": r[11], "price": r[12],
                     "flags": [f for f in (r[13] or "").split(",") if f], "metrics": d.get("metrics", {}),
                     "enrich": d.get("enrich", {}), "themes": d.get("themes", []), "url": d.get("url"), "vol": d.get("vol", {}),
                     "chg": d.get("chg", {}), "fdv": d.get("fdv"), "cg_categories": d.get("cg_categories", []),
                     "sources": d.get("sources"), "n_pools": d.get("n_pools")})
        c = classify(r[3], r[2], (d.get("enrich") or {}).get("category_ids"))     # theme computed on the fly, same rules as the scanner
        sigs[-1]["theme"], sigs[-1]["themes"], sigs[-1]["theme_evidence"] = c["theme"], [c["theme"]], c["evidence"]
    # token velocity
    rows = [{"token": s["token"], "sig": {"score": s["score"]}} for s in sigs]
    store.token_velocity(now, rows, lookback_min=lookback)
    for s, r in zip(sigs, rows):
        s["velocity"] = r["velocity"]
        s["summary"] = explain_signal(s)
        conf = store.conf_get(s["token"])
        s["confirmation"] = {"status": (conf or {}).get("status") or "UNKNOWN", "count": (conf or {}).get("count", 0)}
        th = build_thesis({**s, "confirmation": conf}, allnarr)   # full thesis + narrative are served by /api/token/<addr>; the table gets the one-liners
        s["thesis"] = {"headline": th["headline"], "conviction": th["conviction"]}
        st_ = _story(store, s, allnarr, sid, now, conf)
        s["narrative"] = {"hook": st_["hook"], "status": st_["confirmation"]["status"], "providers": st_["confirmation"]["providers"],
                          "theme": st_["theme"], "copycats": any(a["kind"] == "copycats" for a in st_["attention"])}
        s["card"] = plain.card_fields(s, st_, th["conviction"])        # plain-English fields for the card UI (the codes above are unchanged)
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
            "headline": plain.headline(sigs, narr), "narratives": narr, "unthemed": unthemed, "signals": sigs, "categories": cats,
            "attribution": "Data by Coingecko API"}


def token_detail(store, client, token: str) -> dict:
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
    if enrich and enrich.get("_v", 1) < 3 and client is not None and getattr(client, "mode", "") != "coingecko-keyless":
        try:                                           # stored before profile fields existed: fetch the profile live (1 call)
            resp = client.token_info(token)
            a = (resp or {}).get("data")
            a = a[0] if isinstance(a, list) and a else a
            a = a.get("attributes", {}) if isinstance(a, dict) else {}
            if a:
                enrich = {**enrich, **profile(a), "_v": 3}
        except Exception:
            pass
    conf = store.conf_get(token)
    if conf is None and client is not None and os.environ.get("SOURCES_ENABLED", "true").lower() != "false":
        try:                                           # never checked yet: one cached, rate-limited lookup so the drawer is not empty
            cw = concept_of(r[3], r[2])
            conf = confirm_mod.Sources(store, client).check({
                "token": token, "symbol": r[2], "name": r[3], "theme": c["theme"], "coingecko_coin_id": enrich.get("coingecko_coin_id"),
                "sources": d.get("sources"), "concept_query": cw and cw["query"], "concept_word": cw and cw["word"]})
            store.conf_put(token, sid, conf)
        except Exception:
            conf = None
    tv = {"token": token, "symbol": r[2], "name": r[3], "score": r[4], "stage": r[5], "age_h": r[11], "liq": r[6], "vol_h1": r[7],
          "price": r[8], "fdv": d.get("fdv"), "sources": d.get("sources"), "n_pools": d.get("n_pools"), "confirmation": conf,
          "chg_h1": (d.get("chg") or {}).get("h1"), "flags": flags, "metrics": d.get("metrics", {}), "enrich": enrich,
          "theme": c["theme"], "theme_evidence": c["evidence"], "themes": [c["theme"]], "cg_categories": d.get("cg_categories", []), "velocity": trow[0]["velocity"]}
    nv_, th_ = _story(store, tv, allnarr, sid, now, conf), build_thesis(tv, allnarr)
    return {"token": token, "ca": token, "pool": r[1], "symbol": r[2], "name": r[3], "score": r[4], "stage": r[5], "liq": r[6],
            "vol_h1": r[7], "price": r[8], "flags": flags, "age_h": r[11],
            "detail": d, "enrich": enrich, "history": hist, "narratives": in_narr,
            "summary": explain_signal(tv), "narrative": nv_, "plain": plain.plain_view(nv_, th_, tv), "card": plain.card_fields(tv, nv_, th_["conviction"]), "thesis": th_,
            "ohlcv": pool_ohlcv(client, r[1]), "jupiter_link": swap_link(token), "attribution": "Data by Coingecko API"}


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
