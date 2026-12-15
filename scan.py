#!/usr/bin/env python3
"""Tailwind - rank Solana memecoins & narratives by early-momentum signal.

One-off scan:   python3 scan.py [--top 15] [--json out.json] [--md report.md]
Watch mode:     python3 scan.py --watch 300          (scan every 5 min, store history in SQLite)
History:        python3 scan.py --history "AI"       (narrative score/volume over time)
Env:            COINGECKO_API_KEY, COINGECKO_PLAN (pro|demo|auto)   -- works keyless (reduced coverage).
Data by Coingecko API.
"""
from __future__ import annotations
import argparse, json, os, signal, sys, time, traceback
from datetime import datetime, timezone, timedelta
from scanner.client import CoinGeckoOnchain, load_dotenv
from scanner.collect import collect
from scanner.scoring import score_pool
from scanner.narratives import detect, score_narratives
from scanner.themes import category_theme, ALL_THEMES, assign as assign_themes
from scanner import alerts
from scanner.categories import fetch_categories, discovery_ids
from scanner.enrich import enrich_rows
from scanner.store import Store
from scanner.paper import Ledger
from scanner import track
from scanner import backtest
from scanner.explain import explain_signal, explain_narrative, signal_view
from scanner.thesis import build_thesis, thesis_view, thesis_text, narrative_view
from scanner.coinstory import build_story, story_text
from scanner import confirm
from scanner import mcap
from scanner import hints
from scanner import lore

PROJECT = "Tailwind"
ATTRIBUTION = "Data by Coingecko API"
HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(HERE, "data", "tailwind.db")
LAGOS = timezone(timedelta(hours=1))


def money(x):
    if x is None:
        return "-"
    for d, s in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if abs(x) >= d:
            return f"${x/d:.1f}{s}"
    return f"${x:.0f}"


def age_str(h):
    return f"{h*60:.0f}m" if h < 1 else (f"{h:.1f}h" if h < 48 else f"{h/24:.1f}d")


def arrow(d):
    return "new" if d is None else f"{d:+.0f}"


def cap_cell(r):
    """'$48K FDV*' : market cap (or FDV when market cap is missing), '*' = Early; '?' when unknown (never a made-up number)."""
    v = r.get("cap_usd")
    return "?" if v is None else mcap.fmt(v) + (" FDV" if r.get("cap_kind") == "FDV" else "") + ("*" if r.get("cap_status") == "early" else "")


def run(args, store: Store, quiet=False):
    log = (lambda *a, **k: None) if quiet else print
    client = CoinGeckoOnchain(verbose=args.verbose)
    log(f"{PROJECT} — Solana early-narrative scanner")
    log(ATTRIBUTION)
    log(f"Scanning Solana via {client.mode} ...")
    keyed = client.mode != "coingecko-keyless"

    cats = fetch_categories(client) if keyed and not args.no_categories else []
    disc = discovery_ids(cats, args.discover) if cats else []
    rows, now = collect(client, top_pages=args.top_pages, new_pages=args.new_pages, category_ids=disc, log=log)
    if keyed:                                           # second discovery source: contract addresses found on X (queued by POST /api/xwatch/ingest)
        try:
            from scanner import xwatch
            xwatch.discover(client, store, rows, now, log=log)
        except Exception as e:                          # never break a scan
            log(f"  X search discovery unavailable: {type(e).__name__}")
        try:                                            # third discovery source (DISCOVERY_PUMP=1): pump.fun coins found the way the alpha-calls bot finds them
            from scanner import pumpdisc
            if pumpdisc.enabled():
                pumpdisc.discover(client, store, rows, now, log=log)
        except Exception as e:                          # never break a scan
            log(f"  pump.fun discovery unavailable: {type(e).__name__}")
    for r in rows:
        r["sig"] = score_pool(r)
        r["ca"] = r["token"]                              # contract address = the TOKEN mint (not the pool address, which is r["pool"])
    pool = [r for r in rows if r["liq"] >= args.min_liq]
    dropped = len(rows) - len(pool)
    mx, ea = mcap.caps()
    capn = mcap.mark(pool)                              # cap_usd / cap_kind (MCap or FDV) / cap_status on every row: all coins are stored and count for themes
    pool.sort(key=mcap.rank_key, reverse=True)          # picks (<= MAX_MCAP_USD) first, Early coins boosted; the rest after them

    enrich_calls = 0
    if keyed and not args.no_enrich:
        enrich_calls = enrich_rows(client, store, pool, top_n=args.enrich_top, log=log)      # spent on picks first
        pool.sort(key=mcap.rank_key, reverse=True)

    assign_themes(pool)                                 # keyword + CoinGecko-category theme for every coin (Viral is decided later, from the story evidence)
    smart_stats = {}
    if keyed and not os.environ.get("SMART_DISABLE"):   # smart wallets: tracked wallets in / out of each in-range coin (cached 30 min, capped calls per scan)
        from scanner import filter as filt
        from scanner import smartwallets
        smart_stats = smartwallets.collect(store, client, sorted([r for r in pool if filt.in_range(r)], key=lambda r: -r["sig"]["score"]), now, log=log)
        log(f"  smart wallets: {smart_stats['tracked']} tracked ({smart_stats['auto']} auto, {smart_stats['manual']} manual), {smart_stats['checked']} coin(s) checked "
            f"({smart_stats['cached']} cached), {smart_stats['boosted']} smart money in, {smart_stats['dumped']} sold, {smart_stats['calls']} API calls"
            + (f"; list rebuilt: {smart_stats['build']['wallets']} auto wallets from {smart_stats['build']['winners_fetched']} winners" if (smart_stats.get('build') or {}).get('built') else ""))
    H = hints.current()                                 # optional read-only narrative feed (NARRATIVE_HINTS_PATH); None when unset
    if keyed and not args.no_confirm:                   # off-chain confirmation: news / trending / social (cached, rate-limited, every source optional)
        from scanner import filter as filt
        confirm.confirm_rows(store, client, [r for r in pool if filt.in_range(r)], log=log)      # only the live cap window is worth the source calls
    if H:
        for r in pool:
            hints.apply(r, H, now)                      # attaches r['hint']; a counted strong hint becomes one 'Narrative watch' confirmation source
    lore_stats = {}
    if not args.no_lore:                                # the coin-specific story: X post it cites, website, Jupiter / DexScreener profile (cached 6 h, top N only, no CoinGecko credits)
        from scanner import filter as filt
        cands = sorted([r for r in pool if filt.in_range(r)], key=lambda r: -r["sig"]["score"])
        lore_stats = lore.collect(store, cands, now, log=log)
    lore.backdrop(store)                                # BTC / SOL 24h move for the narrative's market backdrop (one cached CoinGecko call per half hour)
    by_sym: dict[str, list] = {}
    for r in pool:
        by_sym.setdefault(r["symbol"].upper(), []).append(r)
    def _comps_of(rows):                                # themes + the scan peers that vamp / OG detection compares against
        return [{"symbol": r["symbol"], "cap": r.get("cap_usd"), "theme": r.get("theme"), "token": r["token"], "name": r.get("name"), "age_h": r.get("age_h"), "liq": r.get("liq"),
                 "tweets": [x["url"] for x in ((r.get("lore") or {}).get("tweets") or [])], "vol_h1": (r.get("vol") or {}).get("h1"),
                 **lore.comp_extra(r.get("name") or r["symbol"], r["symbol"], r.get("lore"), r.get("confirmation"))} for r in rows]
    comps = _comps_of(pool)
    nvir = nev = 0
    for r in pool:                                      # Viral is decided from the story evidence (fresh catalyst + trending signals), not from the name
        a_ = lore.assess(thesis_view(r), r.get("lore"), r.get("confirmation"), now, comps, copycats=len(by_sym[r["symbol"].upper()]) - 1)
        nev += lore.apply_evidence_theme(r, a_["evidence_theme"])      # the cited post / headlines / site decide the theme; the name is a fallback
        nvir += lore.apply_viral(r, a_["viral"])
    if nev or nvir:
        log(f"  themes from story evidence: {nev} coin(s) re-themed, {nvir} moved to Viral (fresh catalyst + trending signals)")
    comps = _comps_of(pool)
    narr = score_narratives(detect(pool))
    boosted = hints.boost_themes(narr, pool, H)         # active metas heat their themes (+5)
    hist = store.narrative_velocity(now, narr, lookback_min=args.lookback)
    store.token_velocity(now, pool, lookback_min=args.lookback)
    for n in narr:
        n["summary"] = explain_narrative(n)
    if H:
        hp = [r for r in pool if r.get("hint")]
        log(f"  narrative hints ({os.path.basename(H.path or '')}): {len([r for r in hp if r['hint']['level'] == 'strong'])} strong (exact address), "
            f"{len([r for r in hp if r['hint']['level'] == 'weak'])} weak (name / active meta), {len(H.metas)} active metas, {boosted} theme(s) heated")
    tlab = {n["narrative"]: (n.get("velocity") or {}).get("label") for n in narr}
    for r in pool:
        r["summary"] = explain_signal(signal_view(r))
        lv = lore.assess(thesis_view(r), r.get("lore"), r.get("confirmation"), now, comps, copycats=len(by_sym[r["symbol"].upper()]) - 1, theme_label=tlab.get(r.get("theme")))
        r["lore_view"], r["narr_strength"] = lv, lv["strength"]
        tv = thesis_view(r)
        prim = narrative_view(tv, narr)["primary"]
        r["narrative"] = build_story(
            {**tv, "scan_id": None}, store.token_history(r["token"]),
            [{"token": c["token"], "symbol": c["symbol"], "liq": c["liq"]} for c in by_sym[r["symbol"].upper()] if c["token"] != r["token"]],
            {"name": prim["name"], "rank": prim["rank"], "of": prim["of"], "label": prim["label"]} if prim else None, now)
        r["thesis"] = build_thesis(tv, narr)
        r["lore_view"]["thesis"]["conviction"] = r["thesis"]["conviction"]
        lore.finish_writeup(r["lore_view"], r["thesis"]["conviction"])         # the Thesis block quotes the final conviction
    picks = [r for r in pool if mcap.is_pick(r)]
    dist = {k: len([r for r in picks if r["narr_strength"] == k]) for k in ("STRONG", "EMERGING", "THIN", "NONE")}
    log(f"  narrative strength of the {len(picks)} picks: " + ", ".join(f"{lore.LABEL[k]} {v}" for k, v in dist.items()))
    picks.sort(key=lambda r: -(r["sig"]["score"] + lore.RANK_BOOST.get(r["narr_strength"], 0)))
    only_cg = set(client.sources_used) <= {"coingecko-pro", "coingecko-demo"}
    log(f"\n{len(rows)} unique tokens collected, {dropped} dropped (liquidity < {money(args.min_liq)}), "
        f"{client.calls} API calls ({enrich_calls} enrichment), sources: {client.sources_used}")
    cap_txt = "no cap" if mx == float("inf") else f"<= {money(mx)}"
    log(f"Market cap filter: {len(picks)} of {len(pool)} coins are picks ({cap_txt}; {capn['early']} early under {money(ea)}), {capn['above']} above the cap and {capn['unknown']} with no market cap / FDV are stored but hidden "
        f"(themes still count all {len(pool)}).")
    log(f"All calls served by CoinGecko API: {'YES' if only_cg and client.sources_used else 'NO (fallback used)'}")
    log(f"Scan time: {now.astimezone(LAGOS):%Y-%m-%d %H:%M} (Africa/Lagos) | history: {hist['history_scans']} prior scans, "
        f"velocity vs {args.lookback}m ago: {'available' if hist['ref_scan'] else 'collecting...'}\n")

    themes_ranked = [n for n in narr if not n.get("unthemed")]
    other = next((n for n in narr if n.get("unthemed")), None)
    if H and H.metas:
        log("ACTIVE METAS (from the narrative feed): " + " | ".join(hints._short(m) for m in H.metas[:10]))
    log("NARRATIVE THEMES (broad themes; every coin has ONE primary theme; see docs in README)")
    log(f"{'#':>2} {'Theme':<30}{'Score':>6} {'Tok':>4} {'Vol 1h':>9} {'Accel':>6} {'Early%':>6}  {'Velocity':<31}Leaders")
    for i, n in enumerate(themes_ranked[:args.top_narr], 1):
        lead = ", ".join(f"{s}({sc:.0f})" for s, sc, _ in n["top"][:3])
        v = n["velocity"]
        vtxt = "-" if not v else (v["label"] if v["new"] else f"{v['label']} {v['score_delta']:+.1f}pt {v['vol_pct']:+.0f}%vol")
        log(f"{i:>2} {n['narrative'][:29]:<30}{n['score']:>6.1f} {n['members']:>4} {money(n['vol_h1']):>9} "
            f"{n['vol_accel']:>6.2f} {n['early_share']*100:>5.0f}%  {vtxt:<31}{lead}")

    if other:
        log(f"   {other['narrative']}: {other['members']} tokens, {money(other['vol_h1'])} vol 1h (no theme matched; not ranked)")
    if cats:
        log("\nCOINGECKO CATEGORY MOMENTUM (all networks, 24h vol > $1M)  -> discovery: " + (", ".join(disc) or "none"))
        for c in cats[:5]:
            log(f"   {c['name'][:28]:<29} theme {(category_theme(c['id'], c['name']) or '-')[:20]:<20} vol1h {c['vol_chg_h1']:>+9.0f}%  vol6h {c['vol_chg_h6']:>+10.0f}%  24h vol {money(c['h24_volume'])}")

    log("\nTOP SIGNALS")
    dlabel = f"Δ{args.lookback}m"
    log(f"{'#':>2} {'Token':<13}{'MCap':>10}{'Score':>6} {dlabel:>5} {'Stage':<9}{'Age':>6} {'Liq':>8} {'Vol1h':>8} {'VolAcc':>6} {'Buy15m':>6} {'1h%':>6} {'Top10':>6}  {'Theme':<20} {'Confirm':<11}{'Flags':<26} CA (token mint)")
    for i, r in enumerate(picks[:args.top], 1):
        s, m, e = r["sig"], r["sig"]["metrics"], r.get("enrich", {})
        t10 = f"{e['top10_pct_ex_lp']:.0f}%" if e.get("top10_pct_ex_lp") is not None else "-"
        dv = (r.get("velocity") or {}).get("score_delta")
        log(f"{i:>2} {r['symbol'][:12]:<13}{cap_cell(r):>10}{s['score']:>6.1f} {arrow(dv) if r.get('velocity') else '-':>5} {s['stage']:<9}{age_str(r['age_h']):>6} "
            f"{money(r['liq']):>8} {money(r['vol']['h1']):>8} {m['vol_accel_15m_vs_1h']:>6.2f} "
            f"{m['buy_ratio_15m']*100:>5.0f}% {r['chg']['h1']:>+6.0f} {t10:>6}  {r['theme'][:20]:<20} {r['narrative']['confirmation']['status']:<11}{','.join(s['flags'])[:26]:<26} {r['ca']}")
    if not picks:
        log("   (no coin is at or under the market cap right now; raise MAX_MCAP_USD or use --max-mcap 0 to see the rest)")
    log("MCap = GeckoTerminal market_cap_usd; 'FDV' = fdv_usd used when market cap is missing (for pump.fun-style coins the whole supply circulates, so about the same); * = Early (under "
        + money(ea) + "), ranked higher.")
    if args.explain:
        log("\nIN PLAIN WORDS")
        for n in themes_ranked[:3]:
            log(f" • {n['summary']}")
        for r in picks[:5]:
            log(f" • {r['summary']}")
        log("\nCOIN NARRATIVE + THESIS (top signals; deterministic, built only from real fields, CoinGecko token info, stored snapshots and cited sources)")
        for r in picks[:args.explain_n]:
            log(story_text(r["narrative"]) + "\n")
            log(thesis_text(r["thesis"]) + "\n")
        log("  " + build_thesis(thesis_view(picks[0]), narr)["disclaimer"] if picks else "")
    log("\nStages: EARLY=young, accelerating, buyers in control; BUILDING=healthy momentum; REVIVAL=old pool re-igniting; MATURE=old/flat; EXTENDED=already ran; FADING=momentum dying.")
    log("Top10 = share held by top-10 non-LP holders. Δ = score change vs the lookback scan (default 30 min).")
    log(f"Not financial advice. Paper-trade first. {ATTRIBUTION} (https://www.coingecko.com/en/api).")

    out = {"project": PROJECT, "attribution": ATTRIBUTION, "scanned_at": now.isoformat(), "mode": client.mode,
           "sources": client.sources_used, "all_calls_coingecko": bool(only_cg and client.sources_used),
           "history": hist, "categories": cats[:10], "narratives": narr, "narrative_hints": hints.header(H, pool),
           "cap": {"max_mcap_usd": None if mx == float("inf") else mx, "early_mcap_usd": ea, "picks": len(picks), "coins": len(pool), **capn,
                   "note": mcap.NOTE_FDV},
           "signals": [{k: v for k, v in r.items()} for r in picks],                   # picks only (<= MAX_MCAP_USD); every coin is still stored in SQLite
           "above_cap": [{"symbol": r["symbol"], "ca": r["ca"], "cap_usd": r["cap_usd"], "cap_kind": r["cap_kind"], "cap_status": r["cap_status"], "score": r["sig"]["score"]}
                         for r in pool if not mcap.is_pick(r)]}
    prev_sid = store.latest_scan_id()
    prev_tokens = store.scan_tokens(prev_sid) if prev_sid else set()
    sid = store.save_scan(now, client.mode, pool, narr, cats, client.calls)
    if prev_sid and keyed:
        try:
            from scanner import callsbot, filter as _filt
            fresh = [r for r in pool if r.get("token") not in prev_tokens and _filt.in_range(r)]
            if fresh:
                callsbot.announce_rows(store, fresh, source="scan")
        except Exception:
            pass
    if keyed:                                           # mark paper trades + enforce TP/SL/max-hold each scan
        try:
            out["paper"] = Ledger(store).mark(client, min_interval_s=0)
        except Exception as e:
            out["paper"] = {"error": type(e).__name__}
    if keyed:                                           # optional social alerts: OFF unless ALERTS_ENABLED=true; dry-run unless ALERTS_DRY_RUN=false
        try:
            out["alerts"] = alerts.process_scan(store.db, alerts.Config(), pool, narr, sid, now, log=lambda m: print(m, flush=True))
        except Exception as e:
            out["alerts"] = {"error": type(e).__name__}
            print(f"[alerts] error {type(e).__name__}", flush=True)
    if keyed:                                           # auto track record: paper-trade every Watch / Strong pick, mark, exit by the fixed rules, reply to the alert with the result
        try:
            acfg = alerts.Config()
            out["track"], tr_ = track.run_scan(store.db, client, pool, now, acfg.min_score, tuple(acfg.channel_tiers))
            out["track"]["followups"] = alerts.paper_followups(store.db, acfg, tr_, now, log=lambda m: print(m, flush=True))
        except Exception as e:
            out["track"] = {"error": type(e).__name__}
            print(f"[track] error {type(e).__name__}: {str(e)[:120]}", flush=True)
    if args.json:
        json.dump(out, open(args.json, "w"), indent=2, default=str)
    if args.md:
        write_md(args.md, out, picks, narr, cats, now, args)
    out["smart_wallets"] = smart_stats
    out["scan_id"], out["api_calls"] = sid, client.calls
    return out


def write_md(path, out, pool, narr, cats, now, args):
    L = [f"# {PROJECT} report",
         f"*{now.astimezone(LAGOS):%Y-%m-%d %H:%M} Africa/Lagos · source: {out['mode']}*",
         f"*{ATTRIBUTION}*", "",
         "## Narrative themes", "| # | Theme | Score | Tokens | Vol 1h | Accel | Velocity | Leaders |", "|--|--|--|--|--|--|--|--|"]
    for i, n in enumerate([x for x in narr if not x.get("unthemed")][:args.top_narr], 1):
        v = n.get("velocity")
        vtxt = "-" if not v else (v["label"] if v["new"] else f"{v['label']} {v['score_delta']:+.1f}pt")
        L.append(f"| {i} | {n['narrative']} | {n['score']} | {n['members']} | {money(n['vol_h1'])} | {n['vol_accel']} | {vtxt} | "
                 + ", ".join(f"{s} ({sc:.0f})" for s, sc, _ in n["top"][:3]) + " |")
    oth = next((n for n in narr if n.get("unthemed")), None)
    if oth:
        L.append(f"\n*{oth['narrative']}: {oth['members']} tokens, {money(oth['vol_h1'])} vol 1h (no theme matched, not ranked).*")
    if cats:
        L += ["", "## CoinGecko category momentum", "| Category | Theme | Vol 1h chg | Vol 6h chg | 24h volume |", "|--|--|--|--|--|"]
        L += [f"| {c['name']} | {category_theme(c['id'], c['name']) or '-'} | {c['vol_chg_h1']:+.0f}% | {c['vol_chg_h6']:+.0f}% | {money(c['h24_volume'])} |" for c in cats[:5]]
    L += ["", "## Signals", "| # | Token | CA (token mint) | MCap | Theme | Confirmed | Score | Δ | Stage | Age | Liquidity | Vol 1h | Vol accel | Buy% 15m | Top10 holders | Flags |",
          "|--|--|--|--|--|--|--|--|--|--|--|--|--|--|--|--|"]
    for i, r in enumerate(pool[:args.top], 1):
        s, m, e = r["sig"], r["sig"]["metrics"], r.get("enrich", {})
        t10 = f"{e['top10_pct_ex_lp']:.0f}%" if e.get("top10_pct_ex_lp") is not None else "-"
        dv = (r.get("velocity") or {}).get("score_delta")
        L.append(f"| {i} | [{r['symbol']}]({r['url']}) | `{r['ca']}` | {cap_cell(r)} | {r['theme']} | {r['narrative']['confirmation']['status']} | {s['score']} | {arrow(dv) if r.get('velocity') else '-'} | {s['stage']} | {age_str(r['age_h'])} | "
                 f"{money(r['liq'])} | {money(r['vol']['h1'])} | {m['vol_accel_15m_vs_1h']} | {m['buy_ratio_15m']*100:.0f}% | {t10} | {', '.join(s['flags'])} |")
    L += ["", f"*MCap = GeckoTerminal market_cap_usd; **FDV** = fdv_usd, used when market cap is missing (for pump.fun-style coins the whole supply circulates, so it is about the market cap); `*` = Early (under {money(mcap.caps()[1])}); `?` = unknown, never guessed. "
              f"Only coins at or under {('no cap' if mcap.caps()[0] == float('inf') else money(mcap.caps()[0]))} are listed: {out['cap']['picks']} of {out['cap']['coins']} coins this scan; the rest are stored but hidden.*",
          "", "## Coin narrative and thesis (top signals)"]
    for r in pool[:min(args.top, 5)]:
        th, nv = r["thesis"], r["narrative"]
        L += ["", f"### {r['symbol']} · {th['conviction']} · {nv['confirmation']['status']}", f"*{nv['hook']}*", "", f"**CA (token mint):** `{r['ca']}`", "",
              f"**{mcap.label(r.get('cap_kind'))}:** {cap_cell(r)}" + (" · Early" if r.get("cap_status") == "early" else ""), "",
              "**Narrative:** " + nv["paragraph"], "", "**What it is:** " + nv["what"]["text"]]
        if r.get("hint"):
            L += ["", f"**Narrative watch ({r['hint']['level']}, {r['hint']['label']}):** " + (r["hint"].get("risk_text") or r["hint"].get("story") or "")]
        L += ["", "**Why now**"] + [f"- {w['text']}" for w in nv["why_now"]]
        L += ["", "**Attention**"] + [f"- {a['text']}" + (" **(risk)**" if a.get("risk") else "") for a in nv["attention"]]
        L += ["", "**Story arc:** " + nv["arc"]["text"], "", "**Confirmation:** " + nv["confirmation_text"]]
        L += [f"- {x['label']} ({x['kind']}): [{x['title']}]({x['url']}) · {x['source']}" for x in nv["confirmation"].get("sources") or []]
        L += [f"- context, not about this coin: [{x['title']}]({x['url']}) · {x['source']}" for x in nv["confirmation"].get("context") or []]
        L += ["", f"*{nv['theme_line']}*" + (" · not available: " + ", ".join(nv["missing"]) if nv["missing"] else ""), "",
              f"**Conviction:** {th['conviction']} ({'; '.join(th['conviction_basis'])})", ""]
        for title, k in (("Bull case", "bull"), ("Bear case / risks", "bear"), ("Confirms", "confirm"), ("Invalidates", "invalidate")):
            L += [f"**{title}**"] + [f"- {x}" for x in th[k]] + [""]
    L += ["_Thesis: deterministic, from real scan fields only. Not financial advice. Paper trade first._"]
    L += ["", "## In plain words"] + [f"- {n['summary']}" for n in [x for x in narr if not x.get("unthemed")][:3]] + [f"- {r['summary']}" for r in pool[:5]]
    L += ["", f"_{ATTRIBUTION}. Not financial advice. Paper trade first._", ""]
    open(path, "w").write("\n".join(L))


def watch(args):
    """Scan forever every args.watch seconds. Quiet one-line logs, survives errors, stops on SIGTERM/SIGINT."""
    stop = {"flag": False}
    for sg in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sg, lambda *_: stop.update(flag=True))
    pidfile = os.path.join(HERE, "data", "watch.pid")
    open(pidfile, "w").write(str(os.getpid()))
    store = Store(args.db)
    ts = lambda: datetime.now(LAGOS).strftime("%Y-%m-%d %H:%M:%S")
    c0 = CoinGeckoOnchain()
    print(f"[{ts()} Lagos] Tailwind watch started pid={os.getpid()} interval={args.watch}s mode={c0.mode} db={args.db}", flush=True)
    usage = c0.key_usage()
    if usage:
        print(f"[{ts()}] plan={usage['plan']} rpm={usage['rate_limit_request_per_minute']} "
              f"credits_remaining={usage['current_remaining_monthly_calls']}/{usage['monthly_call_credit']}", flush=True)
    try:
        while not stop["flag"]:
            t0 = time.time()
            try:
                out = run(args, store, quiet=True)
                if out["scan_id"] % 12 == 0:                 # refresh the backtest about once an hour
                    try:
                        bt = backtest.run(store.db, CoinGeckoOnchain())
                        print(f"[{ts()}] backtest refreshed: measured_windows={bt['measured_windows']} ohlcv_calls={bt['ohlcv_calls']}", flush=True)
                    except Exception as e:
                        print(f"[{ts()}] backtest error {type(e).__name__}", flush=True)
                top = out["signals"][0] if out["signals"] else None
                tn = next((n for n in out["narratives"] if not n.get("unthemed")), None)
                print(f"[{ts()}] scan#{out['scan_id']} tokens={len(out['signals'])} calls={out['api_calls']} cg_only={out['all_calls_coingecko']} "
                      f"top_signal={top['symbol'] if top else '-'}({top['sig']['score'] if top else 0}) "
                      f"top_narrative={tn['narrative'] if tn else '-'}({tn['score'] if tn else 0})", flush=True)
            except Exception as e:                       # never die on a transient error
                print(f"[{ts()}] ERROR {type(e).__name__}: {str(e)[:200]}", flush=True)
                traceback.print_exc(limit=3)
            next_at = t0 + args.watch                    # fixed deadline: one scan per interval, regardless of scan time
            while not stop["flag"] and time.time() < next_at:
                time.sleep(1)
    finally:
        print(f"[{ts()}] Tailwind watch stopped", flush=True)
        try:
            os.remove(pidfile)
        except OSError:
            pass


def ledger_cli(args):
    store = Store(args.db)
    led = Ledger(store)
    c = CoinGeckoOnchain()
    if c.mode != "coingecko-keyless":
        led.mark(c)
    sm = led.summary()
    print(f"{PROJECT} paper ledger: {sm['open']} open, {sm['closed']} closed, win rate {sm['win_rate'] if sm['win_rate'] is not None else '-'}%, "
          f"realized ${sm['realized_usd_net']:+,.2f}, unrealized ${sm['unrealized_usd_net']:+,.2f} (net of {sm['fee_assumption_pct']}% assumed costs)")
    print(f"{'ID':>3} {'Token':<12}{'Status':<8}{'Opened (Lagos)':<17}{'Size':>9} {'Entry':>12} {'Last/Exit':>12} {'P&L net':>8}  Rules / exit")
    for t in led.list():
        o = datetime.fromisoformat(t["opened_at"]).astimezone(LAGOS)
        px = t["exit_price"] if t["status"] == "closed" else t["last_price"]
        rule = t["exit_reason"] or f"TP +{t['tp_pct']:g}% / SL -{t['sl_pct']:g}% / {t['max_hold_h']:g}h"
        print(f"{t['id']:>3} {(t['symbol'] or '?')[:11]:<12}{t['status']:<8}{o:%m-%d %H:%M}      ${t['size_usd']:>8,.0f} "
              f"{t['entry_price']:>12.4g} {px:>12.4g} {t['pnl_pct_net']:>+7.1f}%  {rule}")
    print(f"\nPaper trades only - no real orders. Prices: {ATTRIBUTION}.")


def test_alert(args):
    """Render (and, only if ALERTS_DRY_RUN=false with credentials, send) ONE sample alert for the current top signal."""
    from scanner.dashboard_data import token_detail
    store = Store(args.db)
    cfg = alerts.Config()
    from scanner.dashboard_data import top_pick
    picks_ = top_pick(store, 1)
    if not picks_:
        print("No pick under the market cap in the latest scan (or no scans stored yet): run `python3 scan.py` first."); return
    td = token_detail(store, CoinGeckoOnchain(), picks_[0])
    card = alerts.make_card(alerts.detail_view(td), cfg)
    chans = alerts.CHANNELS if args.test_alert == "all" else [args.test_alert]
    live = set(cfg.live_channels())
    for ch in chans:
        r = alerts.render_all(card, "new_cross", None, [ch], cfg)[ch]
        mode = "LIVE SEND" if ch in live else ("DRY-RUN (not sent)" if cfg.dry_run else "NOT SENT (channel disabled or credentials missing)")
        print(f"\n===== {ch} · {mode} =====")
        print(r["text"] if "text" in r else json.dumps(r, indent=2, ensure_ascii=False))
        if r.get("buttons"):
            print("  buttons: " + " | ".join(f"[{b['text']}]({b['url']})" for b in r["buttons"][0]))
        if ch in live:
            print("  result:", alerts.send(ch, r, cfg)[0])
    print(f"\n{alerts.DISCLAIMER} {alerts.ATTRIB}.")


def history(args):
    store = Store(args.db)
    st = store.stats()
    print(f"{PROJECT} history DB: {st['scans']} scans, {st['signals']} signal rows, {st['first']} -> {st['last']}")
    if args.history and args.history != "-":
        print(f"\nNarratives matching '{args.history}' (newest first):")
        for ts, sc, mem, vol in store.narrative_history(args.history):
            t = datetime.fromisoformat(ts).astimezone(LAGOS)
            print(f"  {t:%m-%d %H:%M}  score {sc:5.1f}  tokens {mem}  vol1h {money(vol)}")
    print(f"\n{ATTRIBUTION}")


def build_parser():
    ap = argparse.ArgumentParser(prog="tailwind", description="Tailwind — Solana early-narrative scanner. Data by Coingecko API.")
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--top-narr", type=int, default=8)
    ap.add_argument("--top-pages", type=int, default=3, help="pages of top-by-volume pools to also scan (reaches the Average and Higher cap tiers)")
    ap.add_argument("--min-liq", type=float, default=1000, help="liquidity floor in USD (kept low so $2K–$20K cap coins are not dropped; LOW_LIQ / THIN_LIQ flags still apply)")
    ap.add_argument("--new-pages", type=int, default=5, help="pages of newest Solana pools to scan (20 pools each): sub-$100K coins are mostly new")
    ap.add_argument("--max-mcap", type=float, default=None, help="override MAX_MCAP_USD (0 = no cap)")
    ap.add_argument("--enrich-top", type=int, default=25, help="token info + holders for the top N (Analyst)")
    ap.add_argument("--no-enrich", action="store_true"); ap.add_argument("--no-lore", action="store_true", help="skip the per-coin story research (X post, website, Jupiter / DexScreener profile)"); ap.add_argument("--no-confirm", action="store_true", help="skip the off-chain news/social confirmation layer"); ap.add_argument("--no-categories", action="store_true")
    ap.add_argument("--discover", type=int, default=3, help="extra candidate pools from top N momentum categories")
    ap.add_argument("--lookback", type=int, default=30, help="velocity lookback in minutes")
    ap.add_argument("--db", default=DB_PATH)
    ap.add_argument("--json"); ap.add_argument("--md")
    ap.add_argument("--watch", type=int, default=0, help="scan every N seconds (e.g. 300) and store history")
    ap.add_argument("--history", nargs="?", const="-", help="show stored history stats / theme history matching NAME (e.g. Animal)")
    ap.add_argument("--test-alert", choices=alerts.CHANNELS + ["all"], help="render one sample alert for the top signal (dry-run unless ALERTS_DRY_RUN=false and credentials are set)")
    ap.add_argument("--explain-n", type=int, default=3, help="how many top signals get the full thesis with --explain (default 3)")
    ap.add_argument("--explain", action="store_true", help="print plain-language summaries of the top narratives and signals")
    ap.add_argument("--backtest", action="store_true", help="backtest stored signals with CoinGecko pool OHLCV")
    ap.add_argument("--ledger", action="store_true", help="show the paper-trade ledger (marks open trades)")
    ap.add_argument("--verbose", action="store_true")
    return ap


if __name__ == "__main__":
    load_dotenv(os.path.join(HERE, ".env"))
    ap = build_parser()
    a = ap.parse_args()
    if a.backtest:
        st = Store(a.db)
        c = CoinGeckoOnchain()
        print(backtest.format_table(backtest.run(st.db, c if c.mode != "coingecko-keyless" else None, log=print)))
    elif a.test_alert:
        test_alert(a)
    elif a.ledger:
        ledger_cli(a)
    elif a.history is not None:
        history(a)
    elif a.watch:
        watch(a)
    else:
        run(a, Store(a.db))
