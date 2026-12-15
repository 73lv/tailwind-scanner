"""Alpha calls: calls made by the separate alpha-calls bot (Trade), pushed in by tools/push_alpha_calls.py.

POST /api/alpha/ingest (X-Ingest-Token, same secret as /api/xwatch/ingest) stores them; GET /api/alpha/calls lists them, newest first.
The free host wipes SQLite on every deploy, so the exporter always sends the full history and ingest upserts by (mint, called_at).
"""
from __future__ import annotations
import json, re, time

MAX_CALLS = 500                      # per request
MAX_BODY = 1_000_000
_MINT = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
DEAD_MULT = 0.3                      # current multiple at or under this = dead

SCHEMA = """CREATE TABLE IF NOT EXISTS alpha_calls(
  mint TEXT NOT NULL, called_at REAL NOT NULL, symbol TEXT, name TEXT, score REAL, tier TEXT,
  entry_mc REAL, cur_mc REAL, cur_mult REAL, peak_mc REAL, peak_mult REAL,
  peak_5m REAL, peak_15m REAL, peak_1h REAL, peak_6h REAL, peak_24h REAL,
  rug INTEGER DEFAULT 0, last_check REAL, x_handle TEXT, x_url TEXT, x_text TEXT, twitter TEXT,
  received_at REAL, PRIMARY KEY(mint, called_at))"""


def ensure(db):
    db.execute(SCHEMA)


def _f(x):
    try:
        v = float(x)
        return v if v == v and abs(v) < 1e15 else None
    except (TypeError, ValueError):
        return None


def _s(x, n):
    if x is None:
        return None
    s = re.sub(r"[\ud800-\udfff]", "", str(x))[:n]
    return s or None


def _url(u):
    u = _s(u, 300)
    return u if u and re.match(r"^https://(x\.com|twitter\.com|www\.x\.com)/", u) else None


def clean(c: dict) -> dict | None:
    if not isinstance(c, dict):
        return None
    mint = str(c.get("mint") or "")
    at = _f(c.get("called_at"))
    if not _MINT.fullmatch(mint) or not at or at <= 0:
        return None
    entry, peak, cur = _f(c.get("entry_mc")), _f(c.get("peak_mc")), _f(c.get("cur_mc"))
    peaks = {k: _f(c.get(k)) for k in ("peak_5m", "peak_15m", "peak_1h", "peak_6h", "peak_24h")}
    pm = _f(c.get("peak_mult"))
    if pm is None:
        cand = [v for v in peaks.values() if v is not None] + ([peak / entry] if peak and entry else [])
        pm = max(cand) if cand else None
    cm = _f(c.get("cur_mult"))
    if cm is None and cur and entry:
        cm = cur / entry
    return {"mint": mint, "called_at": at, "symbol": _s(c.get("symbol"), 40), "name": _s(c.get("name"), 80), "score": _f(c.get("score")),
            "tier": _s(c.get("tier"), 20), "entry_mc": entry, "cur_mc": cur, "cur_mult": cm, "peak_mc": peak, "peak_mult": pm, **peaks,
            "rug": 1 if c.get("rug") else 0, "last_check": _f(c.get("last_check")), "x_handle": _s(str(c.get("x_handle") or "").lstrip("@"), 40),
            "x_url": _url(c.get("x_url")), "x_text": _s(c.get("x_text"), 280), "twitter": _url(c.get("twitter"))}


def ingest(db, calls: list, now: float | None = None) -> dict:
    ensure(db)
    now = now or time.time()
    out = {"received": len(calls), "new": 0, "updated": 0, "rejected": 0}
    for raw in calls:
        c = clean(raw)
        if not c:
            out["rejected"] += 1
            continue
        had = db.execute("SELECT 1 FROM alpha_calls WHERE mint=? AND called_at=?", (c["mint"], c["called_at"])).fetchone()
        cols = list(c) + ["received_at"]
        db.execute(f"INSERT OR REPLACE INTO alpha_calls({','.join(cols)}) VALUES({','.join('?' * len(cols))})", [c[k] for k in c] + [now])
        out["updated" if had else "new"] += 1
    db.commit()
    return out


def status_of(r: dict) -> str | None:
    if r.get("rug"):
        return "rug"
    m = r.get("cur_mult")
    if m is not None and m <= DEAD_MULT:
        return "dead"
    return None


def list_calls(db, limit: int = 30) -> dict:
    ensure(db)
    db_rows = db.execute("SELECT * FROM alpha_calls ORDER BY called_at DESC LIMIT ?", (max(1, min(int(limit), 200)),))
    names = [d[0] for d in db_rows.description]
    rows = [dict(zip(names, r)) for r in db_rows.fetchall()]
    for r in rows:
        r["status"] = status_of(r)
        r["pump_url"] = "https://pump.fun/coin/" + r["mint"]
        r["dex_url"] = "https://dexscreener.com/solana/" + r["mint"]
        r.pop("received_at", None)
    n, last = db.execute("SELECT COUNT(*), MAX(received_at) FROM alpha_calls").fetchone()
    return {"calls": rows, "total": n, "last_push": last,
            "note": "Calls from Adam's separate alpha-calls bot (low-cap pump.fun coins, $2K-$20K at call time). Peaks are multiples of the call-time market cap."}
