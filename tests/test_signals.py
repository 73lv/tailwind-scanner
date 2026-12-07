import sys, os, json, re, tempfile
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import confirm, signals, lore, writeup
from scanner.store import Store
from test_confirm import Net, rfc, rss
from test_lore import T, NOW, MINT, TURL, gathered

SOL = "7Eeq12NqvPjt7Xxm5d9jXQPHCLFEAnrMVS5zNVbvSTNK"
N = datetime.now(timezone.utc)


def trends_xml(items):
    body = "".join(f"<item><title>{t}</title><ht:approx_traffic>{tr}</ht:approx_traffic>" + "".join(f"<ht:news_item><ht:news_item_title>{n}</ht:news_item_title></ht:news_item>" for n in news) + "</item>"
                   for t, tr, news in items)
    return f"<?xml version='1.0'?><rss xmlns:ht='https://trends.google.com/trending/rss'><channel>{body}</channel></rss>"


def routes(trends=None, feeds=None, pump=None):
    r = {"trends.google.com": trends or (200, trends_xml([("quantum computing stocks", "20K+", ["Quantum chips surge"]), ("ibit", "1000+", ["Bitcoin ETF flows"])])),
         "coindesk.com": (200, rss([("Bitcoin slides as quantum fears grow", "https://cd.example/1", N - timedelta(hours=3), "CoinDesk"),
                                    ("PQC token jumps on Solana, $PQC traders pile in", "https://cd.example/2", N - timedelta(hours=5), "CoinDesk"),
                                    ("Old quantum story", "https://cd.example/old", N - timedelta(days=20), "CoinDesk")])),
         "cointelegraph.com": (200, rss([("Quantum-resistant upgrades planned", "https://ct.example/1", N - timedelta(hours=2), "Cointelegraph")])),
         "decrypt.co": (503, ""), "theblock.co": (200, rss([("Markets wrap", "https://tb.example/1", N - timedelta(hours=1), "The Block")])),
         "pump.fun": pump or (200, json.dumps([{"mint": MINT, "symbol": "PQC", "name": "Post-Quantum Cat", "is_currently_live": True, "num_participants": 7, "volume_1h_usd": 1234},
                                                {"mint": "other", "symbol": "X", "is_currently_live": False}]))}
    return r


def loaded(store=None, **kw):
    """refresh() against a mocked network; returns (store, net)."""
    signals.STATE.update({"trends": [], "feeds": [], "pump": {}, "status": {}})
    d = tempfile.mkdtemp()
    st = store or Store(os.path.join(d, "s.db"))
    net = Net(routes(**kw))
    signals._get_orig = getattr(signals, "_get_orig", signals._get)
    confirm._http_get = net
    signals.refresh(st, fetch=True)
    return st, net


def test_parsers_read_trends_feeds_and_the_pump_fun_live_list():
    t = signals.parse_trends(trends_xml([("quantum", "5000+", ["a", "b"])]), "US")
    assert t == [{"title": "quantum", "traffic": "5000+", "news": ["a", "b"], "geo": "US"}]
    f = signals.parse_feed(rss([("Fresh &amp; new", "https://x/1", N - timedelta(hours=1), "P"), ("Stale", "https://x/2", N - timedelta(days=30), "P")]), "Pub", N)
    assert [x["title"] for x in f] == ["Fresh & new"] and f[0]["source"] == "Pub"
    live = signals.parse_pump_live([{"mint": "m1", "symbol": "A", "is_currently_live": True, "num_participants": 3}, {"mint": "m2", "is_currently_live": False}, "junk"])
    assert list(live) == ["m1"] and live["m1"]["participants"] == 3 and signals.parse_pump_live({"x": 1}) == {}
    assert not hasattr(signals, "parse_tg") and not hasattr(signals, "CHANNELS")


def test_refresh_fills_the_state_degrades_per_source_and_caches():
    st, net = loaded()
    s = signals.STATE["status"]
    assert s["google_trends"]["ok"] and "telegram" not in s and s["pumpfun"]["ok"] and s["pumpfun"]["n"] == 1
    assert s["crypto_rss"]["ok"] and any("Decrypt" in x for x in s["crypto_rss"]["failed"])                         # one blocked feed does not hide the others
    assert {x["source"] for x in signals.STATE["feeds"]} == {"CoinDesk", "Cointelegraph", "The Block"} and all("Old quantum" not in x["title"] for x in signals.STATE["feeds"])
    n1 = len(net.calls)
    signals.refresh(st, fetch=True)
    assert len(net.calls) == n1 + 1 and "decrypt.co" in net.calls[-1][0] or len(net.calls) == n1       # cached pages are not fetched again; only the failed host may be retried after its pause
    calls = len(net.calls)
    signals.refresh(st, fetch=False)
    assert len(net.calls) == calls                                                                        # fetch=False never touches the network


def test_a_blocked_source_is_reported_not_raised_and_remembered():
    st, net = loaded(trends=(429, ""), pump=(403, ""))
    s = signals.STATE["status"]
    assert not s["google_trends"]["ok"] and "429" in s["google_trends"]["why"] and not s["pumpfun"]["ok"] and "403" in s["pumpfun"]["why"]
    assert s["crypto_rss"]["ok"] and "telegram" not in s
    k = len(net.calls)
    signals.refresh(st, fetch=True)
    assert not any("trends.google.com" in c[0] or "pump.fun" in c[0] for c in net.calls[k:])               # a failure is cached for 20 minutes
    confirm._http_get = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
    st2, _ = Store(os.path.join(tempfile.mkdtemp(), "x.db")), None
    assert signals.refresh(st2, fetch=True)["google_trends"]["ok"] is False                                 # even an exception inside a fetch is only a status


def test_trend_and_press_lookups():
    loaded()
    h = signals.trend_hit("quantum")
    assert h["in_query"] and h["query"] == "quantum computing stocks" and h["traffic"] == "20K+" and h["geos"][0] in signals.TREND_GEOS
    b = signals.trend_hit("bitcoin")
    assert b and not b["in_query"] and b["query"] == "ibit"                                                  # only in the headline under another search
    assert signals.trend_hit("dogwifhat") is None and signals.trend_hit("ai") is None                         # short terms never match
    ph = signals.press_hits("quantum")
    assert [p["source"] for p in ph] == ["Cointelegraph", "CoinDesk"] or {p["source"] for p in ph} == {"CoinDesk", "Cointelegraph"}
    assert signals.press_hits("quantum", max_age_h=1.0) == [] and signals.press_hits("zzzzzz") == []
    assert writeup.trend_line(h) == "Google searches for “quantum” are rising (20K+ searches)."
    assert "in the news behind the rising search “ibit”" in writeup.trend_line(b)
    assert writeup.press_line("quantum", ph).endswith("are covering “quantum”.") and "CoinDesk" in writeup.press_line("quantum", ph)
    assert writeup.press_line("x", []) is None and writeup.trend_line(None) is None



def coin(**kw):
    return {"token": MINT, "symbol": "PQC", "name": "Post-Quantum Cat", "theme": "Tech / AI", "coingecko_coin_id": None, "sources": [], **kw}


def test_new_providers_count_as_confirmation_sources():
    loaded()
    confirm._http_get = Net({"trends.google.com": (200, trends_xml([])), "news.google.com": (200, rss([])), "dexscreener": (200, "[]"), "coingecko": (200, "[]")})
    res = confirm.Sources(None, None, env={}).check(coin())
    assert res["status"] == "CONFIRMED" and {"crypto_rss", "pumpfun"} <= set(res["providers"]) and res["count"] >= 2 and res["sig_v"] == confirm.SIG_V
    assert "telegram" not in res["providers"] and "telegram" not in (res.get("failed") or {})
    rs = next(m for m in res["sources"] if m["provider"] == "crypto_rss")
    assert rs["source"] == "CoinDesk" and rs["kind"] == "news" and "$PQC" in rs["title"]
    pf = next(m for m in res["sources"] if m["provider"] == "pumpfun")
    assert pf["title"] == "Live-streaming on pump.fun with 7 watching" and pf["kind"] == "attention"
    assert res.get("x_watch") == {"mentions": [], "catalysts": []} or res.get("skipped", {}).get("x_watch") or "x_watch" in res.get("skipped", {})
    one = confirm.Sources(None, None, env={}).check(coin(token="OTHERMINT", symbol="WOLFY", name="Wolfy"), cheap=True)         # nothing names this one
    assert one["providers"] == [] and one["status"] == "UNCONFIRMED" and set(one["answered"]) <= {"crypto_rss", "pumpfun", "x_watch"}
    signals.STATE.update({"status": {}})
    down = confirm.Sources(None, None, env={}).check(coin(), cheap=True)
    assert down["status"] == "UNKNOWN" and "crypto_rss" in down["failed"]                                       # nothing loaded: unknown, not 'unconfirmed'


def test_cheap_top_up_merges_into_an_older_check_and_covers_the_top_candidates():
    loaded()
    confirm._http_get = Net({"trends.google.com": (200, trends_xml([])), "news.google.com": (200, rss([])), "dexscreener": (200, "[]"), "coingecko": (200, "[]")})
    old = {"status": "PARTIAL", "count": 1, "providers": ["google_news"], "sources": [{"provider": "google_news", "kind": "news", "title": "x", "url": "u", "ts": N.isoformat()},
           {"provider": "x_watch", "kind": "mention", "title": "stale"}], "context": [], "answered": ["google_news", "x_watch"], "failed": {}, "checked_at": N.isoformat()}
    cheap = confirm.Sources(None, None, env={}).check(coin(), cheap=True)
    m = confirm.merge_cheap(old, cheap)
    assert "stale" not in [x["title"] for x in m["sources"]] and "google_news" in m["providers"] and "pumpfun" in m["providers"] and m["status"] == "CONFIRMED"
    assert confirm.merge_cheap(None, cheap) is cheap
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        rows = [{"token": MINT, "symbol": "PQC", "name": "Post-Quantum Cat", "theme": "Tech / AI", "theme_evidence": [], "enrich": {}, "sources": [], "sig": {"score": 70}}] + \
               [{"token": f"T{i}" + "x" * 30, "symbol": f"S{i}", "name": f"N {i}", "theme": "Animal", "theme_evidence": [], "enrich": {}, "sources": [], "sig": {"score": 60 - i}} for i in range(3)]
        os.environ["SOURCES_MAX_PER_SCAN"] = "1"
        confirm._http_get = Net(routes())
        try:
            s = confirm.confirm_rows(st, None, rows, log=lambda *_: None)
        finally:
            os.environ.pop("SOURCES_MAX_PER_SCAN", None)
        assert s["checked"] == 1 and s["cheap"] == 3 and all(r.get("confirmation") for r in rows)                  # the rest of the top candidates get the free providers
        assert "pumpfun" in rows[0]["confirmation"]["providers"]
        os.environ["SIGNALS_ENABLED"] = "false"
        try:
            rows2 = [{**rows[1]}]
            rows2[0].pop("confirmation", None)
            assert confirm.confirm_rows(st, None, rows2, log=lambda *_: None).get("signals") is None
        finally:
            os.environ.pop("SIGNALS_ENABLED", None)


def assess(rec_patch=None, conf=None, comps=None, **t):
    rec, _ = gathered()
    rec.update(rec_patch or {})
    # fixture posts are stamped on NOW (3 Dec); slide them onto this test's clock so freshness does not drift
    for tw in rec.get("tweets") or []:
        if tw.get("ts"):
            dt = datetime.fromisoformat(tw["ts"])
            tw["ts"] = (N - (NOW - dt)).isoformat()
    return lore.assess(T(**t), rec, conf, N, comps=comps or [])


def meta_comps():
    return [{"token": MINT, "symbol": "PQC", "name": "PQC", "kw": ["quantum"], "cat": "Quantum fears hit crypto", "cap": 50000.0, "vol_h1": 1000.0, "liq": 5000.0, "age_h": 3.0, "tweets": []}] + \
           [{"token": f"C{i}" * 20, "symbol": f"Q{i}", "name": f"Q{i}", "kw": ["quantum"], "cat": "Quantum fears hit crypto", "cap": 40000.0, "vol_h1": 900.0, "liq": 5000.0, "age_h": 3.0, "tweets": []} for i in (1, 2)]


def test_the_narrative_shows_trends_press_and_pump_fun_and_the_rating_cites_them():
    loaded()
    conf = {"status": "CONFIRMED", "sources": [{"provider": "pumpfun", "kind": "attention", "title": "Live-streaming on pump.fun", "url": "https://pump.fun/coin/x", "ts": N.isoformat()}],
            "x_watch": {"mentions": [], "catalysts": []}, "context": []}
    lv = assess(conf=conf, comps=meta_comps())
    n = lv["writeup"]["thesis"]
    # Trends / press / pump.fun stay in the rating and sources; they are not pasted as the story
    assert "chatter on x" not in n and "so i think $PQC" not in n
    assert "Google searches" not in n and "covering “quantum”" not in n
    assert "Live-streaming on pump.fun" not in n and "Telegram" not in n
    why = " | ".join(lv["parts"])
    assert "Google searches for “quantum” are rising (+8)" in why and "crypto press is covering “quantum”" in why and "live-streaming on pump.fun (+4)" in why
    kinds = {s["label"] for s in lv["sources"]}
    assert "Google Trends" in kinds and "pump.fun" in kinds and "Public Telegram" not in kinds
    fs = lv["free_signals"]
    assert fs["trends"][0]["term"] == "quantum" and "telegram" not in fs and fs["pumpfun"] is True
    assert lv["live_trend"] and not re.search(r"meme ?coin|Why now|\bago\b|\bjust now\b", n, re.I)
    base = assess(comps=meta_comps())
    assert lv["points"] > base["points"] or lv["points"] == 100.0
    signals.STATE.update({"trends": [], "feeds": [], "pump": {}, "status": {}})
    off = assess(comps=meta_comps())["writeup"]["thesis"]
    assert "Google searches" not in off and "covering “quantum”" not in off                                      # nothing loaded: nothing said


def test_the_new_signals_can_make_a_coin_viral():
    loaded()
    lv = assess(conf={"status": "PARTIAL", "sources": [{"provider": "pumpfun", "kind": "attention", "title": "Live-streaming on pump.fun", "url": "https://pump.fun/coin/x", "ts": N.isoformat()}], "context": []}, comps=meta_comps())
    assert lv["viral"]["is"] and any("pump.fun" in x or "Google searches" in x for x in lv["viral"]["signals"])


def test_punchy_slogans_only_and_never_a_pasted_description():
    for ok in ("The cat that survives Q-day", "Gold you cannot crack", "Send it", "The only uncrackable asset"):
        assert writeup.punchy(ok), ok
    for bad in ("The Quantum Resistant Ledger (QRL) is a first-of-its-kind", "Launch coins on pump.fun with hash-based, post-quantum attestations", "A dog that watches the chart all day long, forever",
                "Fees go to the holders via CASH PAYBACK using PAYDAY", "The Bags launchpad", "x", ""):
        assert not writeup.punchy(bad), bad
    long_desc = "The Quantum Resistant Ledger (QRL) is a first-of-its-kind blockchain built to survive quantum attacks."
    n = assess(rec_patch={"sites": [{"ok": True, "host": "q.io", "url": "https://q.io", "title": "Quantum Resistant Ledger", "description": long_desc}]})["writeup"]["thesis"]
    assert "first-of-its-kind" not in n and "survives Q-day" not in n and "Quantum Resistant Ledger" not in n      # site / token-page text is never the story
    slogan = assess(rec_patch={"sites": [{"ok": True, "host": "q.io", "url": "https://q.io", "title": "PQC — The cat that survives Q-day", "description": long_desc}]})["writeup"]["thesis"]
    assert "survives Q-day" not in slogan and "first-of-its-kind" not in slogan
    same = assess(rec_patch={"sites": [{"ok": True, "host": "q.io", "url": "https://q.io", "title": "Post-Quantum Cat", "description": "The Post-Quantum Cat"}]})["writeup"]["thesis"]
    assert "“The Post-Quantum Cat”" not in same and "The Post-Quantum Cat" not in same
    d = assess(rec_patch={"sites": [{"ok": True, "host": "q.io", "url": "https://q.io", "title": "x", "description": long_desc}]})["writeup"]["thesis"]
    assert "first-of-its-kind" not in d and "chatter on x" not in d and ("posted about it on x." in d or "no clear story on x yet" in d or "signs of real buying" in d)


def test_a_year_is_not_a_ticker():
    assert confirm.title_matches("Crypto teams set 2027 timelines for quantum defenses on Solana", "2027", "2027", MINT) is None
    assert confirm.title_matches(f"gem {MINT}", "2027", "2027", MINT) == "contract address"                       # the address still can


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
