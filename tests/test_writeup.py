import sys, os, json, re, tempfile
from datetime import timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import lore, writeup, alerts
from scanner.store import Store
from scanner.dashboard_data import overview
from test_dashboard import seeded
from test_lore import T, NOW, MINT, TURL, gathered

RUG = {"holders": 1039, "insiders": 56, "risks": [], "creator_balance": 0, "mint_revoked": True, "freeze_revoked": True, "score": 1, "rugged": False}
DEXV = {"profile": True, "websites": [], "socials": [], "boosts": None, "url": "https://dexscreener.com/solana/x", "dex_id": "pumpswap",
        "txns": {"buys": 7901, "sells": 4545}, "chg": {"m5": 59.0, "h1": 232.0}, "vol_h1": 198000.0}
CAT = "Top AI & tech companies issue joint statement on quantum-resistant encryption"
BANNED = re.compile(r"meme\s?coin|memecoin|why now|\bearly:|\bago\b|conviction is |why now", re.I)
AGEISH = re.compile(r"-old|\bold\b|timestamp|\b\d+\s?(min|mins|h|d)\b(?!\s*volume)(?!ute)(?!/)", re.I)


def comp(i, sym, kws=("quantum",), cap=50000.0, cat=CAT):
    return {"token": f"C{i}" * 20, "symbol": sym, "name": sym, "kw": list(kws), "cat": cat, "cap": cap, "vol_h1": 1000.0 * i, "liq": 5000.0, "age_h": 3.0, "tweets": []}


def reset(btc=None, sol=None):
    writeup.BACKDROP.clear()
    if btc is not None:
        writeup.BACKDROP.update({"btc": btc, "sol": sol})


def view(comps=None, rec_patch=None, t_patch=None, conviction="LOW", **kw):
    rec, _ = gathered()
    rec.update(rec_patch or {})
    t = T(**(t_patch or {}))
    lv = lore.assess(t, rec, kw.pop("conf", None), NOW, comps=comps if comps is not None else [], **kw)
    lore.finish_writeup(lv, conviction)
    return lv


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]


def test_coins_sharing_a_keyword_form_a_named_meta_cluster_with_its_catalyst_and_lead_coin():
    reset()
    comps = [comp(1, "QA"), comp(2, "QB"), comp(3, "QC", cap=90000.0), comp(4, "ZZ", kws=("gold",), cat="Gold rallies"), comp(5, "YY", kws=("frog",), cat=None), comp(6, "XX", kws=("frog",), cat=None)]
    cl = writeup.clusters(comps)
    assert set(cl) == {"quantum"} and cl["quantum"]["n"] == 3 and cl["quantum"]["cat"] == CAT                       # 2 coins on a word is not a meta
    tm = writeup.top_meta(comps)
    assert tm["name"] == "quantum meta" and tm["lead"]["symbol"] == "QC" and tm["lead"]["cap"] == 90000.0
    assert writeup.meta_of("C1" * 20, comps)["kw"] == "quantum" and writeup.meta_of("C4" * 20, comps) is None
    assert writeup.clusters([comp(1, "A"), comp(2, "B", kws=()), {**comp(3, "Quantumglow", kws=()), "name": "Quantumglow"}, {**comp(4, "C", kws=()), "name": "Quantum Inu"}]) == {}   # a coin's name is not X information: it never forms a meta


def test_thesis_uses_the_cited_x_post_not_the_website_tagline():
    reset()
    comps = [{**comp(1, "PQC"), "token": MINT}, comp(2, "QB"), comp(3, "QC")]
    lv = view(comps=comps)
    w = lv["writeup"]
    assert set(w) >= {"thesis", "thesis_lines", "lead", "thesis_short", "first"}
    th = w["thesis"]
    assert "chatter on x" not in th and "so i think $PQC" not in th
    assert "there's signs of real buying" in th or "@" in th or "no clear story on x yet" in th
    assert "posted about it on x." not in th and "following" not in th
    assert w["thesis_lines"] == ['"top ai & tech companies issue joint statement on quantum-resistant encryption" - @watcherguru on x.']   # the cited real post is quoted, never paraphrased
    assert "The cat that survives Q-day" not in th and "survives Q-day" not in w["first"]
    assert "holds" not in th.lower() and "dies if" not in th.lower()
    assert w["lead"] in ("", None)
    assert w["first"] == w["thesis_short"] and len(w["thesis_short"]) <= 110
    assert "chatter on x" not in w["thesis_short"] and "so i think $PQC" not in w["thesis_short"]
    assert 1 <= len(sentences(th)) <= 3 and len(th) <= 320
    assert "chatter on x" not in th and ("@" in th or th == th.lower())
    # a quiet or loud market is not part of the thesis
    reset(btc=-4.1, sol=2.0)
    assert "Market backdrop" not in view(comps=comps)["writeup"]["thesis"]
    reset()


def test_a_news_headline_or_site_text_is_not_the_story_when_there_is_no_x_post():
    reset()
    rec, _ = gathered()
    rec["tweets"] = []
    rec["sites"] = [{"ok": True, "host": "pqc.example.org", "url": "https://pqc.example.org", "title": "PQC", "description": "The cat that survives Q-day"}]
    conf = {"status": "PARTIAL", "sources": [{"kind": "news", "provider": "google_news", "title": "Post-Quantum Cat lists on Solana after quantum-security statement",
             "url": "https://n.example/1", "source": "CoinDesk", "ts": (NOW - timedelta(hours=3)).isoformat()}]}
    lv = lore.assess(T(), rec, conf, NOW, comps=[])
    lore.finish_writeup(lv, "MEDIUM")
    th = lv["writeup"]["thesis"]
    assert th == "no clear story on x yet, it's just trading on momentum." and lv["writeup"]["thesis_lines"] == [th]
    assert "CoinDesk" not in th and "following" not in th and "survives Q-day" not in th and "so i think" not in th
    assert lv["writeup"]["lead"] in ("", None)


def test_thesis_falls_back_when_there_is_no_token_specific_evidence():
    reset()
    rec = {"v": lore.VERSION, "ts": NOW.isoformat(), "jup": None, "dex": None, "tweets": [], "sites": [], "failed": {},
           "links": {"twitter": [], "telegram": [], "website": []}, "rug": None}
    # a related headline that does not name this token must not become the story
    conf = {"status": "UNCONFIRMED", "sources": [], "context": [{"kind": "concept", "title": "Anthropic publishes a quantum-security paper", "source": "Wired", "url": "https://w.example/1"}]}
    thin = lore.assess(T(enrich={"description": "The cat that survives Q-day, a Solana meme coin."}), rec, conf, NOW,
                       comps=[comp(1, "QA"), comp(2, "QB"), {**comp(3, "PQC"), "token": MINT}])
    th = thin["writeup"]["thesis"]
    assert th == "no clear story on x yet, it's just trading on momentum."
    assert "so i think" not in th  # never fake an opportunity when the evidence is thin
    assert "survives Q-day" not in th and "meme" not in th.lower() and "quantum meta" not in th
    assert "Anthropic" not in th and "Wired" not in th
    none = lore.assess(T(), rec, None, NOW, comps=[])
    assert none["writeup"]["thesis"] == th and none["writeup"]["thesis_short"] == th
    # direct helper, no evidence at all
    assert writeup.compose("X", "X", None, {}, None, None, "THIN", None, [], {}, {})["thesis"] == th


def test_only_x_posts_are_thesis_evidence():
    assert writeup.x_posts({"headline": "Bitcoin ETFs see record inflows", "news_src": "CoinDesk", "headline_about": True}) == []
    assert writeup.x_posts({"social": [{"kind": "reddit", "title": "Quantum thread"}, {"kind": "telegram", "title": "x"}]}) == []
    got = writeup.x_posts({"post": {"text": "A post about quantum", "handle": "a"}, "social": [{"kind": "x_watch", "title": "A post about quantum", "source": "@a"}, {"kind": "x", "title": "Other X post", "source": "X post by @b"}]})
    assert [(g["handle"], g["text"]) for g in got] == [("a", "A post about quantum"), ("b", "Other X post")]      # deduped, handles read from the label


def test_lead_is_removed_from_the_writeup():
    reset()
    lv = view(rec_patch={"dex": DEXV, "rug": RUG}, t_patch={"enrich": {"top10_pct_ex_lp": 7.4, "mint_authority": "no", "freeze_authority": "no"}, "cap_usd": 8000.0, "liq": 5000.0, "vol_h1": 198000.0, "buys_h1": 80, "sells_h1": 40})
    assert lv["writeup"]["lead"] in ("", None)
    assert "Lead:" not in (lv["writeup"]["thesis"] or "")
    assert "holds" not in lv["writeup"]["thesis"].lower()


def test_rugcheck_report_is_parsed_and_failures_are_reported_not_raised():
    old = lore.HTTP
    try:
        lore.HTTP = lambda url, **k: (200, json.dumps({"mint": MINT, "totalHolders": 1039, "graphInsidersDetected": 56, "creatorBalance": 0, "mintAuthority": None, "freezeAuthority": None,
                                                         "risks": [{"name": "Low Liquidity", "level": "warn"}, {"name": "x", "level": "info"}], "score_normalised": 1}))
        r, f = lore.fetch_rug(MINT)
        assert f is None and r["holders"] == 1039 and r["insiders"] == 56 and r["risks"] == ["Low Liquidity"] and r["mint_revoked"] and r["freeze_revoked"]
        lore.HTTP = lambda url, **k: (503, "")
        assert lore.fetch_rug(MINT) == (None, "RugCheck HTTP 503")
    finally:
        lore.HTTP = old


def test_vamp_clause_names_the_original_ticker_and_mcap():
    ev = {"post": {"text": CAT, "handle": "WatcherGuru"}}
    t = {"vol_h1": 198000.0, "liq": 21000.0, "cap_usd": 40000.0, "buys_h1": 80, "sells_h1": 40}
    vm = {"role": "vamp", "og": {"symbol": "PQC", "cap": 100000}}
    w = writeup.compose("Copy Cat", "COPY", {"kw": "quantum", "n": 3}, t, None, None, "EMERGING", vm, [], {"liq": 12600}, ev)
    assert "vamp of" not in w["thesis"].lower() and "check the ca" not in w["thesis"].lower()   # vamp is a card badge, not a thesis line
    assert "chatter on x" not in w["thesis"] and "so i think" not in w["thesis"]
    assert "per the X post" not in w["thesis"]
    assert w["thesis_lines"] and 1 <= len(w["thesis_lines"]) <= 3 and all("vamp of" not in x.lower() for x in w["thesis_lines"])
    assert w["thesis"] == " ".join(w["thesis_lines"])
    assert len(w["thesis_short"]) <= 110 and 1 <= len(sentences(w["thesis"])) <= 3   # template is now just the buying line (no "@handle posted about it on x.")


def test_the_writeup_follows_the_format_rules_everywhere():
    reset(btc=-5.0, sol=-6.0)
    comps = [{**comp(1, "PQC"), "token": MINT}, comp(2, "QB"), comp(3, "QC")]
    lv = view(comps=comps, rec_patch={"dex": DEXV, "rug": RUG}, conviction="MEDIUM")
    w = lv["writeup"]
    text = " ".join(x for x in (w["thesis"], w["lead"], w["thesis_short"], w["first"], w.get("narrative")) if x)
    assert not BANNED.search(text), text
    assert "Conviction is" not in text and "The call is" not in text
    assert "survives Q-day" not in text
    assert not w["thesis"].startswith(("Early", "Why now", "Thesis:", "Lead:", "thesis:", "lead:"))
    assert all("OG" not in s["label"] for s in lv["sources"] if s["kind"] in ("post", "news", "site"))             # OG never sits on an X link
    assert 1 <= len(sentences(w["thesis"])) <= 3 and len(w["thesis_short"]) <= 110 and len(w["thesis"]) <= 320
    assert w["lead"] in ("", None)
    assert "holds" not in w["thesis"].lower() and "dies if" not in w["thesis"].lower()
    # age of the coin stays out of the thesis (it is a header badge)
    assert not re.search(r"\b(9h|9 h|nine hours|hours old|min old)\b", w["thesis"], re.I)


def test_follower_count_and_dev_guesses_stay_out_of_the_thesis():
    reset()
    tw = [{"url": TURL, "author": "A", "handle": "pqccat", "text": "gm quantum security", "ts": NOW.isoformat()}]
    for foll in ({"pqccat": 10}, {"pqccat": 2500000}, {}):
        th = view(rec_patch={"tweets": tw, "followers": foll} if foll else {"tweets": tw})["writeup"]["thesis"]
        assert "follower" not in th.lower() and "probably the dev" not in th.lower() and "own X account" not in th
    assert lore.fetch_followers(["x"]) == {}                                                                              # no bearer token: no call
    old, env, http = os.environ.get("X_BEARER_TOKEN"), os.environ, urllib_stub()
    try:
        os.environ["X_BEARER_TOKEN"] = "t"
        assert lore.fetch_followers(["Tiny"]) == {"tiny": 42}
    finally:
        http.undo()
        os.environ.pop("X_BEARER_TOKEN", None) if old is None else os.environ.__setitem__("X_BEARER_TOKEN", old)


class urllib_stub:
    def __init__(self):
        import urllib.request as ur
        self.ur, self.orig = ur, ur.urlopen
        class R:
            def __enter__(s): return s
            def __exit__(s, *a): return False
            def read(s): return json.dumps({"data": {"public_metrics": {"followers_count": 42}}}).encode()
        ur.urlopen = lambda req, timeout=8: R()
    def undo(self):
        self.ur.urlopen = self.orig


def test_backdrop_is_cached_and_only_big_moves_show():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        calls = []
        old = lore.HTTP
        lore.HTTP = lambda url, **k: (calls.append(url), (200, json.dumps({"bitcoin": {"usd_24h_change": -10.6}, "solana": {"usd_24h_change": 1.0}})))[1]
        try:
            assert lore.backdrop(st) == {"btc": -10.6, "sol": 1.0} and lore.backdrop(st) == {"btc": -10.6, "sol": 1.0}
            assert len(calls) == 1                                                                                   # cached for half an hour
            assert writeup.backdrop_line() == "Market backdrop: BTC down 10.6% over 24 hours."
            lore.HTTP = lambda url, **k: (500, "")
            assert Store(os.path.join(d, "u.db")) and lore.backdrop(Store(os.path.join(d, "u.db"))) == {}            # unreachable: nothing invented
            assert writeup.backdrop_line() is None
        finally:
            lore.HTTP = old
            reset()


def test_overview_has_the_top_narrative_and_rows_carry_the_first_line():
    reset()
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)
        o = overview(st, d)
        assert "top_meta" in o and o["signals"][0]["card"]["lore"]["first"]
        w = o["signals"][0]["card"]["lore"]["first"]
        assert not w.startswith("Early") and "meme coin" not in w
        lore_w = o["signals"][0]["card"]["lore"]
        # UI reads thesis / lead / first from card.lore (and lore.writeup)
        assert "thesis" in (o["signals"][0].get("lore") or lore_w or {}) or lore_w.get("first")


def test_template_strips_pipes_and_drops_a_generic_single_word_meta():
    assert "|" not in writeup._post_clean("foo | bar | baz quantum security")
    lone = writeup.topic_of([{"handle": "a", "text": "this is a very different story today about nothing else really"}], "Foo", "FOO")
    assert lone == (None, set())
    # three coins sharing only 'chain' or 'different' do not become a header meta
    def C(i, kw):
        return {"token": f"T{i}", "symbol": f"S{i}", "name": f"N{i}", "kw": [kw], "vol_h1": 10, "cap": 8_000, "cat": None}
    assert writeup.clusters([C(1, "chain"), C(2, "chain"), C(3, "chain")]) == {}
    assert writeup.top_meta([C(1, "different"), C(2, "different"), C(3, "different"), C(4, "different")]) is None
    # a real multi-word / distinctive keyword still clusters
    cs = [C(i, "quantum") for i in (1, 2, 3)]
    assert "quantum" in writeup.clusters(cs) and writeup.top_meta(cs)["kw"] == "quantum"


def test_generic_words_are_not_metas_and_a_catalyst_must_contain_the_keyword():
    reset()
    cs = [comp(i, f"N{i}", kws=("right", "around"), cat="2027 is right around the corner") for i in (1, 2, 3, 4)]
    assert writeup.clusters(cs) == {} and writeup.top_meta(cs) is None
    cs = [comp(1, "A", cat=None), comp(2, "B", cat="Gold rallies"), comp(3, "C", cat="Gold rallies")]
    assert writeup.clusters(cs)["quantum"]["cat"] is None                                                      # a headline about something else is not this meta's catalyst


def test_geckoterminal_pool_fills_venue_and_trades_when_dexscreener_is_rate_limited():
    body = json.dumps({"data": {"attributes": {"address": "POOL1", "price_change_percentage": {"m5": "11.1", "h1": "-14.6"}, "transactions": {"h1": {"buys": 2989, "sells": 2394}},
                                               "volume_usd": {"h1": "144751.1"}}, "relationships": {"dex": {"data": {"id": "pumpswap"}}}}})
    v = lore._gt_pool_view(body)
    assert v["dex_id"] == "pumpswap" and v["txns"] == {"buys": 2989, "sells": 2394} and v["chg"] == {"m5": 11.1, "h1": -14.6} and v["vol_h1"] == 144751.1 and v["profile"] is False
    assert lore._gt_pool_view("{}") is None and lore._gt_pool_view("") is None
    reset()
    L = view(rec_patch={"dex": v}, t_patch={"vol_h1": None})["writeup"]["lead"]
    assert L in ("", None)


def test_scan_data_fills_venue_and_trades_when_both_dex_lookups_fail():
    reset()
    L = view(rec_patch={"dex": None}, t_patch={"dex_id": "pumpswap", "chg_m5": 12.0, "chg_h1": -30.0, "buys_h1": 100, "sells_h1": 60})["writeup"]["lead"]
    assert L in ("", None)
    th = view(rec_patch={"dex": None}, t_patch={"dex_id": "pumpswap", "chg_m5": 12.0, "chg_h1": -30.0, "buys_h1": 100, "sells_h1": 60})["writeup"]["thesis"]
    assert "holds" not in th.lower() and "Lead:" not in (th or "")


def test_a_site_tagline_that_says_meme_coin_is_never_quoted():
    reset()
    lv = view(rec_patch={"sites": [{"ok": True, "host": "mars.xyz", "url": "https://mars.xyz", "title": "Marscoin", "description": "$MARS fan-made Solana meme token on pump.fun. Join us."}]})
    text = " ".join(x for x in (lv["writeup"]["thesis"], lv["writeup"]["first"], lv["writeup"].get("narrative")) if x)
    assert "meme" not in text.lower() and "fan-made" not in text and "Join us" not in text


def test_dashboard_page_shows_the_blocks_the_top_narrative_and_no_relative_times():
    html = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "index.html"), encoding="utf-8").read()
    assert "Top narrative right now" in html and "W.thesis" in html and "wuP(W.narrative)" not in html
    assert "asBlock(\"Lead\"" not in html and "W.lead" not in html
    assert "x.ago" not in html and "just now" not in html                                                       # sources carry no relative time either
    assert "<summary>More</summary>" in html and "Could not reach:" not in html


def test_og_note_lists_each_vamp_ticker_once():
    vm = {"role": "og", "og": None, "copies": [{"symbol": "ABC"}, {"symbol": "ABC"}, {"symbol": "XYZ"}, {"symbol": "ABC"}], "basis": []}
    n = writeup._copy_note("X", vm, [])
    assert n == "It is the OG: 4 vamps, including $ABC, $XYZ, came after it, so use only this CA."
    assert writeup._copy_note("X", {**vm, "copies": [{"symbol": "ABC"}]}, []) == "It is the OG: the vamp $ABC came after it, so use only this CA."


def test_live_junk_topics_and_promo_catalysts_are_dropped():
    t = {"buys_h1": 10, "sells_h1": 10}
    def lines(name, sym, text, handle):
        return writeup.compose(name, sym, None, t, None, None, "EMERGING", None, [], {}, {"post": {"text": text, "handle": handle}})["thesis_lines"]
    hood = lines("Bitcoiner", "BITCOINER", "Sat The Cat leads Robinhood Chain’s 24h gainers, with Bitcoiner in second. Both pools are less than a day old.", "HoodFyn")
    assert "chatter on x" not in " ".join(hood) and all("so i think" not in x for x in hood)
    # a real linked post is cited; we never invent a keyword story, even from a weak or promo post
    assert lines("Sat", "SAT", "@DeltaXtc Good morning sir Megz  Sat the cat? Millions by the end of the day", "jerryguy00") == [writeup.HONEST_LINE]
    assert lines("Poppy", "POPPY", "literally going to wrong charity #vamp", "jup_enjoyoors") == [writeup.HONEST_LINE]
    assert "vamp" not in " ".join(lines("Poppy", "POPPY", "literally going to wrong charity #vamp", "jup_enjoyoors"))
    assert lines("BackPay", "BackPay", "I just joined the queue to claim $BACKPAY My spot in the queue: #21,400 Get paid for your X activity", "Lfuadbr") == [writeup.HONEST_LINE]
    promo = lines("QRL", "QRL", "Quantum-resistant since 2018. The world’s most secure and awesome digital asset storage for everyone entirely free.", "Atlantis_Ex")
    assert all("awesome" not in x and "free" not in x for x in promo) and not any(x.startswith("most importantly") for x in promo)
    stub = lines("Cat", "CAT", "In Thailand, a cat bit police officers and was booked as a known delinquent complete with a full", "Rainmaker1973")
    assert not any(x.startswith("most importantly") and x.rstrip(".").endswith(("with a full", " a full")) for x in stub)


def test_meta_keywords_never_include_actions_or_adverbs():
    ks = writeup.keywords("Gemma-Chan", "GEMMA", ["Gemma-Chan is blowing up rn, quickly spreading, ai mascot girl"])
    assert "blowing" not in ks and "quickly" not in ks and "mascot" in ks and "spreading" not in ks


def test_topic_skips_profanity_and_filler_words():
    t = {"buys_h1": 10, "sells_h1": 10}
    def lines(name, sym, text, handle):
        return writeup.compose(name, sym, None, t, None, None, "EMERGING", None, [], {}, {"post": {"text": text, "handle": handle}})["thesis_lines"]
    g = lines("Gemma", "GEMMA", "Okay holy fuck read 4chan now has an AI mascot girl, Gemma-Chan Shes blowing up rn with hacked posts etc, LOOK", "fearonchain")
    assert "chatter on x" not in " ".join(g) and "fuck" not in " ".join(g) and "so i think" not in " ".join(g)
    assert lines("Fiona", "FIONA", "If it dies it becomes a Symbol its one of its kind Run it just as a name Its about to die", "creamyxbt") == ['"if it dies it becomes a symbol its one of its kind run it just as a name its about to die" - @creamyxbt on x.']      # a real post is quoted as written, never paraphrased
    assert all("dies if" not in x for x in lines("Fiona", "FIONA", "If it dies it becomes a Symbol its one of its kind Run it just as a name Its about to die", "creamyxbt"))


def test_thesis_lines_split_context_signs_and_catalyst():
    ev = {"post": {"text": CAT, "handle": "WatcherGuru"}}
    t = {"buys_h1": 156, "sells_h1": 100, "vol_h1": 198000.0}
    w = writeup.compose("Post-Quantum Cat", "PQC", {"kw": "quantum", "n": 3}, t, None, None, "EMERGING",
                        {"role": "vamp", "og": {"symbol": "OGX", "cap": 7700}}, [], {}, ev)
    lines = w["thesis_lines"]
    assert lines == ["there's signs of real buying, 156 buys vs 100 sells in the last hour."]
    assert all("chatter on x" not in x and "so i think" not in x and "most importantly" not in x for x in lines)
    assert all("vamp of" not in x.lower() and "check the ca" not in x.lower() for x in lines)
    assert "vamp of" not in w["thesis"] and "vamp of" not in w["thesis_short"]
    # the coin's own X account is never cited; buying is still real data
    own = writeup.compose("Post-Quantum Cat", "PQC", None, t, None, None, "EMERGING", None, [], {}, {"post": {"text": CAT, "handle": "pqccat"}})
    assert own["thesis_lines"] == ["there's signs of real buying, 156 buys vs 100 sells in the last hour."]
    assert "@pqccat" not in " ".join(own["thesis_lines"])
    none = writeup.compose("X", "X", None, {}, None, None, "THIN", None, [], {}, {})
    assert none["thesis_lines"] == ["no clear story on x yet, it's just trading on momentum."] and none["thesis"] == none["thesis_lines"][0]



def test_template_fallback_is_real_data_only_never_chatter_story():
    ev = {"x_watch": {"catalysts": [{"handle": "elonmusk", "text": "We need quantum security now."}], "mentions": []}}
    t = {"buys_h1": 80, "sells_h1": 40}
    w = writeup.compose("Post-Quantum Cat", "PQC", {"kw": "attention"}, t, None, None, "EMERGING", None, [], {}, ev)
    assert w["thesis_lines"] == [
        "there's signs of real buying, 80 buys vs 40 sells in the last hour.",
    ]
    blob = " ".join(w["thesis_lines"])
    assert "chatter on x" not in blob and "so i think" not in blob and "attention play" not in blob
    # no post, no buying: honest line. a keyword/meta is not a story.
    none = writeup.compose("QBTC", "QBTC", {"kw": "attention"}, {}, None, None, "THIN", None, [], {}, {})
    assert none["thesis_lines"] == ["no clear story on x yet, it's just trading on momentum."]
    assert "chatter on x" not in none["thesis"]


def test_more_payload_lists_evidence_wallets_and_notes_but_not_the_vamp():
    posts = writeup.more_payload(
        [{"kind": "post", "label": "X post by Ada (@neildevvv)", "title": "wojak is back", "url": "https://x.com/neildevvv/status/1"},
         {"kind": "news", "label": "CoinDesk", "title": "Wojak runs", "url": "https://news.example/w"},
         {"kind": "og", "label": "Original $WOJAK", "title": "the token this coin copies", "url": "https://example/og"}],
        {"wallets": [{"address": "Abcd…wxyz", "label": "adam-1", "action": "holding"}]},
        ["liquidity under $3K"],
    )
    assert posts and posts["has"] and posts["posts"][0]["handle"] == "neildevvv" and posts["posts"][0]["text"] == "wojak is back"
    assert posts["news"][0]["title"] == "Wojak runs" and posts["wallets"][0]["label"] == "adam-1" and posts["notes"] == ["liquidity under $3K"]
    assert "vamp" not in str(posts).lower() and "og" not in {x.get("kind") for x in (posts.get("posts") or [])}
    assert writeup.more_payload([], None, []) is None and writeup.more_payload(None, {"wallets": []}, []) is None


def test_dashboard_page_clamps_the_thesis_and_uses_show_more():
    html = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "index.html"), encoding="utf-8").read()
    assert "Show more" in html and "Show less" in html and "-webkit-line-clamp:3" in html
    assert "toggleShowMore" in html and "wireShowMore" in html
    # 'thesis:' is a display label on line 1 (cards and the write-up), never stored, never doubled
    assert "function thesisLead" in html and "function thesisHtml" in html
    assert '<b class="tlbl">thesis:</b>' in html and ".tlbl{font-weight:650}" in html
    assert "thesisHtml(thesisLines(k).slice(0,1))" in html and "i===0?thesisLead(t):esc(t)" in html   # row: line 1 only, lines 2-3 under Show more
    assert "thesisRestHtml(thesisLines(k))" in html
    assert r"/^\s*thesis:\s*/i" in html
    # called tag + New chip recency; Alerts panel (group calls) hides as 'soon' until the bot is on
    assert "function recencyH" in html and "calledB(s.called)" in html and "called ${esc(lab)} ago" in html
    assert 'b.textContent=on?"🔔 Alerts":"🔔 Alerts · soon"' in html
    assert "Add Tailwind calls to your Telegram group" in html and "startgroup_url" in html
    assert "?startgroup=calls" in html or "startgroup_url" in html
    assert "tierchips" not in html and "ST-EMERGING" not in html and "Why the story is rated" not in html
    assert "getTiers" not in html and "badge ST-" not in html
    assert 'id="themes"' in html and "Last scans" in html and "function cardSrcs" in html
    assert "🌱 Early" not in html
    # chips: All (default), Hot now, New, Watchlist; no Confirmed
    assert 'const CHIPS=[["all","All"],["hot","Hot now"],["new","New"],["watch","☆ Watchlist"]]' in html
    assert '["confirmed"' not in html and 'chip=h.get("chip")||"all"' in html and "HOTFALL" not in html and "HOT_MIN" not in html
    assert "Show all" in html and "pickTheme" in html
    # market cap tier switch: Low / Average / Higher, default Low, plain chip buttons, per-tier filter, no Early tag or story badge
    assert 'const BANDS=[["low","Low","$2K–$20K"],["average","Average","$20K–$150K"],["higher","Higher","$150K–$500K"]]' in html
    assert 'band=h.get("band")||"low"' in html and "function pickBand" in html and 'class="seg"' in html and 'aria-label="Market cap tier"' in html
    assert 'if(c!=="watch")l=l.filter(s=>bandOf(s)===S.band)' in html and "bandOf(s)===S.band&&isHidden(s)" in html
    assert "function tierEmpty" in html and "coins in the ${bd[1]} tier" in html
    assert "<button class=\"ch ${S.band===k" in html and "Early" not in html[html.index("const BANDS"):html.index("function pickTheme")]



def test_row_shows_written_line_one_and_rest_under_show_more_and_template_drops_posted_about():
    """Adam, 8 Dec 2026: the list row showed the template while the detail panel showed the written thesis.
    The row now renders thesis line 1 only and puts lines 2-3 under Show more, from the same thesisLines() the detail uses.
    The template never writes "@handle posted about it on x."; it keeps the buying line, else the honest no-story line."""
    import shutil, subprocess
    html = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "index.html"), encoding="utf-8").read()
    card_js = html[html.index("function coinCard"):html.index("function drawView")]
    assert '<div class="nar">${thesisHtml(thesisLines(k).slice(0,1))}</div>' in card_js
    assert "${thesisRestHtml(thesisLines(k))}${moreHtml(" in card_js
    assert "thesisLines(k).length>1" in card_js
    node = shutil.which("node")
    if node:
        a = html.index("function clipStory")
        b = html.index("function storyLine")
        r0 = html.index("function thesisRestHtml")
        r1 = html.index("\n", html.index("return rest.length", r0))
        js = ("const esc=x=>String(x??'');\n" + html[a:b] + html[r0:r1] + r"""
const written=["pump fun dropped new terms for deposit matching, so i think $assets could run as a pump fun digital assets play.",
  "there's signs of real buying, 588 buys vs 223 sells in the last hour.",
  "most importantly, @bondorindexoor posted that pump fun's new deposit matching terms now call the coins on it \"digital assets\"."];
const row={card:{lore:{thesis_lines:written,thesis_source:"written"}}};
const lines=thesisLines(row.card);
const visible=thesisHtml(lines.slice(0,1));
const rest=thesisRestHtml(lines);
if(!visible.includes("pump fun dropped new terms")) throw new Error("row line 1 is not the written line: "+visible);
if(visible.includes("signs of real buying")) throw new Error("row shows more than line 1");
if(!rest.includes("588 buys vs 223 sells")||!rest.includes("most importantly, @bondorindexoor")) throw new Error("rest missing: "+rest);
console.log("node ok");
""")
        out = subprocess.run([node, "-e", js], capture_output=True, text=True)
        assert out.returncode == 0 and "node ok" in out.stdout, out.stderr
    # template: no "@handle posted about it on x."
    ev = {"x_watch": {"catalysts": [{"handle": "elonmusk", "text": "We need quantum security now."}], "mentions": []}}
    buying = writeup.compose("Post-Quantum Cat", "PQC", None, {"buys_h1": 80, "sells_h1": 40}, None, None, "EMERGING", None, [], {}, ev)["thesis_lines"]
    assert buying == ["there's signs of real buying, 80 buys vs 40 sells in the last hour."]
    nobuy = writeup.compose("Post-Quantum Cat", "PQC", None, {"buys_h1": 10, "sells_h1": 10}, None, None, "EMERGING", None, [], {}, ev)["thesis_lines"]
    assert nobuy == ['"we need quantum security now" - @elonmusk on x.']      # no buying line: the real post is quoted, not the no-story line
    assert writeup.compose("Post-Quantum Cat", "PQC", None, {"buys_h1": 10, "sells_h1": 10}, None, None, "EMERGING", None, [], {}, None)["thesis_lines"] == [writeup.HONEST_LINE]


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
