import sys, os, tempfile
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from scanner.enrich import summarise, risk_from, apply, GENERIC_CATEGORIES
from scanner.store import Store
from scanner.categories import discovery_ids
from scanner.client import CoinGeckoOnchain
from test_scoring import pool
from scanner.scoring import score_pool


def info(**kw):
    a = {"gt_score": 70, "mint_authority": "no", "freeze_authority": "no", "is_honeypot": "unknown",
         "developer_holding_percentage": "0.0", "categories": ["Pump Fun", "Dog"], "gt_category_ids": ["pump-fun", "dog"],
         "holders": {"count": 900, "distribution_percentage": {"top_10": "20.5"}}, "websites": ["x.com"]}
    a.update(kw)
    return {"data": {"attributes": a}}


def holders(pcts, label_first=True):
    hs = [{"rank": i + 1, "label": "LP" if (i == 0 and label_first) else None, "percentage": str(p)} for i, p in enumerate(pcts)]
    return {"data": {"attributes": {"holders": hs}}}


def test_summarise_excludes_lp_and_handles_list_payloads():
    e = summarise(info(), holders([30, 5, 4, 3, 2, 2, 1, 1, 1, 1, 1]))
    assert e["top10_pct_ex_lp"] == 21.0 and e["top1_pct_ex_lp"] == 5.0
    assert summarise({"data": []}, {"data": []}) == {}                      # unknown token: no crash
    assert summarise(info(), holders([]))["_partial"] is True               # no holder data yet -> partial, not 0%


def test_null_percentages_are_unknown_not_zero():
    hs = {"data": {"attributes": {"holders": [{"rank": 1, "label": "LP", "percentage": None},
                                              {"rank": 2, "label": None, "percentage": None}]}}}
    e = summarise(info(), hs)
    assert "top10_pct_ex_lp" not in e and e["holders_pct_unknown"] is True
    assert risk_from(e)[0] == []


def test_risk_flags():
    flags, pen = risk_from({"is_honeypot": "yes", "mint_authority": "yes", "top10_pct_ex_lp": 55, "top1_pct_ex_lp": 15,
                            "dev_holding_pct": 12, "gt_score": 20})
    for f in ("HONEYPOT", "MINT_AUTH", "HOLDER_CONC", "WHALE>10%", "DEV_HOLD>10%", "LOW_GT_SCORE"):
        assert f in flags
    assert risk_from({"top10_pct_ex_lp": None})[0] == []                    # unknown holders never penalised


def test_apply_lowers_score_and_adds_categories():
    r = pool(); r["sig"] = score_pool(r); before = r["sig"]["score"]
    apply(r, {**summarise(info(), holders([5, 30, 10, 5])), })
    assert "HOLDER_CONC" in r["sig"]["flags"] and r["sig"]["score"] < before
    assert r["cg_categories"] == ["Dog"] and "pump-fun" in GENERIC_CATEGORIES


def test_discovery_skips_generic_and_negative():
    cats = [{"id": "pump-fun", "vol_chg_h1": 900, "vol_chg_h6": 5}, {"id": "ape", "vol_chg_h1": -5, "vol_chg_h6": 5},
            {"id": "pepe", "vol_chg_h1": 50, "vol_chg_h6": 10}, {"id": "dog", "vol_chg_h1": 20, "vol_chg_h6": 1}]
    assert discovery_ids(cats, 3) == ["pepe", "dog"]


def test_store_velocity_and_cache():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        now = datetime.now(timezone.utc)
        r = pool(token="tok", symbol="A", name="A", pool="pp", price_usd=1.0); r["sig"] = score_pool(r)
        n_old = {"narrative": "Dogs", "score": 40.0, "members": 2, "vol_h1": 1e5, "vol_accel": 1.0, "early_share": .5, "top": []}
        st.save_scan(now - timedelta(minutes=31), "t", [r], [n_old], [], 5)
        n_new = {**n_old, "score": 52.0, "members": 3, "vol_h1": 3e5}
        n_fresh = {**n_old, "narrative": "Cats", "score": 30.0}
        v = st.narrative_velocity(now, [n_new, n_fresh], lookback_min=30)
        assert v["ref_scan"] and n_new["velocity"]["label"] == "RISING" and n_new["velocity"]["score_delta"] == 12.0
        assert n_new["velocity"]["vol_pct"] == 200.0 and n_fresh["velocity"]["label"] == "NEW"
        r2 = {**r, "sig": {**r["sig"], "score": r["sig"]["score"] + 7}}
        st.token_velocity(now, [r2], 30)
        assert r2["velocity"]["score_delta"] == 7.0
        # no history -> velocity None, never fabricated
        n_x = dict(n_old); st2 = Store(os.path.join(d, "empty.db")); st2.narrative_velocity(now, [n_x], 30)
        assert n_x["velocity"] is None
        st.cache_put("tok", {"a": 1, "_v": 3}); assert st.cache_get("tok", 60) == {"a": 1, "_v": 3}
        st.cache_put("old", {"a": 1}); assert st.cache_get("old", 60) is None            # pre-v2 cache entries are ignored
        st.cache_put("p", {"_partial": True, "_v": 3}); st.db.execute("UPDATE token_cache SET fetched=fetched-700 WHERE token='p'")
        assert st.cache_get("p", 60) is None                                  # partial entries expire after 10 min
        assert st.stats()["scans"] == 1


def test_client_never_exposes_key_and_picks_pro_host():
    c = CoinGeckoOnchain(api_key="SECRET-TEST-KEY", plan="pro")
    assert c.base.startswith("https://pro-api.coingecko.com") and c.mode == "coingecko-pro"
    assert "SECRET-TEST-KEY" not in c.base and "SECRET-TEST-KEY" not in repr(c.sources_used)
    d = CoinGeckoOnchain(api_key="SECRET-TEST-KEY", plan="demo")
    assert d.base.startswith("https://api.coingecko.com") and "x-cg-demo-api-key" in d.headers


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
