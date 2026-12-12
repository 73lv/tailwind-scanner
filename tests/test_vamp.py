import sys, os, json, tempfile
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
os.environ.setdefault("LOW_CAP_MAX", "50000")   # these fixtures use $20K-$60K caps; the window itself is tested in test_filter / test_mcap
from scanner import lore, vamp, alerts
from scanner import mcap as mc
from scanner.dashboard_data import overview, token_detail
from test_dashboard import seeded
from test_lore import T, NOW, TURL, gathered

OG_CA = "kQ7vLoHAyf8PMdBY92uZMdnHyioD9kHPj66hJGz9ORIG"


def peer(ca, sym, name, hours_ago, cap=50000.0, liq=8000.0, tweets=()):
    return {"token": ca, "symbol": sym, "name": name, "created": NOW - timedelta(hours=hours_ago), "age_h": hours_ago, "cap": cap, "liq": liq, "tweets": list(tweets)}


ME = {"token": "M" * 44, "symbol": "PQC", "name": "Post-Quantum Cat", "created": NOW - timedelta(hours=9), "tweets": []}


def test_a_later_coin_with_the_same_name_is_a_vamp_of_the_earliest():
    r = vamp.detect(ME, [peer(OG_CA, "PQC", "Post-Quantum Cat", 14, cap=305000.0), peer("B" * 44, "PQC", "Post Quantum Cat", 11)], None)
    assert r["role"] == "vamp" and r["og"]["ca"] == OG_CA and r["og"]["short"] == "kQ7v…ORIG" and r["og"]["cap"] == 305000.0     # the earliest of the cluster is the OG
    assert "same ticker" in r["basis"] and r["og"]["url"].endswith(OG_CA)
    assert vamp.detect({**ME, "name": "Post-Quantum Kitty", "symbol": "PQK"}, [peer(OG_CA, "PQC", "Post-Quantum Cat", 14)], None)["role"] is None   # similar but not the same ticker or name


def test_the_first_launched_is_the_og_and_keeps_its_copy_count():
    r = vamp.detect({**ME, "created": NOW - timedelta(hours=14)}, [peer("A" * 44, "PQC", "Post-Quantum Cat", 9), peer("B" * 44, "PQC", "Post-Quantum Cat", 5), peer("C" * 44, "ZZZ", "Unrelated", 6)], None)
    assert r["role"] == "og" and [c["ca"] for c in r["copies"]] == ["A" * 44, "B" * 44]


def test_the_same_cited_post_counts_and_a_bare_ticker_clash_or_a_dead_original_does_not():
    me = {**ME, "symbol": "NEWX", "name": "Totally New", "tweets": [TURL]}
    assert vamp.detect(me, [peer(OG_CA, "OLDY", "Something Else", 20, tweets=[TURL])], None)["basis"] == ["same cited post"]
    assert vamp.detect(ME, [peer(OG_CA, "PQC", "pqc.market", 200)], None)["role"] is None                                  # same ticker, unrelated name: not a vamp
    assert vamp.detect(ME, [peer(OG_CA, "PQC", "Post-Quantum Cat", 14, cap=300.0, liq=50.0)], None)["role"] is None         # a dead mint is not an original
    assert vamp.detect(ME, [peer(OG_CA, "PQC", "Post-Quantum Cat", 9.01)], None)["role"] is None                           # launched within 2 minutes: not "after"


def test_search_results_feed_the_detection_with_launch_times():
    found = [{"ca": OG_CA, "symbol": "PQC", "name": "Post-Quantum Cat", "created_at": (NOW - timedelta(hours=14)).isoformat(), "mcap": 304637.0, "liq": 34000.0, "url": "https://dexscreener.com/solana/" + OG_CA, "src": "Jupiter search"}]
    r = vamp.detect(ME, [], found)
    assert r["role"] == "vamp" and r["og"]["src"] == "Jupiter search"


def _vamp_view(**kw):
    peers = [peer(OG_CA, "PQC", "Post-Quantum Cat", 14, cap=304637.0)]
    rec, _ = gathered()
    return lore.assess(T(**kw), rec, None, NOW, comps=peers, copycats=0)


def test_the_thesis_names_the_original_with_mcap_and_short_ca_and_links_to_it():
    a = _vamp_view()
    v = a["vamp"]
    assert v["role"] == "vamp" and v["badge"] == "Vamp" and v["og"]["symbol"] == "PQC"
    assert "chatter on x" not in a["writeup"]["thesis"] and "so i think" not in a["writeup"]["thesis"] and "survives Q-day" not in a["writeup"]["thesis"]
    assert "vamp of" not in a["writeup"]["thesis"].lower() and "check the ca" not in a["writeup"]["thesis"].lower()                          # vamp is the card badge, not a thesis line
    og = next(s for s in a["sources"] if s["kind"] == "og")
    assert og["url"].endswith(OG_CA) and og["label"] == "Original $PQC" and "CA kQ7v…ORIG" in og["title"]                     # the CA lives on the link
    assert a["sources"][0]["kind"] == "post" and "OG" not in a["sources"][0]["label"] and all("OG" not in s["label"] for s in a["sources"])
    assert a["thesis"]["kills"][0].startswith("Attention flows to the OG: $PQC") and a["thesis"]["play"] == "$PQC is the play on it."
    assert "only coin with this name" not in a["thesis"]["play"]
    assert len(a["story"]) <= 3 and "-old" not in " ".join(a["story"])                                                    # still no age phrases in the thesis


def test_the_og_is_marked_and_the_copycat_count_is_kept():
    rec, _ = gathered()
    peers = [peer("A" * 44, "PQC", "Post-Quantum Cat", 5), peer("B" * 44, "PQC", "Post-Quantum Cat", 2)]
    a = lore.assess(T(age_h=20.0), rec, None, NOW, comps=peers, copycats=2)
    v = a["vamp"]
    assert v["role"] == "og" and v["badge"] == "OG" and v["copies_n"] == 2  # OG badge stays on the card; the thesis no longer repeats an OG clause
    assert any(k.startswith("Vamps split the attention: 2 copies") for k in a["thesis"]["kills"]) and "vamp" not in a["thesis"]["play"]
    assert any(w.startswith("First mover") for w in a["thesis"]["why"])
    solo = lore.assess(T(), rec, None, NOW, comps=[], copycats=0)["vamp"]
    assert solo["role"] is None and solo["badge"] is None and solo["line"] is None


def _search_http(jup_list=None, jup_status=200, gt=None, calls=None):
    def f(url, **k):
        calls.append(url) if calls is not None else None
        if "jup.ag" in url:
            return jup_status, json.dumps(jup_list or [])
        if "geckoterminal" in url:
            return (200, json.dumps(gt)) if gt else (429, "")
        return 404, ""
    return f


def test_gather_looks_the_ticker_and_name_up_on_jupiter_then_geckoterminal():
    jl = [{"id": OG_CA, "symbol": "PQC", "name": "Post-Quantum Cat", "mcap": 304637.0, "liquidity": 34000.0, "firstPool": {"createdAt": "2026-12-03T03:42:05Z"}, "launchpad": "pump.fun"},
          {"id": "9" * 44, "symbol": "PQC", "name": "pqc.market", "mcap": 327000.0, "firstPool": {"createdAt": "2026-10-08T02:42:29Z"}},        # same ticker, other project
          {"id": "8" * 44, "symbol": "NOPE", "name": "Nope", "mcap": 1.0}]
    peers, fail = lore.search_peers({"token": "M" * 44, "symbol": "PQC", "name": "Post-Quantum Cat"}, None) if False else (None, None)
    old = lore.HTTP
    try:
        calls = []
        lore.HTTP = _search_http(jl, calls=calls)
        peers, fail = lore.search_peers({"token": "M" * 44, "symbol": "PQC", "name": "Post-Quantum Cat"}, None)
        assert fail is None and [p["ca"] for p in peers] == [OG_CA] and peers[0]["src"] == "Jupiter search" and peers[0]["created_at"] == "2026-12-03T03:42:05Z"
        assert len([u for u in calls if "jup.ag" in u]) == 2 and not any("geckoterminal" in u for u in calls)
        gt = {"data": [{"attributes": {"address": "POOL", "pool_created_at": "2026-12-03T03:42:05Z", "market_cap_usd": "304637", "reserve_in_usd": "34000"},
                        "relationships": {"base_token": {"data": {"id": "solana_" + OG_CA}}}}],
              "included": [{"id": "solana_" + OG_CA, "attributes": {"address": OG_CA, "symbol": "PQC", "name": "Post-Quantum Cat"}}]}
        calls.clear()
        lore.HTTP = _search_http(jup_status=503, gt=gt, calls=calls)
        peers, fail = lore.search_peers({"token": "M" * 44, "symbol": "PQC", "name": "Post-Quantum Cat"}, None)
        assert fail is None and peers[0]["ca"] == OG_CA and peers[0]["src"] == "GeckoTerminal search" and peers[0]["mcap"] == 304637.0
        lore.HTTP = _search_http(jup_status=503, gt=None)
        peers, fail = lore.search_peers({"token": "M" * 44, "symbol": "PQC", "name": "Post-Quantum Cat"}, None)
        assert peers == [] and "Jupiter search HTTP 503" in fail and "GeckoTerminal search HTTP 429" in fail                    # reported, never raised
    finally:
        lore.HTTP = old


def test_telegram_header_and_buttons_show_vamp_and_og():
    rec, _ = gathered()
    def msg(comps, copycats, **kw):
        lv = lore.assess(T(**kw), rec, None, NOW, comps=comps, copycats=copycats)
        th = {"ca": "M" * 44, "headline": "h", "conviction": "MEDIUM", "conviction_basis": ["score 55"], "bull": ["b"], "bear": ["r"], "invalidate": ["Liquidity falls below $30K"],
              "theme_context": {"theme": "Tech / AI", "primary": {"rank": 1, "of": 3, "label": "RISING", "velocity": {}}}, "profile": {}}
        v = {"token": "M" * 44, "symbol": "PQC", "name": "PQC", "pool": "P", "price": 1.0, "score": 55.0, "stage": "BUILDING", "liq": 50000.0, "age_h": kw.get("age_h", 9.0), "flags": [], "chg": {"h1": 12.0},
             "vol": {"h1": 20000.0, "h6": 40000.0}, "metrics": {}, "enrich": {"holder_count": 900}, "thesis": th, "narrative": None, "lore": lv, "cap_usd": 60000.0, "cap_kind": "MCap", "cap_status": "early"}
        return alerts.telegram_message(alerts.make_card(v), "new_cross")
    m = msg([peer(OG_CA, "PQC", "Post-Quantum Cat", 14, cap=304637.0)], 0)
    head = m["text"].split("\n")[0]
    assert "· ⏱ 9h · 🧛 Vamp of $PQC" in head and "vamp of $PQC ($305K), so check the ca." not in m["text"] and "<b>Thesis:</b>" not in m["text"] and "<b>Lead:</b>" not in m["text"]
    assert any(b["text"] == "↩ Original $PQC" and b["url"].endswith(OG_CA) for row in m["buttons"] for b in row)
    m2 = msg([peer("A" * 44, "PQC", "Post-Quantum Cat", 5), peer("B" * 44, "PQC", "Post-Quantum Cat", 2)], 2, age_h=20.0)
    assert "· 👑 OG · 2 vamps" in m2["text"].split("\n")[0]


def test_dashboard_rows_and_detail_carry_the_vamp_badge():
    html = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "dashboard", "index.html"), encoding="utf-8").read()
    assert "${vampB((s.card.lore||{}).vamp)}" in html and ("${vampB(((d.lore||{}).vamp))}" in html or "${vampB(L.vamp)}" in html) and 'og:"↩ "' in html
    assert html.index("ageB(d.age_h)") < html.index("vampB(L.vamp)")
    with tempfile.TemporaryDirectory() as d:
        st = seeded(d)
        assert overview(st, d)["signals"][0]["card"]["lore"]["vamp"]["role"] is None
        det = token_detail(st, None, "T" * 32, live=False)
        assert "vamp" in det["lore"]



def test_a_vamp_that_already_holds_3x_the_originals_liquidity_is_displaced():
    me = dict(ME, liq=30_000.0)
    r = vamp.detect(me, [peer(OG_CA, "PQC", "Post-Quantum Cat", 14, cap=305000.0, liq=10_000.0)], None)
    assert r["role"] == "vamp" and r["displaced"] is True and r["og"]["liq"] == 10_000.0     # exactly 3x counts
    r = vamp.detect(dict(me, liq=29_999.0), [peer(OG_CA, "PQC", "Post-Quantum Cat", 14, cap=305000.0, liq=10_000.0)], None)
    assert r["role"] == "vamp" and r["displaced"] is False                                   # just under 3x is a plain vamp
    r = vamp.detect(dict(ME, liq=None), [peer(OG_CA, "PQC", "Post-Quantum Cat", 14, cap=305000.0, liq=10_000.0)], None)
    assert r["displaced"] is False                                                           # unknown liquidity never counts as displaced
    r = vamp.detect(me, [peer(OG_CA, "PQC", "Post-Quantum Cat", 14, cap=305000.0, liq=None)], None)
    assert r["displaced"] is False
    og = vamp.detect(ME, [peer("B" * 44, "PQC", "Post-Quantum Cat", 5)], None)
    assert og["role"] == "og" and "displaced" not in og                                      # only a vamp carries the flag


def test_assess_passes_the_coins_liquidity_to_the_vamp_check():
    rec, _ = gathered()
    og = peer(OG_CA, "PQC", "Post-Quantum Cat", 14, cap=305000.0, liq=10_000.0)
    big = lore.assess(T(liq=40_000.0), rec, None, NOW, comps=[og], copycats=1)["vamp"]
    small = lore.assess(T(liq=12_000.0), rec, None, NOW, comps=[og], copycats=1)["vamp"]
    assert big["role"] == small["role"] == "vamp" and big["displaced"] is True and small["displaced"] is False


def test_displaced_vamp_passes_the_filter_and_a_plain_vamp_is_junk():
    from scanner import filter as filt
    coin = {"liq": 8_000, "cap_usd": 8_000, "narr_strength": "STRONG"}
    plain = {"role": "vamp", "displaced": False, "og": {"ca": OG_CA}}
    assert filt.REASON_VAMP in filt.classify(coin, vamp=plain)["junk_reasons"]
    assert filt.classify(coin, vamp=dict(plain, displaced=True))["junk_reasons"] == []
    assert filt.classify(coin, vamp={"role": "og", "copies": []})["junk_reasons"] == [] and filt.classify(coin, vamp={"role": None})["junk"] is False
    assert filt.REASON_VAMP in filt.classify({**coin, "lore_view": {"vamp": plain}})["junk_reasons"]       # found on the row's lore_view too
    assert filt.REASON_VAMP in filt.classify({**coin, "card": {"lore": {"vamp": plain}}})["junk_reasons"]  # and on the card's lore (carries 'displaced' too)


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
