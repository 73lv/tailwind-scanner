"""Paper-trade ledger (SQLite). Entries and marks use CoinGecko onchain token prices at that moment.
Take-profit / stop-loss / max-hold rules are enforced whenever positions are marked (each watcher scan and
each dashboard refresh). No real trades, no wallet, no signing."""
from __future__ import annotations
import json, time
from datetime import datetime, timezone
from .jupiter import SOL_MINT

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_trades(
  id INTEGER PRIMARY KEY, token TEXT NOT NULL, symbol TEXT, pool TEXT, opened_at TEXT NOT NULL,
  size_usd REAL NOT NULL, size_sol REAL, sol_usd REAL, entry_price REAL NOT NULL, qty REAL NOT NULL,
  tp_pct REAL, sl_pct REAL, max_hold_h REAL, signal_score REAL, signal_stage TEXT, flags TEXT,
  price_impact_pct REAL, status TEXT NOT NULL DEFAULT 'open', last_price REAL, last_marked_at TEXT,
  max_price REAL, min_price REAL, closed_at TEXT, exit_price REAL, exit_reason TEXT, note TEXT);
"""
FEE_PCT = 1.0     # assumed round-trip cost (DEX fees + slippage) deducted from net P&L, shown everywhere


def now_iso():
    return datetime.now(timezone.utc).isoformat()


class Ledger:
    def __init__(self, store):
        self.db = store.db
        self.db.executescript(SCHEMA)

    def open(self, client, token, symbol=None, pool=None, size_usd=None, size_sol=None, tp_pct=50.0, sl_pct=25.0,
             max_hold_h=24.0, signal=None, price_impact_pct=None, note=None):
        if (size_usd is None) == (size_sol is None):
            raise ValueError("give exactly one of size_usd or size_sol")
        size = float(size_usd if size_usd is not None else size_sol)
        if not (0 < size <= 1_000_000):
            raise ValueError("size out of range")
        for v, lo, hi, name in ((tp_pct, 0.1, 10000, "tp_pct"), (sl_pct, 0.1, 100, "sl_pct"), (max_hold_h, 0.05, 24 * 30, "max_hold_h")):
            if v is not None and not (lo <= float(v) <= hi):
                raise ValueError(f"{name} out of range")
        prices = client.token_prices([token, SOL_MINT])
        if token not in prices:
            raise RuntimeError("no CoinGecko price for this token right now")
        sol_usd = prices.get(SOL_MINT)
        if size_sol is not None:
            if not sol_usd:
                raise RuntimeError("no CoinGecko SOL price right now")
            size_usd = float(size_sol) * sol_usd
        else:
            size_sol = float(size_usd) / sol_usd if sol_usd else None
        entry = prices[token]
        sig = signal or {}
        cur = self.db.execute(
            "INSERT INTO paper_trades(token,symbol,pool,opened_at,size_usd,size_sol,sol_usd,entry_price,qty,tp_pct,sl_pct,max_hold_h,"
            "signal_score,signal_stage,flags,price_impact_pct,last_price,last_marked_at,max_price,min_price,note) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (token, symbol, pool, now_iso(), float(size_usd), size_sol, sol_usd, entry, float(size_usd) / entry,
             tp_pct, sl_pct, max_hold_h, sig.get("score"), sig.get("stage"), ",".join(sig.get("flags", [])),
             price_impact_pct, entry, now_iso(), entry, entry, note))
        self.db.commit()
        return self.get(cur.lastrowid)

    def close(self, trade_id, price=None, reason="manual", client=None):
        t = self.get(trade_id)
        if not t or t["status"] != "open":
            raise ValueError("trade not open")
        if price is None:
            price = (client.token_prices([t["token"]]) if client else {}).get(t["token"]) or t["last_price"]
        self.db.execute("UPDATE paper_trades SET status='closed', closed_at=?, exit_price=?, exit_reason=?, last_price=? WHERE id=?",
                        (now_iso(), price, reason, price, trade_id))
        self.db.commit()
        return self.get(trade_id)

    def mark(self, client, min_interval_s=20) -> dict:
        """Mark open trades at live CoinGecko prices and enforce TP / SL / max-hold. Returns counts."""
        open_ = [t for t in self.list() if t["status"] == "open"]
        if not open_:
            return {"marked": 0, "closed": 0}
        fresh = [t for t in open_ if not t["last_marked_at"] or
                 (datetime.now(timezone.utc) - datetime.fromisoformat(t["last_marked_at"])).total_seconds() >= min_interval_s]
        prices = client.token_prices([t["token"] for t in fresh]) if fresh else {}
        closed = 0
        for t in fresh:
            p = prices.get(t["token"])
            if p is None:
                continue
            hi, lo = max(t["max_price"] or p, p), min(t["min_price"] or p, p)
            self.db.execute("UPDATE paper_trades SET last_price=?, last_marked_at=?, max_price=?, min_price=? WHERE id=?",
                            (p, now_iso(), hi, lo, t["id"]))
            ret = (p / t["entry_price"] - 1) * 100
            held_h = (datetime.now(timezone.utc) - datetime.fromisoformat(t["opened_at"])).total_seconds() / 3600
            reason = None
            if t["tp_pct"] and ret >= t["tp_pct"]:
                reason = f"take-profit +{t['tp_pct']:g}%"
            elif t["sl_pct"] and ret <= -t["sl_pct"]:
                reason = f"stop-loss -{t['sl_pct']:g}%"
            elif t["max_hold_h"] and held_h >= t["max_hold_h"]:
                reason = f"max hold {t['max_hold_h']:g}h"
            if reason:
                self.db.execute("UPDATE paper_trades SET status='closed', closed_at=?, exit_price=?, exit_reason=? WHERE id=?",
                                (now_iso(), p, reason, t["id"]))
                closed += 1
        self.db.commit()
        return {"marked": len([t for t in fresh if t["token"] in prices]), "closed": closed}

    def get(self, trade_id):
        r = self.db.execute("SELECT * FROM paper_trades WHERE id=?", (trade_id,))
        cols = [c[0] for c in r.description]
        row = r.fetchone()
        return self._enrich(dict(zip(cols, row))) if row else None

    def list(self, limit=200):
        r = self.db.execute("SELECT * FROM paper_trades ORDER BY status='open' DESC, id DESC LIMIT ?", (limit,))
        cols = [c[0] for c in r.description]
        return [self._enrich(dict(zip(cols, x))) for x in r.fetchall()]

    @staticmethod
    def _enrich(t):
        px = t["exit_price"] if t["status"] == "closed" else t["last_price"]
        gross = (px / t["entry_price"] - 1) * 100 if px else 0.0
        t["pnl_pct_gross"] = round(gross, 2)
        t["pnl_pct_net"] = round(gross - FEE_PCT, 2)
        t["pnl_usd_net"] = round(t["size_usd"] * (gross - FEE_PCT) / 100, 2)
        t["max_runup_pct"] = round((t["max_price"] / t["entry_price"] - 1) * 100, 2) if t.get("max_price") else None
        t["max_drawdown_pct"] = round((t["min_price"] / t["entry_price"] - 1) * 100, 2) if t.get("min_price") else None
        t["flags"] = [f for f in (t.get("flags") or "").split(",") if f]
        return t

    def summary(self):
        ts = self.list(10_000)
        closed = [t for t in ts if t["status"] == "closed"]
        wins = [t for t in closed if t["pnl_pct_net"] > 0]
        return {"open": sum(t["status"] == "open" for t in ts), "closed": len(closed),
                "win_rate": round(100 * len(wins) / len(closed), 1) if closed else None,
                "realized_usd_net": round(sum(t["pnl_usd_net"] for t in closed), 2),
                "unrealized_usd_net": round(sum(t["pnl_usd_net"] for t in ts if t["status"] == "open"), 2),
                "fee_assumption_pct": FEE_PCT}
