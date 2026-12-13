import sys, os, tempfile
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import lore
from scanner.themes import classify, evidence_theme, OTHER
from scanner.dashboard_data import overview, token_detail
from test_dashboard import seeded
from test_lore import T, NOW

QI_POST = "Very important to upgrade your cryptography. Older protocols are no longer secure."


def rec(text=QI_POST, author="Elon Musk", news=None, desc=None):
    ts = NOW - timedelta(hours=2)
    r = {"v": lore.VERSION, "ts": NOW.isoformat(), "failed": {}, "sites": [], "dex": None,
         "jup": {"organic_label": "high", "organic": 80.0, "launchpad": "stonkfun", "audit": {}},
         "links": {"twitter": ["https://x.com/elonmusk/status/1"], "telegram": [], "website": []},
         "tweets": [{"url": "https://x.com/elonmusk/status/1", "author": author, "handle": "elonmusk", "text": text, "ts": ts.isoformat()}] if text else []}
    if desc:
        r["profile"] = desc
    return r


def qi(**kw):
    return T(symbol="QI", name="Quantum Inu", theme="Animal", age_h=1.5, **kw)


def test_the_inu_suffix_gives_animal_by_name_but_the_cited_post_decides():
    assert classify("Quantum Inu", "QI")["theme"] == "Animal"                                      # the weak name guess
    a = lore.assess(qi(), rec(), None, NOW)
    et = a["evidence_theme"]
    assert et and et["theme"] == "Tech / AI" and "cryptography" in et["hits"] and "post it cites" in et["where"]
    story = " ".join(a["story"])
    assert "chatter on x" not in story and "so i think" not in story and "meme coin" not in story and "Its X post says" not in story
    assert "Shiba" not in story and "dog" not in story.lower()                                      # no 'nod to a Shiba Inu / dog-meme' line
    r = {"theme": "Animal", "themes": ["Animal"]}
    assert lore.apply_evidence_theme(r, et) == 1
    assert r["theme"] == "Tech / AI" and r["keyword_theme"] == "Animal" and r["theme_evidence"][0].startswith("story evidence:")
    assert lore.apply_evidence_theme(r, et) == 0 and lore.apply_evidence_theme({"theme": "Animal"}, None) == 0


def test_name_stays_the_fallback_when_there_is_no_evidence_or_it_is_ambiguous():
    a = lore.assess(qi(), None, None, NOW)
    assert a["evidence_theme"] is None and "a guess from the name" in (a.get("what") or "") and a["story"][0] == "researching\u2026"        # nothing researched yet
    assert lore.assess(qi(), rec(text="gm everyone"), None, NOW)["story"][0].startswith("no clear story on x yet")        # researched, no real post
    assert lore.assess(qi(), rec(text="gm everyone"), None, NOW)["evidence_theme"] is None          # post names no topic
    assert evidence_theme([("post", "AI agents and gold and stocks")])["theme"] == "Tech / AI"                    # Tech 2 vs Finance 1 -> Tech
    assert evidence_theme([("post", "AI and gold")]) is None                                         # tie -> no call
    assert evidence_theme([("post", "ai agent")])["theme"] == "Tech / AI"


def test_crypto_slang_and_the_coins_own_name_are_not_evidence():
    for slang in ("bullish whale dev just bought the code, data says layer up", "this is a bull run, ape in"):
        assert evidence_theme([("post", slang)]) is None, slang
    news = {"sources": [{"kind": "news", "provider": "google_news", "title": "Quantum Inu surges 300%", "url": "https://n.example/1", "source": "Wire", "ts": (NOW - timedelta(hours=1)).isoformat(), "ago": "1h ago"}], "context": []}
    a = lore.assess(qi(), rec(text=None), news, NOW)
    assert a["evidence_theme"] is None                                                               # 'Quantum' / 'Inu' came from the coin's own name
    a = lore.assess(qi(), rec(text="the dog is out. shiba inu army"), None, NOW)
    assert a["evidence_theme"]["theme"] == "Animal"


def test_a_token_page_description_needs_two_words_to_move_a_theme():
    def ev(desc):
        return lore.assess(T(name="Santa Claudia", symbol="SC", theme=OTHER, enrich={"description": desc}), rec(text=None), None, NOW)["evidence_theme"]
    assert ev("an ai santa") is None                                                                  # one word on a token page is too weak
    assert ev("an ai agent santa")["theme"] == "Tech / AI"


def test_dashboard_overview_and_detail_re_theme_a_coin_from_its_post():
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)
        assert overview(st, d)["signals"][0]["theme"] == "Animal"
        r = rec(text="This new AI agent model beats everything")
        r["ts"] = datetime.now(timezone.utc).isoformat()
        r["tweets"][0]["ts"] = (datetime.now(timezone.utc) - timedelta(hours=40)).isoformat()      # stale: so it is a theme call, not a Viral one
        st.lore_put("T" * 32, r)
        s0 = overview(st, d)["signals"][0]
        assert s0["theme"] == "Tech / AI" and s0["card"]["theme"] == "Tech / AI" and s0["theme_evidence"][0].startswith("story evidence:")
        det = token_detail(st, None, "T" * 32)
        assert det["card"]["theme"] == "Tech / AI" and "chatter on x" not in det["lore"]["writeup"]["thesis"] and "so i think" not in det["lore"]["writeup"]["thesis"]


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
