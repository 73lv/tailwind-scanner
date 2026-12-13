import sys, os, json, tempfile, threading, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("LOW_CAP_MAX", "50000")   # these fixtures use $20K-$60K caps; the window itself is tested in test_filter / test_mcap
from scanner import guard, subscribers as subs
from scanner.store import Store
from test_dashboard import seeded

KEY = "SENTINEL-COINGECKO-KEY-123"
TOK = "123456:TEST-TOKEN-not-real"


_TG_KEYS = ("TELEGRAM_BOT_TOKEN", "Telegram_bot_token", "Telegram_bot_father", "TELEGRAM_BOT_USERNAME", "TELEGRAM_WEBHOOK_SECRET")
def _hold_tg():
    return {k: os.environ[k] for k in _TG_KEYS if k in os.environ}
def _restore_tg(prev):
    for k in _TG_KEYS:
        os.environ.pop(k, None)
    os.environ.update(prev)

def serve(d, public=True):
    import dashboard
    from http.server import ThreadingHTTPServer
    dashboard.LIMITER = guard.RateLimiter()
    seeded(d).db.close()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
    srv.db_path, srv.client = os.path.join(d, "t.db"), None
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def req(url, data=None, headers=None):
    r = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        resp = urllib.request.urlopen(r)
        return resp.status, json.load(resp), resp.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers


def test_budget_interval_and_rate_limiter():
    db = Store(os.path.join(tempfile.mkdtemp(), "b.db")).db
    assert guard.min_interval({}) == 300 and guard.min_interval({"TAILWIND_SCAN_INTERVAL": "60"}) == 300 and guard.min_interval({"TAILWIND_SCAN_INTERVAL": "900"}) == 900
    assert guard.budget({}) == 15000 and guard.budget({"TAILWIND_DAILY_CALL_BUDGET": "50"}) == 50
    assert not guard.exhausted(db, {"TAILWIND_DAILY_CALL_BUDGET": "50"})
    guard.add(db, 30); guard.add(db, 25)
    assert guard.used(db) == 55 and guard.exhausted(db, {"TAILWIND_DAILY_CALL_BUDGET": "50"}) and guard.status(db, {"TAILWIND_DAILY_CALL_BUDGET": "50"})["exhausted"]
    from datetime import datetime, timezone, timedelta
    assert guard.used(db, datetime.now(timezone.utc) + timedelta(days=1)) == 0                  # the budget resets every UTC day
    rl = guard.RateLimiter()
    assert [rl.allow("1.1.1.1", "x", 3, 60, now=t)[0] for t in (0, 1, 2, 3)] == [True, True, True, False]
    assert rl.allow("2.2.2.2", "x", 3, 60, now=3)[0] and rl.allow("1.1.1.1", "x", 3, 60, now=61)[0]       # other IP / window passed
    ok, wait = rl.allow("1.1.1.1", "y", 1, 60, now=100); ok2, wait2 = rl.allow("1.1.1.1", "y", 1, 60, now=110)
    assert ok and not ok2 and 45 <= wait2 <= 50


def test_budgeted_client_only_serves_cached_candles_and_counts_calls():
    d = tempfile.mkdtemp(); path = os.path.join(d, "c.db"); Store(path).db.close()

    class Inner:
        mode = "coingecko-pro"; calls = 0
        def pool_ohlcv(self, pool, tf, agg, lim):
            Inner.calls += 1; return {"data": {"attributes": {"ohlcv_list": []}}}
        def token_info(self, t): raise AssertionError("visitors must never trigger this")
    c = guard.BudgetedClient(Inner(), path)
    c.pool_ohlcv("P1"); c.pool_ohlcv("P1"); c.pool_ohlcv("P2")
    assert Inner.calls == 2                                                                        # second P1 served from the 5-minute cache
    db = Store(path).db
    assert guard.used(db) == 2
    try:
        c.token_info("x"); assert False
    except AttributeError:
        pass
    os.environ["TAILWIND_DAILY_CALL_BUDGET"] = "2"
    try:
        assert c.pool_ohlcv("P3") is None and Inner.calls == 2                                      # budget used up: no more calls
    finally:
        os.environ.pop("TAILWIND_DAILY_CALL_BUDGET")


def test_public_server_is_read_only_rate_limited_and_never_leaks():
    os.environ.update(TAILWIND_PUBLIC="1", COINGECKO_API_KEY=KEY)
    prev_tg = _hold_tg()
    for k in _TG_KEYS:
        os.environ.pop(k, None)
    try:
        with tempfile.TemporaryDirectory() as d:
            srv, base = serve(d)
            code, h, hdr = req(base + "/healthz")
            assert code == 200 and h["ok"] and h["public"] and h["scans"] == 2 and h["budget"]["budget"] == 15000 and hdr["X-Content-Type-Options"] == "nosniff"
            assert req(base + "/api/app")[1]["public"] and not req(base + "/api/app")[1]["paper_trading"]
            c, o, _ = req(base + "/api/overview?tiers=low,mid")
            assert c == 200 and o["signals"][0]["symbol"] == "DOGX" and o["cap"]["tiers"] == ["low", "mid"]
            assert req(base + "/api/overview")[1]["cap"]["bands"]["average"]["shown"] == 0
            blob = ""
            for path in ("/", "/api/overview", "/api/alerts", "/api/rotation", "/api/app", "/api/tg/status", "/healthz", "/api/token/" + "T" * 32):
                st, body, _ = req(base + path) if path != "/" else (200, {"html": urllib.request.urlopen(base + "/").read().decode()}, None)
                blob += json.dumps(body)
            assert KEY not in blob and "COINGECKO_API_KEY" not in blob and "TELEGRAM_BOT_TOKEN" not in blob
            assert req(base + "/api/paper")[0] == 404                                                # paper trading hidden (stays per-browser)
            for path, body in (("/api/paper/open", {"token": "T" * 32, "size": 50}), ("/api/backtest/run", {}), ("/api/paper/1/close", {})):
                code, r, _ = req(base + path, body); assert code == 403 and "read-only" in r["error"]
            st0 = req(base + "/api/tg/status")[1]
            assert st0["enabled"] is False and st0["calls"]["enabled"] is False                             # no bot token: 'coming soon'
            assert req(base + "/api/tg/link", {"tiers": ["low"]})[1] == {"enabled": False}
            codes = [req(base + "/api/token/" + "T" * 32, headers={"X-Forwarded-For": "9.9.9.9"})[0] for _ in range(45)]
            assert codes.count(429) >= 4 and codes[0] == 200                                         # per-IP limit (40/min)
            code, r, hdr = req(base + "/api/token/" + "T" * 32, headers={"X-Forwarded-For": "9.9.9.9"})
            assert code == 429 and hdr["Retry-After"] and req(base + "/api/token/" + "T" * 32, headers={"X-Forwarded-For": "8.8.8.8"})[0] == 200   # another visitor is fine
            srv.shutdown()
    finally:
        os.environ.pop("TAILWIND_PUBLIC", None); os.environ.pop("COINGECKO_API_KEY", None)
        _restore_tg(prev_tg)


def test_telegram_link_endpoint_with_a_bot_token():
    prev_tg = _hold_tg()
    os.environ.update(TAILWIND_PUBLIC="1", TELEGRAM_BOT_TOKEN=TOK)
    os.environ.pop("TELEGRAM_BOT_USERNAME", None)
    os.environ.pop("TELEGRAM_WEBHOOK_SECRET", None)
    old = subs.HTTP
    subs.HTTP = lambda token, method, payload, timeout=15.0: (200, {"ok": True, "result": {"username": "TailwindTestBot"}})
    try:
        with tempfile.TemporaryDirectory() as d:
            srv, base = serve(d)
            st = req(base + "/api/tg/status")[1]
            assert st["enabled"] and st["username"] == "TailwindTestBot" and st["live"] is False and TOK not in json.dumps(st)
            code, r, _ = req(base + "/api/tg/link", {"tiers": ["mid", "high"]})
            assert code == 200 and r["url"].startswith("https://t.me/TailwindTestBot?start=") and TOK not in json.dumps(r)
            db = Store(os.path.join(d, "t.db")).db
            assert db.execute("SELECT tiers FROM tg_codes").fetchone()[0] == "average,higher"
            codes = [req(base + "/api/tg/link", {"tiers": ["low"]}, {"X-Forwarded-For": "7.7.7.7"})[0] for _ in range(8)]
            assert 429 in codes                                                                       # 6 links / hour / IP
            # optional webhook mode: only the secret path is accepted, and it feeds the same bot
            sec = subs.webhook_secret(TOK)
            assert req(base + "/tg/webhook/" + "0" * 32, {"update_id": 1})[0] == 404
            code, _, _ = req(base + "/tg/webhook/" + sec, {"update_id": 1, "message": {"chat": {"id": 55, "type": "private"}, "text": "/start"}})
            assert code == 200 and subs.get(db, 55) is not None
            srv.shutdown()
    finally:
        subs.HTTP = old
        os.environ.pop("TAILWIND_PUBLIC", None)
        _restore_tg(prev_tg)


def test_token_in_a_dev_environment_is_never_polled_unless_asked():
    keep = {k: os.environ.pop(k, None) for k in ("TAILWIND_PUBLIC", "TELEGRAM_SUBSCRIPTIONS", "TELEGRAM_BOT_TOKEN")}
    try:
        assert subs.token_if_enabled() == ""
        os.environ["TELEGRAM_BOT_TOKEN"] = TOK
        assert subs.token_if_enabled() == ""                                  # token only sits in the environment: do not poll / answer
        os.environ["TELEGRAM_SUBSCRIPTIONS"] = "1"; assert subs.token_if_enabled() == TOK
        os.environ["TELEGRAM_SUBSCRIPTIONS"] = "0"; os.environ["TAILWIND_PUBLIC"] = "1"; assert subs.token_if_enabled() == ""
        os.environ.pop("TELEGRAM_SUBSCRIPTIONS"); assert subs.token_if_enabled() == TOK     # public deployment: on as soon as the token is set
    finally:
        for k in keep: os.environ.pop(k, None)
        os.environ.update({k: v for k, v in keep.items() if v is not None})


def test_local_mode_keeps_full_features():
    os.environ.pop("TAILWIND_PUBLIC", None)
    with tempfile.TemporaryDirectory() as d:
        srv, base = serve(d, public=False)
        assert req(base + "/api/app")[1]["paper_trading"] is True and req(base + "/api/paper")[0] == 200
        srv.shutdown()


def test_db_path_and_port_defaults():
    import dashboard
    os.environ["TAILWIND_DB"] = "/tmp/x/custom.db"
    try:
        assert dashboard.db_path() == "/tmp/x/custom.db"
    finally:
        os.environ.pop("TAILWIND_DB")
    assert dashboard.db_path().endswith("tailwind.db")


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
