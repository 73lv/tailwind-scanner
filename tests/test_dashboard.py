import sys, os, json, tempfile, threading, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner.store import Store
from scanner.scoring import score_pool
from scanner.dashboard_data import overview, token_detail
from test_scoring import pool


def seeded(d):
    st = Store(os.path.join(d, "t.db"))
    now = datetime.now(timezone.utc)
    for mins, bump in ((31, 0), (0, 6)):
        r = pool(token="T" * 32, symbol="DOGX", name="Doge X", pool="P" * 32, price_usd=0.5, url="u", themes=["Dogs"])
        r["sig"] = score_pool(r); r["sig"]["score"] += bump
        n = {"narrative": "Dogs", "score": 40 + bump * 2, "members": 2, "vol_h1": 1e5 * (1 + bump), "vol_accel": 1.2,
             "early_share": .5, "top": [("DOGX", 50, "EARLY")], "tokens": [{"token": "T" * 32, "symbol": "DOGX", "score": 50, "stage": "EARLY"}]}
        st.save_scan(now - timedelta(minutes=mins), "coingecko-pro", [r], [n],
                     [{"id": "dog", "name": "Dog", "vol_chg_h1": 5, "vol_chg_h6": 9, "h24_volume": 2e6, "h24_tx": 10}], 3)
    return st


def test_overview_and_token_detail():
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)
        o = overview(st, d)
        assert not o["empty"] and o["attribution"] == "Data by Coingecko API"
        assert o["narratives"][0]["velocity"]["label"] == "RISING" and o["narratives"][0]["tokens"][0]["symbol"] == "DOGX"
        assert o["signals"][0]["velocity"]["score_delta"] == 6.0 and o["signals"][0]["metrics"]
        assert o["categories"][0]["name"] == "Dog" and o["watcher"]["running"] is False
        t = token_detail(st, None, "T" * 32)                     # no client -> no OHLCV, but no crash
        assert t["symbol"] == "DOGX" and t["ohlcv"] == [] and len(t["history"]) == 2 and t["narratives"][0]["narrative"] == "Dogs"
        assert token_detail(st, None, "Z" * 32)["error"]
        assert overview(Store(os.path.join(d, "empty.db")), d)["empty"] is True


def test_http_server_routes_and_no_secrets():
    import dashboard
    from http.server import ThreadingHTTPServer
    with tempfile.TemporaryDirectory() as d:
        seeded(d).db.close()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        srv.db_path, srv.client = os.path.join(d, "t.db"), None
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        html = urllib.request.urlopen(base + "/").read().decode()
        assert "Data by Coingecko API" in html and "Not financial advice" in html
        assert json.load(urllib.request.urlopen(base + "/api/overview"))["scan"]["mode"] == "coingecko-pro"
        for bad in ("/api/token/short", "/api/token/..%2f..%2fetc%2fpasswd", "/nope"):
            try:
                urllib.request.urlopen(base + bad); assert False
            except urllib.error.HTTPError as e:
                assert e.code == 404
        srv.shutdown()


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
