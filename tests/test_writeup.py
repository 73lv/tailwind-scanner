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


def test_coins_sharing_a_keyword_form_a_named_meta_cluster_with_its_catalyst_and_lead_coin():
    reset()
    comps = [comp(1, "QA"), comp(2, "QB"), comp(3, "QC", cap=90000.0), comp(4, "ZZ", kws=("gold",), cat="Gold rallies"), comp(5, "YY", kws=("frog",), cat=None), comp(6, "XX", kws=("frog",), cat=None)]
    cl = writeup.clusters(comps)
    assert set(cl) == {"quantum"} and cl["quantum"]["n"] == 3 and cl["quantum"]["cat"] == CAT                       # 2 coins on a word is not a meta
    tm = writeup.top_meta(comps)
    assert tm["name"] == "quantum meta" and tm["lead"]["symbol"] == "QC" and tm["lead"]["cap"] == 90000.0
    assert writeup.meta_of("C1" * 20, comps)["kw"] == "quantum" and writeup.meta_of("C4" * 20, comps) is None
    assert "Quantumglow" and writeup.clusters([comp(1, "A"), comp(2, "B", kws=()), {**comp(3, "Quantumglow", kws=()), "name": "Quantumglow"}, {**comp(4, "C", kws=()), "name": "Quantum Inu"}]) .keys() >= {"quantum"}   # a word glued into a name counts


def test_narrative_has_name_tagline_meta_its_post_credibility_and_marks_unverified_claims():
    reset(btc=-4.1, sol=2.0)
    comps = [{**comp(1, "PQC"), "token": MINT}, comp(2, "QB"), comp(3, "QC")]
    rec_patch = {"tweets": [{"url": TURL, "author": "Dev", "handle": "pqccat", "text": "Gold is up 4% in a few hours", "ts": (NOW - timedelta(hours=1)).isoformat()}]}
    lv = view(comps=comps, rec_patch=rec_patch)
    n = lv["writeup"]["narrative"]
    assert n.startswith("Post-Quantum Cat, “The cat that survives Q-day”, a spin-off of the quantum meta.")
    assert f"Today's quantum meta, 3 coins in the scan, runs on “{CAT}”." in n
    assert "Its X post says “Gold is up 4% in a few hours” (unverified)." in n                                         # a claim with a figure is marked
    assert "Market backdrop: BTC down 4.1% over 24 hours." in n                                                         # SOL moved 2.0%: not worth a mention
    assert "Source post is from the coin's own X account, so probably the dev." in n                                    # tweet handle == the coin's X account (@pqccat)
    assert lv["writeup"]["first"] == "Post-Quantum Cat, “The cat that survives Q-day”, a spin-off of the quantum meta."
    reset()
    assert "Market backdrop" not in view(comps=comps, rec_patch=rec_patch)["writeup"]["narrative"]                       # a quiet market is not mentioned
    plain = view(rec_patch={"tweets": [{"url": TURL, "author": "A", "handle": "someone", "text": "love this", "ts": NOW.isoformat()}]})["writeup"]["narrative"]
    assert "(unverified)" not in plain and "from @someone, not the coin's own account" in plain


def test_follower_count_is_used_only_when_known():
    reset()
    tw = [{"url": TURL, "author": "A", "handle": "pqccat", "text": "gm", "ts": NOW.isoformat()}]
    assert "10-follower account, probably the dev" in view(rec_patch={"tweets": tw, "followers": {"pqccat": 10}})["writeup"]["narrative"]
    assert "2,500,000-follower account." in view(rec_patch={"tweets": tw, "followers": {"pqccat": 2500000}})["writeup"]["narrative"]
    assert "follower" not in view(rec_patch={"tweets": tw})["writeup"]["narrative"]                                       # unknown: omitted, not guessed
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


def test_lead_has_venue_numbers_moves_buys_sells_and_the_rugcheck_safety_read():
    reset()
    lv = view(rec_patch={"dex": DEXV, "rug": RUG}, t_patch={"enrich": {"top10_pct_ex_lp": 7.4, "mint_authority": "no", "freeze_authority": "no"}, "cap_usd": 100000.0, "liq": 21000.0, "vol_h1": 198000.0})
    L = lv["writeup"]["lead"]
    assert L.startswith("Lead: Post-Quantum Cat on PumpSwap. About $100K market cap, $198K volume in 1 hour, $21K liquidity.")
    assert "Up 59% in 5 minutes and 232% in 1 hour, 7,901 buys vs 4,545 sells." in L
    assert "RugCheck: 1,039 holders, top 10 excluding the pool hold 7.4%, mint and freeze revoked, creator holds 8%, no risks flagged." in L
    assert L.endswith("It found 56 insider wallets, so it may be bundled.")
    bare = view(rec_patch={"dex": None, "rug": None, "jup": None}, t_patch={"enrich": {}, "metrics": {}, "chg_h1": None, "cap_usd": None, "liq": None, "vol_h1": None})["writeup"]["lead"]
    assert bare == "Lead: Post-Quantum Cat." and not re.search(r"None|nan|\?", bare)                                       # missing fields are omitted, never invented
    risky = view(rec_patch={"dex": DEXV, "rug": {**RUG, "risks": ["Low Liquidity", "Mutable metadata"], "insiders": 3}})["writeup"]["lead"]
    assert "risks flagged: Low Liquidity, Mutable metadata" in risky and "3 insider wallets." in risky and "bundled" not in risky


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


def test_thesis_has_the_play_conviction_reason_it_dies_if_and_the_copycat_note():
    reset(btc=-5.0, sol=-6.0)
    comps = [{**comp(1, "PQC"), "token": MINT}, comp(2, "QB"), comp(3, "QC")]
    dead = [comp(7, "WRAPPED GOLD", kws=(), cap=900.0), comp(8, "GOLD EGG", kws=(), cap=400.0)]
    for d in dead:
        d["symbol"] = "PQC"                                                                                          # same ticker
    lv = view(comps=comps + dead, rec_patch={"dex": DEXV, "rug": RUG}, t_patch={"cap_usd": 100000.0, "liq": 21000.0, "cap_status": "early"}, conviction="LOW")
    th = lv["writeup"]["thesis"]
    assert th.startswith("Thesis: an early spin-off of the quantum meta that rides BTC weakness, with strong buy pressure.")
    assert "Conviction is low: it's already near $100K and insider wallets may be bundled." in th
    assert "It dies if the quantum meta fades, BTC bounces, the insider wallets dump, liquidity falls below $13K, or market cap drops under $60K." in th
    assert th.endswith("Other copycat tickers (WRAPPED GOLD, GOLD EGG) are all under $2K and dead, so use only this CA.")
    live = view(comps=comps + [{**dead[0], "cap": 80000.0}])["writeup"]["thesis"]
    assert "Copycats: WRAPPED GOLD ($80K)" in live and "Use only this CA." in live
    reset()
    assert writeup.thesis("X", "X", None, None, {}, None, None, None, "THIN", False, False, {"role": None}, [], {}).startswith("Thesis: a momentum play with no confirmed story.")


def test_the_writeup_follows_the_format_rules_everywhere():
    reset(btc=-5.0, sol=-6.0)
    comps = [{**comp(1, "PQC"), "token": MINT}, comp(2, "QB"), comp(3, "QC")]
    lv = view(comps=comps, rec_patch={"dex": DEXV, "rug": RUG}, conviction="MEDIUM")
    w = lv["writeup"]
    text = " ".join([w["narrative"], w["lead"], w["thesis"], w["first"]])
    assert not re.search(r"meme ?coin|Why now|\bago\b|\b\d+\s?(min|h|d)\b(?! volume)(?!ute)|-old|\bold\b|timestamp", text, re.I), text
    assert not w["narrative"].startswith(("Early", "Why now")) and not w["narrative"].startswith("thesis")
    assert all("OG" not in s["label"] for s in lv["sources"] if s["kind"] in ("post", "news", "site"))             # OG never sits on an X link
    assert w["narrative"].startswith("Post-Quantum Cat")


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


def test_generic_words_are_not_metas_and_a_catalyst_must_contain_the_keyword():
    reset()
    cs = [comp(i, f"N{i}", kws=("right", "around"), cat="2027 is right around the corner") for i in (1, 2, 3, 4)]
    assert writeup.clusters(cs) == {} and writeup.top_meta(cs) is None
    cs = [comp(1, "A", cat=None), comp(2, "B", cat="Gold rallies"), comp(3, "C", cat="Gold rallies")]
    assert writeup.clusters(cs)["quantum"]["cat"] is None                                                      # a headline about something else is not this meta's catalyst


def test_flat_moves_are_omitted_and_an_avoid_call_reads_naturally():
    reset()
    lead = view(rec_patch={"dex": {**DEXV, "chg": {"m5": 0.1, "h1": -0.2}}})["writeup"]["lead"]
    assert "Down 0%" not in lead and "Up 0%" not in lead and "0% in 1 hour" not in lead
    th = view(conviction="AVOID")["writeup"]["thesis"]
    assert "The call is avoid" in th and "Conviction is avoid" not in th


def test_geckoterminal_pool_fills_venue_moves_and_trades_when_dexscreener_is_rate_limited():
    body = json.dumps({"data": {"attributes": {"address": "POOL1", "price_change_percentage": {"m5": "11.1", "h1": "-14.6"}, "transactions": {"h1": {"buys": 2989, "sells": 2394}},
                                               "volume_usd": {"h1": "144751.1"}}, "relationships": {"dex": {"data": {"id": "pumpswap"}}}}})
    v = lore._gt_pool_view(body)
    assert v["dex_id"] == "pumpswap" and v["txns"] == {"buys": 2989, "sells": 2394} and v["chg"] == {"m5": 11.1, "h1": -14.6} and v["vol_h1"] == 144751.1 and v["profile"] is False
    assert lore._gt_pool_view("{}") is None and lore._gt_pool_view("") is None
    reset()
    L = view(rec_patch={"dex": v})["writeup"]["lead"]
    assert "on PumpSwap." in L and "Up 11% in 5 minutes and down 15% in 1 hour, 2,989 buys vs 2,394 sells." in L


def test_scan_data_fills_venue_moves_and_trades_when_both_dex_lookups_fail():
    reset()
    L = view(rec_patch={"dex": None}, t_patch={"dex_id": "pumpswap", "chg_m5": 12.0, "chg_h1": -30.0, "buys_h1": 100, "sells_h1": 60})["writeup"]["lead"]
    assert "on PumpSwap." in L and "Up 12% in 5 minutes and down 30% in 1 hour, 100 buys vs 60 sells." in L


def test_a_site_tagline_that_says_meme_coin_is_never_quoted():
    reset()
    lv = view(rec_patch={"sites": [{"ok": True, "host": "mars.xyz", "url": "https://mars.xyz", "title": "Marscoin", "description": "$MARS fan-made Solana meme token on pump.fun. Join us."}]})
    assert "meme" not in lv["writeup"]["narrative"].lower() and "meme" not in lv["writeup"]["first"].lower()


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
