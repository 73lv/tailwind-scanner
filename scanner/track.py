"""Auto track record: every Watch / Strong pick is paper-traded automatically and the results are public.

A call opens the first time a coin clears the alert bar (conviction Watch or Strong, score at or above ALERTS_MIN_SCORE, stage not
Already-pumped / Losing-steam, a story found, a known price and market cap, a cap tier the shared alerts cover). One call per coin, ever.
Entry = the scan price and market cap at that moment. Exits are rules, fixed in advance, applied to each scan's own numbers:
  confirm   price is +50% or more (the level every alert's 'Confirms' line points at)             -> take profit
  kill      liquidity under 60% of entry (the 'Exit' line), or price -40% or worse, or a DUMPING / HONEYPOT flag
  time      24 hours after entry, at the latest scan price
  lost      the coin left the scans for 3 hours: closed at the last price we saw (it is labelled as such, and it flatters a rug)
Exit prices are the first scan that shows the trigger, so a fast move can overshoot. Returns are net of an assumed 1% round-trip cost
(real small-cap slippage is usually higher). No real trades, no wallet, nothing is invented: missing price or cap means no call.

The database is wiped on every deploy of the free Render plan, so a seed file (seed/track_seed.json, exported from the scan history of the
box's own watcher with scripts/export_track_seed.py) is loaded when the table is empty. Seeded calls are marked."""
from __future__ import annotations
import json, os, statistics
from datetime import datetime, timezone, timedelta

TARGET_PCT = 50.0
STOP_PCT = -40.0
LIQ_KILL = 0.6
HOLD_H = 24.0
LOST_H = 3.0
FEE_PCT = 1.0
MIN_N = 10                         # fewer closed calls than this: the panel says the sample is small
BAD_STAGES = ("EXTENDED", "FADING")
LABEL = {"HIGH": "Strong", "MEDIUM": "Watch"}
SEED_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "seed", "track_seed.json")

SCHEMA = """
CREATE TABLE IF NOT EXISTS auto_calls(
  id INTEGER PRIMARY KEY, token TEXT NOT NULL UNIQUE, symbol TEXT, name TEXT, theme TEXT, label TEXT, score REAL, stage TEXT, alert_id INTEGER,
  opened_at TEXT NOT NULL, entry_price REAL NOT NULL, entry_cap REAL, entry_liq REAL,
  last_price REAL, last_cap REAL, last_liq REAL, last_seen TEXT, max_price REAL, min_price REAL,
  status TEXT NOT NULL DEFAULT 'open', closed_at TEXT, exit_price REAL, exit_cap REAL, exit_reason TEXT, exit_kind TEXT, seeded INTEGER DEFAULT 0, reported INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS ix_auto_status ON auto_calls(status, id);
"""


def _dt(s):
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def snap_from_row(r: dict) -> dict:
    """A scan row (scan.py) -> the few numbers the tracker needs."""
    return {"token": r["token"], "symbol": r.get("symbol"), "name": r.get("name"), "price": r.get("price_usd"), "cap": r.get("cap_usd"), "liq": r.get("liq"),
            "flags": list((r.get("sig") or {}).get("flags") or []), "stage": (r.get("sig") or {}).get("stage"), "score": (r.get("sig") or {}).get("score"),
            "theme": r.get("theme")}


def eligible(r: dict, min_score: float = 60.0, tiers=("low",)) -> str | None:
    """'Strong' / 'Watch' when the scan row clears the alert bar, else None."""
    conv = ((r.get("thesis") or {}).get("conviction"))
    sig = r.get("sig") or {}
    if conv not in LABEL or r.get("narr_strength") == "NONE":
        return None
    if (sig.get("score") or 0) < min_score or sig.get("stage") in BAD_STAGES:
        return None
    if not r.get("price_usd") or not r.get("cap_usd") or not r.get("liq"):
        return None
    if (r.get("cap_tier") or ("low" if "cap_status" not in r else None)) not in tiers:
        return None
    return LABEL[conv]


def net(entry, px):
    return max(-100.0, round((px / entry - 1) * 100 - FEE_PCT, 2))


class Tracker:
    def __init__(self, db):
        self.db = db
        db.executescript(SCHEMA)
        db.commit()

    # ------------------------------------------------------------------ writes
    def open_call(self, s: dict, label: str, now: datetime, alert_id=None, seeded=0) -> int | None:
        if not (s.get("price") and s.get("liq")):
            return None
        if self.db.execute("SELECT 1 FROM auto_calls WHERE token=?", (s["token"],)).fetchone():
            return None
        cur = self.db.execute(
            "INSERT INTO auto_calls(token,symbol,name,theme,label,score,stage,alert_id,opened_at,entry_price,entry_cap,entry_liq,last_price,last_cap,last_liq,last_seen,max_price,min_price,seeded) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (s["token"], s.get("symbol"), s.get("name"), s.get("theme"), label, s.get("score"), s.get("stage"), alert_id, now.isoformat(), s["price"], s["cap"], s["liq"],
             s["price"], s["cap"], s["liq"], now.isoformat(), s["price"], s["price"], seeded))
        self.db.commit()
        return cur.lastrowid

    def on_scan(self, snaps: dict, now: datetime) -> list[dict]:
        """Mark every open call against this scan and apply the exit rules. Returns the calls that closed now."""
        closed = []
        for c in self.open_calls():
            s = snaps.get(c["token"])
            held_h = (now - _dt(c["opened_at"])).total_seconds() / 3600
            reason = kind = None
            px, cap, liq = c["last_price"], c["last_cap"], c["last_liq"]
            if s and s.get("price"):
                px, liq = s["price"], s.get("liq") or c["last_liq"]
                cap = s.get("cap") or (c["entry_cap"] * px / c["entry_price"] if c["entry_cap"] else None)
                hi, lo = max(c["max_price"] or px, px), min(c["min_price"] or px, px)
                self.db.execute("UPDATE auto_calls SET last_price=?,last_cap=?,last_liq=?,last_seen=?,max_price=?,min_price=? WHERE id=?",
                                (px, cap, liq, now.isoformat(), hi, lo, c["id"]))
                ret = (px / c["entry_price"] - 1) * 100
                fl = set(s.get("flags") or [])
                if "HONEYPOT" in fl:
                    reason, kind = "kill: HONEYPOT flag appeared", "kill"
                elif c["entry_liq"] and liq is not None and liq < LIQ_KILL * c["entry_liq"]:
                    reason, kind = "kill: liquidity fell under 60% of entry", "kill"
                elif ret <= STOP_PCT:
                    reason, kind = f"kill: price {ret:+.0f}%, past the -40% line", "kill"
                elif "DUMPING" in fl:
                    reason, kind = "kill: DUMPING flag (down 30%+ in an hour)", "kill"
                elif ret >= TARGET_PCT:
                    reason, kind = f"confirmed: price {ret:+.0f}%, past the +50% line", "target"
            if not reason and held_h >= HOLD_H:
                reason, kind = "time stop: 24 hours after the call", "time"
            if not reason and not (s and s.get("price")) and c["last_seen"] and (now - _dt(c["last_seen"])).total_seconds() / 3600 >= LOST_H:
                reason, kind = "left the scans: closed at the last price seen", "lost"
            if reason:
                self.db.execute("UPDATE auto_calls SET status='closed',closed_at=?,exit_price=?,exit_cap=?,exit_reason=?,exit_kind=? WHERE id=?",
                                (now.isoformat(), px, cap, reason, kind, c["id"]))
                closed.append(self.get(c["id"]))
        self.db.commit()
        return closed

    def link_alerts(self, now_iso: str):
        """Attach the alert that fired for a coin (new signal / upgrade) to its call, so a result can be sent as a follow-up."""
        try:
            for aid, tok in self.db.execute("SELECT id, token FROM alerts WHERE ts=? AND trigger IN ('new_cross','conviction_up') AND token IS NOT NULL", (now_iso,)).fetchall():
                self.db.execute("UPDATE auto_calls SET alert_id=? WHERE token=? AND alert_id IS NULL", (aid, tok))
            self.db.commit()
        except Exception:
            pass                                           # no alerts table yet

    # ------------------------------------------------------------------ reads
    def _row(self, r, cols):
        return self._view(dict(zip(cols, r)))

    @staticmethod
    def _view(t: dict) -> dict:
        px = t["exit_price"] if t["status"] == "closed" else t["last_price"]
        t["return_pct"] = net(t["entry_price"], px) if px else None
        t["gross_pct"] = round((px / t["entry_price"] - 1) * 100, 2) if px else None
        t["peak_pct"] = round((t["max_price"] / t["entry_price"] - 1) * 100, 1) if t.get("max_price") else None
        t["held_h"] = round(((_dt(t["closed_at"]) if t["closed_at"] else datetime.now(timezone.utc)) - _dt(t["opened_at"])).total_seconds() / 3600, 1)
        return t

    def _q(self, where="", args=(), order="id DESC", limit=1000):
        r = self.db.execute(f"SELECT * FROM auto_calls {where} ORDER BY {order} LIMIT ?", (*args, limit))
        cols = [c[0] for c in r.description]
        return [self._row(x, cols) for x in r.fetchall()]

    def get(self, cid):
        x = self._q("WHERE id=?", (cid,))
        return x[0] if x else None

    def open_calls(self):
        return self._q("WHERE status='open'", order="id")

    def closed_calls(self, limit=200):
        return self._q("WHERE status='closed'", order="closed_at DESC", limit=limit)

    def summary(self) -> dict:
        cl, op = self.closed_calls(10_000), self.open_calls()
        rets = [c["return_pct"] for c in cl if c["return_pct"] is not None]
        wins = [r for r in rets if r > 0]
        best = max(cl, key=lambda c: c["return_pct"], default=None)
        worst = min(cl, key=lambda c: c["return_pct"], default=None)
        orets = [c["return_pct"] for c in op if c["return_pct"] is not None]

        def grp(lbl):
            rr = [c["return_pct"] for c in cl if c["label"] == lbl]
            return {"closed": len(rr), "win_rate": round(100 * sum(r > 0 for r in rr) / len(rr), 1) if rr else None, "avg_return": round(sum(rr) / len(rr), 1) if rr else None}
        first = self.db.execute("SELECT MIN(opened_at) FROM auto_calls").fetchone()[0]
        return {"closed": len(cl), "open": len(op), "wins": len(wins), "win_rate": round(100 * len(wins) / len(rets), 1) if rets else None,
                "avg_return": round(sum(rets) / len(rets), 1) if rets else None, "median_return": round(statistics.median(rets), 1) if rets else None,
                "best": {"symbol": best["symbol"], "return_pct": best["return_pct"]} if best else None,
                "worst": {"symbol": worst["symbol"], "return_pct": worst["return_pct"]} if worst else None,
                "open_avg_return": round(sum(orets) / len(orets), 1) if orets else None,
                "by_label": {"Strong": grp("Strong"), "Watch": grp("Watch")},
                "seeded": self.db.execute("SELECT COUNT(*) FROM auto_calls WHERE seeded=1").fetchone()[0], "since": first,
                "small_sample": len(rets) < MIN_N, "rules": rules(), "fee_pct": FEE_PCT}

    # ------------------------------------------------------------------ seed
    def export(self) -> dict:
        keep = ("token", "symbol", "name", "theme", "label", "score", "stage", "opened_at", "entry_price", "entry_cap", "entry_liq", "last_price", "last_cap", "last_liq", "last_seen",
                "max_price", "min_price", "status", "closed_at", "exit_price", "exit_cap", "exit_reason", "exit_kind")
        return {"version": 1, "note": "Auto-paper-trade calls replayed from the box's own scan history. Public token data only.",
                "calls": [{k: c[k] for k in keep} for c in self._q(order="id", limit=100000)]}

    def load_seed(self, path=SEED_PATH) -> int:
        """Fill an empty table from the seed file (the Render database is wiped on every deploy). Never overwrites a live call."""
        if self.db.execute("SELECT COUNT(*) FROM auto_calls").fetchone()[0] or not os.path.exists(path):
            return 0
        try:
            calls = json.load(open(path)).get("calls") or []
        except Exception:
            return 0
        n = 0
        for c in calls:
            try:
                self.db.execute(
                    "INSERT OR IGNORE INTO auto_calls(token,symbol,name,theme,label,score,stage,opened_at,entry_price,entry_cap,entry_liq,last_price,last_cap,last_liq,last_seen,max_price,min_price,"
                    "status,closed_at,exit_price,exit_cap,exit_reason,exit_kind,seeded,reported) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,1)",
                    tuple(c.get(k) for k in ("token", "symbol", "name", "theme", "label", "score", "stage", "opened_at", "entry_price", "entry_cap", "entry_liq", "last_price", "last_cap", "last_liq",
                                             "last_seen", "max_price", "min_price", "status", "closed_at", "exit_price", "exit_cap", "exit_reason", "exit_kind")))
                n += 1
            except Exception:
                continue
        self.db.commit()
        return n

    def follow_ups(self) -> list[dict]:
        """Closed calls whose result has not been announced yet (alerts send a '+42% since alert' reply for them)."""
        return [c for c in self._q("WHERE status='closed' AND reported=0 AND seeded=0", order="id") if c.get("alert_id")]

    def mark_reported(self, cid):
        self.db.execute("UPDATE auto_calls SET reported=1 WHERE id=?", (cid,))
        self.db.commit()


def run_scan(db, client, rows: list, now: datetime, min_score: float = 60.0, tiers=("low",), seed_path=SEED_PATH) -> tuple[dict, "Tracker"]:
    """One scan's worth of tracking: open new calls, mark the open ones (a coin that left the scans is priced from CoinGecko), apply the exits."""
    tr = Tracker(db)
    seeded = tr.load_seed(seed_path) if seed_path else 0
    opened = 0
    for r in sorted(rows, key=lambda r: -((r.get("sig") or {}).get("score") or 0)):
        lab = eligible(r, min_score, tiers)
        if lab and tr.open_call(snap_from_row(r), lab, now):
            opened += 1
    snaps = {r["token"]: snap_from_row(r) for r in rows}
    missing = [c["token"] for c in tr.open_calls() if not (snaps.get(c["token"]) or {}).get("price")]
    if missing and client is not None:
        try:
            for tok, px in client.token_prices(missing).items():
                snaps[tok] = {"token": tok, "price": px}
        except Exception:
            pass                                           # no price now: the call stays as it was, and is closed as 'left the scans' after 3 hours
    closed = tr.on_scan(snaps, now)
    tr.link_alerts(now.isoformat())
    return {"seeded": seeded, "opened": opened, "closed": len(closed), "open": len(tr.open_calls())}, tr


def rules() -> list[str]:
    return ["Entry: the scan price when a coin first clears the alert bar (Watch or Strong, score 60+, not already pumped, a story found).",
            "Confirmed exit: price +50% or more.", "Kill exit: liquidity under 60% of entry, price -40%, or a DUMPING / HONEYPOT flag.",
            "Time stop: 24 hours after the call.", "Left the scans for 3 hours: closed at the last price seen.",
            f"Results are net of an assumed {FEE_PCT:g}% round-trip cost. Exits use the first scan that shows the trigger, so fast moves can overshoot."]


def refine_with_candles(tr: "Tracker", candles: dict, now: datetime) -> dict:
    """Resolve replayed calls whose coin left the scans, from its own price history: candles = {token: [(unix_ts, close), ...]}.
    The same rules (+50% confirm, -40% kill, 24h time stop) are applied to the candle closes after entry. A call with no
    trigger yet stays open at the latest candle. A coin with no candles at all is dropped (a flat guess would flatter it)."""
    out = {"resolved": 0, "reopened": 0, "dropped": 0}
    for c in tr._q(order="id", limit=100000):
        if c["exit_kind"] not in ("lost", None) and c["status"] == "closed":
            continue
        t0 = _dt(c["opened_at"]).timestamp()
        cs = sorted((t, p) for t, p in (candles.get(c["token"]) or []) if t > t0 and p and p > 0)
        if not cs:
            if c["exit_kind"] == "lost":
                tr.db.execute("DELETE FROM auto_calls WHERE id=?", (c["id"],))
                out["dropped"] += 1
            continue
        reason = kind = at = px = None
        for t, p in cs:
            ret = (p / c["entry_price"] - 1) * 100
            if ret <= STOP_PCT:
                reason, kind, at, px = f"kill: price {ret:+.0f}%, past the -40% line", "kill", t, p
            elif ret >= TARGET_PCT:
                reason, kind, at, px = f"confirmed: price {ret:+.0f}%, past the +50% line", "target", t, p
            elif t - t0 >= HOLD_H * 3600:
                reason, kind, at, px = "time stop: 24 hours after the call", "time", t, p
            if reason:
                break
        hi = max([c["max_price"] or 0] + [p for t, p in cs if not at or t <= at])
        lo = min([c["min_price"] or hi] + [p for t, p in cs if not at or t <= at])
        cap = (c["entry_cap"] * (px or cs[-1][1]) / c["entry_price"]) if c["entry_cap"] else None
        if reason:
            tr.db.execute("UPDATE auto_calls SET status='closed',closed_at=?,exit_price=?,exit_cap=?,exit_reason=?,exit_kind=?,last_price=?,max_price=?,min_price=? WHERE id=?",
                          (datetime.fromtimestamp(at, timezone.utc).isoformat(), px, cap, reason + " (from price history)", kind, px, hi, lo, c["id"]))
            out["resolved"] += 1
        else:
            t, p = cs[-1]
            tr.db.execute("UPDATE auto_calls SET status='open',closed_at=NULL,exit_price=NULL,exit_cap=NULL,exit_reason=NULL,exit_kind=NULL,last_price=?,last_cap=?,last_seen=?,max_price=?,min_price=? WHERE id=?",
                          (p, cap, datetime.fromtimestamp(t, timezone.utc).isoformat(), hi, lo, c["id"]))
            out["reopened"] += 1
    tr.db.commit()
    return out


# ---------------------------------------------------------------------- replay of stored history (seed)
def replay(db, alerts_since: str | None = None) -> "Tracker":
    """Rebuild the calls from stored history: every Watch / Strong alert opens a call at its scan, later scans mark and close it.
    Works on a throw-away in-memory table set so the real tables are never touched. Returns a Tracker over that copy."""
    import sqlite3
    mem = sqlite3.connect(":memory:")
    tr = Tracker(mem)
    try:
        al = db.execute("SELECT id, ts, token, conviction, theme, card FROM alerts WHERE trigger IN ('new_cross','conviction_up') AND conviction IN ('MEDIUM','HIGH') AND token IS NOT NULL ORDER BY id").fetchall()
    except Exception:
        return tr
    scans = db.execute("SELECT id, ts FROM scans ORDER BY id").fetchall()
    pending = list(al)
    for sid, ts in scans:
        now = _dt(ts)
        snaps = {}
        for tok, sym, name, score, stage, liq, price, flags, detail in db.execute("SELECT token,symbol,name,score,stage,liq,price,flags,detail FROM signals WHERE scan_id=?", (sid,)):
            d = {}
            try:
                d = json.loads(detail) if detail else {}
            except Exception:
                pass
            snaps[tok] = {"token": tok, "symbol": sym, "name": name, "price": price, "cap": d.get("cap_usd"), "liq": liq, "stage": stage, "score": score,
                          "flags": [f for f in (flags or "").split(",") if f], "theme": d.get("theme")}
        # alerts are stored just after their scan; open each one at the latest scan at or before it
        nxt = scans[[x[0] for x in scans].index(sid) + 1][1] if sid != scans[-1][0] else None
        still = []
        for a in pending:
            aid, ats, tok, conv, theme, card = a
            if _dt(ats) >= now and (nxt is None or _dt(ats) < _dt(nxt)):
                try:
                    cd = json.loads(card) if card else {}
                except Exception:
                    cd = {}
                s = snaps.get(tok) or {}
                # the entry is what the alert itself said: its price, market cap and liquidity (older scans did not store the market cap)
                ent = {"token": tok, "symbol": cd.get("symbol") or s.get("symbol"), "name": cd.get("name") or s.get("name"), "price": cd.get("price") or s.get("price"),
                       "cap": cd.get("cap_usd") or s.get("cap"), "liq": cd.get("liq") or s.get("liq"), "stage": cd.get("stage") or s.get("stage"),
                       "score": cd.get("score") or s.get("score"), "theme": theme or s.get("theme")}
                tr.open_call(ent, LABEL[conv], now, alert_id=aid, seeded=1)
                continue
            if _dt(ats) >= now:
                still.append(a)
        pending = still
        tr.on_scan(snaps, now)
    return tr
