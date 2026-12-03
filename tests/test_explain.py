import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner.explain import explain_signal, explain_narrative, signal_view
from scanner.scoring import score_pool
from test_scoring import pool


def base(**kw):
    s = {"symbol": "OMNI", "score": 61.3, "stage": "BUILDING", "age_h": 1.2, "liq": 112_900, "vol_h1": 4.4e6, "chg_h1": 34.0,
         "flags": [], "metrics": {"vol_accel_15m_vs_1h": 1.0, "buy_ratio_15m": 0.6}, "enrich": {}, "velocity": None}
    s.update(kw)
    return s


def test_signal_uses_real_numbers_and_stage():
    t = explain_signal(base())
    for frag in ("OMNI scores 61/100", "1.0x", "60% of recent trades are buys", "+34%", "$112.9K", "$4.4M", "1.2 hours old", "Building"):
        assert frag in t, frag
    assert "No risk flags" in t and "top-10" not in t                      # no holder data -> not mentioned


def test_signal_risk_ordering_and_holders():
    t = explain_signal(base(flags=["THIN_LIQ", "HOLDER_CONC", "BRAND_NEW", "MINT_AUTH"], enrich={"top10_pct_ex_lp": 55.2},
                            velocity={"new": False, "score_delta": 7.4}))
    assert "Risk: mint authority is still enabled, the top-10 non-LP holders own over 40%" in t
    assert "own 55%" in t and "+7 points versus 30 minutes ago" in t


def test_narrative_summary():
    n = {"narrative": "AI / agents", "score": 55, "members": 3, "vol_h1": 535_200, "vol_accel": 1.9, "early_share": 1.0,
         "top": [("GROKIA", 47, "BUILDING"), ("AGI", 44, "EARLY")], "velocity": {"new": False, "label": "RISING", "score_delta": 12.7, "vol_pct": 124}}
    t = explain_narrative(n)
    assert "3 tokens" in t and "$535.2K" in t and "accelerating" in t and "rising (+13 pts, volume +124%)" in t and "GROKIA (47)" in t
    assert "not on the board" in explain_narrative({**n, "velocity": {"new": True}})


def test_adapter_from_scanner_row():
    r = pool(symbol="DOGX"); r["sig"] = score_pool(r)
    assert explain_signal(signal_view(r)).startswith("DOGX scores")


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
