"""Group-calls Telegram bot: commands, format, dedupe, 403 drop, webhook auth, JSON mirror, Low-tier early-only calls. The real bot token is never used."""
import sys, os, json, tempfile, threading, urllib.request, urllib.error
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



def test_calls_need_a_scanner_score_of_55_and_the_minimum_is_configurable():
    def sc(tok, score, **kw):
        return _coin(tok, sig={"stage": "BUILDING", "flags": [], "score": score}, **kw)
    assert not callsbot.is_callable(sc("A", 54))
    assert callsbot.is_callable(sc("B", 55)) and callsbot.is_callable(sc("C", 55.0)) and callsbot.is_callable(sc("D", 90))
    assert not callsbot.is_callable(sc("E", 54.9))
    assert callsbot.is_callable({**_coin("F"), "sig": {"stage": "BUILDING", "flags": []}, "score": 60})        # a dashboard row keeps its score at the top level
    assert not callsbot.is_callable({**_coin("G"), "sig": {"stage": "BUILDING", "flags": []}})                 # no score at all is not announced
    assert not callsbot.is_callable({**_coin("H"), "sig": {"stage": "BUILDING", "flags": [], "score": None}})
    old = os.environ.get("CALLS_MIN_SCORE")
    try:
        os.environ["CALLS_MIN_SCORE"] = "70"
        assert not callsbot.is_callable(sc("I", 69)) and callsbot.is_callable(sc("J", 70))
        os.environ["CALLS_MIN_SCORE"] = "40"
        assert callsbot.is_callable(sc("K", 40)) and not callsbot.is_callable(sc("L", 39))
        os.environ["CALLS_MIN_SCORE"] = "junk"                                       # a bad value falls back to 55
        assert callsbot.is_callable(sc("M", 55)) and not callsbot.is_callable(sc("N", 54))
    finally:
        os.environ.pop("CALLS_MIN_SCORE", None) if old is None else os.environ.__setitem__("CALLS_MIN_SCORE", old)
    assert callsbot.min_score({"CALLS_MIN_SCORE": "61"}) == 61.0 and callsbot.min_score({}) == 55.0


def test_a_call_is_still_dropped_when_a_p0_safety_rule_cuts_it():
    ok = _coin("A", sig={"stage": "BUILDING", "flags": [], "score": 80})
    assert callsbot.is_callable(ok)
    assert not callsbot.is_callable({**ok, "rug": {"creator_rug": True}})                  # a serial rugger never gets announced
    assert not callsbot.is_callable({**ok, "chg_h1": -35.0})
    assert callsbot.is_callable({**ok, "rug": None, "jup": None})


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
