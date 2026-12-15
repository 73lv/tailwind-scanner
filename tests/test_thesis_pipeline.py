"""The thesis / lore pipeline fixes: placeholders never override a card, a real X post is quoted instead of the no-story line, promo posts do not make a
STRONG story, clean coins are researched first, 'researching…' while unresearched, and written theses live 24 hours."""
import sys, os, json, re, sqlite3, subprocess, tempfile, shutil
os.environ["THESIS_PUMP_X_ONLY"] = "0"      # these tests cover the generic thesis pipeline; the pump.fun-X-link-only rule is tested in test_alpha_pump.py
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import xwatch, writeup, lore
from scanner.store import Store
import test_xwatch_feed as xf
import test_lore as tl

NOW = xf.NOW
A, B, C = xf.A, xf.B, xf.C
HONEST = writeup.HONEST_LINE
REAL = ["people on x are talking about post-quantum wallets after @watcherguru posted.", "there's signs of real buying, 20 buys vs 10 sells in the last hour."]


def db_():
    return Store(os.path.join(tempfile.mkdtemp(), "x.db")).db


# ---------------------------------------------------------------------------------------------------------------- 1. placeholders
def test_is_placeholder_thesis_detects_no_story_researching_and_generic_flow_lines():
    ph = writeup.is_placeholder_thesis
    assert ph([HONEST]) and ph(HONEST) and ph([HONEST.upper()]) and ph(["Thesis: No clear story on X yet, it's just trading on momentum."])
    assert ph(["no clear story on x yet"]) and ph(["researching\u2026"]) and ph(["researching..."]) and ph([]) and ph(None) and ph(["", "  "])
    assert ph([HONEST, "there's signs of real buying, 80 buys vs 40 sells in the last hour."])                              # placeholder paired with a generic buying line
    assert ph(["there's signs of real buying, 80 buys vs 40 sells in the last hour.", HONEST])                               # line 2 placeholder, nothing else real
    assert ph(["there's signs of real buying, 80 buys vs 40 sells in the last hour."])                                        # the generic line alone says nothing about a story
    assert not ph(REAL) and not ph(["quantum security is getting talked about on x."]) and not ph(['"we need quantum security now" - @elonmusk on x.'])
    assert ph([HONEST, "a real line about quantum security"])                                                                  # line 1 is the placeholder: rejected whatever follows


def test_clean_thesis_and_ingest_reject_placeholders_per_entry_and_keep_the_stored_thesis():
    db = db_()
    out = xwatch.ingest(db, [xf.post(1)], theses=[xf._thesis(A, REAL), xf._thesis(B, [HONEST]), xf._thesis(C, ["No Clear Story on X yet", "there's signs of real buying, 5 buys vs 1 sells in the last hour."]),
                                                  xf._thesis(xf.D, ["researching\u2026"])], now=NOW)
    assert out["accepted"] == 1 and out["rejected"] == 0                                                                       # the post in the same batch is untouched
    assert out["theses"] == {"accepted": 1, "rejected": 3, "replaced": 0}
    assert xwatch.written_for(db, A, NOW)["lines"] == REAL and xwatch.written_of(db, B, NOW) is None and xwatch.written_of(db, C, NOW) is None
    assert xwatch.clean_thesis(xf._thesis(A, [HONEST]), NOW) is None and xwatch.clean_thesis(xf._thesis(A, REAL), NOW)["lines"] == REAL
    # a placeholder never replaces a stored real thesis
    out2 = xwatch.ingest(db, [], theses=[xf._thesis(A, [HONEST])], now=NOW + timedelta(minutes=5))
    assert out2["theses"] == {"accepted": 0, "rejected": 1, "replaced": 0} and xwatch.written_for(db, A, NOW)["lines"] == REAL


def test_http_ingest_mixed_batch_accepts_real_rejects_placeholder_and_returns_200():
    s = xf.Srv()
    try:
        body = {"posts": [xf.post(1), xf.post(2, text="a second real post about quantum security")], "candidates": [],
                "theses": [xf._thesis(A, REAL), xf._thesis(B, [HONEST]), xf._thesis(C, ["a written line about the coin from the post"])]}
        code, out = s.req("/api/xwatch/ingest", body)
        assert code == 200 and out["ok"] and out["accepted"] == 2 and out["rejected"] == 0
        assert out["theses"] == {"accepted": 2, "rejected": 1, "replaced": 0}
        code, out2 = s.req("/api/xwatch/ingest", {"posts": [], "candidates": [], "theses": [xf._thesis(A, [HONEST])]})
        assert code == 200 and out2["theses"]["rejected"] == 1 and out2["theses"]["replaced"] == 0
        db = Store(os.path.join(s.d, "t.db")).db
        assert xwatch.written_for(db, A, datetime.now(timezone.utc))["lines"] == REAL and xwatch.written_of(db, B) is None
    finally:
        s.close()


def test_apply_written_skips_a_stored_placeholder_and_the_queue_does_not_count_it():
    db = db_()
    xwatch.ensure_tables(db)
    db.execute("INSERT INTO xwatch_theses(address,lines,post_url,handle,received_at) VALUES(?,?,?,?,?)", (A, json.dumps([HONEST]), None, None, NOW.timestamp()))
    db.execute("INSERT INTO xwatch_theses(address,lines,post_url,handle,received_at) VALUES(?,?,?,?,?)", (B, json.dumps([HONEST, "there's signs of real buying, 80 buys vs 40 sells in the last hour."]), None, None, NOW.timestamp()))
    db.commit()
    assert xwatch.written_of(db, A, NOW) is None and xwatch.written_for(db, B, NOW) is None
    lv = {"writeup": {"thesis_lines": ["template line"], "thesis": "template line"}}
    assert xwatch.apply_written(lv, A, db, NOW) == "template" and lv["writeup"]["thesis_lines"] == ["template line"] and lv["thesis_source"] == "template"
    q = xwatch.thesis_queue([{"token": A, "symbol": "AAA", "cap_usd": 8000, "band": "low"}], db, NOW)
    assert q[0]["written"] is False and q[0]["written_lines"] is None                                                           # the writer is asked to write it again
    xwatch.prune(db, NOW)
    assert db.execute("SELECT COUNT(*) FROM xwatch_theses").fetchone()[0] == 0                                                  # stale placeholders are cleaned up


# ---------------------------------------------------------------------------------------------------------------- fallback quote
T0 = {"buys_h1": 10, "sells_h1": 10}


def compose(ev, t=None, researched=True, name="Post-Quantum Cat", sym="PQC"):
    return writeup.compose(name, sym, None, T0 if t is None else t, None, None, "EMERGING", None, [], {}, ev, researched=researched)["thesis_lines"]


def test_a_real_post_is_quoted_instead_of_the_no_story_line():
    ev = {"post": {"handle": "WatcherGuru", "text": "JUST IN: Top AI & tech companies issue joint statement on quantum-resistant encryption https://t.co/abc"}}
    assert compose(ev) == ['"top ai & tech companies issue joint statement on quantum-resistant encryption" - @watcherguru on x.']
    xw = {"x_watch": {"catalysts": [{"handle": "elonmusk", "text": "We need quantum security now."}], "mentions": []}}
    assert compose(xw) == ['"we need quantum security now" - @elonmusk on x.']
    long = {"post": {"handle": "a1", "text": "Quantum computers could break older wallets within a decade according to a new paper " * 4}}
    q = compose(long)[0]
    assert q.endswith('\u2026" - @a1 on x.') and len(q) < 190
    assert compose({"post": {"handle": "a1", "text": "Quantum computers could break older wallets"}}, t={"buys_h1": 80, "sells_h1": 40}) == ["there's signs of real buying, 80 buys vs 40 sells in the last hour."]


def test_no_story_line_stays_when_there_is_no_real_quotable_post():
    assert compose(None) == [HONEST] and compose({}) == [HONEST] and compose({"x_watch": {"catalysts": [], "mentions": []}}) == [HONEST]
    for text in ("my call: $PQC 31x easy, join my telegram", "Join our VIP group t.me/pqcalpha for the next 100x", "dm for promo, calls channel open", "gm everyone, big week ahead",
                 "short post", "free airdrop giveaway for everyone entirely free", "Is quantum coming for bitcoin?"):
        assert compose({"post": {"handle": "someone", "text": text}}) == [HONEST], text
    assert compose({"post": {"handle": "pqccat", "text": "We just shipped the quantum wallet for everyone here"}, "own_handles": ["pqccat"]}) == [HONEST]      # the coin's own account
    assert compose({"post": {"handle": "x1", "text": "Quantum computers could break older wallets within a decade according to a new\u2026"}}) == [HONEST]          # cut off by the feed
    shill_then_real = {"x_watch": {"catalysts": [], "mentions": [{"handle": "shiller", "text": "my call 31x join my telegram"}, {"handle": "real1", "text": "Older wallets are exposed to quantum attacks"}]}}
    assert compose(shill_then_real) == ['"older wallets are exposed to quantum attacks" - @real1 on x.']                                                       # the first post is skipped, the real one quoted


def test_promo_phrases_do_not_false_positive_on_normal_crypto_stories():
    for ok in ("Bitcoin up 5% as a 4x4 grid of miners goes live", "Solana processed 2x more transactions than last week", "Quantum computers may break older keys",
               "The team announced a call with regulators about stablecoins", "Join the debate on quantum security tonight on Spaces"):
        assert not writeup.is_promo(ok), ok
    for bad in ("my call 31x", "Join my telegram", "join our free vip group", "t.me/abc", "100x gem", "dm for promo", "VIP group open", "alpha group", "calls channel", "10x soon", "presale live"):
        assert writeup.is_promo(bad), bad


# ---------------------------------------------------------------------------------------------------------------- 2. lore.assess
def _rec(tweets):
    rec, _ = tl.gathered()
    rec["tweets"] = tweets
    return rec


def _tw(text, handle="WatcherGuru", url=None):
    return {"url": url or f"https://x.com/{handle}/status/{tl.TWEET_ID}", "author": handle, "handle": handle, "text": text, "ts": tl.NOW.isoformat().replace("2026-12-03T13", "2026-12-03T10")}


NEWS = {"sources": [{"kind": "news", "provider": "google_news", "title": "Quantum meme coins surge", "url": "https://n.example/1", "source": "CoinDesk",
                     "ts": (tl.NOW - timedelta(hours=3)).isoformat(), "ago": "3h ago"}], "context": []}


def _xw(handle, text):
    return {"provider": "x_watch", "kind": "mention", "x_kind": "mention", "handle": handle, "source": "@" + handle, "text": text, "title": text, "url": f"https://x.com/{handle}/status/9"}


def test_promo_posts_never_count_as_evidence_authors_or_strong():
    real = "Top AI & tech companies issue joint statement on quantum-resistant encryption"
    conf2 = {**NEWS, "sources": NEWS["sources"] + [_xw("elonmusk", "we need quantum security now")]}
    ok = lore.assess(tl.T(), _rec([_tw(real)]), conf2, tl.NOW)
    assert ok["strength"] == "STRONG" and ok["authors"] == ["elonmusk", "watcherguru"] and ok["real_story"] and ok["promo_ignored"] == 0
    # the second author is a promo: it does not count as an author, so STRONG drops to EMERGING
    conf_p = {**NEWS, "sources": NEWS["sources"] + [_xw("shiller", "my call 31x join my telegram t.me/alpha")]}
    p = lore.assess(tl.T(), _rec([_tw(real)]), conf_p, tl.NOW)
    assert p["strength"] == "EMERGING" and p["authors"] == ["watcherguru"] and p["promo_ignored"] == 1 and any("ignored 1 promo" in x for x in p["parts"])
    # one author only (a second post by the same account) is not two authors
    same = lore.assess(tl.T(), _rec([_tw(real)]), {**NEWS, "sources": NEWS["sources"] + [_xw("WatcherGuru", "more on quantum security")]}, tl.NOW)
    assert same["strength"] == "EMERGING" and same["authors"] == ["watcherguru"]
    # the coin's own account is not an independent author
    own_rec = _rec([_tw(real)])
    own_rec["links"]["twitter"] = ["https://x.com/pqccat"]
    own = lore.assess(tl.T(), own_rec, {**NEWS, "sources": NEWS["sources"] + [_xw("pqccat", "we just shipped quantum wallets")]}, tl.NOW)
    assert own["strength"] == "EMERGING" and own["authors"] == ["watcherguru"]


def test_promo_only_story_is_capped_at_thin_and_the_thesis_agrees():
    promo = _tw("my call: $PQC 31x easy, join my telegram t.me/pqcalpha", handle="shiller")
    rec = _rec([promo])
    trending = {"sources": [{"kind": "trend", "provider": "coingecko_trending", "title": "PQC trending", "url": "https://www.coingecko.com/en/coins/pqc", "ago": "now"}], "context": []}
    a = lore.assess(tl.T(), rec, trending, tl.NOW)
    assert a["strength"] == "THIN" and not a["real_story"] and a["authors"] == [] and a["promo_ignored"] == 1 and a["rank_boost"] < 0
    assert a["sources"] and not any(s["kind"] == "post" for s in a["sources"]) and a["writeup"]["thesis_lines"] != [] and "31x" not in " ".join(a["writeup"]["thesis_lines"])
    assert a["catalyst"] is None or "31x" not in a["catalyst"]
    assert a["wu_args"]["ev"]["post"] is None
    # the same evidence with a real post is not capped
    good = lore.assess(tl.T(), _rec([_tw("Top AI & tech companies issue joint statement on quantum-resistant encryption")]), trending, tl.NOW)
    assert lore.LEVELS.index(good["strength"]) > lore.LEVELS.index(a["strength"]) and good["real_story"]
    # a real post by a lone author is still only EMERGING at best: STRONG needs two
    assert good["strength"] in ("EMERGING",) and len(good["authors"]) == 1
    # comp_extra (meta clustering) ignores promo text as well
    assert lore.comp_extra("Post-Quantum Cat", "PQC", rec, None) == {"kw": [], "cat": None}


def test_strong_story_whose_thesis_would_say_no_story_cannot_happen():
    """The bug: a STRONG card whose thesis said 'no clear story on x yet'. Promo posts + trending + a website must not reach STRONG."""
    rec = _rec([_tw("join my telegram 31x my call", handle="a"), _tw("100x gem dm for promo", handle="b", url="https://x.com/b/status/2128329942144323975")])
    conf = {"sources": [{"kind": "trend", "provider": "coingecko_trending", "title": "PQC", "url": "https://www.coingecko.com/en/coins/pqc", "ago": "now"}], "context": []}
    a = lore.assess(tl.T(), rec, conf, tl.NOW)
    assert a["strength"] == "THIN" and a["promo_ignored"] == 2 and a["writeup"]["thesis_lines"] == [HONEST]            # thin, and the thesis says so: no contradiction
    assert not a["real_story"] and not any("31x" in x or "100x" in x for x in a["story"] + a["parts"])


# ---------------------------------------------------------------------------------------------------------------- 3. collect order, researching, TTL
def _row(i, liq, age_h, cap=8000.0):
    return {"token": f"M{i:02d}" + "x" * 30, "symbol": f"S{i}", "name": f"Coin {i}", "enrich": {}, "liq": liq, "age_h": age_h, "cap_usd": cap, "cap_kind": "mcap", "flags": []}


def test_collect_researches_clean_coins_first_then_newest_and_never_skips_them_for_junk():
    rows = [_row(0, 800.0, 0.2),            # junk (liquidity under the $3K Low floor), newest of all
            _row(1, 9000.0, 5.0),           # clean, old
            _row(2, 9000.0, 1.0),           # clean, newest clean
            _row(3, 700.0, 0.5),            # junk
            _row(4, 9000.0, 3.0),           # clean
            _row(5, 9000.0, None)]          # clean, unknown age goes last among the clean ones
    order = [r["symbol"] for r in lore.priority_order(rows)]
    assert order == ["S2", "S4", "S1", "S5", "S0", "S3"], order
    assert [r["symbol"] for r in rows] == ["S0", "S1", "S2", "S3", "S4", "S5"]                      # the caller's list keeps its order
    calls = []
    old = lore.HTTP, lore.PAGE
    lore.HTTP, lore.PAGE = tl.fake_http(calls), lambda u, **k: (200, tl.PAGE)
    try:
        with tempfile.TemporaryDirectory() as d:
            st = Store(os.path.join(d, "t.db"))
            stats = lore.collect(st, rows, tl.NOW, max_n=4, log=lambda m: None)
            assert stats["researched"] == 4 and stats["skipped"] == 2
            got = {r["symbol"] for r in rows if "lore" in r}
            assert got == {"S1", "S2", "S4", "S5"}, got                                                 # all four clean coins researched, both junk coins skipped
            os.environ["LORE_MAX_PER_SCAN"] = "5"
            try:
                rows2 = [_row(i, l, a) for i, l, a in ((0, 800.0, 0.2), (1, 9000.0, 5.0), (2, 9000.0, 1.0), (3, 700.0, 0.5), (4, 9000.0, 3.0), (5, 9000.0, None))]
                s2 = lore.collect(st, rows2, tl.NOW, log=lambda m: None)                               # env limit overrides; S1/2/4/5 are cached, the newest junk coin gets the last slot
                assert s2["cached"] == 4 and s2["researched"] == 1 and s2["skipped"] == 1 and "lore" in rows2[0] and "lore" not in rows2[3]
            finally:
                os.environ.pop("LORE_MAX_PER_SCAN", None)
    finally:
        lore.HTTP, lore.PAGE = old


def test_priority_order_survives_bad_rows_and_known_risks():
    risky = {**_row(1, 9000.0, 1.0), "enrich": {"mint_authority": "yes"}}                            # mint authority still active = junk
    ok = _row(2, 9000.0, 9.0)
    bad = {"token": "Z" * 40, "symbol": "BAD"}                                                       # missing everything: counts as clean, never raises
    assert lore._is_junk_row(risky) and not lore._is_junk_row(bad)
    assert [r["symbol"] for r in lore.priority_order([risky, ok, bad])] == ["S2", "BAD", "S1"]
    assert lore.priority_order([]) == []


def test_unresearched_coin_says_researching_not_no_story():
    a = lore.assess(tl.T(), None, None, tl.NOW)
    assert not a["researched"] and a["writeup"]["thesis_lines"] == ["researching\u2026"] and a["story"] == ["researching\u2026"] and a["writeup"]["first"] == "researching\u2026"
    b = lore.assess(tl.T(), {}, None, tl.NOW)
    assert b["writeup"]["thesis_lines"] == ["researching\u2026"]
    done = lore.assess(tl.T(), {"v": lore.VERSION, "ts": tl.NOW.isoformat(), "jup": None, "dex": None, "tweets": [], "sites": [], "failed": {}, "links": {"twitter": [], "telegram": [], "website": []}}, None, tl.NOW)
    assert done["researched"] and done["writeup"]["thesis_lines"] == [HONEST]
    assert compose(None, researched=False) == ["researching\u2026"] and compose(None, researched=True) == [HONEST]
    assert compose({"post": {"handle": "real1", "text": "Older wallets are exposed to quantum attacks"}}, researched=False) == ['"older wallets are exposed to quantum attacks" - @real1 on x.']
    assert compose(None, t={"buys_h1": 80, "sells_h1": 40}, researched=False)[0].startswith("there's signs of real buying")
    assert writeup.is_placeholder_thesis(["researching\u2026"])


def test_row_ui_renders_researching_muted_and_other_lines_normally():
    node = shutil.which("node")
    if not node:
        return
    html = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "index.html")).read()
    line = next(l for l in html.splitlines() if l.startswith("function thesisLead("))
    js = "const esc=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;');" + line + (
        ";const a=thesisLead('researching\u2026'),b=thesisLead('Thesis: researching...'),c=thesisLead('no clear story on x yet, it is trading on momentum.'),d=thesisLead('');"
        "if(!a.includes('class=\"researching\"')||!b.includes('class=\"researching\"'))throw new Error('researching not muted: '+a+b);"
        "if(c.includes('researching')||!c.includes('thesis:')||d!=='')throw new Error('normal line broken: '+c);console.log('node ok')")
    out = subprocess.run([node, "-e", js], capture_output=True, text=True)
    assert out.returncode == 0 and "node ok" in out.stdout, out.stderr


def test_written_thesis_ttl_is_24_hours_with_env_override_and_longer_keep():
    assert xwatch.THESIS_TTL_H == 24 and xwatch.THESIS_KEEP_H >= 48
    db = db_()
    xwatch.ingest(db, [], theses=[xf._thesis(A, REAL)], now=NOW)
    assert xwatch.written_for(db, A, NOW + timedelta(hours=23, minutes=50)) is not None
    assert xwatch.written_for(db, A, NOW + timedelta(hours=24, minutes=5)) is None and xwatch.written_of(db, A, NOW + timedelta(hours=30))["fresh"] is False
    xwatch.prune(db, NOW + timedelta(hours=30))
    assert xwatch.written_of(db, A, NOW + timedelta(hours=30)) is not None                          # kept on file past the TTL so the queue can say it expired
    xwatch.prune(db, NOW + timedelta(hours=49))
    assert xwatch.written_of(db, A, NOW + timedelta(hours=49)) is None
    os.environ["THESIS_TTL_H"] = "12"
    try:
        assert xwatch._env_hours("THESIS_TTL_H", 24) == 12.0
        os.environ["THESIS_TTL_H"] = "nope"
        assert xwatch._env_hours("THESIS_TTL_H", 24) == 24.0
        os.environ["THESIS_TTL_H"] = "-3"
        assert xwatch._env_hours("THESIS_TTL_H", 24) == 24.0
    finally:
        os.environ.pop("THESIS_TTL_H", None)
    xwatch.ingest(db, [], theses=[xf._thesis(A, REAL)], now=NOW)
    old = xwatch.THESIS_TTL_H
    xwatch.THESIS_TTL_H = 12
    try:
        assert xwatch.written_for(db, A, NOW + timedelta(hours=13)) is None and xwatch.written_for(db, A, NOW + timedelta(hours=11)) is not None
    finally:
        xwatch.THESIS_TTL_H = old


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_") and callable(fn):
            fn(); print("ok", k)
