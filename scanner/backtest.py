"""Signal backtester over Tailwind's own stored scans.

Event = the first scan in which a token's signal score reaches a threshold (40 / 50 / 60), grouped by the stage
it had at that moment. A baseline uses every token's first appearance in any scan (threshold 0).
Forward prices come from CoinGecko pool OHLCV (1-minute candles, Analyst plan) so tokens that dropped out of the
scanner, or died, are still measured (no survivorship bias). Only windows that have fully elapsed are counted.
Returns are reported gross and net of an assumed round-trip cost. Nothing is extrapolated or invented: cells with
few events are marked as such."""
from __future__ import annotations
import json, statistics, time
from collections import defaultdict
from datetime import datetime, timezone

HORIZONS = {"15m": 15 * 60, "1h": 3600, "4h": 4 * 3600}
THRESHOLDS = (0, 40, 50, 60)
COST_PCT = 1.0
MIN_N = 10            # below this a cell is shown but marked "small sample"

SCHEMA = """
CREATE TABLE IF NOT EXISTS candles(pool TEXT, t INTEGER, o REAL, h REAL, l REAL, c REAL, v REAL, PRIMARY KEY(pool, t));
CREATE TABLE IF NOT EXISTS candle_cover(pool TEXT PRIMARY KEY, max_end INTEGER, min_start INTEGER);
CREATE TABLE IF NOT EXISTS backtest_runs(id INTEGER PRIMARY KEY, ts TEXT, result TEXT);
"""


def _ts(s):
    return int(datetime.fromisoformat(s).timestamp())


def events(db, thresholds=THRESHOLDS):
    """First crossing per token per threshold, in scan order."""
    rows = db.execute("SELECT s.ts, g.token, g.pool, g.symbol, g.score, g.stage, g.price FROM signals g "
                      "JOIN scans s ON s.id=g.scan_id ORDER BY g.scan_id").fetchall()
    first: dict[tuple, dict] = {}
    for ts, tok, pool, sym, score, stage, price in rows:
        for th in thresholds:
            if score >= th and (th, tok) not in first:
                first[(th, tok)] = {"threshold": th, "token": tok, "pool": pool, "symbol": sym, "t": _ts(ts),
                                    "score": score, "stage": stage, "scan_price": price}
    return list(first.values())


def ensure_candles(db, client, evs, now=None, max_pools=400, log=lambda *a: None):
    """Fetch/extend 1m candles so every event's longest elapsed horizon is covered. Returns API calls made."""
    db.executescript(SCHEMA)
    now = int(now or time.time())
    need = defaultdict(lambda: [10**12, 0])            # pool -> [earliest start, latest end needed]
    for e in evs:
        end = min(now, e["t"] + max(HORIZONS.values()) + 60)
        n = need[e["pool"]]
        n[0], n[1] = min(n[0], e["t"] - 600), max(n[1], end)
    calls = 0
    for pool, (start, end) in list(need.items())[:max_pools]:
        cov = db.execute("SELECT max_end, min_start FROM candle_cover WHERE pool=?", (pool,)).fetchone()
        if cov and cov[0] >= end - 120 and cov[1] <= start:
            continue
        before, pages, lo = end, 0, None
        while pages < 3:
            resp = client.pool_ohlcv_range(pool, before)
            calls += 1; pages += 1
            lst = (((resp or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
            if lst:
                db.executemany("INSERT OR REPLACE INTO candles VALUES(?,?,?,?,?,?,?)", [(pool, *c[:6]) for c in lst])
                lo = min(c[0] for c in lst)
            if not lst or len(lst) < 1000 or lo <= start:
                break
            before = lo
        prev = db.execute("SELECT min_start FROM candle_cover WHERE pool=?", (pool,)).fetchone()
        db.execute("INSERT OR REPLACE INTO candle_cover VALUES(?,?,?)",
                   (pool, end, min(start, prev[0]) if prev and prev[0] else start))
        db.commit()
    log(f"backtest: candles checked for {len(need)} pools, {calls} OHLCV calls")
    return calls


def forward(db, e, now=None):
    """Forward return / drawdown / run-up for each elapsed horizon. None when not measurable."""
    now = int(now or time.time())
    cs = db.execute("SELECT t, h, l, c FROM candles WHERE pool=? AND t BETWEEN ? AND ? ORDER BY t",
                    (e["pool"], e["t"] - 600, e["t"] + max(HORIZONS.values()) + 60)).fetchall()
    before = [c for c in cs if c[0] <= e["t"]]
    entry = before[-1][3] if before and e["t"] - before[-1][0] <= 600 else e["scan_price"]
    if not entry:
        return None
    out = {"entry": entry}
    # A candle spanning >20x (high/low) or a >20x close-to-close jump is a liquidity pull / rug signature on these
    # pools; prices after it are not exitable. Conservatively book -100% from that candle on (never a windfall).
    rug_t, prev = None, entry
    for t, h, l, c in cs:
        if t <= e["t"]:
            prev = c
            continue
        if (l > 0 and h / l > 20) or (prev and (c / prev > 20 or c / prev < 0.05)):
            rug_t = t
            break
        prev = c
    for name, secs in HORIZONS.items():
        end = e["t"] + secs
        if end > now - 60:
            out[name] = None                            # window not finished yet - never extrapolate
            continue
        if rug_t is not None and rug_t <= end:
            closes = [c[3] for c in cs if e["t"] < c[0] < rug_t]
            out[name] = {"ret": -100.0, "dd": -100.0, "runup": (max(closes + [entry]) / entry - 1) * 100,
                         "traded": True, "liquidity_event": True}
            continue
        win = [c for c in cs if e["t"] < c[0] <= end]
        upto = [c for c in cs if c[0] <= end]
        if not upto:
            out[name] = None
            continue
        exitp = upto[-1][3]
        closes = [c[3] for c in win] + [exitp]          # closes, not wicks: what a trader could realistically get
        out[name] = {"ret": (exitp / entry - 1) * 100, "dd": (min(closes) / entry - 1) * 100,
                     "runup": (max(closes) / entry - 1) * 100, "traded": bool(win), "liquidity_event": False}
    return out


def _stats(xs):
    rets = [x["ret"] for x in xs]
    net = [r - COST_PCT for r in rets]
    return {"n": len(xs), "mean_ret": round(statistics.fmean(rets), 2), "median_ret": round(statistics.median(rets), 2),
            "mean_net": round(statistics.fmean(net), 2), "hit_rate_net": round(100 * sum(r > 0 for r in net) / len(net), 1),
            "avg_drawdown": round(statistics.fmean(x["dd"] for x in xs), 2), "worst_drawdown": round(min(x["dd"] for x in xs), 2),
            "avg_runup": round(statistics.fmean(x["runup"] for x in xs), 2),
            "liquidity_events": sum(1 for x in xs if x.get("liquidity_event")), "small_sample": len(xs) < MIN_N}


def run(db, client=None, now=None, fetch=True, log=lambda *a: None) -> dict:
    db.executescript(SCHEMA)
    now = int(now or time.time())
    evs = events(db)
    calls = ensure_candles(db, client, evs, now, log=log) if (client and fetch) else 0
    cells = defaultdict(list)
    measured = 0
    for e in evs:
        f = forward(db, e, now)
        if not f:
            continue
        for h in HORIZONS:
            if f.get(h):
                measured += 1
                cells[(e["threshold"], "ALL", h)].append(f[h])
                cells[(e["threshold"], e["stage"], h)].append(f[h])
    table = [{"threshold": th, "stage": st, "horizon": h, **_stats(xs)} for (th, st, h), xs in cells.items()]
    table.sort(key=lambda r: (r["threshold"], r["stage"] != "ALL", r["stage"], list(HORIZONS).index(r["horizon"])))
    span = db.execute("SELECT MIN(ts), MAX(ts), COUNT(*) FROM scans").fetchone()
    res = {"computed_at": datetime.now(timezone.utc).isoformat(), "history": {"first_scan": span[0], "last_scan": span[1], "scans": span[2]},
           "events": {str(th): sum(1 for e in evs if e["threshold"] == th) for th in THRESHOLDS},
           "measured_windows": measured, "cost_pct": COST_PCT, "min_n": MIN_N, "ohlcv_calls": calls,
           "method": "first crossing of score threshold per token; entry = 1m close at scan time (CoinGecko pool OHLCV); "
                     "exit = last 1m close at horizon; drawdown/run-up from 1m closes inside the window; a >20x candle (liquidity pull/rug) is booked as -100%; threshold 0 = baseline of all first appearances",
           "table": table, "attribution": "Data by Coingecko API"}
    db.execute("INSERT INTO backtest_runs(ts, result) VALUES(?,?)", (res["computed_at"], json.dumps(res)))
    db.commit()
    return res


def latest(db):
    db.executescript(SCHEMA)
    r = db.execute("SELECT result FROM backtest_runs ORDER BY id DESC LIMIT 1").fetchone()
    return json.loads(r[0]) if r else None


def format_table(res) -> str:
    L = [f"Tailwind signal backtest · history {res['history']['scans']} scans ({(res['history']['first_scan'] or '-')[:16]} -> {(res['history']['last_scan'] or '-')[:16]} UTC)",
         f"events (first crossings): " + ", ".join(f">={k}: {v}" if k != '0' else f"baseline: {v}" for k, v in res["events"].items()) +
         f" · measured windows: {res['measured_windows']} · net = gross - {res['cost_pct']}% assumed costs",
         f"{'Thr':>4} {'Stage':<9}{'Hzn':>4} {'n':>4} {'Mean':>8} {'Median':>8} {'MeanNet':>8} {'Hit%net':>8} {'AvgDD':>8} {'WorstDD':>8} {'AvgRunup':>9} {'Rugs':>5}"]
    for r in res["table"]:
        thr = "base" if r["threshold"] == 0 else f">={r['threshold']}"
        L.append(f"{thr:>4} {r['stage']:<9}{r['horizon']:>4} {r['n']:>4} {r['mean_ret']:>+7.1f}% {r['median_ret']:>+7.1f}% {r['mean_net']:>+7.1f}% "
                 f"{r['hit_rate_net']:>7.0f}% {r['avg_drawdown']:>+7.1f}% {r['worst_drawdown']:>+7.1f}% {r['avg_runup']:>+8.1f}% {r['liquidity_events']:>5}"
                 + ("  (small sample)" if r["small_sample"] else ""))
    if not res["table"]:
        L.append("No completed forward windows yet - keep the watcher running.")
    L.append("Means are dominated by a few memecoin outliers: read the median and hit rate first. Rugs = liquidity-pull candles booked as -100%.")
    L.append(f"Small samples (n<{res['min_n']}) are not evidence of an edge. Past results do not predict future returns. Data by Coingecko API.")
    return "\n".join(L)
