"""Plain-English layer: labels, the one-line story (<=120 chars, never invented), headline, ranking, short sections."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from scanner import plain


def nv(**kw):
    n = {"what": {"source": "coingecko", "description": "Cat Claudia is a cat meme coin on Solana. It has a long story that goes on.", "text": "x"},
         "confirmation": {"status": "UNCONFIRMED", "sources": [], "providers": [], "context": [], "answered": ["google_news"], "failed": {"reddit": "HTTP 403"}},
         "attention": [], "holders": {}, "arc": {}, "theme": {}}
    n.update(kw)
    return n


def test_labels_are_plain_words():
    assert [plain.CONV[k] for k in ("HIGH", "MEDIUM", "LOW", "AVOID")] == ["Strong", "Watch", "Weak", "Avoid"]
    assert plain.STAGE["BUILDING"] == "Gaining momentum" and plain.STAGE["EXTENDED"] == "Already pumped" and plain.STAGE["FADING"] == "Losing steam"
    assert plain.STAGE["EARLY"] == "Just starting" and plain.STAGE["MATURE"] == "Settled"
    assert plain.CONF_SHORT["CONFIRMED"] == "✅ Confirmed" and plain.CONF_SHORT["PARTIAL"] == "◐ Partial" and plain.CONF_SHORT["UNCONFIRMED"] == "— Unconfirmed"
    assert plain.plain_text("BUILDING stage, HIGH conviction") .startswith("Gaining momentum")


def test_story_line_is_short_real_and_honest():
    l = plain.story_line(nv(), {"chg_h1": 46.0, "age_h": 0.5})
    assert len(l) <= 120 and l.startswith("Cat Claudia is a cat meme coin on Solana") and "up 46% in the last hour" in l
    none = plain.story_line(nv(what={"source": "none"}), {"chg_h1": 2.0, "age_h": 3.0})
    assert none.startswith("No project description yet") and "launched 3.0h ago" in none or "launched" in none
    guess = plain.story_line(nv(what={"source": "inferred", "concept": {"phrase": "a Santa / Christmas character"}}), {"chg_h1": None, "age_h": 200})
    assert "guessed from the name" in guess and "trading steadily" in guess
    news = nv(confirmation={"status": "PARTIAL", "sources": [{"kind": "news", "title": "Cat Claudia memecoin jumps on Solana after a very long headline that goes on", "source": "Reuters"}]})
    ln = plain.story_line(news, {"chg_h1": 5, "age_h": 5})
    assert len(ln) <= 120 and "in the news" in ln and "Reuters" in ln


def test_headline_ranking_and_hot():
    sigs = [{"theme": "Tech / AI", "card": {"hot": True}}, {"theme": "Animal", "card": {"hot": True}}, {"theme": "Animal", "card": {"hot": False}}]
    narr = [{"narrative": "Tech / AI", "velocity": {"label": "RISING", "score_delta": 5}}, {"narrative": "Animal", "velocity": {"label": "COOLING", "score_delta": -2}}]
    assert plain.headline(sigs, narr)["text"] == "Tech / AI is heating up · 2 coins to watch"
    assert plain.headline(sigs, [])["text"] == "No theme is clearly heating up · 2 coins to watch"
    assert plain.headline([], [])["text"].startswith("Quiet market")
    assert plain.rank_score(60, "BUILDING", "MEDIUM", "CONFIRMED") > plain.rank_score(60, "BUILDING", "MEDIUM", "UNCONFIRMED") > plain.rank_score(60, "EXTENDED", "MEDIUM", "UNCONFIRMED")
    assert plain.rank_score(90, "BUILDING", "AVOID", "CONFIRMED") < 0
    assert plain.hot_now(55, "BUILDING", "MEDIUM") and not plain.hot_now(55, "EXTENDED", "MEDIUM") and not plain.hot_now(45, "EARLY", "LOW") and not plain.hot_now(70, "EARLY", "AVOID")


def test_sections_are_short_and_use_no_codes():
    t = {"metrics": {"buy_ratio_15m": 0.7, "vol_accel_15m_vs_1h": 1.5}, "enrich": {}, "flags": ["LOW_LIQ", "BOT_LIKE", "OVEREXTENDED"], "liq": 8000.0, "age_h": 0.4, "stage": "EXTENDED",
         "chg_h1": 80.0, "vol_h1": 90_000}
    p = plain.plain_view(nv(), {}, t)
    assert 1 <= len(p["story"]) <= 5 and len(p["why"]) <= 5 and len(p["risks"]) <= 5 and p["exit"]
    txt = " ".join(p["story"] + p["why"] + p["risks"] + p["exit"])
    for code in ("LOW_LIQ", "BOT_LIKE", "OVEREXTENDED", "EXTENDED", "vol_accel"):
        assert code not in txt, code
    assert "$8.0K" in txt or "under $10K" in txt                    # the liquidity risk is spelled out
    assert "Liquidity falls below $4.8K" in " ".join(p["exit"])      # 60% of $8.0K
    assert "No outside sources found yet" in p["sources_note"] and p["unavailable"] == {"reddit": "HTTP 403"}


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
