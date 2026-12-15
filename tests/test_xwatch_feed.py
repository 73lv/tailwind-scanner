"""The ingest feed (POST /api/xwatch/ingest), strict relevance, terms, and X-search candidate discovery (CoinGecko mocked)."""
import sys, os, json, tempfile, threading, urllib.request, urllib.error
os.environ["THESIS_PUMP_X_ONLY"] = "0"      # these tests cover the generic thesis pipeline; the pump.fun-X-link-only rule is tested in test_alpha_pump.py
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from http.server import ThreadingHTTPServer
import dashboard
from scanner import xwatch, writeup, filter as filt, mcap
from scanner.store import Store

NOW = datetime.now(timezone.utc)
TOKEN = "t" * 43
A = "A" * 43 + "p"          # valid base58 (A, p are in the alphabet)
B = "B" * 43 + "p"
C = "C" * 43 + "p"
D = "D" * 43 + "p"


def iso(h=1.0):
    return (NOW - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")


def post(i, handle="elonmusk", text="we need quantum security now", h=1.0, **kw):
    return {"id": str(i), "handle": handle, "text": text, "created_at": iso(h), "url": f"https://x.com/{handle}/status/{i}", "likes": 5, "views": 90, **kw}


class Srv:
    def __init__(self, token=TOKEN):
        self.d = tempfile.mkdtemp()
        Store(os.path.join(self.d, "t.db")).db.close()
        self.old = os.environ.get("XWATCH_INGEST_TOKEN")
        if token is None:
            os.environ.pop("XWATCH_INGEST_TOKEN", None)
        else:
            os.environ["XWATCH_INGEST_TOKEN"] = token
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        self.srv.db_path, self.srv.client = os.path.join(self.d, "t.db"), None
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def close(self):
        self.srv.shutdown()
        if self.old is None:
            os.environ.pop("XWATCH_INGEST_TOKEN", None)
        else:
            os.environ["XWATCH_INGEST_TOKEN"] = self.old

    def req(self, path, body=None, token=TOKEN, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        h = {"Content-Type": "application/json"}
        if token:
            h["X-Ingest-Token"] = token
        r = urllib.request.Request(self.base + path, data=data, headers=h, method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(r) as resp:
                return resp.status, json.load(resp)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")


def test_ingest_auth_rejects_missing_or_wrong_token_and_is_off_without_the_env_var():
    s = Srv()
    try:
        assert s.req("/api/xwatch/ingest", {"posts": [post(1)]}, token=None)[0] == 401
        assert s.req("/api/xwatch/ingest", {"posts": [post(1)]}, token="wrong")[0] == 401
        assert s.req("/api/xwatch/ingest", {"posts": [post(1)]}, token=TOKEN[:-1])[0] == 401
        code, out = s.req("/api/xwatch/ingest", {"posts": [post(1)]})
        assert code == 200 and out["accepted"] == 1 and out["rejected"] == 0
        assert s.req("/api/xwatch/status")[1]["posts_48h"] == 1                      # the 401s stored nothing
    finally:
        s.close()
    off = Srv(token=None)
    try:
        assert off.req("/api/xwatch/ingest", {"posts": [post(1)]})[0] == 404          # disabled: not even a 401 hint
        assert off.req("/api/xwatch/status")[1]["enabled"] is False
    finally:
        off.close()
    assert xwatch.check_token("x", {}) is False and xwatch.check_token("", {"XWATCH_INGEST_TOKEN": "x"}) is False
    assert xwatch.check_token("secret", {"XWATCH_INGEST_TOKEN": "secret"}) is True


def test_size_caps_and_bad_bodies():
    s = Srv()
    try:
        assert s.req("/api/xwatch/ingest", {"posts": [post(i) for i in range(200)]})[0] == 200
        assert s.req("/api/xwatch/ingest", {"posts": [post(i) for i in range(201)]})[0] == 413
        assert s.req("/api/xwatch/ingest", {"posts": [], "candidates": [{"address": A}] * 51})[0] == 413
        big = {"posts": [post(1, text="x" * 600_000)]}
        assert s.req("/api/xwatch/ingest", big)[0] == 413                                # over 512KB
        assert s.req("/api/xwatch/ingest", raw=b"{nope")[0] == 400
        assert s.req("/api/xwatch/ingest", {"posts": "no"})[0] == 400
        assert s.req("/api/xwatch/status")[1]["posts_48h"] == 200
    finally:
        s.close()


def test_upsert_by_id_keeps_48h_and_validates_posts():
    db = Store(os.path.join(tempfile.mkdtemp(), "x.db")).db
    out = xwatch.ingest(db, [post(1, text="first"), post(1, text="edited text", likes=99), post(2, h=60), {"id": "3"}, post(4, handle="bad handle!"),
                             post(5, handle="@WatcherGuru"), post(6, text="  ")], now=NOW)
    assert out["accepted"] == 3 and out["rejected"] == 4                                 # 1 (twice), 5 and... 2 is too old, 3/4/6 invalid
    rows = {p["id"]: p for p in xwatch.ingested(db, NOW)}
    assert set(rows) == {"1", "5"} and rows["1"]["text"] == "edited text" and rows["1"]["likes"] == 99      # upsert by id, one row
    # an old row is pruned on the next push
    db.execute("INSERT INTO xwatch_posts(id,handle,text,created_at,received_at) VALUES('old','nypost','old news',?,0)", (iso(60),))
    xwatch.ingest(db, [post(7)], now=NOW)
    assert db.execute("SELECT COUNT(*) FROM xwatch_posts WHERE id='old'").fetchone()[0] == 0
    st = xwatch.status(db, {"XWATCH_INGEST_TOKEN": "x"}, NOW)
    assert st["enabled"] is True and st["posts_48h"] == 3 and st["last_ingest_at"]


def test_watchlist_handles_are_tagged_watchlist_and_others_post():
    db = Store(os.path.join(tempfile.mkdtemp(), "x.db")).db
    xwatch.ingest(db, [post(1, handle="elonmusk", text="quantum security is the future", matched_coin_id=A),
                       post(2, handle="randomtrader", text="quantum security is the future", matched_coin_id=A)], now=NOW)
    coin = {"name": "Post-Quantum Cat", "symbol": "PQC", "token": A, "keywords": ["quantum", "security"]}
    out = xwatch.for_coin(coin, now=NOW, posts=xwatch.ingested(db, NOW))
    items = out["mentions"] + out["catalysts"]
    assert [i["handle"] for i in items] == ["elonmusk", "randomtrader"] and [i["tier"] for i in items] == ["watchlist", "post"]   # watchlist first
    assert items[0]["label"] == "X post by @elonmusk" and items[0]["url"] == "https://x.com/elonmusk/status/1"
    e1 = writeup.x_posts({"x_watch": out, "token": A})
    assert e1[0]["watch"] is True and e1[0]["handle"] == "elonmusk"                      # watchlist accounts first
    e2 = writeup.x_posts({"x_watch": {"mentions": [], "catalysts": [items[1]]}, "token": A})
    assert e2[0]["watch"] is False and e2[0]["handle"] == "randomtrader"                 # never 'watchlist' for an outside account


def test_evidence_from_ingested_posts_when_there_is_no_x_api_key():
    store = Store(os.path.join(tempfile.mkdtemp(), "x.db"))
    st = xwatch.refresh(store, fetch=True, env={}, now=NOW)
    assert st["line"] == "X watchlist: needs X API key"
    xwatch.ingest(store.db, [post(1, text="We need quantum security now", handle="elonmusk")], now=NOW)
    st = xwatch.refresh(store, fetch=True, env={}, now=NOW)
    assert st["ok"] and st["n"] == 1 and st["line"].startswith("X watchlist: fed by Buidl, last update ") and "needs" not in st["line"]
    assert xwatch.status_line().startswith("X watchlist: fed by Buidl")
    coin = {"name": "Post-Quantum Cat", "symbol": "PQC", "token": A, "keywords": ["quantum", "security"]}
    out = xwatch.for_coin(coin, now=NOW)
    assert out["catalysts"] and out["catalysts"][0]["handle"] == "elonmusk"
    # the bearer token path wins when it is set (no ingest read)
    assert xwatch.refresh(None, fetch=False, env={"X_BEARER_TOKEN": "t"}, now=NOW)["line"] != st["line"]


def test_strict_relevance_related_vs_unrelated():
    coin = {"name": "Post-Quantum Cat", "symbol": "PQC", "token": A, "keywords": ["quantum", "security"]}
    def hit(text, **kw):
        out = xwatch.for_coin(coin, now=NOW, posts=[{"id": "1", "handle": "elonmusk", "text": text, "created_at": iso(), **kw}])
        return (out["mentions"] + out["catalysts"]) or None
    assert hit("aping $PQC right now")                                                   # $TICKER
    assert hit("Post-Quantum Cat is the one")                                            # exact name
    assert hit(f"CA: {A}")                                                               # contract address
    assert hit("quantum security is the next big thing")                                 # 2+ distinctive keywords
    assert hit("only quantum here") is None                                              # 1 keyword is not enough
    assert hit("only quantum here", matched_coin_id=A)                                   # pushed for this coin + 1 keyword
    assert hit("nothing related at all", matched_coin_id=A) is None                      # pushed for it, but the text has no keyword
    assert hit("only quantum here", matched_coin_id=B) is None                           # pushed for another coin
    # a huge popular post from a big account is never attached because it is popular
    assert hit("BREAKING: huge announcement today everyone", likes=900000, views=90000000) is None
    assert hit("the cat video of the day, good dog too", likes=500000) is None            # generic words never count
    assert hit("PQC is pumping") is None                                                  # a bare ticker is not a cashtag
    # the thesis then uses the existing fallback
    th = writeup.compose("Post-Quantum Cat", "PQC", None, {}, None, None, "THIN", None, [], {}, {"x_watch": {"mentions": [], "catalysts": []}, "token": A})["thesis"]
    assert th == "no clear story on x yet, it's just trading on momentum."


def test_coin_keywords_drop_generic_words():
    kws = xwatch.coin_keywords("The Solana Pump Coin AI", "TSPC")
    assert kws == []                                                                      # coin, sol, pump, the, ai alone are not story words
    assert xwatch.coin_keywords("GenZEconomicallyExploitedTraders", "GEET", "gen z traders") == ["economically", "exploited", "traders"]
    assert "quantum" in xwatch.coin_keywords("Post-Quantum Cat", "PQC", "quantum")


def test_terms_endpoint_lists_shown_coins_with_story_words():
    sigs = [{"token": A, "symbol": "JNK", "name": "Junk Coin", "junk": True},
            {"token": B, "symbol": "PQC", "name": "Post-Quantum Cat", "junk": False, "card": {"lore": {"wu_args": {"meta": {"kw": "quantum", "n": 3}}, "evidence_theme": {"hits": ["cryptography"]}}}}]
    out = xwatch.terms_for(sigs + [{"token": f"{i:044d}", "symbol": f"T{i}", "name": f"Name{i}"} for i in range(40)], 30)
    assert len(out) == 30 and out[0]["coin_id"] == B and A not in [x["coin_id"] for x in out]            # clean first, junk last (cut by the 30 limit)
    top = out[0]
    assert set(top) == {"coin_id", "ticker", "name", "meta", "keywords"} and top["meta"] == "quantum"
    assert "quantum" in top["keywords"] and "cryptography" not in top["keywords"]       # website / token-page words are not search terms and "cat" not in top["keywords"] and "post" not in top["keywords"]
    # over HTTP, no auth, from a seeded DB
    s = Srv()
    try:
        code, body = s.req("/api/xwatch/terms")
        assert code == 200 and body == {"terms": []}
    finally:
        s.close()


# ---- X search as a discovery source ----------------------------------------------------------------------------------------
def pool_json(addr, symbol="XTK", name="X Token", fdv=12_000.0, liq=8_000.0):
    return {"data": [{"id": f"solana_P{addr[:6]}", "attributes": {"address": "P" + addr[:30], "name": f"{symbol} / SOL", "pool_created_at": iso(3), "base_token_price_usd": "0.00002",
                                                                  "fdv_usd": str(fdv), "market_cap_usd": None, "reserve_in_usd": str(liq),
                                                                  "transactions": {"h1": {"buys": 30, "sells": 10, "buyers": 20, "sellers": 8}}, "volume_usd": {"h1": "12000"}, "price_change_percentage": {"h1": "12"}},
                      "relationships": {"base_token": {"data": {"id": f"solana_{addr}"}}, "dex": {"data": {"id": "pumpswap"}}}}],
            "included": [{"id": f"solana_{addr}", "type": "token", "attributes": {"address": addr, "symbol": symbol, "name": name}}]}


class FakeClient:
    def __init__(self, table):
        self.table, self.calls = table, []

    def token_pools(self, addr):
        self.calls.append(addr)
        return self.table.get(addr)


def cand(addr, handle="WatcherGuru", i=1, ticker="XTK"):
    return {"address": addr, "ticker": ticker, "post_id": str(i), "handle": handle, "text": f"new gem ${ticker} {addr} is live", "url": f"https://x.com/{handle}/status/{i}", "created_at": iso(0.2)}


def test_candidates_validate_dedupe_and_queue_without_lookups():
    db = Store(os.path.join(tempfile.mkdtemp(), "x.db")).db
    bad = [cand("0" * 40), cand("short"), cand("l" * 44), {"address": 5}, "nope", cand(A + "extra" * 3)]
    out = xwatch.ingest(db, [], bad + [cand(A), cand(A, i=2), cand(B, handle="randomtrader", i=3)], now=NOW)
    assert out["candidates"] == {"new": 2, "duplicate": 1, "invalid": 6}
    st = xwatch.status(db, {}, NOW)
    assert st["candidates_received"] == 2 and st["pending"] == 2 and st["added"] == st["out_of_range"] == st["not_found"] == 0
    assert xwatch.MINT_RE.match(A) and not xwatch.MINT_RE.match("0" * 43) and not xwatch.MINT_RE.match("A" * 31) and not xwatch.MINT_RE.match("A" * 45)
    assert {p["id"] for p in xwatch.ingested(db, NOW)} == {"1", "2", "3"}                  # every post carrying an address is stored as evidence (a duplicate address queues once)


def test_discovery_adds_in_range_coins_skips_the_rest_and_caches_negatives():
    store = Store(os.path.join(tempfile.mkdtemp(), "x.db"))
    xwatch.ingest(store.db, [], [cand(A, "WatcherGuru", 1, "AAA"), cand(B, "randomtrader", 2, "BBB"), cand(C, "elonmusk", 3, "CCC"), cand(D, "nypost", 4, "DDD")], now=NOW)
    fc = FakeClient({A: pool_json(A, "AAA", "A Token", fdv=12_000, liq=8_000), B: pool_json(B, "BBB", "B Token", fdv=700_000, liq=90_000), D: pool_json(D, "DDD", "D Token", fdv=9_000, liq=1_500)})
    rows = [{"token": D, "symbol": "DDD", "sources": ["new_p1"]}]                         # D is already tracked by the pool sources
    out = xwatch.discover(fc, store, rows, NOW, log=lambda *_: None, env={})
    assert out["added"] == 1 and out["out_of_range"] == 1 and out["not_found"] == 1 and out["known"] == 1
    assert sorted(fc.calls) == sorted([A, B, C])                                           # D was not looked up
    added = [r for r in rows if r["token"] == A][0]
    assert added["sources"] == ["x_search"] and added["symbol"] == "AAA" and 2_000 <= added["cap_usd"] <= 15_000 and not filt.cap_reason(added)
    assert "x_search" in rows[0]["sources"] and len(rows) == 2                            # tagged, not duplicated; B and C are not stored as coins
    st = xwatch.status(store.db, {}, NOW)
    assert (st["candidates_received"], st["added"], st["out_of_range"], st["not_found"]) == (4, 2, 1, 1)
    # the next scan: negatives come from the 6h cache, only the added coin is refreshed
    fc.calls.clear()
    rows2 = []
    out2 = xwatch.discover(fc, store, rows2, NOW + timedelta(minutes=5), log=lambda *_: None, env={})
    assert sorted(fc.calls) == sorted([A, D]) and {r["token"] for r in rows2} == {A, D} and out2["added"] == 0 and out2["refreshed"] == 2
    # the same junk rules apply as for every other coin
    thin = {**added, "liq": 2_500.0}
    assert filt.REASON_LOW_LIQ in filt.classify(thin)["junk_reasons"] and not filt.classify(added)["junk"]


def test_the_candidates_post_becomes_the_coins_evidence_and_found_on_x_tag():
    store = Store(os.path.join(tempfile.mkdtemp(), "x.db"))
    xwatch.ingest(store.db, [], [cand(A, "WatcherGuru", 1, "AAA"), cand(B, "randomtrader", 2, "BBB")], now=NOW)
    fc = FakeClient({A: pool_json(A, "AAA", "A Token"), B: pool_json(B, "BBB", "B Token")})
    rows = []
    xwatch.discover(fc, store, rows, NOW, log=lambda *_: None, env={})
    posts = xwatch.ingested(store.db, NOW)
    ev = {}
    for r in rows:
        ev[r["symbol"]] = xwatch.for_coin({"name": r["name"], "symbol": r["symbol"], "token": r["token"]}, now=NOW, posts=posts)
    a = ev["AAA"]["mentions"][0]
    assert a["handle"] == "WatcherGuru" and a["tier"] == "watchlist" and a["label"] == "X post by @WatcherGuru" and a["why"] == "contract address"
    assert writeup.x_posts({"x_watch": ev["AAA"], "token": A})[0]["watch"] is True
    assert writeup.x_posts({"x_watch": ev["BBB"], "token": B})[0]["watch"] is False                              # outside handle: not watchlist
    # a post about address A is not attached to coin B
    assert xwatch.for_coin({"name": "B Token", "symbol": "BBB", "token": B}, now=NOW, posts=[p for p in posts if p["id"] == "1"]) == {"mentions": [], "catalysts": []}
    html = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "index.html"), encoding="utf-8").read()
    assert "found on" in html and 'includes("x_search")' in html and "${xTag(s)}" in html


def _thesis(addr=A, lines=None, **kw):
    return {"coin_id": addr, "lines": lines or ["there's chatter on x about quantum security, so i think $pqc could run as a quantum security play."], **kw}


def test_written_theses_validate_store_replace_and_expire():
    db = Store(os.path.join(tempfile.mkdtemp(), "x.db")).db
    bad = [
        {"lines": ["ok"]},                                                                      # no address
        {"coin_id": "short", "lines": ["ok line here"]},
        {"address": A, "lines": []},
        {"address": A, "lines": ["x"] * 4},
        {"address": A, "lines": ["x" * 221]},
        {"address": A, "lines": ["this is a meme coin play"]},
        {"address": A, "lines": ["a memecoin story"]},
        {"address": A, "lines": ["why now this matters"]},
        {"address": A, "lines": ["it holds if volume stays"]},
        {"address": A, "lines": ["it dies if liquidity leaves"]},
        {"address": A, "lines": ["a vamp of the original"]},
        {"address": A, "lines": ["Early: just listed"]},
        {"address": A, "lines": [123]},
        "nope",
    ]
    good = _thesis(A, ["There's Chatter On X About Quantum Security, So I Think $PQC Could Run As A Quantum Security Play.",
                       "there's signs of real buying, buys almost double sells in the last hour."],
                   handle="@WatcherGuru", post_url="https://x.com/WatcherGuru/status/1")
    out = xwatch.ingest(db, [], theses=bad + [good], now=NOW)
    assert out["theses"] == {"accepted": 1, "rejected": len(bad), "replaced": 0} and out["accepted"] == 0
    rec = xwatch.written_for(db, A, NOW)
    assert rec and rec["fresh"] and rec["lines"][0].startswith("there's chatter on x about quantum security")   # lowercased
    assert rec["handle"] == "WatcherGuru" and rec["post_url"].endswith("/1")
    # replace
    out2 = xwatch.ingest(db, [], theses=[_thesis(A, ["a real story line about quantum security, from a watched account"])], now=NOW)
    assert out2["theses"]["replaced"] == 1 and xwatch.written_for(db, A, NOW)["lines"] == ["a real story line about quantum security, from a watched account"]
    # a placeholder never replaces it (see tests/test_thesis_pipeline.py)
    out3 = xwatch.ingest(db, [], theses=[_thesis(A, ["no clear story on x yet, it's just trading on momentum."])], now=NOW)
    assert out3["theses"] == {"accepted": 0, "rejected": 1, "replaced": 0} and xwatch.written_for(db, A, NOW)["lines"] == ["a real story line about quantum security, from a watched account"]
    # older than THESIS_TTL_H (24 hours) is kept on file but not used
    old = NOW + timedelta(hours=25)
    assert xwatch.written_for(db, A, old) is None and xwatch.written_of(db, A, old)["fresh"] is False
    assert xwatch.written_for(db, A, NOW + timedelta(hours=23)) is not None
    lv = {"writeup": {"thesis_lines": ["template line"], "thesis": "template line"}}
    assert xwatch.apply_written(lv, A, db, NOW) == "written" and lv["writeup"]["thesis_lines"] == ["a real story line about quantum security, from a watched account"] and lv["thesis_source"] == "written"
    lv2 = {"writeup": {"thesis_lines": ["template line"], "thesis": "template line"}}
    assert xwatch.apply_written(lv2, A, db, old) == "template" and lv2["writeup"]["thesis_lines"] == ["template line"] and lv2["thesis_source"] == "template"
    # coin_id and address are equivalent
    assert xwatch.clean_thesis({"address": B, "lines": ["a written line about the coin"]}, NOW)["address"] == B


def test_ingest_http_accepts_theses_and_rejects_too_many():
    s = Srv()
    try:
        code, out = s.req("/api/xwatch/ingest", {"theses": [_thesis()]})
        assert code == 200 and out["theses"]["accepted"] == 1 and out["accepted"] == 0
        assert s.req("/api/xwatch/ingest", {"theses": [_thesis()] * 61})[0] == 413
        # mixed body still works
        code, out = s.req("/api/xwatch/ingest", {"posts": [post(9)], "candidates": [], "theses": [_thesis(B, ["another written line about the other coin"])]})
        assert code == 200 and out["accepted"] == 1 and out["theses"]["accepted"] == 1
        q = s.req("/api/xwatch/thesis-queue")
        assert q[0] == 200 and q[1] == {"coins": []}                                   # empty scan: empty queue, no auth
    finally:
        s.close()


def test_thesis_queue_lists_non_junk_coins_in_every_tier_with_or_without_posts():
    now = NOW
    sigs = [
        {"token": A, "symbol": "PQC", "name": "Post-Quantum Cat", "band": "low", "cap_usd": 8_000, "cap_kind": "FDV",
         "liq": 5_000, "buys_h1": 20, "sells_h1": 10, "vol_h1": 9_000, "chg_h1": 12.0, "theme": "Tech / AI", "junk": False,
         "card": {"more": {"has": True, "posts": [{"handle": "WatcherGuru", "text": "we need quantum security now", "url": "https://x.com/WatcherGuru/status/1"}]}}},
        {"token": B, "symbol": "NON", "name": "No Post Coin", "band": "average", "cap_usd": 80_000, "liq": 20_000,
         "buys_h1": 8, "sells_h1": 7, "vol_h1": 4_000, "chg_h1": -3.0, "theme": "Animal", "junk": False, "card": {"more": None}},
        {"token": C, "symbol": "JNK", "name": "Junk Coin", "band": "higher", "cap_usd": 200_000, "liq": 1_000, "junk": True},
    ]
    db = Store(os.path.join(tempfile.mkdtemp(), "x.db")).db
    xwatch.ingest(db, [], theses=[_thesis(A, ["there's chatter on x about quantum security, so i think $pqc could run as a quantum security play."])], now=now)
    q = xwatch.thesis_queue(sigs, db, now)
    assert [c["ticker"] for c in q] == ["PQC", "NON"]                                  # junk dropped; a coin with no X post is kept
    a, b = q
    assert a["address"] == A and a["band"] == "low" and a["mcap"] == 8_000 and a["liquidity"] == 5_000
    assert a["buys_h1"] == 20 and a["sells_h1"] == 10 and a["vol_h1"] == 9_000 and a["chg_h1"] == 12.0 and a["theme"] == "Tech / AI"
    assert a["posts"] == [{"handle": "WatcherGuru", "text": "we need quantum security now", "url": "https://x.com/WatcherGuru/status/1"}]
    assert a["written"] is True and a["written_age_s"] == 0 and a["written_lines"][0].startswith("there's chatter")
    assert b["ticker"] == "NON" and b["posts"] == [] and b["written"] is False and b["written_lines"] is None and b["written_age_s"] is None
    # expired thesis: still listed, marked not written
    late = xwatch.thesis_queue(sigs, db, now + timedelta(hours=25))
    assert late[0]["written"] is False and late[0]["written_age_s"] >= 24 * 3600 and late[0]["written_lines"] is None


def test_overview_prefers_a_fresh_written_thesis_and_marks_the_source():
    from scanner.dashboard_data import overview
    from test_scoring import pool
    from scanner.scoring import score_pool
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        r = pool(token=A, symbol="PQC", name="Post-Quantum Cat", pool="P" * 32, price_usd=0.5, url="u", fdv=8_000.0)
        r["sig"] = score_pool(r)
        st.save_scan(NOW, "coingecko-pro", [r], [], [], 1)
        o = overview(st, d)
        row = next(s for s in o["signals"] if s["token"] == A)
        assert row["thesis_source"] == "template" and row["card"]["lore"]["thesis_source"] == "template"
        tl = row["card"]["lore"]["thesis_lines"]
        assert "chatter on x" not in " ".join(tl) and "so i think" not in " ".join(tl)
        assert tl[0].startswith("there's signs of real buying") or tl == ["no clear story on x yet, it's just trading on momentum."]
        written = ["people on x are talking about post-quantum wallets after @watcherguru posted, so i think $pqc could run as a quantum security play.",
                   "there's signs of real buying, 20 buys vs 10 sells in the last hour."]
        xwatch.ingest(st.db, [], theses=[_thesis(A, written)], now=NOW)
        o2 = overview(st, d)
        row2 = next(s for s in o2["signals"] if s["token"] == A)
        assert row2["thesis_source"] == "written" and row2["card"]["lore"]["thesis_source"] == "written"
        assert row2["card"]["lore"]["thesis_lines"] == written
        assert "meme coin" not in " ".join(written)




def test_written_thesis_pushed_after_the_scan_shows_on_overview_and_detail():
    """Deploy wipes the DB, the first scan runs, then the feed pushes theses: that scan is older than the theses.
    The written lines must still replace the template on the overview row and the detail panel (and an empty write-up must not block them)."""
    from scanner.dashboard_data import overview, token_detail
    from test_scoring import pool
    from scanner.scoring import score_pool
    scan_t = datetime.now(timezone.utc) - timedelta(minutes=5)
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        r = pool(token=A, symbol="PQC", name="Post-Quantum Cat", pool="P" * 32, price_usd=0.5, url="u", fdv=8_000.0)
        r["sig"] = score_pool(r)
        st.save_scan(scan_t, "coingecko-pro", [r], [], [], 1)
        written = ["quantum resistance is getting talked about on x, so i think $pqc could run as a quantum security play.",
                   "there's signs of real buying, 20 buys vs 10 sells in the last hour."]
        xwatch.ingest(st.db, [], theses=[_thesis(A, written)], now=datetime.now(timezone.utc))
        row = next(s for s in overview(st, d)["signals"] if s["token"] == A)
        assert row["thesis_source"] == "written" and row["card"]["lore"]["thesis_source"] == "written"
        assert row["card"]["lore"]["thesis_lines"] == written
        det = token_detail(st, None, A, live=False)
        assert det["thesis_source"] == "written" and det["lore"]["writeup"]["thesis_lines"] == written
        # empty write-up dict on the lore view: still replaced
        lv = {"writeup": {}, "story": []}
        assert xwatch.apply_written(lv, A, st.db, scan_t) == "written" and lv["writeup"]["thesis_lines"] == written
        # still expires 24 hours after it was pushed
        assert xwatch.written_for(st.db, A, datetime.now(timezone.utc) + timedelta(hours=25)) is None
        assert xwatch.written_for(st.db, A, datetime.now(timezone.utc) + timedelta(hours=23)) is not None


def test_record_call_keeps_the_earliest_and_calls_for_returns_age():
    from datetime import datetime, timezone, timedelta
    from scanner.store import Store
    db = Store(os.path.join(tempfile.mkdtemp(), "calls.db")).db
    now = datetime(2026, 12, 7, 16, 0, tzinfo=timezone.utc)
    earlier = now - timedelta(minutes=12)
    later = now - timedelta(minutes=2)
    assert xwatch.record_call(db, A, "caller1", earlier, url="https://x.com/caller1/status/1", now=now)
    assert not xwatch.record_call(db, A, "caller2", later, url="https://x.com/caller2/status/2", now=now)
    got = xwatch.calls_for(db, [A], now=now)
    assert got[A]["handle"] == "caller1" and got[A]["age_s"] == 12 * 60
    assert abs(got[A]["age_h"] - 0.2) < 1e-9



def test_ingest_strips_lone_surrogates_and_does_not_fail_the_batch():
    """A lone UTF-16 surrogate (half an emoji, as from truncation) is stripped; other rows still store."""
    db = Store(os.path.join(tempfile.mkdtemp(), "surr.db")).db
    lone = chr(0xD83D)                                              # high surrogate, not a valid character on its own
    messy = "hello " + lone + " world"
    out = xwatch.ingest(db, [post(1, text=messy), post(2, text="a clean follow-up")],
                        candidates=[{"address": A, "handle": "alice", "text": "ca " + messy, "created_at": iso(1), "post_id": "99"},
                                    {"address": B, "handle": "bob", "text": "just the mint", "created_at": iso(1), "post_id": "98"}],
                        theses=[{"address": A, "lines": ["people are talking about " + messy + ", so i think this could run as that play."]}],
                        now=NOW)
    assert out["ok"] is True and out["accepted"] == 2 and out["rejected"] == 0
    assert out["candidates"]["new"] == 2 and out["candidates"]["invalid"] == 0
    assert out["theses"]["accepted"] == 1 and out["theses"]["rejected"] == 0
    rows = {p["id"]: p for p in xwatch.ingested(db, NOW)}
    assert "hello" in rows["1"]["text"] and "world" in rows["1"]["text"]
    assert lone not in rows["1"]["text"]
    stored = db.execute("SELECT text FROM xwatch_candidates WHERE address=?", (A,)).fetchone()[0]
    assert "hello" in stored and lone not in stored
    rec = xwatch.written_of(db, A, NOW)
    assert rec and "hello" in rec["lines"][0] and lone not in rec["lines"][0]
    # truncation happens after stripping, so a mid-emoji cut cannot leave a trailing surrogate
    clipped = xwatch.sanitize_text("a" * 1499 + lone + "b", 1500)
    assert clipped == "a" * 1499 + "b" and lone not in clipped
    clipped.encode("utf-8")                                         # must not raise
    # HTTP: JSON with a \\ud83d escape, the same way a truncated emoji arrives
    srv = Srv()
    try:
        body = {"posts": [post(10, text="keep me")], "candidates": [{"address": C, "handle": "eve", "text": "hi", "created_at": iso(1), "post_id": "70"}]}
        raw = json.dumps(body, ensure_ascii=True).replace('"hi"', '"hi \\ud83d there"')
        code, out = srv.req("/api/xwatch/ingest", raw=raw.encode())
        assert code == 200 and out["ok"] is True, (code, out)
        assert out["candidates"]["new"] == 1 and out["accepted"] == 1
        st = Store(srv.srv.db_path).db
        txt = st.execute("SELECT text FROM xwatch_candidates WHERE address=?", (C,)).fetchone()[0]
        assert "hi" in txt and "there" in txt and lone not in txt
        txt.encode("utf-8")
    finally:
        srv.close()

    # one row that still blows up on insert is rejected; the rest of the batch is kept
    blown = []
    real = xwatch._upsert_post
    def boom(db, p, now):
        if p["id"] == "boom1":
            raise UnicodeEncodeError("utf-8", "x", 0, 1, "surrogates not allowed")
        return real(db, p, now)
    xwatch._upsert_post = boom
    try:
        db2 = Store(os.path.join(tempfile.mkdtemp(), "surr2.db")).db
        out = xwatch.ingest(db2, [post("boom1", text="will fail"), post(12, text="still saved")], now=NOW)
        assert out["ok"] is True and out["accepted"] == 1 and out["rejected"] == 1
        ids = {p["id"] for p in xwatch.ingested(db2, NOW)}
        assert ids == {"12"}
    finally:
        xwatch._upsert_post = real



def test_xwatch_feed_mirror_round_trips_theses_posts_and_candidates():
    d = tempfile.mkdtemp()
    path = os.path.join(d, "t.db")
    mirror = xwatch.mirror_path(path)
    db = Store(path).db
    xwatch.ingest(db, [post(1, text="quantum security now", matched_coin_id=A)],
                  candidates=[cand(A, i=1)],
                  theses=[_thesis(A, ["people on x are talking about quantum security, so i think this could run as that play."])],
                  now=NOW, path=mirror)
    assert os.path.isfile(mirror)
    db2 = Store(os.path.join(d, "empty.db")).db
    got = xwatch.load_mirror(db2, mirror)
    assert got["theses"] == 1 and got["posts"] >= 1 and got["candidates"] == 1
    rec = xwatch.written_for(db2, A, NOW)
    assert rec and rec["lines"][0].startswith("people on x are talking about quantum security")
    assert any(p["id"] == "1" for p in xwatch.ingested(db2, NOW))


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_") and callable(fn):
            fn(); print("ok", k)
