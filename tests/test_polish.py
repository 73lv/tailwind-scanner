"""Thesis polish: the thesis is built only from X posts, names the subject readably, never uses a junk word, and skips what it cannot restate."""
import os, re, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scanner import writeup

T = {"buys_h1": 80, "sells_h1": 40, "vol_h1": 20000.0, "liq": 9000, "cap_usd": 9000}
JUNK = ("viral", "views", "boxes", "version", "meta", "coin", "token", "memecoin", "meme coin")


def xev(*posts, **kw):
    return {"token": "M" * 44, "x_watch": {"catalysts": [{"handle": h, "text": x} for h, x in posts], "mentions": []}, **kw}


def lines(name, sym, ev, t=T, vm=None, meta=None, **kw):
    return writeup.compose(name, sym, meta, t, None, None, "EMERGING", vm, [], {}, ev, **kw)["thesis_lines"]


def test_a_vs_an():
    for w, a in (("ai play", "an"), ("quantum play", "a"), ("economic play", "an"), ("uni play", "a"), ("x play", "an"), ("gold play", "a"), ("hour", "an"), ("one", "a")):
        assert writeup._art(w) == a, w
    out = lines("Bun", "BUN", xev(("breadnews", "Bakers across Europe report record sourdough demand this winter"), ("loafwatch", "sourdough starters are selling out as bread prices climb")))
    assert out[0] == "2 accounts on x are talking about sourdough, so i think $BUN could run as a sourdough play."
    out = lines("AI Agent", "AIA", xev(("a1", "AI agents are taking over trading desks"), ("a2", "AI agents now run whole portfolios")))
    assert "as an ai agents play" in out[0] or "as an agents play" in out[0]


def test_junk_words_are_never_a_meta_even_when_the_posts_say_them():
    for text in ("this is going viral, views are insane", "hashcat version 7.1 released with new boxes", "new token and a meme coin are live", "the meta is moving, coin season"):
        out = lines("Zq", "ZQ", xev(("genyrational", text), ("Makayla_stylezz", text)))
        for l in out:
            assert not re.search(r"\babout (viral|views|boxes|version|meta|coin|token)\b|\bas an? (viral|views|boxes|version|meta|coin|token) play", l), (text, out)
        assert "memecoin" not in " ".join(out) and "meme coin" not in " ".join(out)
    assert writeup.keywords("Zq", "ZQ", ["going viral with views and boxes, new version of the meta coin token"]) == []
    assert writeup.humanize_meta({"kw": "viral"}, "x") is None and writeup.humanize_meta({"kw": "views"}, "x") is None and writeup.humanize_meta({"kw": "boxes"}, "x") is None


def test_the_catalyst_is_a_real_paraphrase_of_the_post_about_the_subject():
    out = lines("Post-Quantum Cat", "PQC", xev(("elonmusk", "We need quantum security now."), ("pqcdaily", "New research shows quantum computers could break bitcoin signatures within a decade")))
    assert out[0] == "2 accounts on x are talking about quantum, so i think $PQC could run as a quantum play." or "quantum" in out[0]
    assert out[-1].startswith("most importantly, @") and "posted about" in out[-1] and out[-1].endswith(".")
    out = lines("Post-Quantum Cat", "PQC", xev(("elonmusk", "We need quantum security now.")))
    assert out[0] == "there's chatter on x about quantum security, so i think $PQC could run as a quantum security play."
    assert out[-1] == "most importantly, @elonmusk posted about quantum security."
    assert not re.search(r"\bwe\b|\bi\b", out[-1])


def test_a_post_that_cannot_be_restated_drops_line_three_but_keeps_the_subject():
    out = lines("Bun", "BUN", xev(("breadnews", "sourdough sourdough sourdough!!! lfg, buy now, 100x gem")))
    assert all("most importantly" not in l for l in out)
    out = lines("Bun", "BUN", xev(("a1", "I am buying sourdough starters every day")))
    assert all("most importantly" not in l for l in out)             # first person is not restated


def test_no_relevant_x_post_is_one_honest_line_and_never_an_invented_meta():
    honest = "no clear story on x yet, it's just trading on momentum."
    assert lines("Zq", "ZQ", {}) == [honest]
    assert lines("Zq", "ZQ", xev(), meta={"kw": "quantum", "n": 9}) == [honest]                     # a meta cluster alone is not a story
    assert lines("Zq", "ZQ", xev(("saylor", "You can\u2019t print another day"))) == [honest]          # no clear subject in the post
    assert lines("Zq", "ZQ", xev(("somebody", "gm everyone, big week ahead"))) == [honest]


def test_website_news_and_category_text_never_reach_the_thesis():
    ev = {"token": "M" * 44, "headline": "Quantum security statement from big tech", "news_src": "CoinDesk", "headline_about": True,
          "social": [{"kind": "reddit", "title": "Quantum security thread on reddit", "about": True}, {"kind": "telegram", "title": "Mentioned in 3 public Telegram channels", "about": True}],
          "topics": ["cryptography"], "x_watch": {"mentions": [], "catalysts": []}}
    assert lines("Zq", "ZQ", ev, t={**T, "cg_categories": ["Quantum Themed"]}) == ["no clear story on x yet, it's just trading on momentum."]
    assert writeup.x_posts(ev) == []
    assert writeup.keywords("Quantumglow", "QG", []) == []                                           # not even the coin's name


def test_the_coins_own_account_is_not_the_catalyst_or_the_subject():
    own = xev(("solcraftpf", "We just shipped solcraft turns today for everyone here"))
    assert lines("SOLCRAFT", "SOLCRAFT", own) == ["no clear story on x yet, it's just trading on momentum."]
    out = lines("Post-Quantum Cat", "PQC", {**xev(("pqccat", "The cat that survives Q-day"), ("elonmusk", "We need quantum security now.")), "own_handles": ["pqccat"]})
    assert "@pqccat" not in " ".join(out) and "@elonmusk" in out[-1]


def test_line_two_needs_buys_of_at_least_1_15x_sells_and_amounts_stay_real():
    ev = xev(("elonmusk", "We need quantum security now."))
    assert lines("Post-Quantum Cat", "PQC", ev, t={**T, "buys_h1": 130, "sells_h1": 100})[1] == "there's signs of real buying, 130 buys vs 100 sells in the last hour."
    for b, s_ in ((10690, 10670), (100, 100), (90, 100)):
        out = lines("Post-Quantum Cat", "PQC", ev, t={**T, "buys_h1": b, "sells_h1": s_, "vol_h1": 17000.0})
        assert not any("there's signs of" in l for l in out) and len(out) == 2, (b, s_, out)       # no 'fresh attention' filler
    assert writeup._lc_keep("worth ($3.6M) now") == "worth ($3.6M) now"


def test_real_live_posts_give_readable_subjects_or_the_honest_line():
    cases = [
        ("Bitcoin Cat", "BCAT", "adam3us", "it's a great meme. #bitcoin cat swallowing the world. hyperbitcoinization!",
         ["there's chatter on x about hyperbitcoinization, so i think $BCAT could run as a hyperbitcoinization play.", "most importantly, @adam3us posted about bitcoin cat swallowing the world."]),
        ("PAW AND ORDER", "PAWORDER", "Rainmaker1973", "In Thailand, a cat that repeatedly sank its teeth into police officers was officially booked as a 'known delinquent' at the station \u2014\u2026",
         ["there's chatter on x about police officers, so i think $PAWORDER could run as a police officers play."]),
        ("ixiaospeed", "\u5c0f\u901f", "thealexmorgan15", 'The comment are already starting to meme him Theyre calling him "ixiaospeed" just like when he released his new shoe.', None),
        ("tusla", "tusla", "igetsjiggy6767", "maybe it needs tweet to go Tesla just failed to merge with SpaceX causing the stock to literally GIGA NUKE One of these has to run", "no-line-3"),
        ("SATOSHI", "SATOSHI", "PolyBlotter", 'Update: Polymarket answered. a transaction from a wallet whose "Satoshi" label Arkham removes or reassigns does not count the "Satoshi\u2026', "no-line-3"),
    ]
    for name, sym, handle, text, want in cases:
        out = lines(name, sym, xev((handle, text)), t={})
        j = " ".join(out)
        assert not re.search(r"\b(which|whose|theyre|thats|calling|causing|doing|private|wallet)\b.* play\.", out[0]), out
        assert "answered." not in j and not j.endswith("does.") and "maybe" not in j and "it needs" not in j, out
        if isinstance(want, list):
            assert out == want, out
        elif want == "no-line-3":
            assert all("most importantly" not in l for l in out), out
        else:
            assert out == ["no clear story on x yet, it's just trading on momentum."], out


def test_the_coins_own_name_is_never_the_subject():
    ev = xev(("a", "Universal coin lol is going to the moon soon"), ("b", "$UNIVERSAL (Universal Coin) doubled MC 15K"))
    assert lines("Universal Coin", "UNIVERSAL", ev) == ["no clear story on x yet, it's just trading on momentum."]


def test_vamp_never_appears_and_the_format_rules_hold():
    ev = xev(("elonmusk", "We need quantum security now."))
    out = lines("Post-Quantum Cat", "PQC", ev, vm={"role": "vamp", "og": {"symbol": "Laura", "cap": 7700.0}})
    low = " ".join(out).lower()
    assert "vamp" not in low and "check the ca" not in low
    assert not re.search(r"holds if|dies if|conviction|memecoin|meme coin|why now|^thesis|^lead|early:|\bago\b", low)
    assert " ".join(out) == " ".join(out).lower().replace("$pqc", "$PQC").replace("@elonmusk", "@elonmusk")
    assert 2 <= len(out) <= 3 and len(" ".join(out)) <= 320 and "\n" not in " ".join(out)


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_") and callable(fn):
            fn(); print("ok", k)
