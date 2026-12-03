import sys, os, json, tempfile
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import confirm
from scanner.confirm import Sources, title_matches, confirm_rows
from scanner.store import Store

MINT = "HeBESjd1W9feRBFLGCRyQ1BreRP3G4jRgY5JCtpZ4r93"
NOW = datetime(2026, 12, 3, 3, 0, tzinfo=timezone.utc)
SECRET = "BEARER-SECRET-123"


def rfc(dt):
    return dt.strftime("%a, %d %b %Y %H:%M:%S GMT")


def rss(items):
    body = "".join(f"<item><title>{t}</title><link>{u}</link><pubDate>{rfc(d)}</pubDate><source url='x'>{s}</source></item>" for t, u, d, s in items)
    return f"<?xml version='1.0'?><rss><channel>{body}</channel></rss>"


class Net:
    """Mock for confirm._http_get: routes by URL, records every call, never touches the network."""
    def __init__(self, routes=None, default=(0, "")):
        self.routes, self.default, self.calls = routes or {}, default, []

    def __call__(self, url, headers=None, timeout=10.0):
        self.calls.append((url, headers))
        for frag, resp in self.routes.items():
            if frag in url:
                return resp(url) if callable(resp) else resp
        return self.default


def good_routes():
    gn = rss([("Santa Claudia (S-CLAUDIA) memecoin jumps on Solana - Reuters", "https://n.example/a", NOW - timedelta(hours=2), "Reuters"),
              ("Santa Claus visits Lapland - BBC", "https://n.example/b", NOW - timedelta(hours=1), "BBC"),                    # concept only, no crypto context
              ("Santa Claudia coin old story", "https://n.example/old", NOW - timedelta(days=30), "Old")])                      # too old
    return {"news.google.com": (200, gn),
            "token-profiles/latest": (200, json.dumps([{"chainId": "solana", "tokenAddress": MINT}])),
            "token-boosts/latest": (200, "[]"), "token-boosts/top": (200, "[]"),
            "tokens/v1/solana/": (200, json.dumps([{"url": "https://dexscreener.com/solana/p", "info": {"socials": [{"type": "twitter", "url": "u"}], "websites": [{"url": "w"}]}}])),
            "search/trending": (200, json.dumps({"coins": [{"item": {"id": "other-coin", "name": "Other", "symbol": "OTH", "score": 0}}], "categories": [{"name": "Christmas", "slug": "christmas"}]})),
            "/news?": (200, json.dumps([{"title": "Unrelated market news", "url": "https://cg.example/n", "posted_at": NOW.isoformat(), "source_name": "CG", "related_coin_ids": ["bitcoin"]}])),
            "cryptopanic.com": (403, ""), "reddit.com": (403, "")}


def coin(**kw):
    c = {"token": MINT, "symbol": "S-CLAUDIA", "name": "Santa Claudia", "theme": "Holiday / Seasonal", "coingecko_coin_id": None, "sources": ["trending_5m", "new_p1"],
         "concept_query": None, "concept_word": None}
    c.update(kw)
    return c


def run(net, c=None, env=None, store=None):
    confirm._http_get = net
    confirm._last.clear()
    confirm.GAP.update({k: 0 for k in confirm.GAP})                      # no sleeping in tests
    return Sources(store, None, {"COINGECKO_API_KEY": "k", **(env or {})}, NOW).check(c or coin())


def test_title_matching_is_conservative():
    f = title_matches
    assert f("Why $PEPE is pumping", "Pepe", "PEPE") == "cashtag $PEPE"
    assert f("Buy $S-CLAUDIA now", "Santa Claudia", "S-CLAUDIA") == "cashtag $S-CLAUDIA"
    assert f("Santa Claudia memecoin launches on Solana", "Santa Claudia", "SC").startswith("name")
    assert f("Santa Claudia visits the mall", "Santa Claudia", "SC") is None                          # name without a crypto word
    assert f("A cat on Solana", "Cat", "CAT") is None and f("Gold hits record, crypto follows", "Gold", "GOLD") is None   # common words never match alone
    assert f("DOGE", "x", "AI") is None and f("AI token rally on solana", "AI", "AI") is None         # short ticker without $ never matches
    assert f("TERMINUS token trading on Solana", "Terminus Coin", "TERMINUS") == "ticker TERMINUS + crypto context"
    assert f("terminus is a place", "Terminus Coin", "TERMINUS") is None
    assert f(f"tweet mentions {MINT}", "x", "y", MINT) == "contract address" and f("nothing", "x", "y", MINT) is None


def test_confirmed_with_two_independent_sources_and_quoted_headlines():
    net = Net(good_routes())
    r = run(net)
    assert r["status"] == "CONFIRMED" and r["count"] == 2 and r["providers"] == ["google_news", "dexscreener"]
    news = next(s for s in r["sources"] if s["kind"] == "news")
    assert news["title"] == "Santa Claudia (S-CLAUDIA) memecoin jumps on Solana" and news["source"] == "Reuters" and news["url"] == "https://n.example/a"
    assert news["ts"].startswith("2026-12-03T01:00") and news["ago"] == "2h ago"                    # stored with title, source, URL and timestamp
    assert all(s["title"] != "Santa Claus visits Lapland" for s in r["sources"]) and not any("old story" in s["title"] for s in r["sources"])
    assert {s["kind"] for s in r["sources"]} == {"news", "profile"}
    assert r["failed"]["cryptopanic"].startswith("HTTP 403") and r["failed"]["reddit"] == "HTTP 403" and r["skipped"] == {"x": "not configured"}
    assert any(c["kind"] == "theme" and "Christmas" in c["title"] for c in r["context"])               # trending category of the same theme = context only
    assert r["onchain"] == {"trending": ["5m"], "new_pool": True, "categories": []}                    # on-chain lists never count as confirmation


def test_partial_unconfirmed_and_unknown():
    routes = good_routes()
    routes["news.google.com"] = (200, rss([]))
    r = run(Net(routes))
    assert r["status"] == "PARTIAL" and r["providers"] == ["dexscreener"]
    routes["token-profiles/latest"] = (200, "[]")
    routes["tokens/v1/solana/"] = (200, "[]")
    r = run(Net(routes))
    assert r["status"] == "UNCONFIRMED" and r["count"] == 0 and r["sources"] == []                      # sources answered, nothing matched: on-chain only
    r = run(Net({}, default=(0, "")))                                                                  # nothing reachable at all
    assert r["status"] == "UNKNOWN" and r["answered"] == []


def test_dexscreener_boost_is_labelled_paid_and_trending_needs_exact_coin_id():
    routes = good_routes()
    routes["news.google.com"] = (200, rss([]))
    routes["token-boosts/top"] = (200, json.dumps([{"chainId": "solana", "tokenAddress": MINT, "totalAmount": 50}]))
    routes["search/trending"] = (200, json.dumps({"coins": [{"item": {"id": "santa-claudia", "name": "Santa Claudia", "symbol": "S-CLAUDIA", "score": 2}}], "categories": []}))
    r = run(Net(routes), coin())                                                                       # same name + ticker but no coin id: NOT trending (could be a copycat)
    assert "coingecko_trending" not in r["providers"]
    boost = next(s for s in r["sources"] if s["kind"] == "boost")
    assert boost["paid"] is True and "PAID" in boost["title"]
    r = run(Net(routes), coin(coingecko_coin_id="santa-claudia"))
    t = next(s for s in r["sources"] if s["provider"] == "coingecko_trending")
    assert "rank #3" in t["title"] and t["url"].endswith("/coins/santa-claudia")


def test_x_is_off_by_default_and_never_leaks_its_token():
    net = Net(good_routes())
    r = run(net)
    assert "x" in r["skipped"] and not any("api.x.com" in u for u, _ in net.calls)
    routes = good_routes()
    routes["api.x.com"] = (200, json.dumps({"data": [{"id": "99", "text": f"gm check out {MINT} on solana", "created_at": "2026-12-03T02:00:00Z"}]}))
    net = Net(routes)
    r = run(net, env={"X_BEARER_TOKEN": SECRET})
    xs = [s for s in r["sources"] if s["provider"] == "x"]
    assert xs and xs[0]["url"] == "https://x.com/i/web/status/99" and xs[0]["why"] == "contract address"
    assert SECRET not in json.dumps(r)                                                                 # the bearer token is sent as a header and never stored
    assert any(h and h.get("Authorization") == f"Bearer {SECRET}" for _, h in net.calls)


def test_cache_and_failure_memory_limit_calls_and_a_source_error_never_breaks():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        net = Net(good_routes())
        run(net, store=st)
        n1 = len(net.calls)
        net.calls.clear()
        r = run(net, store=st)                                                                         # all cached (45 min coin TTL, 10 min lists, 30 min failures)
        assert net.calls == [] and r["status"] == "CONFIRMED", len(net.calls)
        assert n1 >= 8

    def boom(url, headers=None, timeout=10.0):
        raise RuntimeError("kaboom")
    r = run(boom)
    assert r["status"] == "UNKNOWN" and r["sources"] == []                                             # exceptions are swallowed per provider


def test_confirm_rows_caps_checks_reuses_cache_and_can_be_disabled():
    def row(i, score):
        return {"token": f"T{i}" + "x" * 30, "symbol": f"SYM{i}", "name": f"Name {i}", "theme": "Animal", "theme_evidence": [], "enrich": {}, "sources": [],
                "sig": {"score": score}}
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        confirm._http_get = Net(good_routes())
        rows = [row(1, 70), row(2, 60), row(3, 50), row(4, 20)]
        os.environ["SOURCES_MAX_PER_SCAN"] = "2"
        try:
            s = confirm_rows(st, None, rows, log=lambda *_: None)
            assert s["checked"] == 2 and rows[0].get("confirmation") and rows[1].get("confirmation") and not rows[2].get("confirmation") and not rows[3].get("confirmation")
            s = confirm_rows(st, None, rows, log=lambda *_: None)                                       # the first two are reused; the next best gets checked
            assert s["reused"] == 2 and s["checked"] == 1 and rows[2].get("confirmation") and not rows[3].get("confirmation")   # score 20 < 35 is never checked
            assert st.conf_latest_map()[rows[0]["token"]] in ("CONFIRMED", "PARTIAL", "UNCONFIRMED", "UNKNOWN")
            os.environ["SOURCES_ENABLED"] = "false"
            fresh = [row(9, 80)]
            assert confirm_rows(st, None, fresh, log=lambda *_: None)["checked"] == 0 and "confirmation" not in fresh[0]
        finally:
            os.environ.pop("SOURCES_MAX_PER_SCAN", None); os.environ.pop("SOURCES_ENABLED", None)


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
