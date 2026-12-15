"""Group-calls Telegram bot: commands, format, dedupe, 403 drop, webhook auth, JSON mirror, Low-tier early-only calls. The real bot token is never used."""
import sys, os, json, tempfile, threading, urllib.request, urllib.error
os.environ["THESIS_PUMP_X_ONLY"] = "0"      # these tests cover the generic thesis pipeline; the pump.fun-X-link-only rule is tested in test_alpha_pump.py
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import callsbot
from scanner.store import Store

TOK = "123456:CALLS-TEST-TOKEN-not-real"
USER = "TailwindTestCallsBot"
SECRET = "webhook-secret-test-abc"


class FakeHttp:
    def __init__(self):
        self.calls = []
        self.fail = {}          # chat_id -> http code
    def __call__(self, token, method, payload, timeout=15.0):
        assert token == TOK                                    # the test token, never a real one
        self.calls.append((method, payload))
        cid = payload.get("chat_id")
        if method == "sendMessage" and cid in self.fail:
            return self.fail[cid], {}
        if method == "setWebhook":
            assert "secret_token" in payload and "/api/telegram/webhook/" in payload["url"]
            return 200, {"ok": True, "result": True}
        return 200, {"ok": True, "result": {"message_id": 1}}


def env():
    return {"TELEGRAM_BOT_TOKEN": TOK, "TELEGRAM_BOT_USERNAME": USER, "TELEGRAM_WEBHOOK_SECRET": SECRET,
            "PUBLIC_URL": "https://tailwind-scanner.onrender.com"}

# Temporarily pin the process env to the test token so handle_update/_send never see a real one. Always restore.
_KEYS = ("TELEGRAM_BOT_TOKEN", "Telegram_bot_token", "Telegram_bot_father", "TELEGRAM_BOT_USERNAME", "TELEGRAM_WEBHOOK_SECRET")
class _Pin:
    def __enter__(self):
        self.prev = {k: os.environ[k] for k in _KEYS if k in os.environ}
        for k in _KEYS:
            os.environ.pop(k, None)
        os.environ.update(env())
        return self
    def __exit__(self, *a):
        for k in _KEYS:
            os.environ.pop(k, None)
        os.environ.update(self.prev)


def setup():
    callsbot.HTTP = FakeHttp()
    callsbot.PER_CHAT_S = 0
    callsbot.GLOBAL_S = 0
    d = tempfile.mkdtemp()
    st = Store(os.path.join(d, "c.db"))
    return st, os.path.join(d, "calls_subs.json")


def test_disabled_without_username_or_token():
    assert callsbot.status({})["enabled"] is False and callsbot.startgroup_url({}) is None
    assert callsbot.status({"TELEGRAM_BOT_TOKEN": TOK})["enabled"] is False
    st = callsbot.status(env())
    assert st["enabled"] is True and st["username"] == USER
    assert st["startgroup_url"] == f"https://t.me/{USER}?startgroup=calls"
    assert TOK not in json.dumps(st) and SECRET not in json.dumps(st)


def test_token_falls_back_to_typo_env_names():
    # canonical name wins; typo names are used only when it is unset. Values are test fakes, never a real token.
    typo = "123456:TYPO-TOKEN-not-real"
    father = "123456:FATHER-TOKEN-not-real"
    assert callsbot.token({}) == ""
    assert callsbot.token({"Telegram_bot_token": typo}) == typo
    assert callsbot.token({"Telegram_bot_father": father}) == father
    assert callsbot.token({"Telegram_bot_token": typo, "Telegram_bot_father": father}) == typo
    assert callsbot.token({"TELEGRAM_BOT_TOKEN": TOK, "Telegram_bot_token": typo}) == TOK
    e = env()
    e.pop("TELEGRAM_BOT_TOKEN")
    e["Telegram_bot_token"] = typo
    st = callsbot.status(e)
    assert st["enabled"] is True and st["startgroup_url"] == f"https://t.me/{USER}?startgroup=calls"
    assert typo not in json.dumps(st) and TOK not in json.dumps(st)


def test_subscribe_tier_stop_and_mirror_restore():
    st, path = setup()
    callsbot.subscribe(st.db, -100, title="Alpha", typ="group", path=path)
    assert callsbot.set_tiers(st.db, -100, "low", path=path) == "low"
    assert callsbot.set_tiers(st.db, -100, "nope", path=path) is None
    assert os.path.isfile(path)
    callsbot.unsubscribe(st.db, -100, path=path)
    # wipe sqlite and restore
    st.db.execute("DELETE FROM calls_subs")
    st.db.commit()
    n = callsbot.load_mirror(st.db, path)
    assert n == 1
    subs = callsbot.active_subs(st.db)          # restored as inactive? we stored active false
    # unsubscribed chats are active=0, so they should not be in active_subs; they are in the table
    row = st.db.execute("SELECT active,tiers FROM calls_subs WHERE chat_id=-100").fetchone()
    assert n == 1 and row[0] == 0 and row[1] == "low"


def test_handle_update_subscribe_and_help():
    st, path = setup()
    with _Pin():
        out = callsbot.handle_update(st.db, {"message": {"chat": {"id": -200, "type": "group", "title": "G"}, "text": "/start@bot"}}, path=path)
        assert out["action"] == "subscribed" and callsbot.active_subs(st.db)[0]["chat_id"] == -200
        out = callsbot.handle_update(st.db, {"message": {"chat": {"id": -200, "type": "group", "title": "G"}, "text": "/tier average"}}, path=path)
        assert out["action"] == "tier" and out["tiers"] == "average"
        out = callsbot.handle_update(st.db, {"my_chat_member": {"chat": {"id": -200, "type": "group", "title": "G"}, "new_chat_member": {"status": "kicked"}}}, path=path)
        assert out["action"] == "removed" and callsbot.active_subs(st.db) == []


def test_format_and_announce_dedupes_and_drops_403():
    st, path = setup()
    with _Pin():
        callsbot.subscribe(st.db, 11, typ="group", path=path)
        callsbot.subscribe(st.db, 22, typ="group", path=path)
        coin = {"token": "C" * 32, "ca": "C" * 32, "symbol": "RUN", "name": "Runner", "band": "low", "cap_usd": 8000,
                "cap_kind": "FDV", "liq": 5000, "chg_h1": 12.5, "pool": "P" * 32, "age_h": 0.5, "sig": {"stage": "BUILDING", "flags": [], "score": 60.0},
                "sources": ["fast"], "thesis_lines": ["there's chatter on x about escaped tigers, so i think $RUN could run as that play."]}
        text = callsbot.format_call(coin, "https://tailwind-scanner.onrender.com")
        assert text.startswith("$RUN — Runner") and "thesis: there's chatter" in text and f"`{'C'*32}`" in text
        assert "Write-up: https://tailwind-scanner.onrender.com/#t=" in text and "meme coin" not in text.lower()
        callsbot.HTTP.fail[22] = 403
        out = callsbot.announce_rows(st, [coin], path=path, env=env())
        assert out["sent"] == 1 and out["dropped"] == 1
        callsbot.HTTP.calls.clear()
        out2 = callsbot.announce_rows(st, [coin], path=path, env=env())
        assert out2["sent"] == 0 and not any(m == "sendMessage" for m, _ in callsbot.HTTP.calls)


def _coin(tok, **kw):
    c = {"token": tok * 32, "ca": tok * 32, "symbol": tok, "name": tok, "cap_usd": 8000, "liq": 5000, "age_h": 0.5,
         "sig": {"stage": "BUILDING", "flags": [], "score": 60.0}, "sources": ["fast"]}
    c.update(kw)
    return c


def test_calls_only_low_tier_caught_early():
    # Low tier ($2K-$20K, liq >= $3K) AND pool < 6h old AND not already run / old pool
    assert callsbot.is_callable(_coin("A"))
    assert callsbot.is_callable(_coin("B", age_h=5.9))
    assert not callsbot.is_callable(_coin("C", age_h=6.0))                 # not in the New chip window
    assert not callsbot.is_callable(_coin("D", age_h=48))                  # old
    assert not callsbot.is_callable(_coin("E", age_h=None))                # unknown age is not early
    assert not callsbot.is_callable(_coin("F", age_h=9999.0))              # missing pool_created_at
    assert not callsbot.is_callable(_coin("G", sig={"stage": "EXTENDED", "flags": []}))
    assert not callsbot.is_callable(_coin("H", sig={"stage": "BUILDING", "flags": ["OVEREXTENDED"]}))
    assert not callsbot.is_callable(_coin("I", sig={"stage": "MATURE", "flags": []}))
    assert not callsbot.is_callable(_coin("J", cap_usd=90000))             # Average tier
    assert not callsbot.is_callable(_coin("K", cap_usd=300000))            # Higher tier
    assert not callsbot.is_callable(_coin("L", cap_usd=30000))             # gap between tiers
    assert not callsbot.is_callable(_coin("M", cap_usd=None))              # unknown cap is not a known low cap
    assert not callsbot.is_callable(_coin("N", cap_usd=1500))              # under $2K
    assert callsbot.is_callable(_coin("O", cap_usd=15000))                 # Low tier top is included
    assert callsbot.is_callable(_coin("P", cap_usd=2000, liq=3000))        # liquidity 1.5x the cap is the most the safety filter allows
    assert not callsbot.is_callable(_coin("Q", liq=2500))                  # under the $3K Low liquidity floor
    assert not callsbot.is_callable(_coin("R", liq=None))

    st, path = setup()
    with _Pin():
        callsbot.subscribe(st.db, 33, typ="group", path=path)
        rows = [_coin("A"), _coin("J", cap_usd=90000), _coin("K", cap_usd=300000), _coin("D", age_h=48),
                _coin("G", sig={"stage": "EXTENDED", "flags": []})]
        out = callsbot.announce_rows(st, rows, path=path, env=env())
        sent = [p["text"].split(" ")[0] for m, p in callsbot.HTTP.calls if m == "sendMessage"]
        assert out["sent"] == 1 and sent == ["$A"], (out, sent)
        callsbot.HTTP.calls.clear()
        out2 = callsbot.announce_rows(st, rows, path=path, env=env())      # dedupe still holds
        assert out2["sent"] == 0 and not any(m == "sendMessage" for m, _ in callsbot.HTTP.calls)


def test_webhook_endpoint_checks_secret_and_never_leaks_it():
    import dashboard
    from http.server import ThreadingHTTPServer
    d = tempfile.mkdtemp()
    Store(os.path.join(d, "t.db")).db.close()
    with _Pin():
        srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        srv.db_path, srv.client = os.path.join(d, "t.db"), None
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            def post(path, body, headers=None):
                r = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **(headers or {})})
                try:
                    resp = urllib.request.urlopen(r)
                    return resp.status, json.load(resp)
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read() or b"{}")
            callsbot.HTTP = FakeHttp()
            callsbot.PER_CHAT_S = 0
            assert post("/api/telegram/webhook/wrong", {"message": {}})[0] == 404
            code, out = post(f"/api/telegram/webhook/{SECRET}", {"message": {"chat": {"id": -9, "type": "group", "title": "G"}, "text": "/start"}},
                             headers={"X-Telegram-Bot-Api-Secret-Token": SECRET})
            assert code == 200 and out["action"] == "subscribed"
            blob = json.dumps(out)
            assert TOK not in blob and SECRET not in blob
        finally:
            srv.shutdown()


def test_set_webhook_includes_secret_token():
    callsbot.HTTP = FakeHttp()
    assert callsbot.set_webhook("https://tailwind-scanner.onrender.com", env()) is True
    method, payload = callsbot.HTTP.calls[-1]
    assert method == "setWebhook" and payload["secret_token"] == SECRET
    assert payload["url"].endswith("/api/telegram/webhook/" + SECRET)



def test_calls_need_a_scanner_score_of_30_and_the_minimum_is_configurable():
    def sc(tok, score, **kw):
        return _coin(tok, sig={"stage": "BUILDING", "flags": [], "score": score}, **kw)
    assert not callsbot.is_callable(sc("A", 29))
    assert callsbot.is_callable(sc("B", 30)) and callsbot.is_callable(sc("C", 30.0)) and callsbot.is_callable(sc("D", 90))
    assert not callsbot.is_callable(sc("E", 29.9))
    assert callsbot.is_callable({**_coin("F"), "sig": {"stage": "BUILDING", "flags": []}, "score": 60})        # a dashboard row keeps its score at the top level
    assert not callsbot.is_callable({**_coin("G"), "sig": {"stage": "BUILDING", "flags": []}})                 # no score at all is not announced
    assert not callsbot.is_callable({**_coin("H"), "sig": {"stage": "BUILDING", "flags": [], "score": None}})
    old = os.environ.get("CALLS_MIN_SCORE")
    try:
        os.environ["CALLS_MIN_SCORE"] = "70"
        assert not callsbot.is_callable(sc("I", 69)) and callsbot.is_callable(sc("J", 70))
        os.environ["CALLS_MIN_SCORE"] = "40"
        assert callsbot.is_callable(sc("K", 40)) and not callsbot.is_callable(sc("L", 39))
        os.environ["CALLS_MIN_SCORE"] = "junk"                                       # a bad value falls back to 30
        assert callsbot.is_callable(sc("M", 30)) and not callsbot.is_callable(sc("N", 29))
    finally:
        os.environ.pop("CALLS_MIN_SCORE", None) if old is None else os.environ.__setitem__("CALLS_MIN_SCORE", old)
    assert callsbot.min_score({"CALLS_MIN_SCORE": "61"}) == 61.0 and callsbot.min_score({}) == 30.0


def test_a_call_is_still_dropped_when_a_p0_safety_rule_cuts_it():
    ok = _coin("A", sig={"stage": "BUILDING", "flags": [], "score": 80})
    assert callsbot.is_callable(ok)
    assert not callsbot.is_callable({**ok, "rug": {"creator_rug": True}})                  # a serial rugger never gets announced
    assert not callsbot.is_callable({**ok, "chg_h1": -35.0})
    assert callsbot.is_callable({**ok, "rug": None, "jup": None})


# ---------------------------------------------------------------------------- source-first lore (Adam, 13 Dec 2026: mirror the $FLOOR style)
def _lore_coin(**kw):
    c = {"token": "L" * 32, "ca": "L" * 32, "symbol": "FLOOR", "name": "Floor", "band": "low", "cap_usd": 8000, "cap_kind": "FDV", "liq": 5000,
         "chg_h1": 12.5, "pool": "P" * 32, "age_h": 0.5, "sig": {"stage": "BUILDING", "flags": [], "score": 40.0}, "sources": ["fast"]}
    c.update(kw)
    return c


SITE = "https://tailwind-scanner.onrender.com"
URL1 = "https://x.com/abc_dev/status/1234567890"


def test_written_source_first_thesis_renders_lore_without_a_doubled_prefix():
    coin = _lore_coin(thesis_lines=['from an x post by @abc_dev: "the floor is lava now" so $floor could run as that play.', "second line stays"],
                      written={"handle": "abc_dev", "post_url": URL1})
    t = callsbot.format_call(coin, SITE)
    L = t.split("\n")
    assert L[0] == "$FLOOR — Floor" and L[1].startswith("Tier: Low · Mcap $8.0K FDV · Liq $5.0K · 1h +12.5%")
    assert 'Lore: From an X post by @abc_dev: "the floor is lava now" so $floor could run as that play.' in L
    assert f"X: post by @abc_dev ({URL1})" in L and "second line stays" in L
    assert "thesis:" not in t and t.lower().count("from an x post") == 1                       # no doubled prefix, no 'thesis: from an x post'
    assert L.index(f"X: post by @abc_dev ({URL1})") == L.index("second line stays") + 1
    assert f"CA: `{'L'*32}`" in t and f"Write-up: {SITE}/#t={'L'*32}" in t and t.endswith("Not financial advice. Data by CoinGecko API.")
    # the UI-prefixed form is handled the same way
    t2 = callsbot.format_call(_lore_coin(thesis_lines=['thesis: from an x post by @abc_dev: "the floor is lava now"'], written={"handle": "abc_dev", "post_url": URL1}), SITE)
    assert 'Lore: From an X post by @abc_dev: "the floor is lava now"' in t2 and "thesis:" not in t2 and "thesis: from" not in t2


def test_raw_catalyst_post_gives_lore_and_x_lines_with_a_short_exact_quote():
    post = {"handle": "Cryptoguy", "url": "https://x.com/Cryptoguy/status/99",
            "text": "the floor is lava and nobody is talking about it yet https://t.co/abcd1234 " + "x" * 5 + ". more words follow after this sentence that make the post long enough to be cut somewhere in the middle of the text for sure"}
    t = callsbot.format_call(_lore_coin(x_post=post), SITE)
    L = t.split("\n")
    lore = next(x for x in L if x.startswith("Lore:"))
    assert lore.startswith('Lore: From an X post by @Cryptoguy: "the floor is lava and nobody is talking about it yet') and lore.endswith('"') is False or lore.endswith('"')
    q = lore.split(': "', 1)[1].rstrip('"')
    assert len(q) <= 142 and "http" not in q and "t.co" not in q
    assert "X: post by @Cryptoguy (https://x.com/Cryptoguy/status/99)" in L
    assert "no clear story" not in t and "thesis:" not in t
    # a promo / call post is never quoted: the old fallback line stays
    promo = callsbot.format_call(_lore_coin(x_post={"handle": "shill", "url": "https://x.com/shill/status/1", "text": "my call 31x join my telegram vip alpha group"}), SITE)
    assert "Lore:" not in promo and "X: post by" not in promo and "thesis: no clear story on x yet" in promo
    # quotes in the post cannot break the quoting
    q2 = callsbot.format_call(_lore_coin(x_post={"handle": "a1", "url": "https://x.com/a1/status/5", "text": 'he said "wagmi" and the floor is lava again'}), SITE)
    assert 'Lore: From an X post by @a1: "he said ' in q2 and q2.split('Lore: ')[1].split("\n")[0].count('"') == 2


def test_older_format_thesis_with_a_catalyst_post_keeps_its_thesis_line_and_adds_the_x_line():
    coin = _lore_coin(thesis_lines=["there's chatter on x about lava floors, so i think $floor could run."], written={"handle": "abc_dev", "post_url": URL1})
    t = callsbot.format_call(coin, SITE)
    assert "thesis: there's chatter on x about lava floors, so i think $floor could run." in t and f"X: post by @abc_dev ({URL1})" in t and "Lore:" not in t
    no_url = callsbot.format_call(_lore_coin(thesis_lines=["there's chatter on x about lava floors."], written={"handle": "abc_dev"}), SITE)
    assert "X: post by" not in no_url and "thesis: there's chatter" in no_url
    unsafe = callsbot.format_call(_lore_coin(thesis_lines=["line"], written={"handle": "abc_dev", "post_url": "javascript:alert(1)"}), SITE)
    assert "X: post by" not in unsafe


def test_layout_without_any_x_post_is_unchanged():
    base = _lore_coin(thesis_lines=["there's chatter on x about escaped tigers, so i think $FLOOR could run as that play."])
    t = callsbot.format_call(base, SITE)
    assert t.split("\n") == ["$FLOOR — Floor", "Tier: Low · Mcap $8.0K FDV · Liq $5.0K · 1h +12.5%", "",
                             "thesis: there's chatter on x about escaped tigers, so i think $FLOOR could run as that play.", "",
                             "CA: `" + "L" * 32 + "`", f"Write-up: {SITE}/#t=" + "L" * 32, "Chart: https://www.geckoterminal.com/solana/pools/" + "P" * 32,
                             "", "Not financial advice. Data by CoinGecko API."]
    assert "thesis: no clear story on x yet" in callsbot.format_call(_lore_coin(), SITE)
    # Low-tier scoring / eligibility is untouched by the lore change
    assert callsbot.is_callable(_lore_coin(sig={"stage": "BUILDING", "flags": [], "score": 30})) and not callsbot.is_callable(_lore_coin(sig={"stage": "BUILDING", "flags": [], "score": 29.9}))


def test_announce_rows_reads_the_written_thesis_and_post_from_the_xwatch_tables():
    from scanner import xwatch
    st, path = setup()
    with _Pin():
        callsbot.subscribe(st.db, 31, typ="group", path=path)
        xwatch.ensure_tables(st.db)
        addr = "L" * 32
        st.db.execute("INSERT INTO xwatch_theses(address,lines,post_url,handle,received_at) VALUES(?,?,?,?,?)",
                      (addr, json.dumps(['from an x post by @abc_dev: "the floor is lava now" so $floor could run as that play.']), URL1, "abc_dev", __import__("time").time()))
        st.db.commit()
        out = callsbot.announce_rows(st, [_lore_coin()], path=path, env=env())
        assert out["sent"] == 1
        sent = [p for m, p in callsbot.HTTP.calls if m == "sendMessage"][-1]["text"]
        assert 'Lore: From an X post by @abc_dev: "the floor is lava now" so $floor could run as that play.' in sent and f"X: post by @abc_dev ({URL1})" in sent
        # no written thesis: the raw matched X post leads instead
        st.db.execute("INSERT INTO xwatch_posts(id,handle,text,created_at,url,likes,views,matched_coin_id,query,received_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      ("77", "rawposter", "lava floors are coming back to solana", "2026-12-13T08:00:00Z", "https://x.com/rawposter/status/77", 1, 1, "M" * 32, None, 1.0))
        st.db.commit()
        callsbot.announce_rows(st, [_lore_coin(token="M" * 32, ca="M" * 32, symbol="LAVA")], path=path, env=env())
        sent2 = [p for m, p in callsbot.HTTP.calls if m == "sendMessage"][-1]["text"]
        assert 'Lore: From an X post by @rawposter: "lava floors are coming back to solana"' in sent2 and "X: post by @rawposter (https://x.com/rawposter/status/77)" in sent2


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
