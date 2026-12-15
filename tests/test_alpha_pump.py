"""Alpha calls ingest/list, the exporter, pump.fun discovery, and the pump.fun-X-link-only thesis rule."""
import sys, os, json, sqlite3, tempfile, time
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from datetime import datetime, timezone
from scanner import alphacalls, pumpdisc, xwatch
from scanner.store import Store
from test_xwatch_feed import Srv, TOKEN, A, B, C
os.environ["THESIS_PUMP_X_ONLY"] = "1"       # the importer above turns it off for its own tests

M1 = "9t4dNVUykSr9HLcHvkQ5u4P6xBs59Xw2covY2Ys7pump"
M2 = "H1tScszzZ3Jj7XdFeHYmQUEcFsk2r8CnJtG8qdcSpump"


def call(m=M1, t=1797329091.9, **kw):
    return {"mint": m, "symbol": "max", "called_at": t, "entry_mc": 6957.7, "cur_mc": 3789.5, "peak_mc": 7467.9,
            "peak_5m": 0.54, "peak_1h": 1.9, "rug": 0, "x_url": "https://x.com/maxpfun/status/2132777138210111911", "x_handle": "maxpfun", **kw}


def test_alpha_ingest_auth_upsert_list():
    s = Srv()
    try:
        assert s.req("/api/alpha/ingest", {"calls": [call()]}, token=None)[0] == 401
        assert s.req("/api/alpha/ingest", {"calls": [call()]}, token="nope")[0] == 401
        assert s.req("/api/alpha/ingest", {"calls": "x"})[0] == 400
        assert s.req("/api/alpha/ingest", {"calls": [call()] * 501})[0] == 413
        code, out = s.req("/api/alpha/ingest", {"calls": [call(), call(M2, 1797289585.4, rug=1), {"mint": "bad"}]})
        assert code == 200 and out["new"] == 2 and out["rejected"] == 1, out
        code, out = s.req("/api/alpha/ingest", {"calls": [call(), call(M2, 1797289585.4, rug=1)]})
        assert out["new"] == 0 and out["updated"] == 2                       # idempotent re-push of the full history
        code, out = s.req("/api/alpha/calls")
        assert code == 200 and out["total"] == 2
        c0, c1 = out["calls"]
        assert c0["mint"] == M1 and c1["status"] == "rug"                      # newest first
        assert abs(c0["peak_mult"] - 1.9) < 1e-9 and c0["status"] is None
        assert c0["pump_url"].endswith(M1) and "dexscreener" in c0["dex_url"]
    finally:
        s.close()
    off = Srv(token=None)
    try:
        assert off.req("/api/alpha/ingest", {"calls": [call()]})[0] == 404
    finally:
        off.close()


def test_alpha_dead_and_bad_links():
    c = alphacalls.clean(call(cur_mc=1000.0, x_url="javascript:alert(1)"))
    assert c["x_url"] is None and alphacalls.status_of(c) == "dead"


def test_exporter_build_from_copy():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), "tools"))
    import push_alpha_calls as ex
    d = tempfile.mkdtemp()
    p = os.path.join(d, "a.sqlite")
    db = sqlite3.connect(p)
    db.execute("CREATE TABLE calls(mint TEXT PRIMARY KEY, symbol TEXT, name TEXT, tier TEXT, score REAL, called_at REAL, mc_entry REAL, twitter TEXT, cur_mc REAL, cur_mult REAL, peak_mc REAL, peak_5m REAL, peak_15m REAL, peak_1h REAL, peak_6h REAL, peak_24h REAL, rug INTEGER, last_check REAL, lore TEXT)")
    db.execute("INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (M1, "max", "max", "GOOD", 48.8, 1797329091.9, 6957.7, None, 3789.5, 0.54, 7467.9, 0.54, 0.54, 0.54, 0.54, 0.54, 0, 1.0,
               json.dumps({"handle": "maxpfun", "url": "https://x.com/maxpfun/status/1", "text": "hi"})))
    db.commit(); db.close()
    conn, tmp = ex.open_ro(p)
    try:
        rows = ex.build(conn, {})
    finally:
        conn.close()
    assert tmp and len(rows) == 1 and rows[0]["entry_mc"] == 6957.7 and rows[0]["x_handle"] == "maxpfun"
    assert alphacalls.clean(rows[0]) is not None


def test_x_link_parse_and_match():
    assert pumpdisc.parse_x_link("https://x.com/maxpfun") == {"handle": "maxpfun", "status": None, "url": "https://x.com/maxpfun"}
    assert pumpdisc.parse_x_link("https://twitter.com/a1lon9/status/2132508839711035676")["status"] == "2132508839711035676"
    assert pumpdisc.parse_x_link("https://x.com/i/status/5")["handle"] is None
    assert pumpdisc.parse_x_link("https://evil.com/x") is None and pumpdisc.parse_x_link("https://x.com/i") is None
    prof, post = "https://x.com/maxpfun", "https://x.com/a1lon9/status/123"
    assert pumpdisc.thesis_matches(prof, "maxpfun", None)
    assert pumpdisc.thesis_matches(prof, None, "https://x.com/MaxPfun/status/9")
    assert not pumpdisc.thesis_matches(prof, "someoneelse", "https://x.com/someoneelse/status/9")
    assert pumpdisc.thesis_matches(post, "x", "https://x.com/a1lon9/status/123")
    assert pumpdisc.thesis_matches(post, "a1lon9", None)
    assert not pumpdisc.thesis_matches("https://x.com/i/status/123", "bob", "https://x.com/bob/status/7")
    assert not pumpdisc.thesis_matches(None, "maxpfun", "https://x.com/maxpfun/status/1")


def _th(addr, handle, url):
    return {"coin_id": addr, "lines": [f'from an x post by @{handle}: "the dog that ran for mayor"', "there's signs of real buying, 40 buys vs 12 sells in the last hour."],
            "handle": handle, "post_url": url}


def test_thesis_only_from_pump_x_link():
    d = tempfile.mkdtemp()
    st = Store(os.path.join(d, "t.db"))
    db = st.db
    old = os.environ.pop("HELIUS_API_KEY", None)
    try:
        pumpdisc.upsert(db, A, twitter="https://x.com/dogmayor")
        pumpdisc.upsert(db, B, twitter="https://x.com/news/status/777")
        pumpdisc.upsert(db, C, meta_tried=time.time())                       # pump.fun coin with no X link
        db.commit()
        out = xwatch.ingest(db, [], [], theses=[_th(A, "dogmayor", "https://x.com/dogmayor/status/1"),
                                                _th(A.replace("A", "D", 1), "dogmayor", "https://x.com/dogmayor/status/1"),
                                                _th(B, "anyone", "https://x.com/news/status/777"),
                                                _th(C, "dogmayor", "https://x.com/dogmayor/status/1")])
        assert out["theses"]["accepted"] == 2 and out["theses"]["not_from_pump_x_link"] == 2, out
        out = xwatch.ingest(db, [], [], theses=[_th(B, "news", "https://x.com/news/status/1")])
        assert out["theses"]["accepted"] == 1                                 # handle 'news' matches the post link's author: accepted
        out = xwatch.ingest(db, [], [], theses=[_th(B, "other", "https://x.com/other/status/1")])
        assert out["theses"]["not_from_pump_x_link"] == 1
        assert xwatch.written_of(db, A)["handle"] == "dogmayor"
        sigs = [{"token": A, "symbol": "DOG"}, {"token": C, "symbol": "NOX"}, {"token": B, "symbol": "NEWS", "junk": True}]
        q = xwatch.thesis_queue(sigs, db, fetch_budget=0)
        assert [x["address"] for x in q] == [A] and q[0]["pump_x_url"] == "https://x.com/dogmayor" and "posts" not in q[0]
        db.execute("UPDATE pump_coins SET twitter='https://x.com/changed' WHERE mint=?", (A,))
        assert xwatch.written_of(db, A) is None                               # a stored thesis that no longer matches the link is not used
    finally:
        if old is not None:
            os.environ["HELIUS_API_KEY"] = old
        db.close()


def test_pump_stream_and_discover():
    d = tempfile.mkdtemp()
    st = Store(os.path.join(d, "t.db"))
    pumpdisc._PENDING.clear()
    pumpdisc.on_message({"txType": "create", "mint": A, "symbol": "NEW", "name": "New", "uri": "https://ipfs.io/ipfs/x"})
    pumpdisc.on_message({"txType": "migrate", "mint": B})
    pumpdisc.on_live([{"mint": C, "symbol": "LIVE", "twitter": "https://x.com/live", "usd_market_cap": 90000.0, "complete": True}, {"mint": "bad"}])
    assert pumpdisc.flush(st.db) == 3
    r = dict(zip(["twitter", "mc_usd", "complete"], st.db.execute("SELECT twitter, mc_usd, complete FROM pump_coins WHERE mint=?", (C,)).fetchone()))
    assert r == {"twitter": "https://x.com/live", "mc_usd": 90000.0, "complete": 1}
    now = datetime.now(timezone.utc)
    fake = {A: {"token": A, "liq": 5000, "fdv": 9000, "mcap": 9000}, C: {"token": C, "liq": 30000, "fdv": 90000, "mcap": 90000}}
    real = xwatch.lookup_row
    xwatch.lookup_row = lambda client, addr, now: dict(fake[addr]) if addr in fake else None
    try:
        rows = [{"token": "Z" * 44, "liq": 1}]
        out = pumpdisc.discover(None, st, rows, now, log=lambda *a: None, env={"PUMP_DISC_MAX": "8"})
    finally:
        xwatch.lookup_row = real
    toks = {r["token"]: r for r in rows}
    assert out["looked"] == 3 and out["not_found"] == 1
    for t in toks.values():
        if t["token"] != "Z" * 44:
            assert t["sources"] == ["pump"]
    if C in toks:
        assert toks[C]["pump_x_url"] == "https://x.com/live"
    out2 = pumpdisc.discover(None, st, [], now, log=lambda *a: None, env={})
    assert out2["looked"] <= 2                                                # the not-indexed coin is cached for 10 minutes
    assert not pumpdisc.enabled({}) and pumpdisc.enabled({"DISCOVERY_PUMP": "1"})


def test_ws_frame_roundtrip():
    import struct
    class Fake:                                                               # server text frame (unmasked) and a ping
        def __init__(self, data): self.data = data; self.sent = b""
        def recv(self, n): out, self.data = self.data[:n], self.data[n:]; return out
        def sendall(self, b): self.sent += b
    w = pumpdisc._WS.__new__(pumpdisc._WS)
    msg = json.dumps({"txType": "create", "mint": A}).encode()
    w.s, w.buf = Fake(bytes([0x89, 0]) + bytes([0x81, len(msg)]) + msg), b""
    assert json.loads(w.recv())["mint"] == A and w.s.sent[:1] == bytes([0x8A])


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_") and callable(f):
            f()
            print("ok", k)
