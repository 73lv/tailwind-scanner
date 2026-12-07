import sys, os, json, tempfile, threading, urllib.request, urllib.error
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("LOW_CAP_MAX", "50000")   # these fixtures use $20K-$60K caps; the window itself is tested in test_filter / test_mcap
from scanner.store import Store
from scanner.scoring import score_pool
from scanner.dashboard_data import overview, token_detail, rotation
from test_scoring import pool


def seeded(d):
    st = Store(os.path.join(d, "t.db"))
    now = datetime.now(timezone.utc)
    for mins, bump in ((31, 0), (0, 6)):
        r = pool(token="T" * 32, symbol="DOGX", name="Doge X", pool="P" * 32, price_usd=0.5, url="u", fdv=40_000.0)
        r["sig"] = score_pool(r); r["sig"]["score"] += bump
        n = {"narrative": "Animal", "score": 40 + bump * 2, "members": 2, "vol_h1": 1e5 * (1 + bump), "vol_accel": 1.2,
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
        assert t["symbol"] == "DOGX" and t["ohlcv"] == [] and len(t["history"]) == 2 and t["narratives"][0]["narrative"] == "Animal"
        assert t["ca"] == "T" * 32 and t["ca"] != t["pool"] and t["thesis"]["ca"] == t["ca"] and o["signals"][0]["ca"] == "T" * 32   # CA is the token mint, not the pool
        th = t["thesis"]                                          # thesis + narrative context reach the API
        assert th["symbol"] == "DOGX" and th["theme_context"]["primary"]["name"] == "Animal" and o["signals"][0]["theme"] == "Animal" and th["theme_context"]["primary"]["label"] == "RISING"
        assert th["bull"] and th["bear"] and th["confirm"] and th["invalidate"] and "Not financial advice" in th["disclaimer"]
        assert o["signals"][0]["thesis"]["headline"].startswith(o["signals"][0]["thesis"]["conviction"]) and "summary" in o["signals"][0]
        assert token_detail(st, None, "Z" * 32)["error"]
        c = o["signals"][0]["card"]                               # plain-English card fields next to the unchanged codes
        assert c["conviction"] == {"HIGH": "Strong", "MEDIUM": "Watch", "LOW": "Weak", "AVOID": "Avoid"}[c["conviction_code"]] and len(c["line"]) <= 120
        assert c["stage"] == {"EARLY": "Just starting", "BUILDING": "Gaining momentum", "EXTENDED": "Already pumped", "FADING": "Losing steam", "MATURE": "Settled"}[o["signals"][0]["stage"]]
        assert o["headline"]["text"] and "Animal" in o["headline"]["text"] and "heating up" in o["headline"]["text"]
        pl = t["plain"]
        assert pl["story"] and pl["why"] and pl["risks"] and pl["exit"] and t["card"]["line"] == c["line"] and list(t).index("narrative") < list(t).index("thesis")
        assert any("Liquidity falls below" in x for x in pl["exit"]) and "sources_note" in pl
        assert overview(Store(os.path.join(d, "empty.db")), d)["empty"] is True


def test_coin_narrative_in_overview_and_drawer_with_confirmation():
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)
        o = overview(st, d)
        n0 = o["signals"][0]["narrative"]
        assert n0["status"] == "UNKNOWN" and n0["hook"] and o["signals"][0]["confirmation"]["status"] == "UNKNOWN"      # never checked
        assert o["signals"][0]["thesis"]["conviction"] != "HIGH"                                                         # unchecked cannot be HIGH
        conf = {"status": "CONFIRMED", "count": 2, "providers": ["google_news", "dexscreener"], "checked_at": datetime.now(timezone.utc).isoformat(), "onchain": {},
                "sources": [{"provider": "google_news", "label": "Google News", "kind": "news", "title": "DogX memecoin trends", "url": "https://n.example/x", "ts": datetime.now(timezone.utc).isoformat(),
                             "source": "Reuters", "ago": "5m ago", "paid": False},
                            {"provider": "dexscreener", "label": "DexScreener", "kind": "profile", "title": "profile", "url": "https://d.example", "ts": None, "source": "DexScreener", "ago": "", "paid": False}],
                "context": [], "failed": {}, "skipped": {}, "answered": ["google_news", "dexscreener"]}
        st.conf_put("T" * 32, 2, conf)
        o = overview(st, d)
        assert o["signals"][0]["narrative"]["status"] == "CONFIRMED" and "Reuters" in o["signals"][0]["narrative"]["hook"]
        t = token_detail(st, None, "T" * 32)
        nv = t["narrative"]
        assert nv["confirmation"]["status"] == "CONFIRMED" and nv["confirmation"]["sources"][0]["url"] == "https://n.example/x" and "Riding news: “DogX memecoin trends” (Reuters, 5m ago)" in nv["paragraph"]
        assert nv["arc"]["scans"] == 2 and nv["arc"]["first_seen"]["scan"] == 1 and nv["theme"]["theme"] == "Animal" and nv["ca"] == "T" * 32
        assert "No project description on CoinGecko" in nv["what"]["text"] and list(t).index("narrative") < list(t).index("thesis")   # narrative comes before the thesis
        assert "conviction" in t["thesis"] and "theme_context" in t["thesis"]


def test_rotation_series_and_labels():
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)
        r = rotation(st, 60, 30)
        assert not r["empty"] and len(r["ts"]) == 2 and r["themes"][0]["name"] == "Animal" and r["themes"][0]["rank"] == 1
        t = r["themes"][0]
        assert len(t["scores"]) == len(t["deltas"]) == 2 and t["deltas"][0] is None            # first scan has nothing to compare with
        assert t["deltas"][1] == 12.0 and t["label"] == "RISING" and t["delta"] == 12.0         # +12 pts vs the scan 31 min earlier
        assert rotation(Store(os.path.join(d, "empty.db")))["empty"] is True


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
        assert "Powered by CoinGecko API" in html and "Not financial advice" in html
        assert json.load(urllib.request.urlopen(base + "/api/overview"))["scan"]["mode"] == "coingecko-pro"
        rot = json.load(urllib.request.urlopen(base + "/api/rotation"))
        assert rot["themes"][0]["name"] == "Animal" and rot["lookback_min"] == 30
        al = json.load(urllib.request.urlopen(base + "/api/alerts"))
        assert "config" in al and "alerts" in al and "sample" in al and "TELEGRAM_BOT_TOKEN" not in json.dumps(al)
        for tag in ('id="chips"', "Hot now", "Watchlist", "HOT_MIN", "Alerts preview", "Paper trades", "Themes", "tw_watch", "All themes", "THEME_LIST", '"Gaming"', '"Politics / Celebrity"', '"Finance / DeFi"', '"Tech / AI"', '"Animal"'):
            assert tag in html, tag
        for gone in ('id="tabs"', 'class="tab"', "#tab=", "viewNarr", "Narrative rotation", 'id="trybar"', "Could not reach:"):
            assert gone not in html, gone
        assert 'id="themes"' in html and "Last scans" in html and "Signal</span>" in html
        assert "Show all" in html and "<summary>More</summary>" in html and "Paper buy $100" in html
        card_js = html[html.index("function coinCard"):html.index("function drawView")]
        for jargon in ("accel", "pace", "EXTENDED", "BUILDING", "HIGH"):                                      # no jargon on the card
            assert jargon not in card_js, jargon
        assert "k.early" not in card_js and "badge ST-" not in card_js
        assert "cardSrcs" in card_js and "k.stage" in card_js and "srcChip" in html
        for bad in ("/api/token/short", "/api/token/..%2f..%2fetc%2fpasswd", "/nope"):
            try:
                urllib.request.urlopen(base + bad); assert False
            except urllib.error.HTTPError as e:
                assert e.code == 404
        srv.shutdown()





def test_paper_endpoints_and_csrf():
    import dashboard
    from http.server import ThreadingHTTPServer
    from test_paper import FakeClient
    from scanner.jupiter import SOL_MINT
    tok = "T" * 32
    with tempfile.TemporaryDirectory() as d:
        seeded(d).db.close()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        srv.db_path, srv.client = os.path.join(d, "t.db"), FakeClient({tok: 0.01, SOL_MINT: 100.0})
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def post(path, body, origin=None, ctype="application/json"):
            h = {"Content-Type": ctype}
            if origin:
                h["Origin"] = origin
            req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers=h, method="POST")
            try:
                return 200, json.load(urllib.request.urlopen(req))
            except urllib.error.HTTPError as e:
                return e.code, json.load(e)
        assert post("/api/paper/open", {"token": tok, "size": 10}, origin="https://evil.example")[0] == 403
        assert post("/api/paper/open", {"token": tok, "size": 10}, ctype="text/plain")[0] == 403
        assert post("/api/paper/open", {"token": "bad", "size": 10})[0] == 400
        code, r = post("/api/paper/open", {"token": tok, "unit": "usd", "size": 25, "tp_pct": 40, "sl_pct": 20}, origin=base.replace("http://", "http://"))
        assert code == 200 and r["trade"]["entry_price"] == 0.01 and r["trade"]["signal_stage"]
        led = json.load(urllib.request.urlopen(base + "/api/paper"))
        assert led["summary"]["open"] == 1 and led["attribution"] == "Data by Coingecko API"
        code, r = post(f"/api/paper/{r['trade']['id']}/close", {})
        assert code == 200 and r["trade"]["status"] == "closed"
        srv.shutdown()


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
