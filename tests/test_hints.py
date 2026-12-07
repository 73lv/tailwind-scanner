import sys, os, json, tempfile, time
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("LOW_CAP_MAX", "50000")   # these fixtures use $20K-$60K caps; the window itself is tested in test_filter / test_mcap
from scanner import hints
from scanner.thesis import conviction, build_thesis
from scanner.store import Store
from scanner.dashboard_data import overview, token_detail
from test_dashboard import seeded

NOW = datetime(2026, 12, 3, 10, 0, tzinfo=timezone(timedelta(hours=1)))
CA1 = "kQ7vLoHAyf8PMdBY92uZMdnHyioD9kHPj66hJGz9CBD"          # fixture addresses (not real feed data)
CA2 = "5vLhmAiCxPK9wfvoMxiRr3MVwra1rd8BdfCRRSappump"
CA3 = "AmwfTUgQ7w4BDiJFPZqapCFZJJP6z87Ruuh6HHDjpump"
CA4 = "HZaqG2tQp82rWueMWVAAvsVdHZh1GUXzbKFqBAdLpump"
iso = lambda h: (NOW - timedelta(hours=h)).isoformat(timespec="minutes")
FEED = {
    "alerts": [
        {"time": iso(5), "narrative": "Post-Quantum Cat (Big Tech migration statement)", "type": "EARLY PING", "ca": CA1, "mc": 34000, "source": "2128358091607642482"},
        {"time": iso(3), "narrative": "PQC catalyst: Elon 'upgrade your cryptography' post", "type": "UPDATE", "ca": CA1, "mc": 360000,
         "note": "see https://x.com/elonmusk/status/2128329942144323974"},
        {"at": iso(2), "narrative": "SAFE (for now) thesis broken; BSC copy now lead", "type": "THESIS_BROKEN", "coins": [CA2], "mc_at_alert": "~$17K"},
        {"time": iso(4), "narrative": "Pixel - Toly's new dog (Happy Hearts rescue)", "type": "EARLY", "ca": CA3, "mc": 16000},
        {"time": iso(60), "narrative": "Old story long gone", "type": "EARLY", "ca": "Mxdd" + "A" * 36 + "pump", "mc": 9000},
        {"time": iso(6), "narrative": "Dante the chimera dog", "type": "EARLY", "ca": "Dnte" + "B" * 36 + "pump", "copies_warned": [CA4]},
    ],
    "active_metas": ["Quantum on Elysium (QUBIT, Montra quantum pairs)", "Pixel Toly's dog (Happy Hearts rescue, 3 Dec)"],
    "reviewed_skipped": [
        {"time": iso(1), "items": [f"SPAM {CA4} ~207K 78m - paid shill amplification, already past early; other note"]},
        {"time": iso(1), "items": ["no address here, just chatter about nothing"]},
    ],
    "deep_dive_covered": ["LONGCAT", {"at": iso(30), "items": [f"EARLY PING sent: ZZZ {CA2} ~79K quantum"]}],
}


def tv(token="Z" * 40, symbol="ZZZ", name="Zed", theme="Other / Unthemed", age_h=1.0):
    return {"token": token, "symbol": symbol, "name": name, "theme": theme, "age_h": age_h}


def H(feed=FEED):
    return hints.Hints(feed)


def test_strong_ca_match_confirms_and_combines_story_catalyst_and_x_urls():
    h = H().match(tv(CA1, "PQC", "Post-Quantum Cat", "Tech / AI", 5), NOW)
    assert h["level"] == "strong" and h["type"] == "EARLY" and h["confirms"] and not h["risk"] and not h["faded"]
    assert "Post-Quantum Cat" in h["story"] and "catalyst" in h["story"] and "upgrade your cryptography" in h["story"]
    assert any("2128358091607642482" in u for u in h["urls"]) and any("elonmusk" in u for u in h["urls"])
    c = hints.merge_conf({"status": "UNCONFIRMED", "count": 0, "providers": [], "sources": [], "context": [], "answered": ["google_news"]}, h)
    assert c["status"] == "PARTIAL" and c["providers"] == ["narrative_watch"] and c["sources"][0]["label"] == "Narrative watch" and c["count"] == 1
    c2 = hints.merge_conf({"status": "PARTIAL", "count": 1, "providers": ["dexscreener"], "sources": [], "context": []}, h)
    assert c2["status"] == "CONFIRMED" and c2["count"] == 2 and c2["providers"] == ["dexscreener", "narrative_watch"]


def test_thesis_broken_is_a_risk_and_lowers_conviction_not_a_confirmation():
    h = H().match(tv(CA2, "SAFE", "SAFE for now"), NOW)
    assert h["level"] == "strong" and h["type"] == "THESIS_BROKEN" and h["risk"] and not h["confirms"] and "thesis broken" in h["risk_text"]
    t = {"score": 70.0, "stage": "BUILDING", "flags": [], "enrich": {"top10_pct_ex_lp": 10.0}, "confirmation": hints.merge_conf(
        {"status": "CONFIRMED", "count": 2, "providers": ["google_news", "dexscreener"], "sources": [], "context": []}, h), "hint": h}
    lvl, basis = conviction(t)
    assert lvl == "LOW" and any("thesis broke" in b for b in basis)
    assert conviction({**t, "hint": None})[0] == "HIGH"
    c = hints.merge_conf(None, h)
    assert c["providers"] == [] and c["context"] and c["status"] == "UNKNOWN"          # not counted as a source


def test_ca_found_in_free_text_and_skipped_for_risk():
    h = H().match(tv(CA4, "QACC", "Quantum Accelerationism"), NOW)
    assert h["level"] == "strong" and h["type"] in ("COPY", "SKIPPED") and h["risk"] and not h["confirms"]
    assert "paid shill" in (h["risk_text"] or "") or "copy" in (h["risk_text"] or "")
    d = H().match(tv(CA2, "ZZZ", "Zed"), NOW)                                           # newest entry for CA2 is the broken-thesis alert
    assert d["type"] == "THESIS_BROKEN"
    only_dive = hints.Hints({"deep_dive_covered": FEED["deep_dive_covered"]}).match(tv(CA2), NOW)
    assert only_dive["type"] == "EARLY" and only_dive["confirms"] is False or only_dive["type"] == "EARLY"
    assert H().match(tv("Q" * 40), NOW) is None                                         # no CA, no name: nothing


def test_weak_matches_need_whole_word_recency_and_theme_and_never_hit_generic_words():
    h = H().match(tv("N" * 40, "PIXEL", "Pixel", "Animal", 3.0), NOW)
    assert h and h["level"] == "weak" and not h["confirms"] and "matched by name" in h["story"]
    assert H().match(tv("N" * 40, "PIXEL", "Pixel", "Gaming", 3.0), NOW) is None                # theme disagrees (the story is an Animal story)
    assert H().match(tv("N" * 40, "PIXELS", "Pixels", "Animal", 3.0), NOW) is None              # whole word only: PIXELS is not PIXEL
    assert H().match(tv("N" * 40, "SAFE", "Safe", "Finance / DeFi", 0.5), NOW) is None          # generic word: ticker alone never matches
    assert hints.Hints({"active_metas": ["Elon says SAFE for now"]}).match(tv("M" * 40, "SAFE", "Safe", age_h=0.5), NOW) is None
    assert H().match(tv("N" * 40, "PIXEL", "Pixel", "Animal", 400.0), NOW) is None              # coin far older than the story
    m = H().match(tv("N" * 40, "QUBIT", "Qubit Coin", "Tech / AI", 2.0), NOW)                   # active meta ticker
    assert m and m["metas"] and "QUBIT" in m["metas"][0] and not m["confirms"]


def test_recency_fades_after_48h_and_is_never_counted():
    h = H().match(tv("Mxdd" + "A" * 36 + "pump"), NOW)
    assert h["level"] == "strong" and h["faded"] and not h["confirms"] and h["weight"] <= 0.25
    mid = hints._weight(36)
    assert 0.5 < mid < 1 and hints._weight(10) == 1.0 and hints._weight(40) < hints._weight(30)
    c = hints.merge_conf(None, h)
    assert c["providers"] == [] and c["count"] == 0


def test_generic_format_and_template_are_understood():
    g = {"metas": ["Frog summer"], "hints": [{"time": iso(2), "type": "CATALYST", "narrative": "Frog festival trending", "cas": [CA3], "urls": ["https://x.com/a/status/1"]},
                                            {"time": iso(1), "type": "SKIPPED", "note": f"{CA4} bot volume, skip", "ca": CA4}]}
    h = hints.Hints(g)
    a = h.match(tv(CA3), NOW)
    assert a["type"] == "CATALYST" and a["confirms"] and "https://x.com/a/status/1" in a["urls"]
    assert h.match(tv(CA4), NOW)["risk"] is True
    tpl = json.load(open(os.path.join(os.path.dirname(__file__), "..", "docs", "hints-template.json")))
    assert hints.Hints(tpl).entries == [] and hints.Hints(tpl).metas == []


def test_loader_is_optional_rereads_on_change_and_never_writes():
    assert hints.current(env={}) is None
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "feed.json")
        assert hints.current(p) is None                                  # missing file: feature just off
        open(p, "w").write("{not json")
        assert hints.current(p) is None                                  # unreadable: off, no crash
        json.dump({"active_metas": ["One meta"]}, open(p, "w"))
        os.utime(p, (time.time() - 100, time.time() - 100))
        before = os.stat(p).st_mtime
        a = hints.current(p)
        assert a.metas == ["One meta"] and hints.current(p) is a          # cached while unchanged
        json.dump({"active_metas": ["One meta", "Two meta"]}, open(p, "w"))
        assert hints.current(p).metas == ["One meta", "Two meta"]
        os.chmod(p, 0o444)
        hints.current(p); hints.apply({"token": "x" * 40, "symbol": "X", "name": "X"}, hints.current(p), NOW)     # works on a read-only file
        assert hints.current(env={"NARRATIVE_HINTS_PATH": p}).metas[0] == "One meta"
        os.chmod(p, 0o644)


def test_theme_boost_for_active_metas_and_header():
    h = H()
    narr = [{"narrative": "Tech / AI", "score": 40.0, "members": 1}, {"narrative": "Gaming", "score": 41.0, "members": 1}]
    rows = [{"token": "a" * 40, "symbol": "QUBIT", "name": "Qubit", "theme": "Tech / AI", "age_h": 1}]
    assert hints.boost_themes(narr, rows, h) == 1 and narr[0]["narrative"] == "Tech / AI" and narr[0]["score"] == 45.0 and narr[0]["meta_boost"] == 5
    hd = hints.header(h, [{"hint": {"level": "strong"}}, {}])
    assert hd["n_metas"] == 2 and hd["matched"] == 1 and hd["strong"] == 1 and hd["metas"][0]["label"] == "Quantum on Elysium"


def test_hints_flow_into_the_dashboard_overview_and_drawer():
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)
        feed = {"alerts": [{"time": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(), "narrative": "Doge X rides the dog meta (Elon post)", "type": "EARLY",
                            "ca": "T" * 32, "mc": 12000, "source": "2128358091607642482"}], "active_metas": ["Doge X dog meta"]}
        p = os.path.join(d, "feed.json"); json.dump(feed, open(p, "w"))
        os.environ["NARRATIVE_HINTS_PATH"] = p
        try:
            o = overview(st, d)
            s = o["signals"][0]
            assert s["hint"]["level"] == "strong" and s["card"]["hint"]["label"] == "Early ping" and s["confirmation"]["status"] == "PARTIAL"
            assert "Narrative watch" in s["card"]["line"] and o["hints"]["strong"] == 1 and o["hints"]["metas"]
            t = token_detail(st, None, "T" * 32)
            assert any("Doge X rides the dog meta" in x for x in t["plain"]["story"] + t["plain"]["why"])
            assert any(x["label"] == "Narrative watch" and "x.com" in x["url"] for x in t["plain"]["sources"])
            assert t["card"]["confirm_code"] == "PARTIAL" and any("Narrative watch" in x for x in t["thesis"]["bull"])
        finally:
            del os.environ["NARRATIVE_HINTS_PATH"]
        o = overview(st, d)
        assert "hint" not in o["signals"][0] and o["hints"] is None                       # feature is fully off without the env var


def test_no_hint_no_description_still_gets_a_real_story():
    from scanner import plain
    nv = {"what": {"source": "none"}, "confirmation": {}, "attention": [{"kind": "copycats"}], "holders": {"now": 1240, "delta_first": 180, "span_min": 90},
          "theme": {"theme": "Animal"}}
    l = plain.story_line(nv, {"chg_h1": 3, "age_h": 2.0, "metrics": {"buy_ratio_15m": 0.7}})
    assert "Animal coin" in l and "1,240 holders (+180)" in l and "70% buyers" in l and len(l) <= 120


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
