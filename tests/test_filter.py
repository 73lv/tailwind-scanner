"""Junk filter and default ranking: flags, reasons, list payload, alerts."""
import sys, os, json, tempfile, threading, urllib.request, urllib.error
from datetime import datetime, timezone
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import filter as filt
from scanner.filter import (
    REASON_BUNDLED, REASON_INSIDERS, REASON_MINT, REASON_FREEZE,
    REASON_TOP10, REASON_NO_STORY, REASON_LOW_LIQ, REASON_CAP_LOW, REASON_CAP_HIGH,
)
from scanner.store import Store
from scanner.scoring import score_pool
from scanner.dashboard_data import overview, token_detail
from scanner import alerts
from test_scoring import pool
from test_dashboard import seeded
from test_alerts import mkrow, scan


def test_missing_data_is_not_junk():
    c = filt.classify({"liq": None, "narr_strength": None, "enrich": {}})
    assert c == {"junk": False, "junk_reasons": []}
    # RugCheck unavailable: no rug, unknown authorities, no holder split
    c = filt.classify({"liq": 50_000, "narr_strength": "THIN", "enrich": {"mint_authority": "unknown"}})
    assert c["junk"] is False and c["junk_reasons"] == []
    assert filt.classify({"liq": 50_000, "narr_strength": "STRONG"}, rug=None)["junk"] is False


def test_each_junk_rule_and_combined_reasons():
    assert REASON_LOW_LIQ in filt.classify({"liq": 2_999, "narr_strength": "STRONG"})["junk_reasons"]
    assert REASON_LOW_LIQ not in filt.classify({"liq": 3_000, "narr_strength": "STRONG"})["junk_reasons"]
    assert filt.classify({"liq": None, "narr_strength": "STRONG"})["junk"] is False  # missing liquidity is not junk
    assert REASON_NO_STORY in filt.classify({"liq": 50_000, "narr_strength": "NONE"})["junk_reasons"]
    assert REASON_NO_STORY not in filt.classify({"liq": 50_000, "narr_strength": "NONE", "sources": ["fast"]})["junk_reasons"]
    assert REASON_NO_STORY not in filt.classify({"liq": 50_000, "narr_strength": "NONE", "sources": ["x_search"]})["junk_reasons"]
    assert filt.classify({"liq": 50_000, "narr_strength": "NONE", "sources": ["fast"]})["junk"] is False
    assert filt.classify({"liq": 50_000, "narr_strength": "THIN"})["junk"] is False

    bundled = filt.classify({"liq": 50_000, "narr_strength": "STRONG"}, rug={"risks": ["Token is bundled"], "insiders": 0, "mint_revoked": True, "freeze_revoked": True})
    assert bundled["junk"] and REASON_BUNDLED in bundled["junk_reasons"] and REASON_INSIDERS not in bundled["junk_reasons"]

    ins = filt.classify({"liq": 50_000, "narr_strength": "STRONG"}, rug={"risks": [], "insiders": 20, "mint_revoked": True, "freeze_revoked": True})
    assert REASON_INSIDERS in ins["junk_reasons"]
    assert REASON_INSIDERS not in filt.classify({"liq": 50_000, "narr_strength": "STRONG"}, rug={"insiders": 19, "mint_revoked": True, "freeze_revoked": True})["junk_reasons"]

    mint = filt.classify({"liq": 50_000, "narr_strength": "STRONG"}, rug={"mint_revoked": False, "freeze_revoked": True})
    assert REASON_MINT in mint["junk_reasons"] and REASON_FREEZE not in mint["junk_reasons"]
    frz = filt.classify({"liq": 50_000, "narr_strength": "STRONG", "enrich": {"mint_authority": "no", "freeze_authority": "yes"}})
    assert REASON_FREEZE in frz["junk_reasons"] and REASON_MINT not in frz["junk_reasons"]

    # RugCheck says revoked: that wins over a conflicting enrich 'yes'
    ok = filt.classify({"liq": 50_000, "narr_strength": "STRONG", "enrich": {"mint_authority": "yes", "freeze_authority": "yes"}},
                       rug={"mint_revoked": True, "freeze_revoked": True})
    assert ok["junk"] is False

    t10 = filt.classify({"liq": 50_000, "narr_strength": "STRONG", "enrich": {"top10_pct_ex_lp": 50.01}})
    assert REASON_TOP10 in t10["junk_reasons"]
    assert REASON_TOP10 not in filt.classify({"liq": 50_000, "narr_strength": "STRONG", "enrich": {"top10_pct_ex_lp": 50.0}})["junk_reasons"]
    # incl-LP used only when ex-LP is missing
    assert REASON_TOP10 in filt.classify({"liq": 50_000, "narr_strength": "STRONG", "enrich": {"top10_pct_incl_lp": 60}})["junk_reasons"]

    many = filt.classify({"liq": 500, "narr_strength": "NONE", "enrich": {"top10_pct_ex_lp": 80, "mint_authority": "yes"}},
                         rug={"risks": ["Bundled supply"], "insiders": 56, "mint_revoked": False, "freeze_revoked": False})
    for r in (REASON_LOW_LIQ, REASON_BUNDLED, REASON_INSIDERS, REASON_MINT, REASON_FREEZE, REASON_TOP10, REASON_NO_STORY):
        assert r in many["junk_reasons"], r


def test_stamp_copies_flags_onto_the_card():
    s = {"liq": 1_000, "narr_strength": "NONE", "card": {"rank": 10, "line": "x"}}
    out = filt.stamp(s)
    assert s["junk"] is True and s["hidden"] is True and REASON_NO_STORY in s["junk_reasons"]
    assert s["card"]["junk"] is True and s["card"]["hidden"] is True and s["card"]["junk_reasons"] == s["junk_reasons"]
    assert s["card"]["rank"] == 10                      # other card fields are left alone
    assert out["junk"] is True


def test_default_sort_is_story_then_volume():
    rows = [
        {"symbol": "THIN_HI", "narr_strength": "THIN", "vol_h1": 90_000, "liq": 50_000},
        {"symbol": "STR_LO", "narr_strength": "STRONG", "vol_h1": 1_000, "liq": 50_000},
        {"symbol": "STR_HI", "narr_strength": "STRONG", "vol": {"h1": 8_000}, "liq": 50_000},
        {"symbol": "EMER", "narr_strength": "EMERGING", "vol_h1": 50_000, "liq": 50_000},
        {"symbol": "NONE", "narr_strength": "NONE", "vol_h1": 999_000, "liq": 50_000},
    ]
    shown, counts = filt.select(rows, show_all=True)
    assert [s["symbol"] for s in shown] == ["STR_HI", "STR_LO", "EMER", "THIN_HI", "NONE"]
    assert counts["junk"] == 1 and counts["clean"] == 4 and counts["hidden"] == 1 and counts["shown"] == 5
    clean, c2 = filt.select(rows, show_all=False, top=10)
    assert [s["symbol"] for s in clean] == ["STR_HI", "STR_LO", "EMER", "THIN_HI"]
    assert c2["hidden"] == 1 and c2["excluded_n"] == 0 and c2["shown"] == 4 and "NONE" not in [s["symbol"] for s in clean]


def test_overview_flags_junk_on_signal_and_card_and_show_all_zero_drops_them():
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)                                  # storyless DOGX: junk, but in the default payload so the UI can hide it
        o = overview(st, d)
        s = o["signals"][0]
        assert s["junk"] is True and s["hidden"] is True and REASON_NO_STORY in s["junk_reasons"]
        assert s["card"]["junk"] is True and s["card"]["hidden"] is True and s["card"]["junk_reasons"] == s["junk_reasons"]
        assert o["filter"]["junk"] == 1 and o["filter"]["hidden"] == 1 and o["filter"]["clean"] == 0
        assert o["story"]["counts"]["hidden"] == 1 and o["story"]["hidden_default"] == 1
        t = token_detail(st, None, "T" * 32)
        assert t["junk"] is True and t["hidden"] is True and t["card"]["junk"] is True and REASON_NO_STORY in t["junk_reasons"]

        clean = overview(st, d, show_all=False)
        assert clean["signals"] == [] and clean["filter"]["shown"] == 0 and clean["filter"]["hidden"] == 1


def test_overview_sorts_strong_before_thin_then_by_volume():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db"))
        now = datetime.now(timezone.utc)
        rows = []
        for sym, token, vol in (("AAA", "A" * 32, 5_000), ("BBB", "B" * 32, 80_000), ("CCC", "C" * 32, 9_000)):
            r = pool(token=token, symbol=sym, name=sym + " coin", pool="P" + token[:16], price_usd=0.2, url="u", fdv=40_000.0,
                     vol={"m5": 1e3, "m15": 2e3, "m30": 3e3, "h1": vol, "h6": vol * 2, "h24": vol * 3})
            r["sig"] = score_pool(r)
            rows.append(r)
        n = {"narrative": "Animal", "score": 40, "members": 3, "vol_h1": 1e5, "vol_accel": 1.2,
             "early_share": .5, "top": [("BBB", 50, "EARLY")], "tokens": [{"token": "B" * 32, "symbol": "BBB", "score": 50, "stage": "EARLY"}]}
        st.save_scan(now, "coingecko-pro", rows, [n], [], 1)
        from test_lore import gathered
        rec, _ = gathered()                                 # a real researched story (Emerging/Strong); AAA stays storyless
        rec = {**rec, "rug": {"holders": 200, "insiders": 0, "risks": [], "mint_revoked": True, "freeze_revoked": True}, "rug_failed": None}
        st.lore_put("B" * 32, rec)
        st.lore_put("C" * 32, rec)
        o = overview(st, d, show_all=True)
        # B and C have a story; AAA is NONE. Same strength: volume B 80k then C 9k; no-story last.
        strengths = [s["narr_strength"] for s in o["signals"]]
        assert strengths[0] in ("STRONG", "EMERGING", "THIN") and strengths[-1] == "NONE"
        story = [s for s in o["signals"] if s["narr_strength"] != "NONE"]
        assert [s["symbol"] for s in story] == ["BBB", "CCC"]
        clean = overview(st, d, show_all=False)
        assert all(not s["junk"] for s in clean["signals"]) and all(s["symbol"] != "AAA" for s in clean["signals"])


def test_http_default_includes_flagged_junk_and_show_all_zero_drops_it():
    import dashboard
    from http.server import ThreadingHTTPServer
    with tempfile.TemporaryDirectory() as d:
        seeded(d).db.close()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        srv.db_path, srv.client = os.path.join(d, "t.db"), None
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        try:
            o = json.load(urllib.request.urlopen(base + "/api/overview"))
            s = o["signals"][0]
            assert s["junk"] is True and s["card"]["junk"] is True and "junk_reasons" in s and o["filter"]["hidden"] >= 1
            clean = json.load(urllib.request.urlopen(base + "/api/overview?show_all=0"))
            assert clean["signals"] == [] and clean["filter"]["hidden"] >= 1
        finally:
            srv.shutdown()


def test_alerts_never_fire_for_junk_coins():
    cfg = alerts.Config({"ALERTS_ENABLED": "true", "ALERTS_DRY_RUN": "true", "ALERTS_MIN_SCORE": "50"})
    now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)

    def row(**kw):
        r = mkrow(80, **{k: v for k, v in kw.items() if k in ("liq", "token", "symbol")})
        r.update({k: v for k, v in kw.items() if k not in ("liq", "token", "symbol")})
        r["cap_tier"] = "low"
        scan([r])
        return r

    none = row(narr_strength="NONE", cap_usd=8_000)
    thin_liq = row(token="Y" * 40, symbol="YY", narr_strength="STRONG", liq=500, cap_usd=8_000)
    insider = row(token="X" * 40, symbol="XX", narr_strength="STRONG", cap_usd=8_000,
                  lore={"rug": {"insiders": 40, "risks": [], "mint_revoked": True, "freeze_revoked": True}})
    clean = row(token="W" * 40, symbol="WW", narr_strength="STRONG", cap_usd=8_000, liq=8_000)
    with tempfile.TemporaryDirectory() as d:
        db = Store(os.path.join(d, "a.db")).db
        out = alerts.process_scan(db, cfg, [none, thin_liq, insider], [], 1, now, log=lambda m: None)
        assert out.get("skipped_junk") == 3 and out.get("skipped_nostory") == 1 and out["new"] == 0
        out2 = alerts.process_scan(db, cfg, [clean], [], 2, now, log=lambda m: None)
        assert out2["new"] == 1 and out2.get("skipped_junk", 0) == 0



def test_junk_min_liq_is_configurable():
    assert filt.junk_min_liq({}) == 3_000
    assert filt.junk_min_liq({"JUNK_MIN_LIQ": "1500"}) == 1500.0
    import os
    old = os.environ.get("JUNK_MIN_LIQ")
    try:
        os.environ["JUNK_MIN_LIQ"] = "4000"
        assert filt.reason_low_liq(4_000) in filt.classify({"liq": 3_999, "narr_strength": "STRONG"})["junk_reasons"]
        assert filt.reason_low_liq(4_000) not in filt.classify({"liq": 4_000, "narr_strength": "STRONG"})["junk_reasons"]
    finally:
        if old is None:
            os.environ.pop("JUNK_MIN_LIQ", None)
        else:
            os.environ["JUNK_MIN_LIQ"] = old


def test_cap_window_excludes_outside_range_and_keeps_unknown():
    os.environ.pop("LOW_CAP_MAX", None)                      # the shared fixtures pin 50000; this test checks the real $2K-$20K default

    assert filt.band_limits({"LOW_CAP_MIN": "", "LOW_CAP_MAX": ""})["low"] == (2_000, 20_000)
    assert filt.cap_limits({}) == (2_000, 500_000)                                   # the whole live range: lowest tier min .. highest tier max
    assert filt.band_limits({"LOW_CAP_MIN": "3000", "LOW_CAP_MAX": "8000"})["low"] == (3000.0, 8000.0)
    assert filt.cap_reason({"cap_usd": 1_500}) == REASON_CAP_LOW
    assert filt.cap_reason({"cap_usd": 15_001}) is None and filt.cap_reason({"cap_usd": 20_000}) is None and filt.cap_reason({"cap_usd": 500_001}) == REASON_CAP_HIGH
    assert filt.cap_reason({"cap_usd": 2_000}) is None and filt.cap_reason({"cap_usd": 15_000}) is None
    assert filt.cap_reason({"cap_usd": 8_000}) is None
    # FDV is used when market cap is missing
    assert filt.cap_reason({"fdv": 30_000}) is None and filt.cap_reason({"fdv": 80_000}) is None
    assert filt.cap_reason({"mcap": 4_000}) is None
    # no cap data is kept
    assert filt.cap_reason({}) is None and filt.cap_reason({"cap_usd": None, "fdv": None}) is None
    # select always drops cap outliers, even with show_all, and does not junk-flag them
    rows = [
        {"symbol": "IN", "token": "A"*32, "narr_strength": "STRONG", "vol_h1": 1000, "liq": 3000, "cap_usd": 8_000},
        {"symbol": "HI", "token": "B"*32, "narr_strength": "STRONG", "vol_h1": 9000, "liq": 3000, "cap_usd": 600_000},
        {"symbol": "LO", "token": "C"*32, "narr_strength": "STRONG", "vol_h1": 9000, "liq": 3000, "cap_usd": 500},
        {"symbol": "??", "token": "D"*32, "narr_strength": "STRONG", "vol_h1": 2000, "liq": 3000},
    ]
    shown, counts = filt.select(rows, show_all=True)
    assert [s["symbol"] for s in shown] == ["??", "IN"]
    assert counts["excluded_n"] == 2 and counts["excluded_by"] == {REASON_CAP_HIGH: 1, REASON_CAP_LOW: 1}
    assert {e["reason"] for e in counts["excluded"]} == {REASON_CAP_LOW, REASON_CAP_HIGH}
    assert all(not s.get("junk") for s in shown)


def test_cap_tiers_boundaries_gap_and_unknown():
    for k in ("LOW_CAP_MIN", "LOW_CAP_MAX", "AVG_CAP_MIN", "AVG_CAP_MAX", "HIGH_CAP_MIN", "HIGH_CAP_MAX"):
        os.environ.pop(k, None)
    assert filt.band_limits({}) == {"low": (2_000, 20_000), "average": (20_000, 150_000), "higher": (150_000, 500_000)}
    got = {v: filt.band_of_cap(v) for v in (None, 1_999, 2_000, 15_000, 19_999, 20_000, 20_001, 50_000, 149_999, 150_000, 500_000, 500_001)}
    assert got == {None: "low", 1_999: None, 2_000: "low", 15_000: "low", 19_999: "low", 20_000: "average", 20_001: "average", 50_000: "average",
                   149_999: "average", 150_000: "higher", 500_000: "higher", 500_001: None}
    assert filt.band_of({"fdv": 60_000}) == "average" and filt.band_of({"mcap": 200_000, "fdv": 9_000}) == "higher" and filt.band_of({}) == "low"   # market cap first, FDV as the fallback
    assert [filt.cap_reason({"cap_usd": v}) for v in (1_999, 30_000, 600_000)] == [REASON_CAP_LOW, None, REASON_CAP_HIGH]
    assert filt.in_range({"cap_usd": 80_000}) and filt.in_range({"cap_usd": 300_000}) and filt.in_range({}) and filt.in_range({"cap_usd": 30_000}) and not filt.in_range({"cap_usd": 1_000})
    env = {"AVG_CAP_MIN": "60000", "AVG_CAP_MAX": "100000", "HIGH_CAP_MIN": "100000", "HIGH_CAP_MAX": "400000"}      # env overrides each tier
    assert filt.band_of_cap(70_000, env) == "average" and filt.band_of_cap(100_000, env) == "higher" and filt.band_of_cap(55_000, env) is None
    assert filt.cap_limits(env) == (2_000, 400_000)
    # select keeps every tier, drops the gap and the top, and the coin carries its tier in band_of
    rows = [{"symbol": s, "token": s[0] * 32, "narr_strength": "STRONG", "vol_h1": 1, "liq": 90_000, "cap_usd": v} for s, v in (("LOW", 9_000), ("AVG", 80_000), ("HIGH", 300_000), ("GAP", 30_000), ("TOP", 900_000))]
    shown, counts = filt.select(rows, show_all=True)
    assert sorted(x["symbol"] for x in shown) == ["AVG", "GAP", "HIGH", "LOW"] and counts["excluded_by"] == {REASON_CAP_HIGH: 1}   # $30K is Average now


def test_junk_liquidity_floor_follows_the_cap_tier():
    for k in ("JUNK_MIN_LIQ", "JUNK_MIN_LIQ_AVG", "JUNK_MIN_LIQ_HIGH"):
        os.environ.pop(k, None)
    assert (filt.junk_min_liq({}), filt.junk_min_liq({}, "low"), filt.junk_min_liq({}, "average"), filt.junk_min_liq({}, "higher")) == (3_000, 3_000, 10_000, 25_000)

    def junky(cap, liq):
        r = filt.classify({"cap_usd": cap, "liq": liq, "narr_strength": "STRONG"})
        return any(x.startswith("liquidity under") for x in r["junk_reasons"]), r["junk_reasons"]
    assert junky(8_000, 2_999)[0] and not junky(8_000, 3_000)[0]                               # low: $3K
    assert junky(80_000, 9_999)[0] and not junky(80_000, 10_000)[0]   # average: $10K (a low-tier liquidity is junk here)
    assert junky(300_000, 24_999)[0] and not junky(300_000, 25_000)[0] and junky(300_000, 12_000)[0]            # higher: $25K
    assert junky(None, 2_000)[0] and not junky(None, 3_500)[0]                                 # no cap data counts as low
    assert "liquidity under $10K" in junky(80_000, 5_000)[1] and "liquidity under $25K" in junky(300_000, 5_000)[1] and REASON_LOW_LIQ in junky(8_000, 100)[1]
    assert not junky(300_000, None)[0]                                                          # missing liquidity is never junk
    os.environ.update({"JUNK_MIN_LIQ": "4000", "JUNK_MIN_LIQ_AVG": "12000", "JUNK_MIN_LIQ_HIGH": "30000"})
    try:
        assert junky(8_000, 3_999)[0] and not junky(8_000, 4_000)[0]
        assert junky(80_000, 11_999)[0] and not junky(80_000, 12_000)[0]
        assert junky(300_000, 29_999)[0] and not junky(300_000, 30_000)[0]
    finally:
        for k in ("JUNK_MIN_LIQ", "JUNK_MIN_LIQ_AVG", "JUNK_MIN_LIQ_HIGH"):
            os.environ.pop(k, None)


def test_alerts_skip_coins_outside_the_cap_window():
    os.environ.pop("LOW_CAP_MAX", None)
    cfg = alerts.Config({"ALERTS_ENABLED": "true", "ALERTS_DRY_RUN": "true", "ALERTS_MIN_SCORE": "50"})
    now = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)

    def row(**kw):
        r = mkrow(80, **{k: v for k, v in kw.items() if k in ("liq", "token", "symbol")})
        r.update({k: v for k, v in kw.items() if k not in ("liq", "token", "symbol")})
        r.setdefault("cap_usd", 8_000)
        r["cap_tier"] = "low"
        scan([r])
        return r

    high = row(token="H"*40, symbol="HI", narr_strength="STRONG", cap_usd=600_000)
    ok = row(token="W"*40, symbol="WW", narr_strength="STRONG", cap_usd=8_000)
    with tempfile.TemporaryDirectory() as d:
        db = Store(os.path.join(d, "a.db")).db
        out = alerts.process_scan(db, cfg, [high], [], 1, now, log=lambda m: None)
        assert out.get("skipped_cap") == 1 and out["new"] == 0
        out2 = alerts.process_scan(db, cfg, [ok], [], 2, now, log=lambda m: None)
        assert out2["new"] == 1 and out2.get("skipped_cap", 0) == 0




# ---- P0 safety cuts (SAFETY_V2) ---------------------------------------------------------------------------------------------------------
import copy


def _with_env(**kv):
    class _E:
        def __enter__(s):
            s.old = {k: os.environ.get(k) for k in kv}
            for k, v in kv.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
        def __exit__(s, *a):
            for k, v in s.old.items():
                os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)
    return _E()


def _clean(**kw):
    """A Low-tier coin that passes every rule: liq between the floor and 1.5x the cap, healthy trading, no story gate (STRONG)."""
    c = {"liq": 6_000, "cap_usd": 8_000, "narr_strength": "STRONG", "chg_h1": 12.0, "flags": [], "metrics": {"txn_per_trader_1h": 3.0, "vol_accel_15m_vs_1h": 1.2},
         "enrich": {"mint_authority": "no", "freeze_authority": "no", "top10_pct_ex_lp": 18.0}}
    c.update(kw)
    return c


def _reasons(coin, **kw):
    return filt.classify(coin, **kw)["junk_reasons"]


def test_p0_clean_coin_and_missing_rug_jup_vamp_are_never_junk():
    assert filt.classify(_clean()) == {"junk": False, "junk_reasons": []}
    assert filt.classify(_clean(), rug=None, jup=None, vamp=None)["junk"] is False
    assert filt.classify(_clean(rug=None, jup=None, vamp=None))["junk"] is False
    empty = {"liq": None, "narr_strength": None}
    assert filt.classify(empty, rug={}, jup={}, vamp={}) == {"junk": False, "junk_reasons": []}
    # a cached RugCheck summary from before lore version 6 has none of the new keys: still clean
    old_rug = {"holders": 90, "insiders": 2, "risks": [], "mint_revoked": True, "freeze_revoked": True, "rugged": False}
    assert filt.classify(_clean(), rug=old_rug)["junk"] is False
    # every new field explicitly null
    nulls = {k: None for k in ("creator_rug", "creator_tokens_n", "creator_tokens_max_cap", "top10_ex_infra", "dev_pct", "lp_unlocked", "launchpad", "t22_flags")}
    assert filt.classify(_clean(), rug={**old_rug, **nulls}, jup={"holder_change_1h": None, "traders_1h": None})["junk"] is False
    assert filt.classify(_clean(metrics={}, flags=None, chg_h1=None, cap_usd=None, liq=None))["junk"] is False       # no metrics, flags, change, cap or liquidity at all


def test_p0_creator_history_cuts():
    assert _reasons(_clean(), rug={"creator_rug": True}) == [filt.REASON_CREATOR_RUG]
    assert _reasons(_clean(), rug={"creator_rug": False}) == []
    dead = lambda n, cap: {"creator_tokens_n": n, "creator_tokens_max_cap": cap}
    assert _reasons(_clean(), rug=dead(3, 14_999.0)) == [filt.REASON_DEAD_LAUNCHES]
    assert _reasons(_clean(), rug=dead(42, 0)) == [filt.REASON_DEAD_LAUNCHES]
    assert _reasons(_clean(), rug=dead(2, 100.0)) == []                       # only two earlier launches
    assert _reasons(_clean(), rug=dead(3, 15_000.0)) == []                    # one of them got to $15K: not a dead dev
    assert _reasons(_clean(), rug=dead(5, None)) == []                        # unknown caps are never a reason
    assert _reasons(_clean(), rug=dead(None, 100.0)) == []


def test_p0_token_2022_dev_and_lp_cuts():
    assert _reasons(_clean(), rug={"t22_flags": ["transferHook"]}) == [filt.REASON_T22]
    assert _reasons(_clean(), rug={"t22_flags": []}) == [] and _reasons(_clean(), rug={"t22_flags": None}) == []
    assert _reasons(_clean(), rug={"dev_pct": 15.1}) == [filt.REASON_DEV]
    assert _reasons(_clean(), rug={"dev_pct": 15.0}) == [] and _reasons(_clean(), rug={"dev_pct": None}) == []
    assert _reasons(_clean(), rug={"dev_pct": 99.9, "t22_flags": ["transferFee"]}) == [filt.REASON_T22, filt.REASON_DEV]
    assert _reasons(_clean(), rug={"lp_unlocked": True, "launchpad": "raydium"}) == [filt.REASON_LP_UNLOCKED]
    assert _reasons(_clean(), rug={"lp_unlocked": True, "launchpad": None}) == [filt.REASON_LP_UNLOCKED]
    for lp in ("pump_fun", "meteora_dbc", "raydium_launchlab"):
        assert _reasons(_clean(), rug={"lp_unlocked": True, "launchpad": lp}) == [], lp         # bonding-curve launchpads hold the LP themselves
    assert _reasons(_clean(), rug={"lp_unlocked": False, "launchpad": "raydium"}) == []


def test_p0_top10_band_follows_the_cap_tier_and_uses_the_new_text():
    assert filt.REASON_TOP10 == "top 10 holders too concentrated" and filt.TOP10_BAND == {"low": 40.0, "average": 35.0, "higher": 30.0}
    low, avg, high = _clean(), _clean(cap_usd=100_000, liq=40_000), _clean(cap_usd=300_000, liq=60_000)
    at = lambda coin, v: _reasons(coin, rug={"top10_ex_infra": v})
    assert at(low, 40.0) == [] and at(low, 40.1) == [filt.REASON_TOP10]
    assert at(avg, 35.0) == [] and at(avg, 35.1) == [filt.REASON_TOP10]
    assert at(high, 30.0) == [] and at(high, 30.1) == [filt.REASON_TOP10]
    assert at(low, 35.1) == [] and at(avg, 38.0) == [filt.REASON_TOP10]                          # the same share is fine in Low, junk in Average
    assert at(_clean(cap_usd=None), 41.0) == [filt.REASON_TOP10] and at(low, None) == []         # unknown cap counts as Low
    assert _reasons(_clean(enrich={"top10_pct_ex_lp": 51.0, "mint_authority": "no", "freeze_authority": "no"}), rug={"top10_ex_infra": 45.0}) == [filt.REASON_TOP10]   # one reason, not two


def test_p0_wash_trading_divergence_and_sanity_cuts():
    wash = lambda tpt, tr=None, flags=(), **kw: _clean(metrics={"txn_per_trader_1h": tpt, "vol_accel_15m_vs_1h": 1.2}, flags=list(flags), **({"traders_h1": tr} if tr is not None else {}), **kw)
    assert _reasons(wash(10.1, 10)) == [filt.REASON_WASH]
    assert _reasons(wash(10.0, 50)) == [] and _reasons(wash(10.1, 9)) == []                       # exactly 10 txns per trader is fine; under 10 traders is too small to judge
    assert _reasons(wash(25.0, flags=["BOT_LIKE"])) == [filt.REASON_WASH]                         # trader count unknown, the scanner already saw >= 10 traders (BOT_LIKE)
    assert _reasons(wash(25.0)) == []                                                             # nothing proves 10 traders: not rejected
    assert _reasons(wash(25.0), jup={"traders_1h": 40}) == [filt.REASON_WASH]                     # Jupiter's trader count works too
    assert _reasons(wash(25.0, traders={"h1": 12})) == [filt.REASON_WASH]
    assert _reasons(_clean(sig={"metrics": {"txn_per_trader_1h": 30.0}, "flags": ["BOT_LIKE"]}, metrics=None, flags=None)) == [filt.REASON_WASH]   # alert rows keep these under sig
    div = lambda hc, acc: _reasons(_clean(metrics={"vol_accel_15m_vs_1h": acc}), jup={"holder_change_1h": hc})
    assert div(-20.0, 1.5) == [filt.REASON_DIVERGENCE] and div(-55.0, 4.0) == [filt.REASON_DIVERGENCE]
    assert div(-19.9, 3.0) == [] and div(-30.0, 1.49) == [] and div(5.0, 9.0) == [] and div(None, 9.0) == []
    assert _reasons(_clean(metrics={}), jup={"holder_change_1h": -50}) == []                      # no volume metric: not rejected
    assert _reasons(_clean(liq=12_001, cap_usd=8_000)) == [filt.REASON_FAKE_LIQ]                  # just over 1.5x the cap
    assert _reasons(_clean(liq=12_000, cap_usd=8_000)) == [] and _reasons(_clean(liq=11_999, cap_usd=8_000)) == [] and _reasons(_clean(liq=6_000, cap_usd=0)) == []
    assert _reasons(_clean(chg_h1=-30.0)) == [filt.REASON_DUMP] and _reasons(_clean(chg_h1=-29.9)) == []
    assert _reasons(_clean(chg_h1=None, chg={"h1": -45.0})) == [filt.REASON_DUMP]
    assert _reasons(_clean(flags=["OLD_POOL"])) == [filt.REASON_OLD] and _reasons(_clean(flags="OLD_POOL,THIN_LIQ")) == [filt.REASON_OLD]
    assert _reasons(_clean(sig={"flags": ["OLD_POOL"]}, flags=None)) == [filt.REASON_OLD]
    assert _reasons(_clean(flags=["BOT_LIKE", "LOW_ACTIVITY", "FEW_TRADERS"])) == []              # score-only flags never hide a coin on their own


def test_p0_vamp_cut_and_row_lookups():
    plain = {"role": "vamp", "displaced": False}
    assert _reasons(_clean(), vamp=plain) == [filt.REASON_VAMP] and _reasons(_clean(), vamp={"role": "vamp"}) == [filt.REASON_VAMP]
    assert _reasons(_clean(), vamp={"role": "vamp", "displaced": True}) == []
    assert _reasons(_clean(), vamp={"role": "og"}) == [] and _reasons(_clean(), vamp={"role": None}) == []
    rug, jup, vm = {"creator_rug": True}, {"holder_change_1h": -30.0}, {"role": "vamp"}
    assert filt.rug_from({"rug": rug}) is rug and filt.jup_from({"jup": jup}) is jup and filt.vamp_from({"vamp": vm}) is vm
    assert filt.jup_from({"lore_view": {"jup": jup}}) is jup and filt.jup_from({"lore_rec": {"jup": jup}}) is jup
    assert filt.jup_from({"lore_view": {"wu_args": {"jup": jup}}}) is jup                         # lore_view keeps jup / rug under wu_args
    assert filt.rug_from({"lore_view": {"wu_args": {"rug": rug}}}) is rug
    assert filt.vamp_from({"lore_view": {"vamp": vm}}) is vm and filt.vamp_from({"card": {"lore": {"vamp": vm}}}) is vm
    assert filt.jup_from({}) is None and filt.vamp_from({"card": None}) is None and filt.jup_from(None) is None and filt.vamp_from({"vamp": "x"}) is None
    assert _reasons(_clean(lore_view={"wu_args": {"rug": rug, "jup": {}}, "vamp": vm})) == [filt.REASON_CREATOR_RUG, filt.REASON_VAMP]   # classify finds all three on the row


def test_p0_explicit_args_win_over_the_row_and_pass_through_apply_stamp_and_is_junk():
    row = _clean(rug={"creator_rug": True}, jup={"holder_change_1h": -40}, metrics={"vol_accel_15m_vs_1h": 2.0}, card={})
    assert _reasons(row, rug={"creator_rug": False}) == [filt.REASON_DIVERGENCE]
    assert _reasons(row, rug={}, jup={"holder_change_1h": 0}) == []
    c = copy.deepcopy(row)
    out = filt.apply(c, rug={}, jup=None, vamp={"role": "vamp"})
    assert c["junk"] is True and c["junk_reasons"] == out["junk_reasons"] == [filt.REASON_DIVERGENCE, filt.REASON_VAMP]
    c = copy.deepcopy(row)
    filt.stamp(c, rug={}, jup={}, vamp={"role": "vamp", "displaced": True})
    assert c["junk"] is False and c["hidden"] is False and c["card"]["junk"] is False
    filt.stamp(c, rug={"dev_pct": 40}, jup={}, vamp=None)
    assert c["card"]["junk_reasons"] == [filt.REASON_DEV] and c["card"]["hidden"] is True
    assert filt.is_junk(_clean(), rug={"dev_pct": 40}, jup=None) and not filt.is_junk(_clean(), jup={"holder_change_1h": -90})
    assert filt.is_junk(_clean(), vamp={"role": "vamp"}) and not filt.is_junk(_clean(), jup=None, vamp=None)
    stale = _clean(); stale["junk"] = False
    assert filt.is_junk(stale) is False and filt.is_junk(stale, rug={"dev_pct": 40}) is True       # a stamped flag is reused only when nothing is passed in


def test_p0_safety_v2_off_rolls_every_new_rule_back():
    bad = _clean(liq=20_000, chg_h1=-50.0, flags=["OLD_POOL"], rug={"creator_rug": True, "dev_pct": 50, "t22_flags": ["transferHook"], "lp_unlocked": True, "top10_ex_infra": 90,
                                                                        "creator_tokens_n": 9, "creator_tokens_max_cap": 10},
                 jup={"holder_change_1h": -50}, metrics={"txn_per_trader_1h": 40.0, "vol_accel_15m_vs_1h": 3.0}, traders_h1=100)
    on = _reasons(bad, vamp={"role": "vamp"})
    assert set(on) == {filt.REASON_CREATOR_RUG, filt.REASON_DEAD_LAUNCHES, filt.REASON_T22, filt.REASON_DEV, filt.REASON_LP_UNLOCKED, filt.REASON_TOP10, filt.REASON_WASH,
                       filt.REASON_DIVERGENCE, filt.REASON_FAKE_LIQ, filt.REASON_DUMP, filt.REASON_OLD, filt.REASON_VAMP} and len(on) == 12
    for off in ("0", "false", "FALSE", "no", "off", " Off "):
        with _with_env(SAFETY_V2=off):
            assert filt.safety_v2() is False
            assert filt.classify(bad, vamp={"role": "vamp"}) == {"junk": False, "junk_reasons": []}, off
    for on_v in (None, "1", "true", "yes", "", "on"):
        with _with_env(SAFETY_V2=on_v):
            assert filt.safety_v2() is True and len(_reasons(bad, vamp={"role": "vamp"})) == 12, on_v
    with _with_env(SAFETY_V2="0"):                                                                 # the original rules keep working with the flag off
        assert filt.classify(_clean(liq=2_000)) == {"junk": True, "junk_reasons": [REASON_LOW_LIQ]}
        assert REASON_BUNDLED in _reasons(_clean(), rug={"risks": ["Bundled wallets"], "creator_rug": True})
        assert filt.REASON_CREATOR_RUG not in _reasons(_clean(), rug={"risks": ["Bundled wallets"], "creator_rug": True})
    assert filt.safety_v2({"SAFETY_V2": "0"}) is False and filt.safety_v2({}) is True


def test_p0_the_old_liquidity_floors_stay_and_no_volume_or_trader_gate_exists():
    assert REASON_LOW_LIQ in _reasons(_clean(liq=2_999))
    assert _reasons(_clean(liq=3_000)) == []
    assert _reasons(_clean(liq=9_999, cap_usd=100_000)) == [filt.reason_low_liq(10_000)] and _reasons(_clean(liq=24_999, cap_usd=300_000)) == [filt.reason_low_liq(25_000)]
    thin = _clean(vol_h1=120.0, flags=["LOW_ACTIVITY", "FEW_TRADERS"], traders_h1=3, metrics={"txn_per_trader_1h": 2.0})
    assert _reasons(thin) == []                                                                    # low 1h volume or few traders only lowers the score


def test_p0_siq_from_the_real_report_is_cut_and_overview_applies_it():
    from scanner import lore
    report = json.load(open(os.path.join(os.path.dirname(__file__), "fixtures", "rc_siq.json"), encoding="utf-8"))
    old = lore.HTTP
    lore.HTTP = lambda url, **k: (200, json.dumps(report))
    try:
        rug, _ = lore.fetch_rug("S" * 44)
    finally:
        lore.HTTP = old
    assert filt.classify(_clean(), rug=rug)["junk_reasons"] == [filt.REASON_CREATOR_RUG, filt.REASON_DEAD_LAUNCHES]    # 4 earlier launches, none past $5.9K
    with tempfile.TemporaryDirectory() as d, _with_env(LOW_CAP_MAX="50000"):                       # the seeded fixture's cap is above the real $15K Low limit
        st = seeded(d)
        token = "T" * 32                                                                           # the seeded (story-less) coin
        before = overview(st, d)["signals"][0]
        assert before["token"] == token and filt.REASON_CREATOR_RUG not in before["junk_reasons"]
        rec = {"v": lore.VERSION, "ts": datetime.now(timezone.utc).isoformat(), "failed": {}, "rug": rug, "jup": {"holder_change_1h": -60.0}}
        st.lore_put(token, rec)
        s = overview(st, d)["signals"][0]
        assert s["junk"] is True and filt.REASON_CREATOR_RUG in s["junk_reasons"] and s["card"]["hidden"] is True and s["card"]["junk_reasons"] == s["junk_reasons"]
        det = token_detail(st, None, token)
        assert det["card"]["junk"] is True and filt.REASON_CREATOR_RUG in det["junk_reasons"] and filt.REASON_DEAD_LAUNCHES in det["card"]["junk_reasons"]
        with _with_env(SAFETY_V2="0"):                                                             # rolled back: the same stored report no longer cuts the coin
            back = overview(st, d)["signals"][0]
            assert filt.REASON_CREATOR_RUG not in back["junk_reasons"] and REASON_NO_STORY in back["junk_reasons"]
            assert filt.REASON_CREATOR_RUG not in token_detail(st, None, token)["junk_reasons"]


def test_p0_alerts_never_fire_for_a_serial_rugger_or_a_plain_vamp_but_stay_quiet_on_missing_data():
    cfg = alerts.Config({"ALERTS_ENABLED": "true", "ALERTS_DRY_RUN": "true", "ALERTS_MIN_SCORE": "50"})
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    def run(**extra):
        r = mkrow(80, token="R" * 40, symbol="RUG"); r.update(extra); scan([r])
        with tempfile.TemporaryDirectory() as d:
            return alerts.process_scan(Store(os.path.join(d, "a.db")).db, cfg, [r], [], 1, now, log=lambda m: None)
    assert run()["new"] == 1
    assert run(vamp={"role": "vamp", "displaced": False})["new"] == 0
    assert run(vamp={"role": "vamp", "displaced": True})["new"] == 1
    assert run(sig={**mkrow(80)["sig"], "metrics": {**mkrow(80)["sig"]["metrics"], "vol_accel_15m_vs_1h": 2.0}}, jup={"holder_change_1h": -30.0})["new"] == 0   # holders leaving while volume spikes
    out = run(rug={"creator_rug": True})
    assert out["new"] == 0 and out["skipped_junk"] == 1
    assert run(rug=None, jup=None, vamp=None)["new"] == 1                                         # null rug / jup / vamp: still clean


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
