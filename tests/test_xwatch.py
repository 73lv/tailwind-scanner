"""X watchlist: query batching, matching, catalyst vs mention, no-token no-op, no Telegram source."""
import sys, os, json, tempfile, re
os.environ["THESIS_PUMP_X_ONLY"] = "0"      # these tests cover the generic thesis pipeline; the pump.fun-X-link-only rule is tested in test_alpha_pump.py
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import xwatch, confirm, signals, writeup, lore
from scanner.store import Store
from test_confirm import Net
from test_lore import T, NOW, MINT, TURL, gathered

N = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def test_watchlist_has_the_57_accounts_and_bezos():
    assert len(xwatch.WATCH_ACCOUNTS) == 57
    assert len(set(h.lower() for h in xwatch.WATCH_ACCOUNTS)) == 57
    assert {"Reuters", "AP", "CNBC", "WSJ", "BBCWorld", "FoxNews", "CNN", "ABC"} <= set(xwatch.WATCH_ACCOUNTS)
    assert "JeffBezos" in xwatch.WATCH_ACCOUNTS and "blueorigin" in xwatch.WATCH_ACCOUNTS
    assert "elonmusk" in xwatch.WATCH_ACCOUNTS


def test_query_batches_stay_under_the_length_limit_and_cover_every_account():
    qs = xwatch.watch_queries()
    assert qs and all(len(q) <= xwatch.MAX_QUERY for q in qs)
    joined = " ".join(qs)
    for h in xwatch.WATCH_ACCOUNTS:
        assert f"from:{h}" in joined
    tight = xwatch.watch_queries(xwatch.WATCH_ACCOUNTS, limit=80)
    assert len(tight) > len(qs) and all(len(q) <= 80 for q in tight)
    # a few requests per scan: one per batch (cached 6h)
    assert 2 <= len(qs) <= 6


def test_mention_matching_needs_ca_cashtag_or_multiword_name():
    mint = "SoLmintAddress1111111111111111111111111111"
    assert xwatch.mention_why(f"buy {mint} now", "Post-Quantum Cat", "PQC", mint) == "contract address"
    assert xwatch.mention_why("aping $PQC today", "Post-Quantum Cat", "PQC", mint) == "cashtag $PQC"
    assert xwatch.mention_why("Post-Quantum Cat is flying", "Post-Quantum Cat", "PQC", mint) == "name “Post-Quantum Cat”"
    # bare ticker / generic single-word name / common words: no match
    assert xwatch.mention_why("PQC is pumping on solana", "Post-Quantum Cat", "PQC", None) is None
    assert xwatch.mention_why("cat video goes viral", "Cat", "CAT", None) is None
    assert xwatch.mention_why("gold hits a new high", "Gold", "GOLD", None) is None


def test_catalyst_vs_mention_distinction():
    elon = "We need quantum security now, the threat is real."
    kws = ["quantum", "security"]
    # does not name the coin, but 2 of its story words are in the post
    why = xwatch.catalyst_why(elon, "Post-Quantum Cat", "PQC", "Tech / AI", kws)
    assert why and why.startswith("catalyst:") and "quantum" in why and "security" in why
    # one shared word is not enough (strict relevance) ...
    assert xwatch.catalyst_why(elon, "Post-Quantum Cat", "PQC", "Tech / AI") is None
    assert xwatch.catalyst_why(elon, "Post-Quantum Cat", "PQC", "Tech / AI", ["quantum"]) is None
    # ... unless the post was pushed for this very coin
    assert xwatch.catalyst_why(elon, "Post-Quantum Cat", "PQC", "Tech / AI", ["quantum"], matched=True)
    # a cashtag is a mention, never a catalyst
    assert xwatch.catalyst_why("quantum security is why I bought $PQC", "Post-Quantum Cat", "PQC", "Tech / AI", kws) is None
    assert xwatch.mention_why("quantum security is why I bought $PQC", "Post-Quantum Cat", "PQC", None)
    # generic greeting does not match a 'Good Dog' coin; the theme label alone never matches
    assert xwatch.catalyst_why("good morning everyone", "Good Dog", "GOOD", "Animal") is None
    assert xwatch.catalyst_why("tech and ai are everywhere", "Zorb", "ZRB", "Tech / AI") is None


def test_for_coin_splits_mentions_and_catalysts_and_shapes_evidence():
    posts = [
        {"id": "11", "handle": "elonmusk", "text": "We need quantum security now.", "created_at": (N - timedelta(hours=2)).isoformat(), "likes": 9000, "views": 100000},
        {"id": "22", "handle": "WatcherGuru", "text": "New gem $PQC just listed", "created_at": (N - timedelta(hours=1)).isoformat(), "likes": 10, "views": 500},
        {"id": "33", "handle": "nypost", "text": "unrelated sports news", "created_at": (N - timedelta(hours=3)).isoformat()},
        {"id": "44", "handle": "elonmusk", "text": "old quantum post", "created_at": (N - timedelta(days=5)).isoformat()},
    ]
    out = xwatch.for_coin({"name": "Post-Quantum Cat", "symbol": "PQC", "token": "mint", "theme": "Tech / AI", "keywords": ["quantum", "security"]}, now=N, posts=posts)
    assert len(out["mentions"]) == 1 and out["mentions"][0]["handle"] == "WatcherGuru" and out["mentions"][0]["kind"] == "mention"
    assert out["mentions"][0]["label"] == "X post by @WatcherGuru"
    assert out["mentions"][0]["url"] == "https://x.com/WatcherGuru/status/22"
    assert out["mentions"][0]["likes"] == 10 and out["mentions"][0]["created_at"]
    assert len(out["catalysts"]) == 1 and out["catalysts"][0]["handle"] == "elonmusk" and out["catalysts"][0]["kind"] == "catalyst"
    assert "44" not in (out["catalysts"][0]["id"],)  # older than 48h dropped
    assert all(x["id"] != "33" for x in out["mentions"] + out["catalysts"])


def test_no_token_is_a_clean_noop():
    xwatch.STATE.update({"posts": [{"id": "1"}], "status": {}})
    st = xwatch.refresh(store=None, fetch=True, env={}, now=N)
    assert st["ok"] is False and st["n"] == 0 and st["line"] == "X watchlist: needs X API key" and st["requests"] == 0
    assert xwatch.STATE["posts"] == []
    assert xwatch.status_line() == "X watchlist: needs X API key"
    # nothing explodes when matching
    assert xwatch.for_coin({"name": "X", "symbol": "X", "token": "t"}) == {"mentions": [], "catalysts": []}


def test_refresh_batches_requests_parses_posts_and_caches(monkeypatch=None):
    users = [{"id": "1", "username": "elonmusk", "name": "Elon"}, {"id": "2", "username": "WatcherGuru", "name": "WG"}]
    payload = json.dumps({"data": [
        {"id": "99", "text": "quantum security matters", "created_at": (N - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
         "author_id": "1", "public_metrics": {"like_count": 5, "impression_count": 50}},
    ], "includes": {"users": users}})
    net = Net({"api.x.com/2/tweets/search/recent": (200, payload)})
    confirm._http_get = net
    confirm._last.clear()
    d = tempfile.mkdtemp()
    store = Store(os.path.join(d, "s.db"))
    st = xwatch.refresh(store, fetch=True, env={"X_BEARER_TOKEN": "test-token"}, now=N)
    assert st["ok"] and st["n"] == 1 and st["requests"] == len(xwatch.watch_queries())
    assert xwatch.STATE["posts"][0]["handle"] == "elonmusk" and "quantum" in xwatch.STATE["posts"][0]["text"]
    # Authorization is a header, the token must not appear in recorded URLs
    assert all("test-token" not in (u or "") for u, _ in net.calls)
    n1 = len(net.calls)
    st2 = xwatch.refresh(store, fetch=True, env={"X_BEARER_TOKEN": "test-token"}, now=N)
    assert st2.get("cached") and len(net.calls) == n1  # 6h cache, no extra requests
    # confirm provider attaches x_watch
    res = confirm.Sources(store, None, env={"X_BEARER_TOKEN": "test-token"}, now=N).check(
        {"token": "kQ7vLoHAyf8PMdBY92uZMdnHyioD9kHPj66hJGz9CBD", "symbol": "PQC", "name": "Post-Quantum Cat", "theme": "Tech / AI", "keywords": ["quantum", "security"]}
    )
    assert res["x_watch"]["catalysts"] and res["x_watch"]["catalysts"][0]["handle"] == "elonmusk"
    assert "x_watch" in (res["providers"] or []) or res["x_watch"]["catalysts"]


def test_telegram_is_not_a_narrative_source():
    assert not hasattr(signals, "CHANNELS") and not hasattr(signals, "parse_tg") and not hasattr(signals, "tg_mentions")
    src = Path_read = open(os.path.join(os.path.dirname(os.path.dirname(__file__)), "scanner", "signals.py"), encoding="utf-8").read()
    assert "t.me" not in src and "telegram" not in src.lower()
    assert "telegram" not in confirm.PROVIDERS and "telegram" not in confirm.CHEAP
    assert "x_watch" in confirm.PROVIDERS and "x_watch" in confirm.CHEAP
    # a telegram social item is never an X post
    ev = {"social": [{"kind": "telegram", "title": "Mentioned in 3 public Telegram channels", "about": True}]}
    assert writeup.x_posts(ev) == []                            # only X posts are thesis input


def test_thesis_comes_from_the_x_posts_and_skips_the_coins_own_account():
    ev = {
        "post": {"text": "The cat that survives Q-day", "handle": "pqccat"},
        "x_watch": {"catalysts": [{
            "handle": "elonmusk", "text": "We need quantum security now.", "kind": "catalyst",
            "id": "1", "created_at": N.isoformat(),
        }], "mentions": []},
        "token": MINT,
    }
    t = {"vol_h1": 198000.0, "buys_h1": 80, "sells_h1": 40, "liq": 8000, "cap_usd": 8000}
    w = writeup.compose("Post-Quantum Cat", "PQC", {"kw": "quantum", "n": 3}, t, None, None, "EMERGING", None, [], {}, ev)
    th = w["thesis"]
    assert "chatter on x" not in " ".join(w["thesis_lines"]) and "so i think" not in " ".join(w["thesis_lines"])
    assert any(l.startswith("there's signs of real buying") for l in w["thesis_lines"])
    assert w["thesis_lines"] == ["there's signs of real buying, 80 buys vs 40 sells in the last hour."]
    assert "survives Q-day" not in th and "per the X post" not in th              # the coin's own account is never the catalyst
    assert w["lead"] == ""
    assert "holds" not in th.lower() and "dies if" not in th.lower() and not th.startswith("Thesis")
    assert len(th) <= 320
    assert "chatter on x" not in w["thesis_short"] and "so i think $PQC" not in (w["thesis_short"] or "")
    assert len(w["thesis_short"]) <= 110


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
