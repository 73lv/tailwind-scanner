#!/usr/bin/env python3
"""Tailwind dashboard - local web UI over the SQLite history store (stdlib only).

    python3 dashboard.py [--port 8787] [--host 127.0.0.1]

Reads data/tailwind.db (filled by `scan.py --watch 300`). Token sparklines come from CoinGecko pool OHLCV,
fetched server-side with COINGECKO_API_KEY (the key is never sent to the browser). Data by Coingecko API.
"""
from __future__ import annotations
import argparse, json, os, re, sys
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from scanner.client import CoinGeckoOnchain, load_dotenv
from scanner.store import Store
from scanner.dashboard_data import overview, token_detail, rotation
from scanner.paper import Ledger
from scanner import jupiter, backtest, alerts

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
INDEX = os.path.join(HERE, "dashboard", "index.html")


class Handler(BaseHTTPRequestHandler):
    server_version = "Tailwind/0.1"

    def _send(self, code, body: bytes, ctype="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, default=str).encode())

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                return self._send(200, open(INDEX, "rb").read(), "text/html; charset=utf-8")
            if u.path == "/api/overview":
                store = Store(self.server.db_path)
                try:
                    return self._json(overview(store, DATA, lookback=int(q.get("lookback", ["30"])[0]),
                                               top=int(q.get("top", ["25"])[0])))
                finally:
                    store.db.close()
            m = re.fullmatch(r"/api/token/([A-Za-z0-9]{20,60})", u.path)
            if m:
                store = Store(self.server.db_path)
                try:
                    return self._json(token_detail(store, self.server.client, m.group(1)))
                finally:
                    store.db.close()
            if u.path == "/api/rotation":
                store = Store(self.server.db_path)
                try:
                    return self._json(rotation(store, int(q.get("points", ["60"])[0]), int(q.get("lookback", ["30"])[0])))
                finally:
                    store.db.close()
            if u.path == "/api/alerts":
                store = Store(self.server.db_path)
                try:
                    cfg = alerts.Config()
                    sample = None
                    try:                                            # preview of the next alert, rendered from the live top signal (never stored or sent)
                        cands = [r[0] for r in store.db.execute("SELECT token FROM signals WHERE scan_id=(SELECT MAX(id) FROM scans) AND stage NOT IN ('EXTENDED','FADING') ORDER BY score DESC LIMIT 8")]
                        top = None                                      # prefer a coin that has off-chain confirmation, so the preview shows the full format
                        for t_ in cands:
                            if ((store.conf_get(t_) or {}).get("status")) in ("CONFIRMED", "PARTIAL"):
                                top = (t_,); break
                        top = top or ((cands[0],) if cands else None)
                        if top:
                            td = token_detail(store, self.server.client, top[0])
                            card = alerts.make_card(alerts.detail_view(td), cfg)
                            sample = {"title": "PREVIEW · what the next alert looks like", "symbol": card["symbol"], "ca": card["ca"],
                                      "rendered": alerts.render_all(card, "new_cross", None, alerts.CHANNELS, cfg)}
                    except Exception:
                        sample = None
                    return self._json({"config": cfg.describe(), "sample": sample, "alerts": alerts.feed(store.db, int(q.get("limit", ["40"])[0]), (q.get("trigger", [None])[0] or None)),
                                       "attribution": "Data by Coingecko API"})
                finally:
                    store.db.close()
            if u.path == "/api/paper":
                store = Store(self.server.db_path)
                try:
                    led = Ledger(store)
                    marked = led.mark(self.server.client) if self.server.client else {"marked": 0, "closed": 0}
                    return self._json({"trades": led.list(), "summary": led.summary(), "marked": marked,
                                       "attribution": "Data by Coingecko API"})
                finally:
                    store.db.close()
            if u.path == "/api/backtest":
                store = Store(self.server.db_path)
                try:
                    return self._json({"result": backtest.latest(store.db)})
                finally:
                    store.db.close()
            if u.path == "/api/jupiter/quote":
                mint = q.get("mint", [""])[0]
                if not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", mint):
                    return self._json({"error": "bad mint"}, 400)
                unit, size = q.get("unit", ["sol"])[0], float(q.get("size", ["0.5"])[0])
                sol = size
                if unit == "usd":                                   # convert with CoinGecko's live SOL price
                    px = self.server.client.token_prices([jupiter.SOL_MINT]).get(jupiter.SOL_MINT) if self.server.client else None
                    if not px:
                        return self._json({"ok": False, "error": "no SOL price"}, 503)
                    sol = size / px
                res = jupiter.quote(mint, min(max(sol, 0.001), 10_000))
                return self._json({**res, "size_sol": round(sol, 4), "swap_link": jupiter.swap_link(mint)})
            if u.path == "/healthz":
                return self._json({"ok": True})
            return self._json({"error": "not found"}, 404)
        except Exception as e:                                   # never leak internals or secrets
            return self._json({"error": type(e).__name__}, 500)

    def _same_origin(self) -> bool:
        """Block cross-site POSTs from other web pages to this local server (CSRF)."""
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and origin.split("://", 1)[-1] != host:
            return False
        return (self.headers.get("Content-Type") or "").startswith("application/json")

    def do_POST(self):
        u = urlparse(self.path)
        if not self._same_origin():
            return self._json({"error": "forbidden"}, 403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(min(n, 10_000)) or b"{}")
        except Exception:
            return self._json({"error": "bad json"}, 400)
        store = Store(self.server.db_path)
        try:
            led = Ledger(store)
            if u.path == "/api/paper/open":
                tok = str(body.get("token", ""))
                if not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", tok):
                    return self._json({"error": "bad token"}, 400)
                if not self.server.client:
                    return self._json({"error": "no price source"}, 503)
                sig = store.db.execute("SELECT symbol,pool,score,stage,flags FROM signals WHERE token=? ORDER BY scan_id DESC LIMIT 1",
                                       (tok,)).fetchone()
                if not sig:
                    return self._json({"error": "token not in scanner history"}, 404)
                unit = body.get("unit", "usd")
                size = float(body.get("size", 0))
                impact = body.get("price_impact_pct")
                t = led.open(self.server.client, tok, symbol=sig[0], pool=sig[1],
                             size_usd=size if unit == "usd" else None, size_sol=size if unit == "sol" else None,
                             tp_pct=float(body.get("tp_pct", 50)), sl_pct=float(body.get("sl_pct", 25)),
                             max_hold_h=float(body.get("max_hold_h", 24)),
                             signal={"score": sig[2], "stage": sig[3], "flags": [f for f in (sig[4] or "").split(",") if f]},
                             price_impact_pct=float(impact) if impact not in (None, "") else None)
                return self._json({"trade": t})
            if u.path == "/api/backtest/run":
                if not self.server.client:
                    return self._json({"error": "no data source"}, 503)
                return self._json({"result": backtest.run(store.db, self.server.client)})
            m = re.fullmatch(r"/api/paper/(\d+)/close", u.path)
            if m:
                return self._json({"trade": led.close(int(m.group(1)), client=self.server.client)})
            return self._json({"error": "not found"}, 404)
        except (ValueError, RuntimeError) as e:
            return self._json({"error": str(e)[:160]}, 400)
        except Exception as e:
            return self._json({"error": type(e).__name__}, 500)
        finally:
            store.db.close()

    def log_message(self, fmt, *a):                              # quiet, and never logs query strings
        sys.stderr.write("[dashboard] %s %s\n" % (self.command, urlparse(self.path).path))


if __name__ == "__main__":
    load_dotenv(os.path.join(HERE, ".env"))
    ap = argparse.ArgumentParser(description="Tailwind dashboard. Data by Coingecko API.")
    ap.add_argument("--host", default="127.0.0.1"); ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--db", default=os.path.join(DATA, "tailwind.db"))
    a = ap.parse_args()
    Store(a.db).db.close()                                       # ensure schema exists
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.db_path, srv.client = a.db, CoinGeckoOnchain()
    print(f"Tailwind dashboard on http://{a.host}:{a.port}  (source: {srv.client.mode}) - Data by Coingecko API", flush=True)
    srv.serve_forever()
