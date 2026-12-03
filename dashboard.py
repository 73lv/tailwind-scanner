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
from scanner.dashboard_data import overview, token_detail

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
            if u.path == "/healthz":
                return self._json({"ok": True})
            return self._json({"error": "not found"}, 404)
        except Exception as e:                                   # never leak internals or secrets
            return self._json({"error": type(e).__name__}, 500)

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
