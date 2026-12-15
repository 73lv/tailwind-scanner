#!/usr/bin/env python3
"""Tailwind dashboard - web UI over the SQLite history store (stdlib only).

    python3 dashboard.py [--port 8787] [--host 127.0.0.1]        local, full features
    PORT=10000 TAILWIND_PUBLIC=1 TAILWIND_EMBEDDED_WATCHER=1 python3 dashboard.py     public deployment (binds 0.0.0.0:$PORT)

Reads the SQLite DB (filled by `scan.py --watch 300` or by the embedded scan loop). Chart candles come from CoinGecko pool OHLCV, fetched
server-side with COINGECKO_API_KEY (the key is never sent to the browser). TAILWIND_PUBLIC=1 makes it safe for visitors: read-only, per-IP
rate limits, no on-demand API calls except cached chart candles, daily call budget. Data by Coingecko API.
"""
from __future__ import annotations
import argparse, json, os, re, sys, threading, time
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from scanner.client import CoinGeckoOnchain, load_dotenv
from scanner.store import Store
from scanner.dashboard_data import overview, token_detail, rotation, top_pick
from scanner.paper import Ledger
from scanner import jupiter, backtest, alerts, guard, subscribers, mcap, embedded, xwatch, callsbot, tgingress, alphacalls, pumpdisc

_OV_CACHE: dict = {}                                              # /api/overview answers by query string, kept for _OV_TTL seconds (cleared on every X ingest)
_OV_TTL = float(os.environ.get("TAILWIND_OVERVIEW_CACHE_S", "120") or 0)

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
INDEX = os.path.join(HERE, "dashboard", "index.html")
LIMITER = guard.RateLimiter()


def public() -> bool:
    """TAILWIND_PUBLIC=1: read-only for visitors, per-IP rate limits, no on-demand API calls (cached chart candles only)."""
    return (os.environ.get("TAILWIND_PUBLIC") or "").strip().lower() in ("1", "true", "yes", "on")


def db_path() -> str:
    """TAILWIND_DB, else /data/tailwind.db when a writable /data disk exists, else ./data/tailwind.db."""
    p = (os.environ.get("TAILWIND_DB") or "").strip()
    if p:
        return p
    if os.path.isdir("/data") and os.access("/data", os.W_OK):
        return "/data/tailwind.db"
    return os.path.join(DATA, "tailwind.db")


class Handler(BaseHTTPRequestHandler):
    server_version = "Tailwind/0.1"

    def _send(self, code, body: bytes, ctype="application/json", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _ip(self) -> str:
        """Client IP; behind a proxy (public mode) the first X-Forwarded-For hop."""
        if public():
            xf = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            if xf:
                return xf[:64]
        return self.client_address[0]

    def _limit(self, bucket: str, limit: int, window: float = 60.0) -> bool:
        """Per-IP sliding window (public mode only). Sends 429 with Retry-After and returns False when over the limit."""
        if not public():
            return True
        ok, wait = LIMITER.allow(self._ip(), bucket, limit, window)
        if not ok:
            self._send(429, json.dumps({"error": "too many requests", "retry_after": wait}).encode(), headers={"Retry-After": str(wait)})
        return ok

    def _store(self) -> Store:
        return Store(self.server.db_path)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, default=str).encode())

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        try:
            if u.path == "/healthz":                             # always cheap, never needs the API
                return self._json(self._health())
            if u.path in ("/", "/index.html"):
                return self._send(200, open(INDEX, "rb").read(), "text/html; charset=utf-8")
            if u.path.startswith("/api/") and not self._limit("api", 240):
                return
            if u.path == "/api/app":
                return self._json(self._app_info())
            if u.path == "/api/tg/status":
                return self._json(self._tg_status())
            if u.path == "/api/pump/status":                    # no auth, read-only: pump.fun discovery counters
                return self._json(pumpdisc.status())
            if u.path == "/api/alpha/calls":                    # no auth, read-only: calls pushed from the alpha-calls bot, newest first
                store = Store(self.server.db_path)
                try:
                    return self._json(alphacalls.list_calls(store.db, int(q.get("limit", ["30"])[0])))
                finally:
                    store.db.close()
            if u.path == "/api/xwatch/status":                  # no auth, read-only: how the X watchlist feed is doing
                store = Store(self.server.db_path)
                try:
                    return self._json(xwatch.status(store.db))
                finally:
                    store.db.close()
            if u.path == "/api/xwatch/terms":                   # no auth, read-only: what to search X for (the shown coins and their story words)
                store = Store(self.server.db_path)
                try:
                    ov = overview(store, DATA, top=20, tiers=("low",), show_all=True)
                    return self._json({"terms": xwatch.terms_for(ov.get("signals") or [], 30)})
                finally:
                    store.db.close()
            if u.path == "/api/xwatch/thesis-queue":            # no auth, read-only: non-junk coins in every tier a writer should cover
                store = Store(self.server.db_path)
                try:
                    ov = overview(store, DATA, top=120, show_all=False)
                    return self._json({"coins": xwatch.thesis_queue(ov.get("signals") or [], store.db)})
                finally:
                    store.db.close()
            if u.path == "/api/overview":
                store = Store(self.server.db_path)
                try:
                    raw_all = (q.get("show_all", [None])[0])
                    # default includes junk (flagged) so the UI Show all toggle can reveal them; ?show_all=0 returns the clean list only
                    show_all = True if raw_all is None else (raw_all or "").strip().lower() not in ("0", "false", "no", "off")
                    key = u.query
                    hit = _OV_CACHE.get(key)
                    if hit and time.time() - hit[0] < _OV_TTL and hit[2] == self.server.db_path:        # three tiers are assessed per request: reuse the answer for a short while
                        return self._json(hit[1])
                    out = overview(store, DATA, lookback=int(q.get("lookback", ["30"])[0]),
                                   top=min(int(q.get("top", ["25"])[0]), 120),
                                   tiers=mcap.parse_tiers(q.get("tiers", ["low"])[0]),
                                   show_all=show_all)
                    if len(_OV_CACHE) > 8:
                        _OV_CACHE.clear()
                    _OV_CACHE[key] = (time.time(), out, self.server.db_path)
                    return self._json(out)
                finally:
                    store.db.close()
            m = re.fullmatch(r"/api/token/([A-Za-z0-9]{20,60})", u.path)
            if m:
                if not self._limit("token", 40):
                    return
                store = Store(self.server.db_path)
                try:
                    return self._json(token_detail(store, self.server.client, m.group(1), live=not public()))
                finally:
                    store.db.close()
            if u.path == "/api/sources":                       # which free narrative sources this server can reach (one request each, cached 10 minutes)
                import time as _t
                from scanner import signals as _sg
                c_ = getattr(self.server, "_probe", None)
                if not c_ or _t.time() - c_[0] > 600:
                    c_ = self.server._probe = (_t.time(), _sg.probe())
                store_ = Store(self.server.db_path)
                try:                                           # how the new providers changed the confirmation status of the coins in the latest scan
                    from scanner import confirm as _cf
                    sid_ = store_.db.execute("SELECT MAX(id) FROM scans").fetchone()[0]
                    toks_ = [r[0] for r in store_.db.execute("SELECT token FROM signals WHERE scan_id=?", (sid_,))] if sid_ else []
                    now_, was_, by_ = {}, {}, {}
                    for tk in toks_:
                        cf = store_.conf_get(tk)
                        if not cf:
                            continue
                        now_[cf.get("status")] = now_.get(cf.get("status"), 0) + 1
                        old_ = _cf.recount({**cf, "sources": [m for m in cf.get("sources") or [] if m.get("provider") not in _cf.CHEAP]})
                        was_[old_["status"]] = was_.get(old_["status"], 0) + 1
                        for pv in cf.get("providers") or []:
                            by_[pv] = by_.get(pv, 0) + 1
                    conf_ = {"coins_checked": sum(now_.values()), "now": now_, "without_the_new_providers": was_, "coins_per_provider": by_}
                finally:
                    store_.db.close()
                return self._json({"probe": c_[1], "loaded": _sg.STATE.get("status") or {}, "confirmation": conf_, "attribution": "Google Trends RSS, X watchlist, crypto press RSS, pump.fun"})
            if u.path == "/api/track":                         # public auto track record: every Watch / Strong pick, paper-traded by fixed rules
                from scanner import track as _tk
                store = Store(self.server.db_path)
                try:
                    tr_ = _tk.Tracker(store.db)
                    tr_.load_seed()
                    view = lambda c: {k: c.get(k) for k in ("id", "token", "symbol", "name", "theme", "label", "opened_at", "closed_at", "entry_price", "entry_cap", "exit_price", "exit_cap",
                                                            "last_price", "last_cap", "return_pct", "gross_pct", "peak_pct", "held_h", "exit_reason", "exit_kind", "status", "seeded")}
                    return self._json({"summary": tr_.summary(), "closed": [view(c) for c in tr_.closed_calls(int(q.get("limit", ["100"])[0]))],
                                       "open": [view(c) for c in tr_.open_calls()][::-1],
                                       "note": "The free hosting plan wipes this database on every deploy. Calls from before a deploy are restored from a seed file exported from our own scan history "
                                               "(marked 'earlier history'); calls made live since then are kept until the next deploy.",
                                       "attribution": "Data by Coingecko API"})
                finally:
                    store.db.close()
            if u.path == "/api/prices":                        # latest scan price per coin, for the browser-side paper portfolio (no CoinGecko call)
                cas = [x for x in (q.get("cas", [""])[0]).split(",") if re.fullmatch(r"[A-Za-z0-9]{20,60}", x)][:30]
                store = Store(self.server.db_path)
                try:
                    import json as _j
                    out_ = {}
                    for ca in cas:
                        r_ = store.db.execute("SELECT g.price, s.ts, g.symbol, g.liq, g.detail FROM signals g JOIN scans s ON s.id=g.scan_id WHERE g.token=? ORDER BY g.scan_id DESC LIMIT 1", (ca,)).fetchone()
                        a_ = store.db.execute("SELECT last_price, last_seen FROM auto_calls WHERE token=?", (ca,)).fetchone() if store.db.execute("SELECT 1 FROM sqlite_master WHERE name='auto_calls'").fetchone() else None
                        if r_ and r_[0] and not (a_ and a_[0] and a_[1] and a_[1] > r_[1]):
                            try:
                                cap_ = (_j.loads(r_[4]) if r_[4] else {}).get("cap_usd")
                            except Exception:
                                cap_ = None
                            out_[ca] = {"price": r_[0], "ts": r_[1], "symbol": r_[2], "liq": r_[3], "cap": cap_}
                        elif a_ and a_[0]:
                            out_[ca] = {"price": a_[0], "ts": a_[1], "symbol": None, "liq": None, "cap": None}
                    return self._json({"prices": out_})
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
                        cands = top_pick(store)                         # only coins at or under MAX_MCAP_USD, best first
                        top = None                                      # prefer a coin that has off-chain confirmation, so the preview shows the full format
                        for t_ in cands:
                            if ((store.conf_get(t_) or {}).get("status")) in ("CONFIRMED", "PARTIAL"):
                                top = (t_,); break
                        top = top or ((cands[0],) if cands else None)
                        if top:
                            td = token_detail(store, self.server.client, top[0], live=not public())
                            card = alerts.make_card(alerts.detail_view(td), cfg)
                            sample = {"title": "PREVIEW · what the next alert looks like", "symbol": card["symbol"], "ca": card["ca"],
                                      "rendered": alerts.render_all(card, "new_cross", None, alerts.CHANNELS, cfg)}
                    except Exception:
                        sample = None
                    return self._json({"config": cfg.describe(), "sample": sample, "alerts": alerts.feed(store.db, int(q.get("limit", ["40"])[0]), (q.get("trigger", [None])[0] or None)),
                                       "attribution": "Data by Coingecko API"})
                finally:
                    store.db.close()
            if u.path in ("/api/paper", "/api/jupiter/quote") and public() and u.path == "/api/paper":
                return self._json({"error": "paper trading is per-browser on the public site"}, 404)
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
                if not self._limit("jup", 20):
                    return
                mint = q.get("mint", [""])[0]
                if not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", mint):
                    return self._json({"error": "bad mint"}, 400)
                unit, size = q.get("unit", ["sol"])[0], float(q.get("size", ["0.5"])[0])
                sol = size
                if unit == "usd" and public():
                    unit, size, sol = "sol", min(size, 100.0), min(size, 100.0)     # public site: no on-demand CoinGecko price call
                if unit == "usd":                                   # convert with CoinGecko's live SOL price
                    px = self.server.client.token_prices([jupiter.SOL_MINT]).get(jupiter.SOL_MINT) if self.server.client else None
                    if not px:
                        return self._json({"ok": False, "error": "no SOL price"}, 503)
                    sol = size / px
                res = jupiter.quote(mint, min(max(sol, 0.001), 10_000))
                return self._json({**res, "size_sol": round(sol, 4), "swap_link": jupiter.swap_link(mint)})
            return self._json({"error": "not found"}, 404)
        except Exception as e:                                   # never leak internals or secrets
            return self._json({"error": type(e).__name__}, 500)

    def _health(self) -> dict:
        h = {"ok": True, "public": public(), "watcher": "embedded" if embedded.STATE.get("running") else "external"}
        try:
            store = self._store()
            try:
                r = store.db.execute("SELECT COUNT(*), MAX(ts) FROM scans").fetchone()
                h["scans"], h["last_scan"] = r[0], r[1]
                h["budget"] = guard.status(store.db)
            finally:
                store.db.close()
        except Exception:
            h["db"] = "error"
        return h

    def _tg_status(self) -> dict:
        """Telegram status for the Alerts panel. Never returns a token or webhook secret."""
        calls = callsbot.status()
        token = subscribers.token_if_enabled()
        if not token:
            return {"enabled": False, "calls": calls}
        store = self._store()
        try:
            return {"enabled": True, "username": subscribers.bot_username(store.db, token), "live": os.environ.get("TELEGRAM_LIVE", "0").strip().lower() in ("1", "true", "yes", "on"), "dry_run": alerts.Config().dry_run, "ingress": tgingress.MODE,
                    "tiers": {t: subscribers.TIER_TEXT[t] for t in subscribers.TIERS}, "calls": calls}
        finally:
            store.db.close()

    def _app_info(self) -> dict:
        lo, mid = mcap.tier_limits()
        return {"public": public(), "paper_trading": not public(), "tiers": {"low": [mcap.floor(), lo], "mid": [lo, mid], "high": [mid, None]}, "early_below": mcap.caps()[1],
                "attribution": "Data by Coingecko API", "scan_interval_s": guard.min_interval()}

    def _same_origin(self) -> bool:
        """Block cross-site POSTs from other web pages to this local server (CSRF)."""
        origin = self.headers.get("Origin")
        host = self.headers.get("Host", "")
        if origin and origin.split("://", 1)[-1] != host:
            return False
        return (self.headers.get("Content-Type") or "").startswith("application/json")


    def _calls_webhook(self, secret: str):
        """POST /api/telegram/webhook/<TELEGRAM_WEBHOOK_SECRET>. 404 when the feature is off or the secret is wrong. Never logs the secret."""
        hdr = self.headers.get("X-Telegram-Bot-Api-Secret-Token")
        if not callsbot.enabled() or not callsbot.check_secret(secret, hdr):
            return self._json({"error": "not found"}, 404)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json({"error": "bad length"}, 400)
        if n <= 0:
            return self._json({"ok": True})
        if n > 256_000:
            self.close_connection = True
            return self._json({"error": "body too large"}, 413)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json({"error": "bad json"}, 400)
        store = Store(self.server.db_path)
        try:
            callsbot.ensure(store.db)
            callsbot.load_mirror(store.db, callsbot.mirror_path(self.server.db_path))
            sub_tok = subscribers.token_if_enabled() if tgingress.shared_token() else None      # shared token: DMs + inline buttons go to the subscription bot
            return self._json(tgingress.route(store.db, body, sub_token=sub_tok, calls_path=callsbot.mirror_path(self.server.db_path)))
        finally:
            store.db.close()

    def _xwatch_ingest(self):
        """POST /api/xwatch/ingest  header X-Ingest-Token  body {"posts":[...<=200], "candidates":[...<=50], "theses":[...<=60]}  (<=512KB). 404 when XWATCH_INGEST_TOKEN is unset."""
        if not xwatch.ingest_enabled():
            return self._json({"error": "not found"}, 404)
        if not self._limit("xingest", 60):
            return
        if not xwatch.check_token(self.headers.get("X-Ingest-Token")):
            return self._json({"error": "unauthorized"}, 401)
        _OV_CACHE.clear()
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json({"error": "bad length"}, 400)
        if n <= 0:
            return self._json({"error": "empty body"}, 400)
        if n > xwatch.MAX_BODY:
            self.close_connection = True
            return self._json({"error": "body too large", "max_bytes": xwatch.MAX_BODY}, 413)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json({"error": "bad json"}, 400)
        posts = body.get("posts", []) if isinstance(body, dict) else None
        cands = body.get("candidates", []) if isinstance(body, dict) else None
        theses = body.get("theses", []) if isinstance(body, dict) else None
        if not isinstance(posts, list) or not isinstance(cands, list) or not isinstance(theses, list):
            return self._json({"error": "expected {posts:[...], candidates:[...], theses:[...]}"}, 400)
        if len(posts) > xwatch.MAX_POSTS or len(cands) > xwatch.MAX_CANDIDATES or len(theses) > xwatch.MAX_THESES:
            return self._json({"error": "too many items", "max_posts": xwatch.MAX_POSTS, "max_candidates": xwatch.MAX_CANDIDATES, "max_theses": xwatch.MAX_THESES}, 413)
        store = Store(self.server.db_path)
        try:
            out = xwatch.ingest(store.db, posts, cands, theses=theses, path=xwatch.mirror_path(self.server.db_path))
            if (out.get("candidates") or {}).get("new"):
                xwatch.kick_discover(self.server.db_path, cap=min(15, xwatch.MAX_CANDIDATES))
            return self._json(out)
        finally:
            store.db.close()

    def _alpha_ingest(self):
        """POST /api/alpha/ingest  header X-Ingest-Token  body {"calls":[...<=500]}  (<=1MB). 404 when XWATCH_INGEST_TOKEN is unset."""
        if not xwatch.ingest_enabled():
            return self._json({"error": "not found"}, 404)
        if not self._limit("aingest", 30):
            return
        if not xwatch.check_token(self.headers.get("X-Ingest-Token")):
            return self._json({"error": "unauthorized"}, 401)
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._json({"error": "bad length"}, 400)
        if n <= 0:
            return self._json({"error": "empty body"}, 400)
        if n > alphacalls.MAX_BODY:
            self.close_connection = True
            return self._json({"error": "body too large", "max_bytes": alphacalls.MAX_BODY}, 413)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return self._json({"error": "bad json"}, 400)
        calls = body.get("calls") if isinstance(body, dict) else None
        if not isinstance(calls, list):
            return self._json({"error": "expected {calls:[...]}"}, 400)
        if len(calls) > alphacalls.MAX_CALLS:
            return self._json({"error": "too many items", "max_calls": alphacalls.MAX_CALLS}, 413)
        store = Store(self.server.db_path)
        try:
            return self._json(alphacalls.ingest(store.db, calls))
        finally:
            store.db.close()

    def do_POST(self):
        u = urlparse(self.path)
        m = re.fullmatch(r"/tg/webhook/([0-9a-f]{32})", u.path)
        if m:                                                    # optional webhook mode (TELEGRAM_WEBHOOK=1 + PUBLIC_URL): the secret path is derived from the token
            token = subscribers.token_if_enabled()
            if not token or m.group(1) != subscribers.webhook_secret(token):
                return self._json({"error": "not found"}, 404)
            try:
                upd = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 50_000)) or b"{}")
                store = self._store()
                try:
                    subscribers.Bot(token, store.db).handle(upd)
                finally:
                    store.db.close()
            except Exception:
                pass
            return self._json({"ok": True})
        if u.path == "/api/alpha/ingest":                       # server-to-server: same X-Ingest-Token secret as the X feed
            return self._alpha_ingest()
        if u.path == "/api/xwatch/ingest":                      # server-to-server: its own auth (X-Ingest-Token), no browser origin check
            return self._xwatch_ingest()
        m = re.fullmatch(r"/api/telegram/webhook/([^/]+)", u.path)
        if m:
            return self._calls_webhook(m.group(1))
        if not self._same_origin():
            return self._json({"error": "forbidden"}, 403)
        if u.path == "/api/tg/link":                             # 'Get alerts on Telegram': a one-time deep link carrying the chosen tiers
            if not self._limit("tglink", 6, 3600):
                return
            token = subscribers.token_if_enabled()
            if not token:
                return self._json({"enabled": False}, 200)
            try:
                body = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 2000)) or b"{}")
            except Exception:
                body = {}
            store = self._store()
            try:
                url = subscribers.link_url(store.db, token, subscribers.parse_tiers(body.get("tiers") or "low"))
                return self._json({"enabled": True, "url": url} if url else {"enabled": True, "error": "bot name unavailable"}, 200 if url else 503)
            finally:
                store.db.close()
        if public():
            return self._json({"error": "read-only on the public site (watchlist and paper trades stay in your browser)"}, 403)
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
        path = urlparse(self.path).path
        shown = "/api/telegram/webhook/…" if path.startswith("/api/telegram/webhook/") else ("/tg/webhook/…" if path.startswith("/tg/webhook/") else path)
        sys.stderr.write("[dashboard] %s %s\n" % (self.command, shown))


def main(argv=None):
    load_dotenv(os.path.join(HERE, ".env"))
    ap = argparse.ArgumentParser(description="Tailwind dashboard. Data by Coingecko API.")
    ap.add_argument("--host", default=os.environ.get("HOST") or ("0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT") or 8787))
    ap.add_argument("--db", default=None)
    a = ap.parse_args(argv)
    path = a.db or db_path()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    _st = Store(path)                                            # ensure schema exists, restore the auto track record from the seed file on a fresh database
    try:
        from scanner import track as _track
        print(f"[track] restored {_track.Tracker(_st.db).load_seed()} earlier calls from the seed file", flush=True)
    except Exception as e:
        print(f"[track] seed not loaded: {type(e).__name__}", flush=True)
    _st.db.close()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    srv.db_path = path
    real = CoinGeckoOnchain()
    srv.client = guard.BudgetedClient(real, path) if public() else real     # visitors can only trigger cached, budget-counted chart candles
    mode = "PUBLIC read-only" if public() else "local"
    print(f"Tailwind dashboard ({mode}) on http://{a.host}:{a.port}  (source: {real.mode}, db: {path}) - Data by Coingecko API", flush=True)
    if os.environ.get("TAILWIND_EMBEDDED_WATCHER", "").lower() in ("1", "true", "yes", "on"):
        embedded.start(path)
    if pumpdisc.enabled():                                       # DISCOVERY_PUMP=1: PumpPortal websocket + pump.fun live list, in background threads
        pumpdisc.start(path)
    calls_hook = False
    if callsbot.enabled():
        try:
            st = Store(path)
            callsbot.ensure(st.db)
            n = callsbot.load_mirror(st.db, callsbot.mirror_path(path))
            st.db.close()
            if n:
                print(f"[calls] restored {n} group subscriber(s) from the mirror file", flush=True)
        except Exception as e:
            print(f"[calls] mirror not loaded: {type(e).__name__}", flush=True)
        try:
            st = Store(path)
            xw = xwatch.load_mirror(st.db, xwatch.mirror_path(path))
            st.db.close()
            if any(xw.values()):
                print(f"[xwatch] restored mirror theses={xw['theses']} posts={xw['posts']} candidates={xw['candidates']} calls={xw['calls']}", flush=True)
        except Exception as e:
            print(f"[xwatch] mirror not loaded: {type(e).__name__}", flush=True)
        pub = (os.environ.get("PUBLIC_URL") or "").strip()
        if pub.startswith("https://") and callsbot.webhook_secret():
            calls_hook = callsbot.set_webhook(pub)
            print("[calls] webhook:", "set" if calls_hook else "FAILED", flush=True)
    tok = subscribers.token_if_enabled()
    if tok:
        pub = (os.environ.get("PUBLIC_URL") or "").strip()
        if tgingress.shared_token() and calls_hook:       # ONE ingress: the calls webhook also carries the DM bot's updates (no poller, so no deleteWebhook / 409)
            tgingress.MODE = "webhook-shared"
            print("[telegram] shared bot token: single webhook ingress for DMs + groups (poller not started)", flush=True)
        elif tgingress.shared_token():                    # shared token but no webhook: ONE poller routes DMs and groups
            tgingress.MODE = "polling-shared"
            cp = callsbot.mirror_path(path)
            subscribers.start_background(path, tok, router=lambda d, u: tgingress.route(d, u, sub_token=tok, calls_path=cp), allowed=tgingress.POLL_ALLOWED)
            print("[telegram] shared bot token: single polling ingress for DMs + groups", flush=True)
        elif pub.startswith("https://") and os.environ.get("TELEGRAM_WEBHOOK", "").lower() in ("1", "true", "yes"):
            db = Store(path).db
            tgingress.MODE = "webhook"
            print("[telegram] webhook mode:", "set" if subscribers.set_webhook(db, tok, pub) else "FAILED", flush=True)
        else:
            tgingress.MODE = "polling"
            subscribers.start_background(path, tok)
    srv.serve_forever()


if __name__ == "__main__":
    main()
