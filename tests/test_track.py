import sys, os, json, sqlite3, tempfile, threading, shutil, subprocess
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("LOW_CAP_MAX", "50000")   # these fixtures use $20K-$60K caps; the window itself is tested in test_filter / test_mcap
from scanner import track, alerts
from scanner.alerts import Config, make_card, row_view
from scanner.store import Store
from test_alerts import mkrow, scan
import test_public as pub

N = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
A = "A" * 40


def S(price=1.0, liq=100_000.0, cap=60_000.0, flags=(), token=A, symbol="AAA"):
    return {"token": token, "symbol": symbol, "name": symbol, "price": price, "cap": cap, "liq": liq, "flags": list(flags), "stage": "BUILDING", "score": 66.0, "theme": "Animal"}


def tracker():
    db = sqlite3.connect(":memory:")
    return track.Tracker(db)


def opened(**kw):
    t = tracker()
    cid = t.open_call(S(**kw), "Watch", N)
    return t, cid


def test_only_watch_and_strong_picks_that_clear_the_alert_bar_open_a_call():
    r = mkrow(); scan([r]); r.update(cap_usd=40_000.0, cap_tier="low", price_usd=0.01); r["thesis"]["conviction"] = "MEDIUM"
    assert track.eligible(r) == "Watch"
    r["thesis"]["conviction"] = "HIGH"; assert track.eligible(r) == "Strong"
    for bad in ({"thesis": {"conviction": "LOW"}}, {"narr_strength": "NONE"}, {"cap_usd": None}, {"cap_tier": "mid"}, {"price_usd": None}):
        assert track.eligible({**r, **bad}) is None, bad
    assert track.eligible({**r, "sig": {**r["sig"], "stage": "EXTENDED"}}) is None and track.eligible({**r, "sig": {**r["sig"], "score": 59}}) is None
    t = tracker()
    assert t.open_call(S(), "Watch", N) and t.open_call(S(), "Strong", N) is None             # one call per coin, ever
    assert t.open_call(S(price=None), "Watch", N) is None and t.open_call(S(token="B" * 40, liq=None), "Watch", N) is None   # never guess a missing number


def test_exits_confirm_kill_time_and_lost():
    t, cid = opened()
    assert t.on_scan({A: S(price=1.3)}, N + timedelta(minutes=5)) == [] and t.get(cid)["peak_pct"] == 30.0
    c = t.on_scan({A: S(price=1.58, cap=94_800.0)}, N + timedelta(minutes=10))[0]
    assert c["exit_kind"] == "target" and c["exit_reason"].startswith("confirmed") and c["exit_cap"] == 94_800.0 and c["return_pct"] == 57.0     # 58% gross minus the 1% cost
    t, cid = opened(); c = t.on_scan({A: S(liq=55_000)}, N + timedelta(minutes=5))[0]
    assert c["exit_kind"] == "kill" and "liquidity" in c["exit_reason"]
    t, cid = opened(); assert t.on_scan({A: S(price=0.6)}, N + timedelta(minutes=5))[0]["exit_reason"].startswith("kill: price -40%")
    t, cid = opened(); assert "DUMPING" in t.on_scan({A: S(price=0.9, flags=["DUMPING"])}, N + timedelta(minutes=5))[0]["exit_reason"]
    t, cid = opened(); assert "HONEYPOT" in t.on_scan({A: S(flags=["HONEYPOT"])}, N + timedelta(minutes=5))[0]["exit_reason"]
    t, cid = opened()
    assert t.on_scan({A: S(price=1.1)}, N + timedelta(hours=23)) == []
    c = t.on_scan({A: S(price=1.1)}, N + timedelta(hours=24))[0]
    assert c["exit_kind"] == "time" and c["return_pct"] == 9.0
    t, cid = opened()
    assert t.on_scan({}, N + timedelta(hours=2)) == []                                        # not in the scan: stays open
    c = t.on_scan({}, N + timedelta(hours=3, minutes=1))[0]
    assert c["exit_kind"] == "lost" and "left the scans" in c["exit_reason"]


def test_a_coin_that_left_the_scans_is_priced_from_coingecko_and_missing_prices_are_never_invented():
    db = sqlite3.connect(":memory:")
    class C:
        def token_prices(self, a): return {A: 1.7}
    t = track.Tracker(db); t.open_call(S(), "Watch", N)
    info, tr = track.run_scan(db, C(), [], N + timedelta(minutes=30), seed_path=None)
    assert info["closed"] == 1 and tr.get(1)["exit_kind"] == "target" and tr.get(1)["exit_price"] == 1.7
    t2 = track.Tracker(sqlite3.connect(":memory:")); t2.db.execute("DELETE FROM auto_calls"); t2.open_call(S(), "Watch", N)
    class Dead:
        def token_prices(self, a): raise RuntimeError("down")
    info, tr = track.run_scan(t2.db, Dead(), [], N + timedelta(minutes=30), seed_path=None)
    assert info["closed"] == 0 and tr.get(1)["status"] == "open"


def test_run_scan_opens_calls_from_scan_rows():
    r = mkrow(); scan([r]); r.update(cap_usd=40_000.0, cap_tier="low", price_usd=0.01); r["thesis"]["conviction"] = "HIGH"
    db = sqlite3.connect(":memory:")
    info, tr = track.run_scan(db, None, [r], N, seed_path=None)
    assert info["opened"] == 1 and tr.open_calls()[0]["label"] == "Strong" and tr.open_calls()[0]["entry_cap"] == 40_000.0
    assert track.run_scan(db, None, [r], N + timedelta(minutes=5), seed_path=None)[0]["opened"] == 0


def test_summary_is_win_rate_average_best_worst_and_flags_a_small_sample():
    t = tracker()
    for i, (px, tok) in enumerate(((1.6, "B"), (0.5, "C"), (1.55, "D"))):
        t.open_call(S(token=tok * 40, symbol=tok), "Strong" if i == 0 else "Watch", N)
        t.on_scan({tok * 40: S(token=tok * 40, price=px, symbol=tok)}, N + timedelta(minutes=5))
    s = t.summary()
    assert s["closed"] == 3 and s["wins"] == 2 and s["win_rate"] == 66.7 and s["best"]["symbol"] == "B" and s["worst"]["symbol"] == "C" and s["small_sample"]
    assert s["avg_return"] == round((59 - 51 + 54) / 3, 1) and s["by_label"]["Strong"]["closed"] == 1 and s["by_label"]["Watch"]["win_rate"] == 50.0


def test_seed_round_trip_only_fills_an_empty_table():
    t, cid = opened(); t.on_scan({A: S(price=2.0)}, N + timedelta(minutes=5))
    p = os.path.join(tempfile.mkdtemp(), "seed.json"); json.dump(t.export(), open(p, "w"))
    fresh = tracker()
    assert fresh.load_seed(p) == 1 and fresh.summary()["seeded"] == 1 and fresh.closed_calls()[0]["return_pct"] == 99.0
    assert fresh.load_seed(p) == 0                                                           # never overwrites
    live = tracker(); live.open_call(S(token="Z" * 40), "Watch", N)
    assert live.load_seed(p) == 0 and len(live._q()) == 1
    assert tracker().load_seed("/nonexistent.json") == 0
    assert fresh.follow_ups() == []                                                          # seeded calls are never announced


def make_history(d):
    """Scans + signals + one Watch alert, as the watcher stores them."""
    st = Store(os.path.join(d, "h.db")); alerts.ensure_schema(st.db)
    for i in range(4):
        ts = (N + timedelta(minutes=5 * i)).isoformat()
        st.db.execute("INSERT INTO scans(id,ts,mode,tokens,api_calls) VALUES(?,?,?,?,?)", (i + 1, ts, "t", 1, 1))
        if i != 3:                                                                           # the coin leaves the scans after 3 scans
            st.db.execute("INSERT INTO signals(scan_id,token,pool,symbol,name,score,stage,liq,price,flags,detail) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                          (i + 1, A, "P" * 20, "AAA", "Aaa", 66.0, "BUILDING", 100_000.0, 1.0 + 0.2 * i, "", json.dumps({"cap_usd": 40_000 * (1 + 0.1 * i)})))
    card = {"symbol": "AAA", "name": "Aaa", "price": 1.0, "cap_usd": None, "liq": 100_000.0, "stage": "BUILDING", "score": 66.0, "theme": "Animal"}
    st.db.execute("INSERT INTO alerts(ts,trigger,token,symbol,theme,score,conviction,status,channels,rendered,card) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (N.isoformat(), "new_cross", A, "AAA", "Animal", 66.0, "MEDIUM", "dry_run", "{}", "{}", json.dumps(card)))
    st.db.commit()
    return st


def test_replay_opens_calls_at_the_alert_and_candles_resolve_a_coin_that_left_the_scans():
    st = make_history(tempfile.mkdtemp())
    tr = track.replay(st.db)
    c = tr._q()[0]
    assert c["label"] == "Watch" and c["entry_price"] == 1.0 and c["entry_cap"] in (40_000, 60_000) and c["alert_id"] == 1 and c["seeded"] == 1       # the alert had no market cap, the scan of that moment did
    assert c["status"] == "open" and c["last_price"] == 1.4                                  # marked through the stored scans, then it left
    t0 = int(N.timestamp())
    out = track.refine_with_candles(tr, {A: [(t0 + 3600, 1.2), (t0 + 7200, 1.62), (t0 + 9000, 3.0)]}, N + timedelta(hours=5))
    c = tr._q()[0]
    assert out["resolved"] == 1 and c["exit_kind"] == "target" and c["exit_price"] == 1.62 and "price history" in c["exit_reason"]
    tr2 = track.replay(st.db)
    assert track.refine_with_candles(tr2, {}, N + timedelta(hours=5))["dropped"] == 0        # still open (not 'lost' yet) with no candles: untouched
    tr2.on_scan({}, N + timedelta(hours=9))
    assert track.refine_with_candles(tr2, {}, N + timedelta(hours=9))["dropped"] == 1 and tr2._q() == []   # a flat guess would flatter it: dropped


def test_the_paper_result_goes_back_to_the_alert_as_a_follow_up_dry_run():
    r = mkrow(); scan([r]); r.update(cap_usd=40_000.0, cap_tier="low", price_usd=0.01); r["thesis"]["conviction"] = "MEDIUM"
    st = Store(os.path.join(tempfile.mkdtemp(), "a.db"))
    cfg = Config({"ALERTS_ENABLED": "true", "ALERTS_MIN_SCORE": "60"})
    out = alerts.process_scan(st.db, cfg, [r], scan([r]), 1, N)
    assert out["new"] == 1
    info, tr = track.run_scan(st.db, None, [r], N, seed_path=None)
    assert tr.open_calls()[0]["alert_id"] == 1
    r2 = {**r, "price_usd": 0.0158, "cap_usd": 94_800.0}
    info, tr = track.run_scan(st.db, None, [r2], N + timedelta(minutes=40), seed_path=None)
    assert info["closed"] == 1 and len(tr.follow_ups()) == 1
    assert alerts.paper_followups(st.db, cfg, tr, N + timedelta(minutes=40)) == 1
    a = alerts.feed(st.db)[0]
    assert a["trigger"] == "followup_paper" and a["status"] == "dry_run" and a["reply_to"] == 1
    t = a["rendered"]["telegram"]["text"]
    assert "+57% since alert" in t and "Paper result:" in t and "no real money" in t and "$40K" in t and "$95K" in t
    assert alerts.paper_followups(st.db, cfg, tr, N + timedelta(minutes=45)) == 0           # announced once
    off = Config({})
    assert alerts.paper_followups(st.db, off, tr, N) == 0


def test_public_api_track_and_prices_and_the_page_has_the_paper_trading_ui():
    d = tempfile.mkdtemp()
    os.environ["TAILWIND_PUBLIC"] = "1"
    try:
        srv, base = pub.serve(d)
        st = Store(os.path.join(d, "t.db")); tr = track.Tracker(st.db)
        tr.open_call(S(token="T" * 32, symbol="DOGX"), "Strong", N); tr.on_scan({"T" * 32: S(token="T" * 32, price=1.8)}, N + timedelta(minutes=5)); st.db.commit()
        code, body, _ = pub.req(base + "/api/track")
        assert code == 200 and body["summary"]["closed"] == 1 and body["closed"][0]["symbol"] == "DOGX" and body["closed"][0]["return_pct"] == 79.0 and "wipes" in body["note"]
        assert body["summary"]["rules"] and body["summary"]["small_sample"]
        code, body, _ = pub.req(base + "/api/prices?cas=" + "T" * 32 + ",bad!,x")
        assert code == 200 and list(body["prices"]) == ["T" * 32] and body["prices"]["T" * 32]["price"] > 0
        code, _, _ = pub.req(base + "/api/paper/open", {"token": "x"})
        assert code in (403, 404)                                                            # still no server-side trades on the public site
        html = urllib_get(base + "/")
        for mark in ("Paper trading, no real money", "tw_paper_v1", "Paper buy $100", "Track record", "Share read-only link", "Reset to $1,000", "My portfolio"):
            assert mark in html, mark
        srv.shutdown()
    finally:
        os.environ.pop("TAILWIND_PUBLIC", None)


def urllib_get(u):
    import urllib.request
    return urllib.request.urlopen(u).read().decode()


def test_page_script_parses():
    node = shutil.which("node")
    if not node:
        return
    import re
    html = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "index.html")).read()
    js = re.findall(r"<script>(.*?)</script>", html, re.S)[-1]
    p = os.path.join(tempfile.mkdtemp(), "page.js"); open(p, "w").write(js)
    r = subprocess.run([node, "--check", p], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:400]


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
