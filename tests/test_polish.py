"""Thesis polish: readable meta names, a/an, and a catalyst clause that reads as an event (or is skipped)."""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scanner import writeup

T = {"buys_h1": 80, "sells_h1": 40, "vol_h1": 20000.0, "liq": 9000, "cap_usd": 9000}
GLUED = "economicallyexploitedtraders"
GEET_POST = {"text": "MarketWatch JUST GAVE US THE NEW NEET. They published an Article about how Gen Z traders abandoned employment to trade memecoins only to end up broke and", "handle": "nimsybags"}


def th(name, sym, meta, post=None, headline=None, t=T, ev=None, vm=None, strength="EMERGING"):
    e = {"token": "M" * 44, "post": post, "headline": headline, "news_src": "CoinDesk" if headline else None, "headline_about": True if headline else None, **(ev or {})}
    return writeup.compose(name, sym, meta, t, None, None, strength, vm, [], {}, e)["thesis"]


def test_a_glued_slug_is_never_printed():
    out = th("GenZEconomicallyExploitedTraders", "GEET", {"kw": GLUED, "n": 8}, GEET_POST)
    assert GLUED not in out and "economicallyexploited" not in out
    assert out.startswith("the gen z traders meta is picking up, so i think $GEET could run as a gen z traders play.")
    # no evidence to name the story: split on the CamelCase words of the name
    assert writeup.humanize_meta({"kw": GLUED}, "GenZEconomicallyExploitedTraders") == "economically exploited traders"
    # a meta with a display label uses it
    assert writeup.humanize_meta({"kw": GLUED, "label": "Gen Z Traders"}, "x") == "gen z traders"
    # a plain word stays, a joke slug is dropped
    assert writeup.humanize_meta({"kw": "quantum"}, "Post-Quantum Cat") == "quantum"
    assert writeup.humanize_meta({"kw": "gyaaaat"}, "GYAT") is None and writeup.humanize_meta({"kw": "called"}, "x") is None
    # still unreadable and nothing in the evidence: no fake story
    out = th("Zq", "ZQ", {"kw": "qxzvbnmlkjhgfdsapoiuytr", "n": 3}, None)
    assert "qxzvbnmlkjhgfdsapoiuytr" not in out and out.startswith("no clear story yet")
    # fall back to the coin's category
    out = th("Zq", "ZQ", {"kw": "qxzvbnmlkjhgfdsapoiuytr", "n": 3}, GEET_POST, t={**T, "cg_categories": ["Quantum Themed"]})
    assert "qxzvbnmlkjhgfdsapoiuytr" not in out and "the gen z traders meta" in out
    assert writeup.category_label({"cg_categories": ["Quantum Themed", "Solana Ecosystem"]}) == "quantum"
    assert writeup.category_label({"cg_categories": ["Tech / AI"]}) == "tech and ai"


def test_a_vs_an():
    for w, a in (("ai play", "an"), ("quantum play", "a"), ("economic play", "an"), ("uni play", "a"), ("x play", "an"), ("gold play", "a"), ("hour", "an"), ("one", "a")):
        assert writeup._art(w) == a, w
    out = th("AI Agent", "AIA", {"kw": "ai", "n": 3}, None)
    assert "as an ai play" in out or out.startswith("no clear story")
    out = th("AI Agent", "AIA", {"kw": "agents", "n": 3}, {"text": "OpenAI says agents are the next big thing for crypto trading", "handle": "sama"})
    assert "as an agents play" in out
    assert " a economic" not in th("Economic Cat", "EC", {"kw": "economic", "n": 3}, {"text": "A post about economic collapse and what it means for savers", "handle": "x1"})


def test_the_catalyst_clause_is_an_event_in_plain_words():
    out = th("GenZEconomicallyExploitedTraders", "GEET", {"kw": GLUED, "n": 8}, GEET_POST)
    assert "most importantly, @nimsybags posted about how gen z traders quit their jobs to trade." in out
    assert "following" not in out and "memecoin" not in out and "employment" not in out
    assert 2 <= len(re.split(r"(?<=[.!?])\s+", out)) <= 3 and len(out) <= 320
    # a short on-topic statement becomes 'posted about <topic>'
    out = th("Post-Quantum Cat", "PQC", {"kw": "quantum", "n": 3}, {"text": "We need quantum security now.", "handle": "elonmusk"})
    assert "most importantly, @elonmusk posted about quantum security." in out


def test_a_fragment_or_unrelated_post_skips_the_most_importantly_clause():
    for text, handle in (("You can\u2019t print another day", "saylor"), ("quantumlana", "luminaries"),
                         ("Fun fact: fear can make a roe deer\u2019s rear end nearly twice as big. When the animal gets frightened", "nexta_tv"),
                         ("gm everyone, big week ahead for the whole team", "someone")):
        out = th("Laura", "LAURA", {"kw": "quantum", "n": 13}, {"text": text, "handle": handle})
        assert "most importantly" not in out and "following" not in out and "@" not in out, (text, out)
        assert out.startswith("the quantum meta is picking up, so i think $LAURA could run as a quantum play.")
        assert "there's signs of" in out and out.rstrip().endswith(("hour.", "traded in the last hour."))
    # a vamp is a card badge: it never becomes a thesis line
    out = th("Laura", "LAURA", {"kw": "quantum", "n": 13}, {"text": "You can\u2019t print another day", "handle": "saylor"}, vm={"role": "vamp", "og": {"symbol": "Laura", "cap": 7700.0}})
    assert "vamp of" not in out.lower() and "check the ca" not in out.lower()
    assert out.rstrip().endswith(("hour.", "traded in the last hour."))


def test_news_keeps_the_source_clause_and_bans_still_hold():
    out = th("Post-Quantum Cat", "PQC", {"kw": "quantum", "n": 3}, None, headline="Post-Quantum Cat lists on Solana after quantum-security statement")
    assert "following a CoinDesk report" in out and "most importantly" in out
    for out in (th("GenZEconomicallyExploitedTraders", "GEET", {"kw": GLUED, "n": 8}, GEET_POST), out):
        low = out.lower()
        assert not re.search(r"holds if|dies if|conviction|memecoin|meme coin|why now|^thesis|^lead", low)
        assert "\n" not in out and ("$" in out)


def test_own_account_posts_amounts_and_weak_buying():
    # the coin's own account talking about itself is not a catalyst
    out = th("SOLCRAFT", "SOLCRAFT", {"kw": "solcraft", "n": 3}, {"text": "We just shipped solcraft turns today for everyone here", "handle": "solcraftpf"})
    assert "most importantly" not in out and "@solcraftpf" not in out
    # dollar amounts keep their K / M / B
    out = th("Laura", "LAURA", {"kw": "quantum", "n": 3}, {"text": "You can\u2019t print another day", "handle": "saylor"}, vm={"role": "vamp", "og": {"symbol": "LAURA", "cap": 3_600_000.0}})
    assert "vamp of" not in out.lower() and "($3.6M)" not in out and "($3.6m)" not in out
    assert writeup._lc_keep("worth ($3.6M) now") == "worth ($3.6M) now"
    # 10690 buys vs 10670 sells is not 'real buying'
    out = th("Laura", "LAURA", {"kw": "quantum", "n": 3}, {"text": "You can\u2019t print another day", "handle": "saylor"}, t={**T, "buys_h1": 10690, "sells_h1": 10670, "vol_h1": 17000.0})
    assert "real buying" not in out and "traded in the last hour" in out
    out = th("Laura", "LAURA", {"kw": "quantum", "n": 3}, {"text": "You can\u2019t print another day", "handle": "saylor"}, t={**T, "buys_h1": 130, "sells_h1": 100})
    assert "130 buys vs 100 sells" in out


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_") and callable(fn):
            fn(); print("ok", k)
