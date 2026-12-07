"""Smart wallets: auto list building, LP / bot exclusion, manual merge, boost, dump -> junk, neutral cases. CoinGecko is mocked."""
import sys, os, json, tempfile
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import smartwallets as sw
from scanner import filter as filt
from scanner import writeup
from scanner.store import Store

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
ALPH = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def addr(i: int) -> str:
    return (ALPH[i % 58] * 3 + ALPH[(i * 7) % 58] * 41)[:44]


def trader(a, buy=None, sell=3000.0, real=2000.0, unreal=500.0, bc=5, sc=3, bought=1e6, sold=None, avg=0.0001, **kw):
    sold = bought * 0.9 if sold is None else sold
    buy = 1000.0 + (sum(map(ord, a)) % 97) * 40 if buy is None else buy        # distinct amounts: equal buys would look like a bundle
    return {"address": a, "realized_pnl_usd": str(real), "unrealized_pnl_usd": str(unreal), "token_balance": "0", "average_buy_price_usd": str(avg),
            "total_buy_count": bc, "total_sell_count": sc, "total_buy_token_amount": str(bought), "total_sell_token_amount": str(sold),
            "total_buy_usd": str(buy), "total_sell_usd": str(sell), **kw}


class Fake:
    """Stands in for CoinGeckoOnchain: counts calls, records paths, never touches the network."""
    mode = "coingecko-pro"

    def __init__(self, pools=None, traders=None):
        self.calls, self.log, self.pools, self.traders = 0, [], pools or [], traders or {}

    def get(self, path, **kw):
        self.calls += 1
        self.log.append((path, kw))
        if path.endswith("trending_pools") or path.endswith("/pools"):
            return {"data": self.pools} if "trending" in path else {"data": []}
        if "/top_traders" in path:
            tok = path.split("/tokens/")[1].split("/")[0]
            t = self.traders.get(tok)
            return None if t is None else {"data": {"attributes": {"traders": t}}}
        return None


def pool_row(tok, cap=800_000, age_d=3, price=0.001):
    return {"attributes": {"address": "pool" + tok, "market_cap_usd": str(cap), "fdv_usd": str(cap), "base_token_price_usd": str(price),
                           "pool_created_at": (NOW - timedelta(days=age_d)).isoformat().replace("+00:00", "Z")},
            "relationships": {"base_token": {"data": {"id": "solana_" + tok}}}}


def store():
    return Store(os.path.join(tempfile.mkdtemp(), "t.db"))


def winners_fixture():
    toks = [addr(100 + i) for i in range(4)]
    W1, W2, W3, LP, BOT, INFRA, POOR, LATE = (addr(i) for i in range(1, 9))
    tr = {}
    for i, t in enumerate(toks):
        rows = [trader(INFRA)]                                                  # in every token's list, qualifies everywhere: infrastructure
        rows.append(trader(LP, label="LP"))
        rows.append(trader(BOT, bc=400, sc=300))                                # huge tx count
        rows.append(trader(POOR, buy=1000, real=600, unreal=-300))              # ROI under 1.0
        rows.append(trader(LATE, avg=0.0009))                                   # bought near the current price 0.001: not early
        if i < 3:
            rows.append(trader(W1))
        if i in (0, 2):
            rows.append(trader(W2))
        if i == 1:
            rows.append(trader(W3))                                             # one win only
        tr[t] = rows
    return toks, tr, dict(W1=W1, W2=W2, W3=W3, LP=LP, BOT=BOT, INFRA=INFRA, POOR=POOR, LATE=LATE)


def test_list_building_and_exclusions():
    toks, tr, A = winners_fixture()
    c = Fake(pools=[pool_row(t) for t in toks], traders=tr)
    st = store()
    out = sw.build_auto(st, c, NOW, max_calls=10)
    got = {a: m for a, m in sw.wallet_map(st).items()}
    assert set(got) == {A["W1"], A["W2"]}, got                                  # 2+ winners only; W3 had one win
    assert got[A["W1"]]["wins"] == 3 and got[A["W2"]]["wins"] == 2 and got[A["W1"]]["score"] > got[A["W2"]]["score"]
    assert all(m["source"] == "auto" for m in got.values())
    for bad in ("LP", "BOT", "INFRA", "POOR", "LATE", "W3"):
        assert A[bad] not in got, bad
    assert out["winners"] == 4 and out["wallets"] == 2 and out["calls"] == c.calls and c.calls <= 10


def test_bundled_wallets_are_excluded():
    toks, tr, A = winners_fixture()
    B = [addr(40 + i) for i in range(3)]
    for t in toks[:2]:                                                          # three wallets with the same ~$9.1K buy in two winners: a bundle
        tr[t] = tr[t] + [trader(b, buy=9125 + i * 3, real=3000, unreal=0) for i, b in enumerate(B)]
    c = Fake(pools=[pool_row(t) for t in toks], traders=tr)
    st = store()
    sw.build_auto(st, c, NOW, max_calls=10)
    got = set(sw.wallet_map(st))
    assert not (set(B) & got) and A["W1"] in got
    assert sw.bundled([trader(b, buy=9125 + i) for i, b in enumerate(B)] + [trader(addr(50), buy=9125 * 2)]) == set(B)
    assert sw.bundled([trader(addr(51), buy=9000), trader(addr(52), buy=9100)]) == set()


def test_build_respects_call_cap_and_refresh_interval():
    toks, tr, _ = winners_fixture()
    c = Fake(pools=[pool_row(t) for t in toks], traders=tr)
    st = store()
    out = sw.build_auto(st, c, NOW, max_calls=4)                                # 2 pool lists + 2 winners
    assert out["calls"] == 4 and out["winners_fetched"] == 2
    c2 = Fake(pools=[pool_row(t) for t in toks], traders=tr)
    env = {"SMART_ENABLED": "true"}
    r = sw.refresh(st, c2, NOW + timedelta(hours=1), env=env)                   # built 1h ago: no rebuild, no calls
    assert r["built"] is False and c2.calls == 0
    r = sw.refresh(st, c2, NOW + timedelta(hours=7), env=env)
    assert r["built"] is True and c2.calls > 0


def test_old_or_small_pools_are_not_winners():
    c = Fake(pools=[pool_row(addr(200), cap=100_000), pool_row(addr(201), age_d=200)], traders={})
    assert sw._pool_winners(c, NOW) == []


def test_manual_merge():
    st = store()
    d = tempfile.mkdtemp()
    f = os.path.join(d, "w.txt")
    a, b, c_ = addr(11), addr(12), addr(13)
    open(f, "w").write(f"# comment\n{a},adam-1\n{b}\nnot-an-address,x\n")
    st.db.executescript(sw.SCHEMA)
    st.db.execute("INSERT INTO smart_wallets VALUES(?,?,?,?,?,?)", (a, None, "auto", 22.0, 2, "x"))     # an auto row for the same wallet
    env = {"SMART_WALLETS": f"{c_},from-env; {a},ignored-dup"}
    n = sw.sync_manual(st, env, path=f)
    m = sw.wallet_map(st)
    assert n == 3 and set(m) == {a, b, c_}
    assert m[a]["source"] == "manual" and m[a]["label"] == "adam-1" and m[b]["label"] is None and m[c_]["label"] == "from-env"
    sw.sync_manual(st, {}, path=f)                                              # env var removed: that manual wallet goes away
    assert set(sw.wallet_map(st)) == {a, b}
    toks, tr, A = winners_fixture()
    os.environ["SMART_WALLETS_FILE"] = f
    try:
        sw.build_auto(st, Fake(pools=[pool_row(t) for t in toks], traders=tr), NOW)     # auto rebuild never touches or duplicates manual rows
    finally:
        os.environ.pop("SMART_WALLETS_FILE", None)
    m = sw.wallet_map(st)
    assert m[a]["source"] == "manual" and m[b]["source"] == "manual" and A["W1"] in m


def test_repo_manual_file_is_valid():
    got = sw.manual_wallets({}, path=sw.MANUAL_FILE)
    assert len(got) == 6 and [l for _, l in got] == [f"adam-{i}" for i in range(1, 7)]


def wallets3():
    return {addr(21): {"label": "adam-1", "source": "manual"}, addr(22): {"label": None, "source": "auto"}, addr(23): {"label": None, "source": "auto"}}


def test_evaluate_actions():
    w = wallets3()
    s = sw.evaluate([trader(addr(21), sold=0), trader(addr(22), sold=2e5), trader(addr(23), sold=9.5e5), trader(addr(99)), trader(addr(21), buy=1)], w)
    assert s["buyers"] == 3 and s["holders"] == 2 and s["sellers"] == 1 and s["net"] == 1
    assert {x["action"] for x in s["wallets"]} == {"holding", "sold"} and s["wallets"][0]["label"] == "adam-1"
    assert "…" in s["wallets"][0]["address"] and len(s["wallets"][0]["address"]) == 9
    assert sw.is_boost(s) and not sw.is_dump(s)


def test_boost_sorts_ahead_inside_the_tier_only():
    base = {"narr_strength": "EMERGING", "vol_h1": 1000}
    smart_in = {"holders": 2, "sellers": 0, "buyers": 2, "net": 2}
    a, b = {**base, "token": "a"}, {**base, "token": "b", "vol_h1": 10, "smart": smart_in}
    assert sorted([a, b], key=filt.sort_key)[0]["token"] == "b"                 # smart money in beats a bigger 1h volume
    strong = {"narr_strength": "STRONG", "vol_h1": 1}
    assert sorted([b, strong], key=filt.sort_key)[0] is strong                  # never jumps a strength tier
    thin_in = {"narr_strength": "THIN", "vol_h1": 1, "smart": smart_in}
    assert sorted([thin_in, a], key=filt.sort_key)[0] is a


def test_dump_is_junk_and_neutral_is_not():
    clean = {"liq": 50_000, "narr_strength": "EMERGING", "enrich": {}}
    dumped = {"buyers": 2, "holders": 0, "sellers": 2, "net": -2, "wallets": []}
    c = filt.classify({**clean, "smart": dumped})
    assert c["junk"] and c["junk_reasons"] == [filt.REASON_SMART_SOLD] == ["smart wallets sold"]
    assert filt.classify({**clean, "smart": {"buyers": 2, "holders": 1, "sellers": 1, "net": 0}})["junk"]       # an even split is not smart money in
    mixed = {"buyers": 3, "holders": 2, "sellers": 1, "net": 1}
    assert filt.classify({**clean, "smart": mixed})["junk"] is False            # holders outnumber sellers
    for neutral in (None, {}, {"buyers": 0, "holders": 0, "sellers": 0, "net": 0, "wallets": []}):
        assert filt.classify({**clean, "smart": neutral})["junk"] is False and not sw.is_boost(neutral) and not sw.is_dump(neutral)
    assert filt.classify(clean)["junk"] is False
    shown, cnt = filt.select([{"token": "x", **clean, "smart": dumped}, {"token": "y", **clean}], show_all=False)
    assert [c["token"] for c in shown] == ["y"] and cnt["junk"] == 1


def row(tok, score=50):
    return {"token": tok, "sig": {"score": score}}


def test_collect_checks_caches_and_caps_calls():
    st = store()
    w = wallets3()
    st.db.executescript(sw.SCHEMA)
    for a, m in w.items():
        if m["source"] == "auto":                                                      # the manual wallet comes in through the env var, like in production
            st.db.execute("INSERT INTO smart_wallets VALUES(?,?,?,?,?,?)", (a, m["label"], m["source"], 20.0, 2, "x"))
    toks = [addr(300 + i) for i in range(5)]
    tr = {toks[0]: [trader(addr(21), sold=0), trader(addr(22), sold=0)],           # smart money in
          toks[1]: [trader(addr(21), sold=1e6), trader(addr(23), sold=1e6)],       # smart wallets sold
          toks[2]: [trader(addr(77))],                                             # none found
          toks[3]: None,                                                           # API failure
          toks[4]: [trader(addr(22), sold=0)]}
    c = Fake(traders=tr)
    env = {"SMART_AUTO": "false", "SMART_MAX_CHECKS": "4", "SMART_WALLETS": f"{addr(21)},adam-1", "SMART_WALLETS_FILE": os.devnull}
    rows = [row(t, 90 - i) for i, t in enumerate(toks)]
    s = sw.collect(st, c, rows, NOW, env=env)
    assert s["calls"] == c.calls == 4 and s["checked"] == 3 and s["failed"] == 1       # capped at 4 fresh lookups, 5th coin waits
    assert s["boosted"] == 1 and s["dumped"] == 1
    assert sw.is_boost(rows[0]["smart"]) and sw.is_dump(rows[1]["smart"]) and rows[2]["smart"]["buyers"] == 0
    assert rows[3].get("smart") is None and rows[4].get("smart") is None              # failure / not reached: neutral
    assert all(kw.get("traders") == 50 and kw.get("sort") == "total_buy_usd_desc" for p, kw in c.log)
    rows2 = [row(t, 90 - i) for i, t in enumerate(toks)]
    s2 = sw.collect(st, c, rows2, NOW, env=env)                                         # second scan: the three good results are cached
    assert s2["cached"] == 3 and s2["calls"] == 2 and rows2[0]["smart"] == rows[0]["smart"]
    assert sw.cached(st, toks[1])["sellers"] == 2
    assert sw.card_view(rows[0]["smart"])["tone"] == "in" and sw.card_view(rows[1]["smart"])["tone"] == "out" and sw.card_view(rows[2]["smart"]) is None


def test_no_wallets_no_calls_and_disabled():
    st = store()
    c = Fake(traders={addr(1): [trader(addr(2))]})
    s = sw.collect(st, c, [row(addr(1))], NOW, env={"SMART_AUTO": "false", "SMART_WALLETS_FILE": os.devnull})
    assert c.calls == 0 and s["tracked"] == 0
    c = Fake()
    assert sw.collect(st, c, [row(addr(1))], NOW, env={"SMART_ENABLED": "false"})["enabled"] is False and c.calls == 0


def test_thesis_mentions_smart_money_only_when_true():
    t = {"buys_h1": 12, "sells_h1": 5, "vol_h1": 20_000}
    base = writeup._signs(t, None)
    assert base and "smart" not in base
    s = writeup._signs({**t, "smart": {"buyers": 3, "holders": 3, "sellers": 0, "net": 3}}, None)
    assert s.startswith("there's signs of smart money, 3 tracked wallets hold it, and real buying") and "last hour" in s
    assert writeup._signs({**t, "smart": {"buyers": 1, "holders": 1, "sellers": 0, "net": 1}}, None).startswith("there's signs of smart money, 1 tracked wallet holds it")
    for smart in ({"buyers": 2, "holders": 0, "sellers": 2, "net": -2}, {"buyers": 0, "holders": 0, "sellers": 0, "net": 0}, None):
        assert writeup._signs({**t, "smart": smart}, None) == base
    assert writeup._signs({"smart": {"buyers": 2, "holders": 2, "sellers": 0, "net": 2}}, None) == "there's signs of smart money, 2 tracked wallets hold it"
    for banned in ("memecoin", "meme coin", "why now", "holds if", "dies if"):
        assert banned not in s.lower()


if __name__ == "__main__":
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); print("ok", n)
