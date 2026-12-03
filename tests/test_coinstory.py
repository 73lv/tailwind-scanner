import sys, os
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner.coinstory import build_story, concept_of, holder_growth, story_text, _first_sentence

NOW = datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc)
MINT = "HeBESjd1W9feRBFLGCRyQ1BreRP3G4jRgY5JCtpZ4r93"
DESC = "Claudia is a viral AI star. This season she trades the algorithm for the North Pole."


def snaps():
    out = []
    for i, (mins, price, liq, holders, stage, score) in enumerate([(90, 6e-5, 100_000, 700, "EARLY", 40), (60, 8e-5, 120_000, 900, "BUILDING", 55), (30, 1e-4, 150_000, 1100, "BUILDING", 60)]):
        out.append({"scan": 10 + i, "ts": (NOW - timedelta(minutes=mins)).isoformat(), "price": price, "liq": liq, "holders": holders, "stage": stage, "score": score, "fdv": liq * 0.6})
    return out


def tok(**kw):
    t = {"token": MINT, "symbol": "S-CLAUDIA", "name": "Santa Claudia", "score": 65.0, "stage": "BUILDING", "age_h": 1.5, "liq": 190_000, "vol_h1": 4_600_000,
         "chg_h1": 45.0, "price": 1.4e-4, "fdv": 130_000, "flags": [], "metrics": {"vol_accel_15m_vs_1h": 1.2, "buy_ratio_15m": 0.68}, "scan_id": 13,
         "enrich": {"_v": 3, "description": DESC, "websites": ["https://santaclaudia.site"], "twitter": "s_claudia", "telegram": "s_claudia", "holder_count": 1418},
         "theme": "Holiday / Seasonal", "theme_evidence": ["name word “santa”"], "sources": ["trending_5m"], "n_pools": 2,
         "confirmation": {"status": "CONFIRMED", "count": 2, "providers": ["google_news", "dexscreener"], "onchain": {"trending": ["5m"], "new_pool": False, "categories": []},
                          "sources": [{"provider": "google_news", "label": "Google News", "kind": "news", "title": "Santa Claudia memecoin jumps on Solana", "url": "https://n.example/a",
                                       "ts": "2026-12-03T02:00:00+00:00", "source": "Reuters", "ago": "2h ago", "paid": False},
                                      {"provider": "dexscreener", "label": "DexScreener", "kind": "profile", "title": "DexScreener profile on file (twitter)", "url": "https://dexscreener.com/x",
                                       "ts": NOW.isoformat(), "source": "DexScreener", "ago": "just now", "paid": False}], "context": [], "failed": {"reddit": "HTTP 403"}, "skipped": {}, "answered": ["google_news", "dexscreener"]}}
    t.update(kw)
    return t


def test_story_is_about_the_coin_and_cites_sources():
    n = build_story(tok(), snaps(), [{"token": "OTHERMINT" + "z" * 20, "symbol": "S-CLAUDIA", "liq": 90_000}], {"name": "Holiday / Seasonal", "rank": 2, "of": 7, "label": "COOLING"}, NOW)
    assert n["ca"] == MINT and n["confirmation"]["status"] == "CONFIRMED"
    p = n["paragraph"]
    assert p.startswith("Santa Claudia (S-CLAUDIA): Claudia is a viral AI star. This season") and "Riding news: “Santa Claudia memecoin jumps on Solana” (Reuters, 2h ago)" in p
    assert "Holiday" not in p and "rank" not in p.lower()                                           # the theme is NOT the story
    assert n["theme"] == {"theme": "Holiday / Seasonal", "rank": 2, "of": 7, "label": "COOLING"} and n["theme_line"] == "Theme: Holiday / Seasonal (#2 of 7, COOLING)"
    assert n["what"]["source"] == "coingecko" and "per CoinGecko" in n["what"]["text"]
    assert n["what"]["concept"]["inferred"] and "inferred from the name only" in n["what"]["concept"]["note"] and n["inferred"]
    why = " | ".join(w["text"] for w in n["why_now"])
    for frag in ("Launched 1.5 hours ago", "Price +45% in the last hour on $4.6M", "68% of trades", "Holders grew by 718 since first seen (700 → 1,418)",
                 "Liquidity went from $100.0K to $190.0K (+90%)", "onchain trending pools list (5m", "Riding news"):
        assert frag in why, frag
    assert "Riding a hot theme" not in why                                                          # theme is COOLING: not a catalyst
    att = " | ".join(a["text"] for a in n["attention"])
    assert "website, x, telegram (missing: discord)" in att and "2 pools" in att
    assert any(a["kind"] == "copycats" and a["risk"] and "mint …zzzz" in a["text"] and "verify the mint" in a["text"] for a in n["attention"])
    a = n["arc"]
    assert a["first_seen"]["scan"] == 10 and a["stages"] == ["EARLY", "BUILDING"] and a["peak_score"] == 65.0 and round(a["price_change_pct"]) == 133
    assert a["text"].startswith("First seen by Tailwind at scan #10") and "stages EARLY → BUILDING" in a["text"] and "seen in 4 scans" in a["text"]
    assert n["holders"]["delta_first"] == 718 and n["hook"].startswith("Claudia is a viral AI star.") and "news: “Santa Claudia memecoin" in n["hook"] and "Reuters" in n["hook"]
    assert n["short"][0].startswith("Santa Claudia (S-CLAUDIA): Claudia") and "Not financial advice" in n["disclaimer"]
    txt = story_text(n)
    assert "NARRATIVE · Santa Claudia" in txt and "https://n.example/a" in txt and "[RISK]" in txt


def test_no_description_says_so_and_labels_inference_never_invents():
    t = tok(enrich={"_v": 3, "websites": [], "holder_count": None}, confirmation={"status": "UNCONFIRMED", "count": 0, "providers": [], "sources": [], "context": [], "onchain": {}})
    n = build_story(t, [], None, None, NOW)
    assert n["what"]["text"].startswith("No project description on CoinGecko.") and n["what"]["source"] == "inferred" and n["what"]["inferred"]
    assert "Santa Claus / a Christmas character (inferred from the name only" in n["what"]["text"]
    assert "No news or social mentions were found" in n["paragraph"] and "on-chain only (UNCONFIRMED)" in n["paragraph"]
    assert n["arc"]["first_seen"] is None and "First time on the board" in n["arc"]["text"]
    assert any(a["risk"] and "No website or socials" in a["text"] for a in n["attention"]) and "holder count" in n["missing"]
    assert not any(w["kind"] in ("news", "holders") for w in n["why_now"])
    # a name that is not clearly literal gets NO inferred concept
    n2 = build_story(tok(name="Zorblax", symbol="ZRX", theme_evidence=[], enrich={"_v": 3}, confirmation=None), [], None, None, NOW)
    assert n2["what"]["concept"] is None and n2["what"]["source"] == "none" and not n2["inferred"]
    assert "has not been checked yet" in n2["paragraph"] and n2["confirmation"]["status"] == "UNKNOWN"
    assert n2["hook"].startswith("No project description on CoinGecko")


def test_ticker_initials_concepts_and_holder_growth():
    n = build_story(tok(name="Chinese Inu", symbol="CI", enrich={"_v": 3, "holder_count": 100}, confirmation=None), [], None, None, NOW)
    assert n["what"]["ticker_note"] == "The ticker CI matches the initials of “Chinese Inu” (inferred from the name)."
    assert concept_of("Official Trump", "TRUMP")["news"] is True and concept_of("Warren/Trump69", "WT69")["word"] == "trump"
    assert concept_of("Zorblax", "ZRX") is None and concept_of("Catecoin", "CATE") is None or concept_of("Catecoin", "CATE")["word"] == "cat"
    hg = holder_growth(snaps(), 1418, NOW)
    assert hg["first"] == 700 and hg["delta_first"] == 718 and hg["span_min"] == 90 and hg["delta_recent"] == 318 and hg["recent_min"] == 30
    assert holder_growth(snaps(), None, NOW) is None
    assert _first_sentence("Short one. Second sentence here that is fine.", 200) == "Short one. Second sentence here that is fine."


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
