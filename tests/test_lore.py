import sys, os, json, tempfile
os.environ["THESIS_PUMP_X_ONLY"] = "0"      # these tests cover the generic thesis pipeline; the pump.fun-X-link-only rule is tested in test_alpha_pump.py
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import lore, plain, alerts
from scanner.thesis import conviction
from scanner.store import Store
from scanner.dashboard_data import overview, token_detail
from test_dashboard import seeded

NOW = datetime(2026, 12, 3, 13, 0, tzinfo=timezone.utc)
MINT = "kQ7vLoHAyf8PMdBY92uZMdnHyioD9kHPj66hJGz9CBD"
TWEET_ID = "2128329942144323974"                                   # 2026-12-03 03:26:15 UTC (the id carries the time)
TURL = f"https://x.com/WatcherGuru/status/{TWEET_ID}"
OEMBED = {"author_name": "Watcher Guru", "author_url": "https://twitter.com/WatcherGuru", "html":
          '<blockquote class="twitter-tweet"><p lang="en" dir="ltr">JUST IN: Top AI &amp; tech companies issue joint statement on quantum-resistant encryption<br><br>'
          '<a href="https://t.co/abc">https://t.co/abc</a> <a href="https://t.co/xyz">pic.twitter.com/xyz</a></p>&mdash; Watcher Guru</blockquote>'}
JUP = [{"id": MINT, "name": "Post-Quantum Cat", "symbol": "PQC", "twitter": TURL, "website": "https://pqc.example.org", "launchpad": "pump.fun",
        "graduatedAt": (NOW - timedelta(hours=1)).isoformat(), "createdAt": (NOW - timedelta(hours=9)).isoformat(), "holderCount": 900, "organicScore": 71.0,
        "organicScoreLabel": "medium", "stats1h": {"holderChange": 40.0, "numOrganicBuyers": 12, "numTraders": 300},
        "audit": {"isSus": False, "devBalancePercentage": 8.2, "devMints": 12, "devMigrations": 1, "topHoldersPercentage": 30}}]
DEX = [{"url": "https://dexscreener.com/solana/pool1", "liquidity": {"usd": 50000}, "info": {"websites": [{"url": "https://pqc.example.org"}],
        "socials": [{"type": "telegram", "url": "https://t.me/pqccat"}, {"type": "twitter", "url": "https://x.com/pqccat"}]}, "boosts": {"active": 3}}]
PAGE = '<html><head><title> PQC — Post-Quantum Cat </title><meta property="og:description" content="The cat that survives Q-day. $PQC"></head></html>'


def fake_http(calls):
    def f(url, **k):
        calls.append(url)
        if "jup.ag" in url:
            return 200, json.dumps(JUP)
        if "dexscreener" in url:
            return 200, json.dumps(DEX)
        if "oembed" in url:
            return 200, json.dumps(OEMBED)
        return 404, ""
    return f


def T(**kw):
    t = {"token": MINT, "symbol": "PQC", "name": "Post-Quantum Cat", "age_h": 9.0, "liq": 50000.0, "vol_h1": 20000.0, "cap_usd": 60000.0, "chg_h1": 12.0, "flags": [],
         "metrics": {"buy_ratio_1h": 0.6}, "enrich": {}, "theme": "Tech / AI", "hint": None, "score": 55.0, "stage": "BUILDING"}
    t.update(kw)
    return t


def gathered():
    calls = []
    old = lore.HTTP, lore.PAGE
    lore.HTTP, lore.PAGE = fake_http(calls), lambda u, **k: (200, PAGE)
    try:
        return lore.gather(T(), NOW), calls
    finally:
        lore.HTTP, lore.PAGE = old


def test_post_time_comes_from_its_id_and_oembed_text_is_clean():
    assert lore.tweet_time(TWEET_ID).isoformat() == "2026-12-03T03:26:15.322000+00:00"
    tw = lore.parse_oembed(OEMBED, TURL)
    assert tw["author"] == "Watcher Guru" and tw["handle"] == "WatcherGuru" and tw["url"] == TURL
    assert tw["text"] == "JUST IN: Top AI & tech companies issue joint statement on quantum-resistant encryption" and tw["ts"].startswith("2026-12-03T03:26")
    assert lore.parse_oembed({"nope": 1}, TURL) is None


def test_website_title_and_description_are_parsed_and_capped():
    p = lore.parse_page(PAGE)
    assert p["title"] == "PQC — Post-Quantum Cat" and p["description"] == "The cat that survives Q-day. $PQC"
    assert lore.parse_page("") == {"title": None, "description": None}
    assert len(lore.parse_page("<title>" + "x" * 900 + "</title>")["title"]) <= 120


def test_website_fetch_refuses_private_hosts_and_odd_schemes():
    for u in ("http://127.0.0.1/", "http://localhost:8080/x", "http://169.254.169.254/latest/meta-data", "http://10.0.0.5/", "file:///etc/passwd", "ftp://example.com/"):
        assert lore._fetch_page(u) == (0, ""), u
    assert not lore._public_host("localhost") and not lore._public_host("nonexistent.invalid")


def test_gather_collects_every_source_and_sorts_the_links():
    rec, calls = gathered()
    assert rec["jup"]["organic_label"] == "medium" and rec["jup"]["audit"]["dev_mints"] == 12 and rec["dex"]["boosts"] == 3
    assert [t["handle"] for t in rec["tweets"]] == ["WatcherGuru"]                       # the post the coin links, read through X oEmbed
    assert rec["links"]["telegram"] == ["https://t.me/pqccat"] and "https://x.com/pqccat" in rec["links"]["twitter"] and rec["links"]["website"] == ["https://pqc.example.org"]
    assert rec["sites"][0]["description"].startswith("The cat that survives") and not rec["failed"]
    assert sum("jup.ag" in u for u in calls) == 3 and sum("dexscreener" in u for u in calls) == 1 and sum("oembed" in u for u in calls) == 1


def test_links_in_the_wrong_field_are_reclassified_and_explorers_dropped():
    l = lore._links({"website": "https://x.com/dev/status/2128047275910033741", "twitter": None}, {"websites": [{"url": "https://solscan.io/token/abc"}]},
                    {"websites": ["https://t.me/grp", "https://good.example.com"]})
    assert l["twitter"] == ["https://x.com/dev/status/2128047275910033741"] and l["telegram"] == ["https://t.me/grp"] and l["website"] == ["https://good.example.com"]


def test_batch_prefetch_uses_one_call_per_30_coins_retries_a_429_and_reports_failures():
    mints = [f"M{i:02d}" + "x" * 30 for i in range(45)]
    calls = []
    old, slp = lore.HTTP, lore.time.sleep
    lore.time.sleep = lambda s: None
    seen429 = {"n": 0}

    def http(url, **k):
        calls.append(url)
        ms = url.split("query=")[-1].split(",") if "jup.ag" in url else url.rsplit("/", 1)[-1].split(",")
        if "jup.ag" in url:
            if not seen429["n"]:
                seen429["n"] = 1
                return 429, ""                                                 # first call is rate limited, the retry works
            return 200, json.dumps([{"id": m, "twitter": None} for m in ms])
        return 200, json.dumps([{"baseToken": {"address": m}, "liquidity": {"usd": 1}, "info": {"websites": [{"url": "https://x.example.org"}], "socials": []}} for m in ms])
    lore.HTTP = http
    try:
        pre = lore.prefetch(mints)
        assert len(pre["jup"]) == 45 and len(pre["dex"]) == 45 and pre["ok"] == {"jup": True, "dex": True}
        assert sum("jup.ag" in u for u in calls) == 3 and sum("dexscreener" in u for u in calls) == 2                   # 429 retry + 2 chunks; 2 chunks
        rec = lore.gather({"token": mints[0], "symbol": "A", "name": "A", "enrich": {}}, NOW, pre)
        n = len(calls)
        assert rec["jup"] is not None and rec["dex"]["websites"] and len(calls) == n
        lore.HTTP = lambda url, **k: (429, "")
        bad = lore.prefetch(mints[:3])
        assert bad["ok"] == {"jup": False, "dex": False} and bad["failed"]["jupiter"] == "HTTP 429"
        rec = lore.gather({"token": mints[0], "symbol": "A", "name": "A", "enrich": {}}, NOW, bad)
        assert rec["failed"] == {"jupiter": "HTTP 429", "dexscreener": "HTTP 429"} and lore.needs_refresh(rec, NOW + timedelta(minutes=40))
    finally:
        lore.HTTP, lore.time.sleep = old, slp


def test_a_failing_source_is_recorded_and_never_raises():
    old = lore.HTTP
    lore.HTTP = lambda url, **k: (503, "")
    try:
        rec = lore.gather(T(), NOW)
    finally:
        lore.HTTP = old
    assert rec["jup"] is None and set(rec["failed"]) >= {"jupiter", "dexscreener"} and rec["tweets"] == []
    assert lore.needs_refresh(rec, NOW + timedelta(minutes=10)) is False and lore.needs_refresh(rec, NOW + timedelta(minutes=40)) is True     # failures retry after 30 min
    ok, _ = gathered()
    assert lore.needs_refresh(ok, NOW + timedelta(hours=5)) is False and lore.needs_refresh(ok, NOW + timedelta(hours=7)) is True               # 6 h cache


def test_fresh_catalyst_with_a_second_source_is_strong_and_quotes_real_text():
    rec, _ = gathered()
    news = {"sources": [{"kind": "news", "provider": "google_news", "title": "Quantum meme coins surge", "url": "https://n.example/1", "source": "CoinDesk",
                         "ts": (NOW - timedelta(hours=3)).isoformat(), "ago": "3h ago"}], "context": []}
    one = lore.assess(T(), rec, news, NOW, comps=[], copycats=0)
    assert one["strength"] == "EMERGING" and one["authors"] == ["watcherguru"] and one["rank_boost"] == 12        # STRONG needs 2+ distinct non-promo X authors
    two = {**news, "sources": news["sources"] + [{"provider": "x_watch", "kind": "mention", "x_kind": "mention", "handle": "elonmusk", "source": "@elonmusk",
                                                  "text": "we need quantum security now", "title": "we need quantum security now", "url": "https://x.com/elonmusk/status/1"}]}
    a = lore.assess(T(), rec, two, NOW, comps=[], copycats=0)
    assert a["strength"] == "STRONG" and a["has_story"] and a["rank_boost"] == 25 and a["authors"] == ["elonmusk", "watcherguru"]
    assert "Watcher Guru" not in a["catalyst"] and "quantum-resistant encryption" in a["catalyst"] and "JUST IN" not in a["catalyst"]     # the poster is a source link, not a 'driver'
    assert a["catalyst"].startswith("Post-Quantum Cat rides “Top AI & tech companies") and not any(w in a["catalyst"] for w in ("ago", "Why now", "meme coin"))
    assert a["story"][0] == a["writeup"]["thesis"] == a["writeup"]["narrative"]
    assert "chatter on x" not in a["writeup"]["thesis"] and "so i think $PQC" not in a["writeup"]["thesis"]
    assert "survives Q-day" not in a["writeup"]["thesis"]                                  # website tagline is never the story
    assert any("Watcher Guru" in s["label"] for s in a["sources"] if s["kind"] == "post")
    assert 1 <= len(a["story"]) <= 2 and "chatter on x" not in " ".join(a["story"]) and "so i think" not in " ".join(a["story"])
    kinds = [s["kind"] for s in a["sources"]]
    assert "post" in kinds and "news" in kinds and all(s["url"] for s in a["sources"] if s["kind"] in ("post", "news"))
    assert "pqc.example.org" in " ".join(s["url"] or "" for s in a["sources"]) and a["points"] >= 50


def test_one_fresh_post_is_emerging_and_an_old_post_is_not_a_catalyst():
    rec, _ = gathered()
    rec["sites"] = []; rec["links"]["website"] = []; rec["links"]["telegram"] = []; rec["dex"] = None
    a = lore.assess(T(), rec, None, NOW)
    assert a["strength"] == "EMERGING" and a["catalyst"].startswith("Post-Quantum Cat rides ") and "Why now" not in a["catalyst"]
    old = lore.assess(T(), rec, None, NOW + timedelta(days=90))
    assert old["strength"] in ("THIN", "NONE") and "leans on an older post" in old["catalyst"] and "not a fresh catalyst" in old["catalyst"] and "ago" not in old["catalyst"]


def test_links_and_a_description_without_a_catalyst_are_thin():
    rec = {"v": lore.VERSION, "ts": NOW.isoformat(), "jup": None, "dex": None, "tweets": [], "sites": [], "failed": {},
           "links": {"twitter": ["https://x.com/somecoin"], "telegram": ["https://t.me/somecoin"], "website": ["https://somecoin.xyz"]}}
    a = lore.assess(T(enrich={"description": "A dog that watches the chart all day long, forever."}), rec, None, NOW)
    assert a["strength"] == "THIN" and "no clear story on x yet" in " ".join(a["story"]) and a["rank_boost"] < 0
    assert "no confirmed catalyst" in a["thesis"]["play"]


def test_narrative_is_in_our_own_words_and_never_pastes_a_token_page_or_site_description():
    rec, _ = gathered()
    desc = "The pump.fun launchpad secured by Winternitz signatures. Quantum safe memes for everyone, forever."
    a = lore.assess(T(enrich={"description": desc}, theme="Tech / AI"), rec, None, NOW)
    text = " ".join(a["story"] + [a["writeup"]["thesis"], a["writeup"]["lead"] or "", a["thesis"]["play"]] + a["thesis"]["why"] + a["thesis"]["next"] + a["thesis"]["kills"])
    for bad in ("Winternitz", "Quantum safe memes", "Token page", "token page", "Website:", "According to", "site says", "page says", "survives Q-day"):
        assert bad not in text, bad
    assert "chatter on x" not in a["writeup"]["thesis"] and "so i think $PQC" not in a["writeup"]["thesis"]
    assert a["thesis"]["play"].startswith("$PQC is the play on it")
    assert [s["kind"] for s in a["sources"]].count("profile") == 1 and all(s["title"] != desc for s in a["sources"])      # descriptions are evidence only


def test_nothing_found_says_no_clear_story_and_sinks():
    a = lore.assess(T(), None, None, NOW)
    assert a["strength"] == "NONE" and not a["has_story"] and a["story"][0] == "researching\u2026" and not a["researched"]       # not researched yet
    a = lore.assess(T(), {"v": lore.VERSION, "ts": NOW.isoformat(), "jup": None, "dex": None, "tweets": [], "sites": [], "failed": {}, "links": {"twitter": [], "telegram": [], "website": []}}, None, NOW)
    assert a["strength"] == "NONE" and a["researched"] and a["story"][0].startswith("no clear story on x yet")
    assert a["sources"] == [] and a["rank_boost"] == -30 and a["thesis"]["play"].startswith("No clear play")
    assert "story" not in a["thesis"]["play"].lower() or "no story" in a["thesis"]["play"].lower()
    good = plain.rank_score(50, "BUILDING", "MEDIUM", "UNCONFIRMED", "under", 0.0, "STRONG")
    none = plain.rank_score(50, "BUILDING", "MEDIUM", "UNCONFIRMED", "under", 0.0, "NONE")
    assert good - none == 55 and not plain.hot_now(80, "EARLY", "MEDIUM", "NONE") and plain.hot_now(80, "EARLY", "MEDIUM", "THIN")
    nm = lore.assess(T(name="Santa Claus", symbol="XMAS"), {"v": lore.VERSION, "ts": NOW.isoformat(), "jup": None, "dex": None, "tweets": [], "sites": [], "failed": {}, "links": {"twitter": [], "telegram": [], "website": []}}, None, NOW)
    assert nm["strength"] == "NONE" and "nod to" in (nm.get("what") or "") and nm["story"][0].startswith("no clear story on x yet") and not any("page says" in x or "site says" in x for x in nm["story"])


def test_hints_only_count_when_they_name_the_coin():
    strong = {"level": "strong", "type": "EARLY", "story": "Quantum meta ping", "confirms": True, "risk": False, "faded": False, "urls": ["https://x.com/a/status/1234567890123"]}
    weak = {"level": "weak", "type": "META", "story": "Active meta: quantum", "confirms": False, "risk": False, "faded": False, "metas": ["quantum"]}
    risk = {**strong, "risk": True, "confirms": False, "risk_text": "Narrative watch noted: copy of a rug"}
    assert lore.assess(T(hint=strong), None, None, NOW)["strength"] in ("EMERGING", "STRONG")
    w = lore.assess(T(hint=weak), None, None, NOW)
    assert w["strength"] != "STRONG" and "by name only" in (w["catalyst"] or "")
    r = lore.assess(T(hint=risk), None, None, NOW)
    assert r["strength"] in ("THIN", "NONE") and any("Narrative watch noted" in k for k in r["thesis"]["kills"])


def test_thesis_has_a_play_why_next_and_kill_levels_from_real_numbers():
    rec, _ = gathered()
    comps = [{"symbol": "BIG", "cap": 400000.0, "theme": "Tech / AI"}, {"symbol": "OTHER", "cap": 500000.0, "theme": "Animal"}, {"symbol": "TINY", "cap": 70000.0, "theme": "Tech / AI"}]
    a = lore.assess(T(), rec, None, NOW, comps=comps, copycats=2)
    th = a["thesis"]
    assert th["play"].startswith("$PQC is the play on it") and "after it" not in th["play"] and "2 copycats" in th["play"]
    assert any("BIG $400K" in x and "6.7x" in x for x in th["why"]) and not any("OTHER" in x or "TINY" in x for x in th["why"])
    assert any("$90K" in x for x in th["next"]) and any("$30K" in x for x in th["kills"]) and any("$36K" in x for x in th["kills"])
    assert any("12 tokens" in x for x in th["kills"])                                                 # serial launcher, from the Jupiter audit
    assert any("organic" in x for x in th["why"]) and any("holders" in x for x in th["why"])
    assert len(th["why"]) <= 6 and len(th["next"]) <= 4 and len(th["kills"]) <= 5


def test_story_caps_conviction():
    base = {"score": 70.0, "stage": "BUILDING", "flags": [], "enrich": {"top10_pct_ex_lp": 10.0}, "confirmation": {"status": "CONFIRMED", "count": 2}}
    assert conviction(base)[0] == "HIGH" and conviction({**base, "narr_strength": "NONE"})[0] == "LOW"
    assert conviction({**base, "narr_strength": "THIN"})[0] == "MEDIUM" and conviction({**base, "narr_strength": "STRONG"})[0] == "HIGH"
    unconf = {**base, "score": 40.0, "confirmation": {"status": "UNCONFIRMED", "count": 0}, "narr_strength": "STRONG"}
    assert conviction(unconf)[0] == "MEDIUM" and conviction({**unconf, "narr_strength": "EMERGING"})[0] == "LOW"


def test_collect_caches_per_coin_and_limits_the_number_researched():
    calls = []
    old = lore.HTTP, lore.PAGE
    lore.HTTP, lore.PAGE = fake_http(calls), lambda u, **k: (200, PAGE)
    try:
        with tempfile.TemporaryDirectory() as d:
            st = Store(os.path.join(d, "t.db"))
            rows = [{"token": f"M{i}" + "x" * 30, "symbol": f"S{i}", "name": f"Coin {i}", "enrich": {}} for i in range(5)]
            s1 = lore.collect(st, rows, NOW, max_n=3, log=lambda m: None)
            assert s1["researched"] == 3 and s1["skipped"] == 2 and "lore" in rows[0] and "lore" not in rows[4]
            n = len(calls)
            s2 = lore.collect(st, rows, NOW + timedelta(hours=2), max_n=3, log=lambda m: None)           # inside the 6 h cache: no network at all
            assert s2["researched"] == 0 and s2["cached"] == 3 and len(calls) == n
            s3 = lore.collect(st, rows, NOW + timedelta(hours=7), max_n=3, log=lambda m: None)
            assert s3["researched"] == 3 and len(calls) > n
            os.environ["LORE_ENABLED"] = "false"
            try:
                assert lore.collect(st, rows, NOW + timedelta(days=2), log=lambda m: None)["researched"] == 0
            finally:
                del os.environ["LORE_ENABLED"]
    finally:
        lore.HTTP, lore.PAGE = old


def test_dashboard_lists_stories_first_and_keeps_no_story_coins_for_the_toggle():
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)
        o0 = overview(st, d)
        s0 = o0["signals"][0]
        assert s0["card"]["strength"] == "NONE" and o0["story"]["counts"]["NONE"] == 1
        st0 = s0["card"]["lore"]["story"][0]
        assert "chatter on x" not in st0 and "so i think" not in st0
        assert st0.startswith("no clear story on x yet") or st0.startswith("there's signs of real buying") or "posted about it on x." in st0
        assert not s0["card"]["hot"]
        rec, _ = gathered()
        rec["token"] = "T" * 32
        st.lore_put("T" * 32, rec)
        o = overview(st, d)
        c = o["signals"][0]["card"]
        assert c["strength"] in ("EMERGING", "STRONG") and c["lore"]["sources"] and c["lore"]["sources"][0]["url"] and o["story"]["counts"]["NONE"] == 0
        assert c["rank"] > s0["card"]["rank"] + 30
        td = token_detail(st, None, "T" * 32, live=False)
        L = td["lore"]
        assert L["strength"] == c["strength"] and L["thesis"]["play"] and L["thesis"]["kills"] and L["thesis"]["conviction"] == td["thesis"]["conviction"]
        assert td["card"]["lore"]["label"] == L["label"]


def test_telegram_alert_shows_the_narrative_the_play_and_clickable_sources():
    rec, _ = gathered()
    lv = lore.assess(T(), rec, None, NOW, comps=[], copycats=0)
    lore.finish_writeup(lv, "MEDIUM")
    th = {"ca": MINT, "headline": "h", "conviction": "MEDIUM", "conviction_basis": ["score 55"], "bull": ["b"], "bear": ["r"], "invalidate": ["Liquidity falls below $30K"],
          "theme_context": {"theme": "Tech / AI", "primary": {"rank": 1, "of": 3, "label": "RISING", "velocity": {}}}, "profile": {}}
    v = {"token": MINT, "symbol": "PQC", "name": "PQC", "pool": "P", "price": 1.0, "score": 55.0, "stage": "BUILDING", "liq": 50000.0, "age_h": 9.0, "flags": [], "chg": {"h1": 12.0},
         "vol": {"h1": 20000.0, "h6": 40000.0}, "metrics": {}, "enrich": {"holder_count": 900}, "thesis": th, "narrative": None, "lore": lv, "cap_usd": 60000.0, "cap_kind": "MCap", "cap_status": "early"}
    card = alerts.make_card(v)
    m = alerts.telegram_message(card, "new_cross")
    L = m["text"].split("\n")
    assert "chatter on x" not in L[1] and "so i think $PQC" not in L[1] and "<b>Lead:</b>" not in m["text"] and "<b>Thesis:</b>" not in m["text"]
    assert "survives Q-day" not in m["text"] and "Watcher Guru" not in m["text"] and "Why now" not in m["text"] and "meme coin" not in m["text"]
    assert "</b> · ⏱ 9h · " in L[0] and "-old" not in m["text"] and not L[1].startswith("Early")
    assert "Conviction is medium" not in m["text"] and "dies if" not in m["text"] and "holds" not in m["text"].lower()
    t = m["text"]
    assert "<code>" in t
    assert "Token page" not in t and "📈" not in t and "☠️" not in t
    first = m["buttons"][-1]                                                                           # the sources are the last button row
    assert m["buttons"][0][0]["text"] == "Chart" and first[0]["url"] == TURL and first[0]["text"].startswith("𝕏") and all(b["url"].startswith("http") for b in first)
    assert len(m["text"]) < 3500 and card["lore"]["sources"][0]["url"] == TURL


def test_alerts_skip_coins_with_no_story():
    import sqlite3
    db = sqlite3.connect(":memory:")
    cfg = alerts.Config({"ALERTS_ENABLED": "true", "ALERTS_DRY_RUN": "true"})
    row = {"token": "Z" * 40, "symbol": "ZZ", "sig": {"score": 80.0, "stage": "BUILDING", "flags": [], "metrics": {}}, "thesis": {"conviction": "HIGH"}, "narr_strength": "NONE",
           "cap_tier": "low", "liq": 1.0, "age_h": 1}
    out = alerts.process_scan(db, cfg, [row], [], 1, NOW, log=lambda m: None)
    assert out.get("skipped_nostory") == 1 and out["new"] == 0



# ---- P0 safety fields (RugCheck report -> fetch_rug, Jupiter buy volume) ----------------------------------------------------------
RC_SIQ = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "rc_siq.json"), encoding="utf-8"))


def _rug_of(report):
    old = lore.HTTP
    lore.HTTP = lambda url, **k: (200, json.dumps(report))
    try:
        rug, fail = lore.fetch_rug("M" * 44)
    finally:
        lore.HTTP = old
    assert fail is None
    return rug


def test_lore_version_is_6_so_old_records_are_researched_again():
    assert lore.VERSION == 6
    rec = {"v": 5, "ts": NOW.isoformat(), "failed": {}}
    assert lore.needs_refresh(rec, NOW) and not lore.needs_refresh({**rec, "v": 6}, NOW)


def test_fetch_rug_reads_the_safety_fields_off_the_real_siq_report():
    r = _rug_of(RC_SIQ)
    assert r["creator_rug"] is True and r["creator_tokens_n"] == len(RC_SIQ["creatorTokens"]) == 4
    assert abs(r["creator_tokens_max_cap"] - max(c["marketCap"] for c in RC_SIQ["creatorTokens"])) < 1e-9 and r["creator_tokens_max_cap"] < 15_000
    assert r["top10_ex_infra"] == 19.8 and r["dev_pct"] == 4.1 and r["t22_flags"] == [] and r["launchpad"] == "pump_fun"
    assert r["token_program"] == lore.T22 and r["creator"] == RC_SIQ["creator"] and r["lp_unlocked"] is False
    assert r["risks"] == ["Creator history of rugged tokens"] and r["holders"] == 97 and r["mint_revoked"] and r["freeze_revoked"]   # the old keys are unchanged
    assert r["rugged"] is False and r["insiders"] == 0 and r["creator_balance"] == RC_SIQ["creatorBalance"]


def test_fetch_rug_checks_the_full_risk_list_not_just_the_first_five():
    d = json.loads(json.dumps(RC_SIQ))
    d["risks"] = [{"name": f"Minor risk {i}", "level": "warn"} for i in range(6)] + [{"name": "Large Amount of LP Unlocked", "level": "danger"}]
    r = _rug_of(d)
    assert r["lp_unlocked"] is True and len(r["risks"]) == 5 and "Large Amount of LP Unlocked" not in r["risks"] and r["creator_rug"] is False
    d["risks"] = [{"name": "Creator history of rugged tokens", "level": "danger"}] * 1 + d["risks"]
    assert _rug_of(d)["creator_rug"] is True
    d2 = json.loads(json.dumps(RC_SIQ)); d2["risks"] = []; d2["rugged"] = True
    assert _rug_of(d2)["creator_rug"] is True                                      # RugCheck's own rugged flag counts too


def test_fetch_rug_flags_token_2022_extensions_and_transfer_fees():
    d = json.loads(json.dumps(RC_SIQ))
    d["token_extensions"] = {"transferHook": {"programId": "H"}, "permanentDelegate": None, "nonTransferable": False, "pausableConfig": {}, "defaultAccountState": "frozen"}
    assert _rug_of(d)["t22_flags"] == ["transferHook", "defaultAccountState"]
    d["token_extensions"] = {"defaultAccountState": "Initialized"}
    assert _rug_of(d)["t22_flags"] == []                                           # an initialized default account state is harmless
    d["token_extensions"], d["transferFee"] = {}, {"pct": 5}
    assert _rug_of(d)["t22_flags"] == ["transferFee"]
    d["tokenProgram"] = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"           # classic SPL token: extensions are ignored, only a fee counts
    d["token_extensions"], d["transferFee"] = {"transferHook": {"x": 1}}, {"pct": 0}
    assert _rug_of(d)["t22_flags"] == []


def test_fetch_rug_top_holders_leave_out_pools_and_infrastructure():
    d = {"mint": "M", "tokenProgram": "x", "token": {"supply": 1000}, "creatorBalance": 100, "risks": [],
         "markets": [{"pubkey": "POOL", "liquidityA": "VA", "liquidityB": "VB"}],
         "knownAccounts": {"LOCK": {"type": "LOCKER"}, "AMM1": {"type": "AMM"}, "NOPE": {"type": "CREATOR"}},
         "topHolders": [{"address": "a1", "owner": "POOL", "pct": 40.0}, {"address": "VA", "owner": "o", "pct": 30.0}, {"address": "a3", "owner": "LOCK", "pct": 20.0},
                        {"address": "NOPE", "owner": "NOPE", "pct": 5.0}, {"address": "a5", "owner": "w5", "pct": 3.5}]}
    r = _rug_of(d)
    assert r["top10_ex_infra"] == 8.5 and r["dev_pct"] == 10.0 and r["creator_tokens_n"] == 0 and r["creator_tokens_max_cap"] is None
    d["topHolders"], d["token"] = [], {}
    r = _rug_of(d)
    assert r["top10_ex_infra"] is None and r["dev_pct"] is None and r["launchpad"] is None and r["t22_flags"] == []     # nothing known -> None, never a made-up number


def test_jup_view_keeps_buy_volume_and_dev_mints_stay_out_of_the_filter():
    from scanner import filter as filt
    j = dict(JUP[0], stats1h={"holderChange": 40.0, "numTraders": 300, "buyVolume": 12345.6, "buyOrganicVolume": 800.0})
    j["audit"] = dict(j["audit"], devMints=197_432)
    v = lore._jup_view(j)
    assert v["buy_vol_1h"] == 12345.6 and v["buy_organic_vol_1h"] == 800.0 and v["audit"]["dev_mints"] == 197_432 and v["holder_change_1h"] == 40.0
    assert lore._jup_view(dict(JUP[0], stats1h={}))["buy_vol_1h"] is None
    row = {"liq": 50_000, "narr_strength": "STRONG", "cap_usd": 8_000, "jup": v}
    row["liq"] = 8_000
    assert filt.classify(row)["junk_reasons"] == []                                 # a shared deployer's 197,432 mints never rejects a coin


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
