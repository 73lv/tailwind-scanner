import sys, os, tempfile
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import mcap, alerts
from scanner.alerts import Config, make_card, row_view, process_scan
from scanner.store import Store
from scanner.dashboard_data import overview, token_detail, top_pick
from test_alerts import mkrow, scan, CA
from test_dashboard import seeded
from test_scoring import pool
from scanner.scoring import score_pool


def test_pick_never_fakes_a_number():
    assert mcap.pick(48_000, 90_000) == (48_000.0, "MCap")           # market cap wins
    assert mcap.pick(None, 90_000) == (90_000.0, "FDV")              # FDV fallback is labelled
    assert mcap.pick(None, None) == (None, None) and mcap.pick(0, 0) == (None, None)
    assert mcap.fmt(None) == "?" and mcap.fmt(48_000) == "$48K" and mcap.fmt(9_500) == "$9.5K" and mcap.fmt(1_200_000) == "$1.2M"
    assert mcap.label("FDV") == "FDV" and mcap.label("MCap") == "MCap"


def test_caps_status_and_boost():
    assert mcap.caps({}) == (100_000.0, 50_000.0) and mcap.caps({"MAX_MCAP_USD": "250000", "EARLY_MCAP_USD": "30000"}) == (250_000.0, 30_000.0)
    assert mcap.caps({"MAX_MCAP_USD": "0"})[0] == float("inf")
    assert mcap.caps({"MAX_MCAP_USD": "20000"})[1] == 20_000.0       # early cap never above the max
    assert mcap.tier_limits({}) == (100_000.0, 500_000.0) and mcap.floor({}) == 2_000.0
    assert mcap.tier_limits({"TIER_MID_MAX_USD": "2000000"}) == (100_000.0, 2_000_000.0) and mcap.tier_limits({"TIER_MID_MAX_USD": "50"})[1] == 100_000.0
    # Floor is $2K (LOW_CAP_MIN); Low goes to $100K (Early under $50K), Mid $100K-$500K, High above
    vals = (9_999, 10_000, 49_999, 50_000, 100_000, 100_001, 500_000, 500_001, None)
    assert [mcap.tier(v, {}) for v in vals] == ["low", "low", "low", "low", "low", "mid", "mid", "high", None]
    assert [mcap.status(v, 100_000, 50_000) for v in vals] == ["early", "early", "early", "under", "under", "above", "above", "above", "unknown"]
    assert mcap.boost("early") == mcap.EARLY_BOOST and mcap.boost("under") == 0
    assert mcap.parse_tiers("mid,low") == ("low", "mid") and mcap.parse_tiers("nonsense") == ("low",) and mcap.parse_tiers(["high"]) == ("high",)
    assert mcap.tier_label("mid") == "Mid cap"
    assert mcap.window_label(2_000, 50_000) == "$2K–$50K" and mcap.compact_money(2_000) == "$2K"


def test_mark_and_ranking_put_picks_first():
    a, b, c, d = (mkrow(70, token="A" * 40, symbol="AAA"), mkrow(60, token="B" * 40, symbol="BBB"), mkrow(90, token="C" * 40, symbol="CCC"), mkrow(95, token="D" * 40, symbol="DDD"))
    for r, v in ((a, 80_000), (b, 30_000), (c, 400_000), (d, 5_000)):
        r["fdv"], r["mcap"] = v, None
    counts = mcap.mark([a, b, c, d], 100_000, 50_000)
    assert counts["early"] == 2 and counts["under"] == 1 and counts["above"] == 1 and counts["micro"] == 0
    assert (a["cap_status"], a["cap_kind"], a["cap_tier"]) == ("under", "FDV", "low") and b["cap_status"] == "early" and c["cap_tier"] == "mid" and d["cap_tier"] == "low"
    order = sorted([c, a, b, d], key=mcap.rank_key, reverse=True)
    assert order[0]["symbol"] == "DDD" and {order[1]["symbol"], order[2]["symbol"]} == {"AAA", "BBB"} and mcap.is_pick(a) and mcap.is_pick(b) and not mcap.is_pick(c) and mcap.is_pick(d) and mcap.is_pick({"x": 1})


def test_overview_filters_by_tier_and_counts():
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)                                                 # one coin, FDV $40K: Low cap, Early
        o = overview(st, d)
        assert [s["symbol"] for s in o["signals"]] == ["DOGX"] and o["cap"]["low"] == 1 and o["cap"]["early_n"] == 1 and o["cap"]["tiers"] == ["low"]
        s = o["signals"][0]
        assert s["cap_usd"] == 40_000 and s["cap_kind"] == "FDV" and s["cap_status"] == "early" and s["cap_tier"] == "low"
        assert s["card"]["cap"] == "$40K" and s["card"]["cap_label"] == "FDV" and s["card"]["early"] and s["card"]["tier"] == "low" and s["card"]["tier_label"] == "Low cap"
        o2 = overview(st, d, tiers=("mid", "high"))                    # the old Mid/High chips are gone: the argument no longer hides anything
        assert [s["symbol"] for s in o2["signals"]] == ["DOGX"] and o2["signals"][0]["band"] == "low" and o2["cap"]["low"] == 1 and o2["narratives"]
        assert o2["cap"]["bands"]["low"]["shown"] == 1 and o2["cap"]["bands"]["average"]["shown"] == 0 and o2["cap"]["bands"]["higher"]["shown"] == 0
        assert [x["symbol"] for x in overview(st, d, tiers="low,mid")["signals"]] == ["DOGX"]
        assert overview(st, d, tiers="garbage")["cap"]["tiers"] == ["low"]
        t = token_detail(st, None, "T" * 32)
        assert t["cap_usd"] == 40_000 and t["cap_tier"] == "low" and t["thesis"]["market_cap"]["label"] == "FDV" and any("Early" in x for x in t["thesis"]["bull"]) and any("Early" in x for x in t["plain"]["why"])


def test_unknown_market_cap_is_shown_as_question_mark_and_is_not_a_pick():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "u.db"))
        r = pool(token="U" * 32, symbol="UNK", name="Unknown", pool="Q" * 32, price_usd=1.0, url="u")
        r["sig"] = score_pool(r)
        r["fdv"] = None
        st.save_scan(datetime.now(timezone.utc), "coingecko-pro", [r], [], [], 1)
        o = overview(st, d, tiers=("low", "mid", "high"))
        assert o["cap"]["unknown"] == 1 and [x["symbol"] for x in o["signals"]] == ["UNK"] and o["signals"][0]["band"] == "low"   # no cap data is kept, in the Low tier, and never a made-up number
        assert o["signals"][0]["cap_usd"] is None


def test_alerts_show_mcap_and_tier_and_skip_other_tiers():
    os.environ.pop("LOW_CAP_MAX", None)                      # real default window: $2K-$15K
    r = mkrow(66.4); r["fdv"] = 48_000; r["mcap"] = None; mcap.mark([r], 100_000, 50_000); scan([r])
    c = make_card(row_view(r), Config({}))
    t = alerts.telegram_message(c, "new_cross")["text"]
    assert "$48K FDV (Low cap)" in t and "Early" in t and len(t.split("\n")) <= 10
    assert "fdv $48k" in alerts.x_text(c, "new_cross").lower() and c["tier"] == "low"
    import sqlite3
    from scanner.alerts import ensure_schema
    def run(value, env=None):
        x = mkrow(80, token="Z" * 40, symbol="BIG", liq=30_000 if value >= 150_000 else 15_000 if value >= 20_000 else 4_000); x["fdv"] = value; x["mcap"] = None; mcap.mark([x], 100_000, 50_000); scan([x])
        db = Store(os.path.join(tempfile.mkdtemp(), "a.db")).db; ensure_schema(db)
        cfg = Config({"ALERTS_ENABLED": "true", "ALERTS_DRY_RUN": "true", "ALERTS_MIN_SCORE": "50", **(env or {})})
        return process_scan(db, cfg, [x], [], 1, datetime.now(timezone.utc), log=lambda *_: None)
    assert run(900_000)["new"] == 0 and (run(900_000).get("skipped_tier") == 1 or run(900_000).get("skipped_cap") == 1)  # High cap: outside the live window / alert tiers
    assert run(300_000)["new"] == 0 and run(5_000)["new"] == 1                            # $300K is in the Higher cap tier but the default alert tier is low
    assert run(300_000, {"ALERTS_TIERS": "low,mid"})["new"] == 0                          # legacy 'mid' now means Average ($50K-$150K): $300K is Higher
    assert run(300_000, {"ALERTS_TIERS": "low,higher"})["new"] == 1                       # higher opt-in lets the Higher tier through
    assert run(80_000, {"ALERTS_TIERS": "low,mid"})["new"] == 1                           # legacy mid opt-in lets an Average coin through
    assert run(5_000, {"ALERTS_TIERS": "low,mid,high"})["new"] == 1                       # $5K stays in the live window
    assert run(20_000)["new"] == 0 and run(12_000)["new"] == 1                            # $20K is Average now, and the default alert tier is Low; $12K is in Low
    assert run(20_000, {"ALERTS_TIERS": "average"})["new"] == 1                           # $20K alerts for Average
    assert run(1_000)["new"] == 0                                                        # under $2K: never alerted


def test_overview_lists_each_cap_tier_with_its_own_counts():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "b.db"))
        rows = []
        for i, (sym, v) in enumerate((("LOWA", 9_000), ("AVGA", 80_000), ("AVGB", 120_000), ("HIGA", 300_000), ("GAPA", 30_000), ("TOPA", 900_000))):
            r = pool(token=chr(65 + i) * 32, symbol=sym, name=sym + " coin", pool=chr(97 + i) * 32, price_usd=1.0, url="u", fdv=float(v))
            r["sig"] = score_pool(r)
            rows.append(r)
        st.save_scan(datetime.now(timezone.utc), "coingecko-pro", rows, [], [], 1)
        o = overview(st, d)
        by = {s["symbol"]: s["band"] for s in o["signals"]}
        assert by == {"LOWA": "low", "AVGA": "average", "AVGB": "average", "GAPA": "average", "HIGA": "higher"}          # $30K is Average now; above-$500K coins are not listed
        b = o["cap"]["bands"]
        assert [(k, b[k]["shown"]) for k in ("low", "average", "higher")] == [("low", 1), ("average", 3), ("higher", 1)]
        assert (b["average"]["min"], b["average"]["max"], b["average"]["min_liq"], b["higher"]["min_liq"], b["low"]["min_liq"]) == (20_000, 150_000, 10_000, 25_000, 3_000)
        assert o["cap"]["window"] == "$2K–$20K, $20K–$150K, $150K–$500K"


if __name__ == "__main__":
    n = 0
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            n += 1
            fn(); print("ok", k)
