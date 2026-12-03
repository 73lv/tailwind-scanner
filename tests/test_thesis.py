import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner.thesis import build_thesis, thesis_text, conviction, thesis_view
from scanner.enrich import summarise, profile
from scanner.scoring import score_pool
from test_scoring import pool

E3 = {"_v": 3, "description": "Claudia is a viral AI star.", "websites": ["https://x.example"], "twitter": "claudia", "telegram": None,
      "mint_authority": "no", "freeze_authority": "no", "top10_pct_ex_lp": 18.0, "gt_score": 72.0}


def tok(**kw):
    t = {"token": "TOK1", "symbol": "CLAU", "name": "Claudia", "score": 66.0, "stage": "EARLY", "age_h": 2.0, "liq": 80_000, "vol_h1": 900_000,
         "chg_h1": 40.0, "flags": [], "metrics": {"vol_accel_15m_vs_1h": 2.0, "buy_ratio_15m": 0.64}, "enrich": dict(E3),
         "theme": "Tech / AI", "theme_evidence": ["name word “ai”", "CoinGecko category Ai"], "cg_categories": ["Ai", "Inu"], "velocity": {"new": False, "score_delta": 6.0},
         "confirmation": {"status": "CONFIRMED", "count": 2}}
    t.update(kw)
    return t


def narr():
    return [{"narrative": "Animal", "score": 70, "members": 4, "vol_h1": 2e6, "vol_accel": 1.5, "early_share": .5, "tokens": [], "velocity": None},
            {"narrative": "Tech / AI", "score": 61.0, "members": 3, "vol_h1": 1.2e6, "vol_accel": 1.8, "early_share": .67,
             "tokens": [{"token": "TOK1", "symbol": "CLAU", "score": 66.0, "stage": "EARLY"}, {"token": "TOK2", "symbol": "GROKIA", "score": 47.0, "stage": "BUILDING"}],
             "velocity": {"new": False, "label": "RISING", "score_delta": 9.0, "vol_pct": 120.0}},
            {"narrative": "Finance / DeFi", "score": 40, "members": 2, "vol_h1": 1e5, "vol_accel": 1.0, "early_share": 0, "tokens": [], "velocity": None},
            {"narrative": "Other / Unthemed", "unthemed": True, "score": 99, "members": 20, "vol_h1": 9e6, "vol_accel": 1.0, "early_share": 0, "tokens": [], "velocity": None}]


def test_narrative_context_and_siblings():
    th = build_thesis(tok(), narr())
    p = th["theme_context"]["primary"]
    assert p["name"] == "Tech / AI" and p["rank"] == 2 and p["of"] == 3 and p["label"] == "RISING"   # Unthemed (score 99) is not ranked
    assert [s["symbol"] for s in th["theme_context"]["siblings"]] == ["GROKIA"]
    assert "ranked #2 of 3 themes" in th["theme_context"]["text"] and "rising (+9 pts, volume +120%" in th["theme_context"]["text"]
    assert "matched by name word “ai”, CoinGecko category Ai" in th["theme_context"]["text"]
    assert th["profile"]["categories"] == ["Ai", "Inu"]                                              # raw CoinGecko categories stay a detail


def test_bull_bear_confirm_invalidate_use_real_numbers():
    th = build_thesis(tok(), narr())
    bull = " ".join(th["bull"])
    for frag in ("Tech / AI is #2 of 3", "2.0x the 1-hour", "64% of the last 15 minutes", "only 18%", "$80.0K", "+6 points", "72/100", "Mint and freeze authority are both disabled"):
        assert frag in bull, frag
    assert any("Stage is EARLY" in b for b in th["bull"])
    assert "$64.0K" in " ".join(th["confirm"]) and "$48.0K" in " ".join(th["invalidate"])           # 80% / 60% of $80K
    assert any("COOLING" in x for x in th["invalidate"]) and any("below 40" in x for x in th["invalidate"])
    assert th["conviction"] == "HIGH"
    assert th["headline"].startswith("HIGH · EARLY · Tech / AI #2/3 RISING · 2.0x vol pace, 64% buys")
    assert "Not financial advice" in th["disclaimer"]
    assert th["ca"] == "TOK1" and "CA (token mint): TOK1" in thesis_text(th)


def test_risks_flags_and_conviction_rules():
    flags = ["MINT_AUTH", "THIN_LIQ", "HOLDER_CONC"]
    th = build_thesis(tok(flags=flags, enrich={**E3, "mint_authority": "yes", "top10_pct_ex_lp": 55.0}), narr())
    bear = " ".join(th["bear"])
    assert "MINT_AUTH: mint authority is still enabled" in bear and "HOLDER_CONC" in bear and "THIN_LIQ" in bear
    assert th["conviction"] == "MEDIUM" and "-1 for MINT_AUTH, HOLDER_CONC" in th["conviction_basis"][1]     # 66 = HIGH, one downgrade for severe flags
    three = conviction(tok(flags=["MINT_AUTH", "HOLDER_CONC", "LOW_LIQ"]))
    assert three[0] == "LOW" and "3+ severe flags" in " ".join(three[1])                                      # HIGH -2
    assert conviction(tok(flags=["HONEYPOT"]))[0] == "AVOID" and conviction(tok(flags=["DUMPING"]))[0] == "AVOID"
    assert conviction(tok(stage="FADING"))[0] == "AVOID"
    assert conviction(tok(stage="EXTENDED"))[0] == "MEDIUM"                                                  # HIGH -1
    assert conviction(tok(score=50))[0] == "MEDIUM" and conviction(tok(score=30))[0] == "LOW"
    lab, basis = conviction(tok(enrich={**E3, "top10_pct_ex_lp": None}))
    assert lab == "MEDIUM" and "capped at MEDIUM" in " ".join(basis)                                        # unknown holders cap HIGH


def test_missing_data_is_said_to_be_missing():
    e = {"_v": 3, "description": None, "websites": [], "twitter": None, "telegram": None, "mint_authority": "no", "freeze_authority": "no"}
    th = build_thesis(tok(enrich=e, metrics={"vol_accel_15m_vs_1h": 1.0, "buy_ratio_15m": 0.5}), narr())
    assert set(th["profile"]["missing"]) >= {"description", "website", "socials"} and th["profile"]["description"] is None
    assert any("No website or social links" in b for b in th["bear"])
    assert any("Holder concentration is unknown" in b for b in th["bear"])
    assert "no description in CoinGecko token info" in thesis_text(th)
    old = build_thesis(tok(enrich={"_v": 2, "gt_score": 50.0, "top10_pct_ex_lp": 20.0}), narr())               # pre-profile cache
    assert any("stored before profile" in m for m in old["profile"]["missing"]) and not any("No website" in b for b in old["bear"])
    off = build_thesis(tok(enrich={}), None)                                       # theme known but no narratives passed
    assert off["theme_context"]["primary"] is None and "not on the board" in off["theme_context"]["text"]
    none = build_thesis(tok(enrich={}, theme="Other / Unthemed", theme_evidence=[]), None)
    assert none["theme_context"]["primary"] is None and "Unthemed" in none["theme_context"]["text"]
    assert any("No CoinGecko token info" in b for b in none["bear"]) and not any("Narrative heat" in b for b in none["bull"])
    assert not any("pace" in c for c in build_thesis(tok(age_h=0.1), narr())["confirm"])                     # no pace ratio for a <15 min pool


def test_cooling_alone_and_unthemed():
    n = narr(); n[1]["velocity"] = {"new": False, "label": "COOLING", "score_delta": -8.0, "vol_pct": -40.0}
    th = build_thesis(tok(), n)
    assert any("is cooling" in b for b in th["bear"]) and not any("Narrative heat" in b for b in th["bull"])
    assert any("stops cooling" in c for c in th["confirm"]) and any("keeps cooling" in c for c in th["invalidate"])
    alone = [{"narrative": "Holiday / Seasonal", "score": 60, "members": 1, "vol_h1": 1e6, "vol_accel": 1, "early_share": 1, "velocity": {"new": True},
              "tokens": [{"token": "TOK1", "symbol": "CLAU", "score": 66, "stage": "EARLY"}]}]
    th = build_thesis(tok(theme="Holiday / Seasonal", theme_evidence=["name word “santa”"]), alone)
    assert any("No sibling tokens" in b for b in th["bear"]) and th["theme_context"]["primary"]["label"] == "NEW"
    assert "only token in this theme" in th["theme_context"]["text"]
    un = build_thesis(tok(theme="Other / Unthemed", theme_evidence=[]), narr())
    assert un["theme_context"]["primary"] is None and "Other / Unthemed" in un["headline"]
    assert any("No narrative tailwind" in b for b in un["bear"])
    cl = build_thesis({k: v for k, v in tok().items() if k not in ("theme", "theme_evidence")} | {"name": "Grok AI", "symbol": "GAI"}, narr())
    assert cl["theme_context"]["theme"] == "Tech / AI"                                                   # classified on the fly when not provided


def test_profile_extraction_sanitises_untrusted_fields():
    a = {"description": "  hi \n there " + "x" * 600, "websites": ["javascript:alert(1)", "https://ok.example", "http://b.example", "https://c.example"],
         "twitter_handle": "SG8860/status/2128299364267565276", "telegram_handle": "good_handle", "discord_url": "javascript:x"}
    p = profile(a)
    assert p["websites"] == ["https://ok.example", "http://b.example"] and p["twitter"] is None and p["twitter_malformed"] is True
    assert p["telegram"] == "good_handle" and p["discord_url"] is None and len(p["description"]) <= 400 and p["description"].startswith("hi there")
    s = summarise({"data": {"attributes": {"description": "d", "websites": ["https://w.example"], "twitter_handle": "abc", "gt_score": 70,
                                          "mint_authority": "no", "freeze_authority": "no", "developer_holding_percentage": "0.0"}}}, None)
    assert s["_v"] == 3 and s["description"] == "d" and s["twitter"] == "abc" and s["has_socials"]


def test_json_serialisable_and_row_adapter():
    r = pool(symbol="DOGX"); r["sig"] = score_pool(r); r["token"] = r.get("token", "T"); r.setdefault("name", "Dogx")
    th = build_thesis(thesis_view(r), None)
    json.dumps(th)
    assert th["symbol"] == "DOGX" and th["conviction"] in ("HIGH", "MEDIUM", "LOW", "AVOID")


def test_unconfirmed_coin_cannot_be_high():
    base = tok()
    assert conviction(base)[0] == "HIGH" and any("confirmed by 2 sources" in b for b in conviction(base)[1])
    for st in ("UNCONFIRMED", "UNKNOWN"):
        lvl, basis = conviction(tok(confirmation={"status": st, "count": 0}))
        assert lvl == "MEDIUM" and any("no off-chain confirmation" in b for b in basis), st
    assert conviction(tok(confirmation=None))[0] == "MEDIUM"                       # never checked -> cannot be HIGH either
    assert conviction(tok(confirmation={"status": "PARTIAL", "count": 1}))[0] == "HIGH"


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)

