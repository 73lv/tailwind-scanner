import sys, os, json, tempfile, re
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("LOW_CAP_MAX", "50000")   # these fixtures use $20K-$60K caps; the window itself is tested in test_filter / test_mcap
from scanner import lore, alerts, subscribers as subs
from scanner.themes import classify, THEME_ORDER, ALL_THEMES, OTHER, VIRAL
from scanner.dashboard_data import overview, token_detail
from test_dashboard import seeded
from test_lore import T, NOW

HTML = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "index.html"), encoding="utf-8").read()


def rec(post_h=3.0, boosts=True, organic="high", holders=None):
    ts = NOW - timedelta(hours=post_h)
    return {"v": lore.VERSION, "ts": NOW.isoformat(), "failed": {}, "sites": [], "dex": {"boosts": 5, "url": "https://dexscreener.com/solana/x", "websites": [], "socials": []} if boosts else None,
            "jup": {"organic_label": organic, "organic": 80.0, "holder_change_1h": holders, "launchpad": "pump.fun", "audit": {}},
            "links": {"twitter": ["https://x.com/someone/status/1"], "telegram": [], "website": []},
            "tweets": [{"url": "https://x.com/someone/status/1", "author": "Someone", "handle": "someone", "text": "this video is everywhere", "ts": ts.isoformat()}]}


def test_viral_is_the_sixth_theme_and_never_comes_from_the_name():
    assert THEME_ORDER[-1] == VIRAL == "Viral" and len(THEME_ORDER) == 6 and ALL_THEMES[-1] == OTHER
    for n in ("Viral Cat", "Going Viral", "Trending Now", "Breaking News"):
        assert classify(n, "X")["theme"] != VIRAL, n


def test_viral_needs_a_fresh_catalyst_plus_trending_signals():
    a = lore.assess(T(theme=OTHER), rec(), None, NOW)
    v = a["viral"]
    assert v["is"] and len(v["signals"]) >= 2 and "fresh post" in v["reason"] and "Someone" not in v["reason"] and v["reason"].startswith("Viral moment:")
    assert a["thesis"]["why"][0].startswith("Viral moment:") and any("viral moment" in p for p in a["parts"])
    assert not lore.assess(T(), rec(boosts=False, organic="low"), None, NOW)["viral"]["is"]              # a fresh post alone is a story, not a viral moment
    assert not lore.assess(T(), rec(post_h=200), None, NOW)["viral"]["is"]                                # trending signals but no fresh catalyst
    assert not lore.assess(T(), None, None, NOW)["viral"]["is"]                                           # no evidence at all
    boost_only = rec(organic="low")
    assert lore.assess(T(), boost_only, None, NOW)["viral"]["signals"] == ["DexScreener boost (paid, so only a weak signal)"]
    news = {"sources": [{"kind": "news", "provider": "google_news", "title": "Cat video breaks the internet", "url": "https://n.example/2", "source": "BBC", "ts": (NOW - timedelta(hours=2)).isoformat(), "ago": "2h ago"}], "context": []}
    n2 = lore.assess(T(), rec(boosts=False, organic="low"), news, NOW, copycats=3)["viral"]
    assert n2["is"] and any("copycats" in s for s in n2["signals"])


def test_apply_viral_moves_unthemed_coins_easily_and_themed_coins_only_with_two_signals():
    one = {"is": True, "signals": ["CoinGecko trending"], "reason": "Viral moment: a post"}
    two = {"is": True, "signals": ["CoinGecko trending", "2 fresh headlines"], "reason": "Viral moment: a post"}
    r = {"theme": OTHER}
    assert lore.apply_viral(r, one) == 1 and r["theme"] == VIRAL and r["themes"] == [VIRAL] and r["theme_evidence"] == ["Viral moment: a post"]
    r = {"theme": "Animal"}
    assert lore.apply_viral(r, one) == 0 and r["theme"] == "Animal"
    assert lore.apply_viral(r, two) == 1 and r["theme"] == VIRAL and r["keyword_theme"] == "Animal"
    assert lore.apply_viral(r, two) == 0 and lore.apply_viral({"theme": OTHER}, {"is": False}) == 0 and lore.apply_viral({"theme": OTHER}, None) == 0


def test_dashboard_puts_a_viral_coin_in_the_viral_theme_and_lists_the_theme_everywhere():
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)
        assert overview(st, d)["signals"][0]["theme"] == "Animal"                           # keyword theme without a story
        r = rec()
        r["ts"] = datetime.now(timezone.utc).isoformat()
        r["tweets"][0]["ts"] = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
        st.lore_put("T" * 32, r)
        o = overview(st, d)
        s0 = o["signals"][0]
        assert s0["theme"] == VIRAL and s0["card"]["theme"] == VIRAL and "Viral moment" in s0["theme_evidence"][0]
        assert token_detail(st, None, "T" * 32)["lore"]["viral"]["is"]
    assert re.search(r'THEME_LIST=\[[^\]]*"Viral"', HTML)                                   # static dashboard list
    text, kb = subs.themes_view({"themes": []})                                             # Telegram /themes options
    assert any(b["text"].endswith("Viral") for row in kb["inline_keyboard"] for b in row) and len(kb["inline_keyboard"]) == 7


def test_every_contract_address_has_a_copy_button_that_copies_the_full_address():
    assert "const caShort=" in HTML and "const caFull=" in HTML and HTML.count("${CPY(ca)}") == 2                  # list rows + coin detail
    assert 'data-ca="${esc(ca)}"' in HTML and "ca=b.dataset.ca" in HTML                                          # the full CA comes from the data attribute, not the shortened text
    assert "navigator.clipboard" in HTML and "isSecureContext" in HTML and 'execCommand("copy")' in HTML          # API + legacy fallback
    assert "✓ Copied" in HTML and 'id="toast"' in HTML.replace("t.id=\"toast\"", 'id="toast"') and "min-height:30px" in HTML
    assert "copyCA(event,'" not in HTML


def test_telegram_puts_the_full_address_in_a_tap_to_copy_code_span():
    ca = "6aPXErchjfESVWejxNu4JWM4xdzCMSwooXtgZDrR4rtR"
    th = {"ca": ca, "headline": "h", "conviction": "MEDIUM", "conviction_basis": ["s"], "bull": ["b"], "bear": ["r"], "invalidate": ["Liquidity falls below $30K"],
          "theme_context": {"theme": "Viral", "primary": {}}, "profile": {}}
    v = {"token": ca, "symbol": "TERM", "name": "T", "pool": "P", "price": 1.0, "score": 55.0, "stage": "BUILDING", "liq": 50000.0, "age_h": 9.0, "flags": [], "chg": {"h1": 1.0},
         "vol": {"h1": 1.0, "h6": 2.0}, "metrics": {}, "enrich": {}, "thesis": th, "narrative": None, "lore": None, "cap_usd": 60000.0, "cap_kind": "MCap", "cap_status": "early"}
    card = alerts.make_card(v)
    for trig, extra in (("new_cross", None), ("conviction_up", {"prev": "LOW"}), ("followup_invalidated", {"reason": "x", "since": "y"}), ("followup_confirmed", {"reason": "x", "since": "y", "mins": 30})):
        m = alerts.telegram_message(card, trig, extra)
        assert f"<code>{ca}</code>" in m["text"], trig


def test_detail_shows_thesis_and_lead_and_sources_sit_in_more():
    assert "wuP(W.narrative)" not in HTML and "W.thesis" in HTML and 'asBlock("Lead"' not in HTML
    body = HTML[HTML.index("async function openD"):HTML.index("function enterBox")]
    assert body.index("writeupBlock(d)") < body.index("<summary>More</summary>") < body.index("loreSources(d)") < body.index("Warning signs")
    assert "Could not reach:" not in HTML and "Top narrative right now" in HTML


def test_thesis_has_no_age_launchpad_or_poster_and_age_sits_in_the_header():
    import re as _re
    from scanner import plain
    for age_h in (0.05, 9.0, 40.0, 1320.0):
        a = lore.assess(T(age_h=age_h), rec(), None, NOW)
        text = " ".join(a["story"] + [a["thesis"]["play"]] + a["thesis"]["why"] + a["thesis"]["next"] + a["thesis"]["kills"])
        assert not _re.search(r"-old|min old|\bold\b|only \d+", text), text                               # no age phrases anywhere in the thesis
        assert "pump.fun" not in a["story"][0] and "Who's driving" not in text and "wrote the post" not in text and "Someone" not in text
        assert a["drivers"] is None and not any("holders up" in x for x in a["story"])
        assert any(s["kind"] == "post" and "Someone" in s["label"] for s in a["sources"])                    # the cited post stays in the sources
    assert [plain.age_badge(x) for x in (0.05, 0.5, 1.2, 38.0, 55 * 24, None)] == ["⏱ 3m", "⏱ 30m", "⏱ 1h", "⏱ 38h", "⏱ 55d", ""]
    m = _re.search(r"const ageB=", HTML)
    assert m and HTML.count("${ageB(s.age_h)}") == 1 and HTML.count("${ageB(d.age_h)}") == 1                 # coin row and detail header
    assert HTML.index("ageB(d.age_h)") < HTML.index("writeupBlock(d)}") and "${age(d.age_h)} old" not in HTML


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
