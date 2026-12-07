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
    assert "Quantumglow" and writeup.clusters([comp(1, "A"), comp(2, "B", kws=()), {**comp(3, "Quantumglow", kws=()), "name": "Quantumglow"}, {**comp(4, "C", kws=()), "name": "Quantum Inu"}]) .keys() >= {"quantum"}   # a word glued into a name counts


def test_thesis_uses_the_cited_x_post_not_the_website_tagline():
    reset()
    comps = [{**comp(1, "PQC"), "token": MINT}, comp(2, "QB"), comp(3, "QC")]
    lv = view(comps=comps)
    w = lv["writeup"]
    assert set(w) >= {"thesis", "lead", "thesis_short", "first"}
    th = w["thesis"]
    assert "quantum-resistant encryption" in th and "per the X post" in th
    assert "The cat that survives Q-day" not in th and "survives Q-day" not in w["first"]
    assert "Rides the quantum meta" in th and "3 coins deep" in th
    assert "Holds if volume stays above" in th and "dies if" in th.lower()
    assert w["first"] == w["thesis_short"] and len(w["thesis_short"]) <= 110
    assert 1 <= len(sentences(th)) <= 2
    # a quiet or loud market is not part of the thesis
    reset(btc=-4.1, sol=2.0)
    assert "Market backdrop" not in view(comps=comps)["writeup"]["thesis"]
    reset()


def test_thesis_uses_a_news_headline_when_there_is_no_x_post():
    reset()
    rec, _ = gathered()
    rec["tweets"] = []
    rec["sites"] = [{"ok": True, "host": "pqc.example.org", "url": "https://pqc.example.org", "title": "PQC", "description": "The cat that survives Q-day"}]
    conf = {"status": "PARTIAL", "sources": [{"kind": "news", "provider": "google_news", "title": "Post-Quantum Cat lists on Solana after quantum-security statement",
             "url": "https://n.example/1", "source": "CoinDesk", "ts": (NOW - timedelta(hours=3)).isoformat()}]}
    lv = lore.assess(T(), rec, conf, NOW, comps=[])
    lore.finish_writeup(lv, "MEDIUM")
    th = lv["writeup"]["thesis"]
    assert "per the CoinDesk headline" in th
    assert "per the X post" not in th
    assert "survives Q-day" not in th and "The cat that" not in th
    # hook is a substring of the headline (minus banned words)
    assert "quantum-security statement" in th or "Post-Quantum Cat lists" in th


def test_thesis_falls_back_when_there_is_no_token_specific_evidence():
    reset()
    rec = {"v": lore.VERSION, "ts": NOW.isoformat(), "jup": None, "dex": None, "tweets": [], "sites": [], "failed": {},
           "links": {"twitter": [], "telegram": [], "website": []}, "rug": None}
    # a related headline that does not name this token must not become the story
    conf = {"status": "UNCONFIRMED", "sources": [], "context": [{"kind": "concept", "title": "Anthropic publishes a quantum-security paper", "source": "Wired", "url": "https://w.example/1"}]}
    thin = lore.assess(T(enrich={"description": "The cat that survives Q-day, a Solana meme coin."}), rec, conf, NOW,
                       comps=[comp(1, "QA"), comp(2, "QB"), {**comp(3, "PQC"), "token": MINT}])
    th = thin["writeup"]["thesis"]
    assert th.startswith("No clear story yet")
    assert "trading on the quantum meta" in th
    assert "survives Q-day" not in th and "meme" not in th.lower()
    assert "Anthropic" not in th and "Wired" not in th
    none = lore.assess(T(), rec, None, NOW, comps=[])
    assert none["writeup"]["thesis"] == "No clear story yet."
    assert none["writeup"]["thesis_short"] == "No clear story yet."
    # direct helper, no evidence at all
    assert writeup.compose("X", "X", None, {}, None, None, "THIN", None, [], {}, {})["thesis"] == "No clear story yet."


def test_related_headline_that_does_not_name_the_token_is_ignored():
    hook, src = writeup.pick_evidence({"headline": "Bitcoin ETFs see record inflows", "news_src": "CoinDesk", "headline_about": False},
                                      "Post-Quantum Cat", "PQC", MINT)
    assert hook is None and src is None
    hook, src = writeup.pick_evidence({"headline": "Bitcoin ETFs see record inflows", "news_src": "CoinDesk"},
                                      "Post-Quantum Cat", "PQC", MINT)
    assert hook is None and src is None


def test_lead_is_one_sentence_of_venue_numbers_and_the_key_rugcheck_result():
    reset()
    lv = view(rec_patch={"dex": DEXV, "rug": RUG}, t_patch={"enrich": {"top10_pct_ex_lp": 7.4, "mint_authority": "no", "freeze_authority": "no"}, "cap_usd": 100000.0, "liq": 21000.0, "vol_h1": 198000.0})
    L = lv["writeup"]["lead"]
    assert L.startswith("On PumpSwap, $100K market cap, $198K volume in 1 hour, $21K liquidity, 7,901 buys vs 4,545 sells")
    assert "RugCheck found 56 insider wallets" in L
    assert L.count(".") == 1
    bare = view(rec_patch={"dex": None, "rug": None, "jup": None}, t_patch={"enrich": {}, "metrics": {}, "chg_h1": None, "cap_usd": None, "liq": None, "vol_h1": None})["writeup"]["lead"]
    assert bare in (None, "") or (not re.search(r"None|nan|\?", bare) and "Lead:" not in (bare or ""))
    risky = view(rec_patch={"dex": DEXV, "rug": {**RUG, "risks": ["Low Liquidity", "Mutable metadata"], "insiders": 3}})["writeup"]["lead"]
    assert "RugCheck flags Low Liquidity, Mutable metadata" in risky and "bundled" not in risky
    assert "Down 0%" not in (lv["writeup"]["lead"] or "")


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
    ev = {"post": {"text": CAT}}
    t = {"vol_h1": 198000.0, "liq": 21000.0, "cap_usd": 40000.0}
    vm = {"role": "vamp", "og": {"symbol": "PQC", "cap": 100000}}
    w = writeup.compose("Copy Cat", "COPY", {"kw": "quantum", "n": 3}, t, None, None, "EMERGING", vm, [], {"liq": 12600}, ev)
    assert "a vamp of $PQC ($100K)" in w["thesis"]
    assert "quantum-resistant encryption" in w["thesis"] and "per the X post" in w["thesis"]
    assert len(w["thesis_short"]) <= 110 and 1 <= len(sentences(w["thesis"])) <= 2


def test_the_writeup_follows_the_format_rules_everywhere():
    reset(btc=-5.0, sol=-6.0)
    comps = [{**comp(1, "PQC"), "token": MINT}, comp(2, "QB"), comp(3, "QC")]
    lv = view(comps=comps, rec_patch={"dex": DEXV, "rug": RUG}, conviction="MEDIUM")
    w = lv["writeup"]
    text = " ".join(x for x in (w["thesis"], w["lead"], w["thesis_short"], w["first"], w.get("narrative")) if x)
    assert not BANNED.search(text), text
    assert "Conviction is" not in text and "The call is" not in text
    assert "survives Q-day" not in text
    assert not w["thesis"].startswith(("Early", "Why now", "Thesis:", "Lead:"))
    assert all("OG" not in s["label"] for s in lv["sources"] if s["kind"] in ("post", "news", "site"))             # OG never sits on an X link
    assert 1 <= len(sentences(w["thesis"])) <= 2 and len(w["thesis_short"]) <= 110
    assert w["lead"] and w["lead"].count(".") == 1 and not w["lead"].startswith("Lead:")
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
    assert "On PumpSwap" in L and "2,989 buys vs 2,394 sells" in L and "$145K volume in 1 hour" in L


def test_scan_data_fills_venue_and_trades_when_both_dex_lookups_fail():
    reset()
    L = view(rec_patch={"dex": None}, t_patch={"dex_id": "pumpswap", "chg_m5": 12.0, "chg_h1": -30.0, "buys_h1": 100, "sells_h1": 60})["writeup"]["lead"]
    assert "On PumpSwap" in L and "100 buys vs 60 sells" in L


def test_a_site_tagline_that_says_meme_coin_is_never_quoted():
    reset()
    lv = view(rec_patch={"sites": [{"ok": True, "host": "mars.xyz", "url": "https://mars.xyz", "title": "Marscoin", "description": "$MARS fan-made Solana meme token on pump.fun. Join us."}]})
    text = " ".join(x for x in (lv["writeup"]["thesis"], lv["writeup"]["first"], lv["writeup"].get("narrative")) if x)
    assert "meme" not in text.lower() and "fan-made" not in text and "Join us" not in text


def test_dashboard_page_shows_the_blocks_the_top_narrative_and_no_relative_times():
    html = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "index.html"), encoding="utf-8").read()
    assert "Top narrative right now" in html and "W.thesis" in html and "W.lead" in html and "wuP(W.narrative)" not in html
    assert "x.ago" not in html and "just now" not in html                                                       # sources carry no relative time either
    assert "<summary>More</summary>" in html and "Could not reach:" not in html


def test_og_note_lists_each_vamp_ticker_once():
    vm = {"role": "og", "og": None, "copies": [{"symbol": "ABC"}, {"symbol": "ABC"}, {"symbol": "XYZ"}, {"symbol": "ABC"}], "basis": []}
    n = writeup._copy_note("X", vm, [])
    assert n == "It is the OG: 4 vamps, including $ABC, $XYZ, came after it, so use only this CA."
    assert writeup._copy_note("X", {**vm, "copies": [{"symbol": "ABC"}]}, []) == "It is the OG: the vamp $ABC came after it, so use only this CA."


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
