"""One shared Telegram bot token for the DM subscription bot and the group-calls bot: a single ingress routes both, no deleteWebhook, no second poller.
The real bot token is never used (fake HTTP only)."""
import sys, os, json, tempfile, threading, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import callsbot, subscribers as subs, tgingress
from scanner.store import Store

TOK = "123456:SHARED-TEST-TOKEN-not-real"
OTHER = "654321:OTHER-TEST-TOKEN-not-real"
SECRET = "webhook-secret-shared-abc"
KEYS = ("TELEGRAM_BOT_TOKEN", "Telegram_bot_token", "Telegram_bot_father", "TELEGRAM_BOT_USERNAME", "TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_SUBSCRIPTIONS", "TAILWIND_PUBLIC")


class Http:
    """Fake Telegram: records (token, method, payload)."""
    def __init__(self, updates=None):
        self.calls, self.updates = [], list(updates or [])
    def __call__(self, token, method, payload, timeout=15.0):
        self.calls.append((token, method, payload))
        if method == "getUpdates":
            u, self.updates = self.updates, []
            return 200, {"ok": True, "result": u}
        if method == "getMe":
            return 200, {"ok": True, "result": {"username": "TailwindTestBot"}}
        return 200, {"ok": True, "result": {"message_id": 7}}
    def methods(self):
        return [m for _, m, _ in self.calls]
    def texts(self, cid):
        return [p.get("text", "") for _, m, p in self.calls if m == "sendMessage" and p.get("chat_id") == cid]


class Pin:
    """Pin the process env to the test config (calls bot + DM bot enabled, public deployment)."""
    def __init__(self, sub_tok=TOK, calls_tok=TOK):
        self.sub_tok, self.calls_tok = sub_tok, calls_tok
    def __enter__(self):
        self.prev = {k: os.environ[k] for k in KEYS if k in os.environ}
        for k in KEYS:
            os.environ.pop(k, None)
        os.environ.update({"TELEGRAM_BOT_TOKEN": self.sub_tok, "TELEGRAM_BOT_USERNAME": "TailwindTestBot", "TELEGRAM_WEBHOOK_SECRET": SECRET, "TAILWIND_PUBLIC": "1"})
        return self
    def __exit__(self, *a):
        for k in KEYS:
            os.environ.pop(k, None)
        os.environ.update(self.prev)


def dm(text, cid=111):
    return {"update_id": 1, "message": {"message_id": 1, "chat": {"id": cid, "type": "private", "first_name": "Adam"}, "from": {"username": "adam"}, "text": text}}


def grp(text, cid=-100500, typ="supergroup"):
    return {"update_id": 2, "message": {"message_id": 2, "chat": {"id": cid, "type": typ, "title": "Adam Group"}, "from": {"username": "adam"}, "text": text}}


def fresh():
    d = tempfile.mkdtemp()
    st = Store(os.path.join(d, "t.db"))
    callsbot.PER_CHAT_S = 0; callsbot.GLOBAL_S = 0; subs.SLEEP = 0
    return st, os.path.join(d, "t.db"), os.path.join(d, "calls_subs.json")


def test_is_dm_update_classifies_private_vs_group():
    assert tgingress.is_dm_update(dm("/start"))
    assert tgingress.is_dm_update({"callback_query": {"id": "1", "data": "t:low", "message": {"chat": {"id": 1, "type": "private"}}}})
    assert tgingress.is_dm_update({"my_chat_member": {"chat": {"id": 1, "type": "private"}}})
    assert not tgingress.is_dm_update(grp("/start")) and not tgingress.is_dm_update(grp("/start", typ="group"))
    assert not tgingress.is_dm_update({"my_chat_member": {"chat": {"id": -1, "type": "supergroup"}}})
    assert not tgingress.is_dm_update({"channel_post": {"chat": {"id": -1, "type": "channel"}}}) and not tgingress.is_dm_update("junk")


def test_shared_token_detection_and_separate_token_support():
    with Pin():
        assert tgingress.shared_token() is True
    env = {"TELEGRAM_BOT_TOKEN": TOK, "TELEGRAM_BOT_USERNAME": "x", "TELEGRAM_WEBHOOK_SECRET": SECRET}
    assert tgingress.shared_token(env) is False             # TAILWIND_PUBLIC not set: the DM bot is off, nothing to share
    env["TAILWIND_PUBLIC"] = "1"
    with Pin():
        os.environ["TELEGRAM_SUBSCRIPTIONS"] = "0"
        assert tgingress.shared_token() is False            # DM bot switched off
    with Pin():
        os.environ["TELEGRAM_BOT_USERNAME"] = ""
        assert tgingress.shared_token() is False            # calls bot off


def test_shared_token_route_sends_dm_start_to_subscribers_and_group_start_to_calls():
    st, dbp, mirror = fresh()
    h = Http(); subs.HTTP = h; callsbot.HTTP = h
    with Pin():
        r1 = tgingress.route(st.db, dm("/start", 111), sub_token=TOK, calls_path=mirror)
        r2 = tgingress.route(st.db, grp("/start@TailwindTestBot", -100500), sub_token=TOK, calls_path=mirror)
        r3 = tgingress.route(st.db, grp("/start", -200, typ="group"), sub_token=TOK, calls_path=mirror)
    assert r1 == {"ok": True, "action": "dm"} and r2["action"] == "subscribed" and r3["action"] == "subscribed"
    assert subs.get(st.db, 111) is not None                                      # the DM subscriber exists
    assert any("Welcome to Tailwind" in t for t in h.texts(111))                  # DM welcome, not the group text
    rows = {r[0] for r in st.db.execute("SELECT chat_id FROM calls_subs WHERE active=1").fetchall()}
    assert rows == {-100500, -200}                                               # both groups subscribed, the DM chat was NOT added as a group
    assert any("Tailwind calls are on for this chat" in t for t in h.texts(-100500)) and any("Tailwind calls are on for this chat" in t for t in h.texts(-200))
    assert "deleteWebhook" not in h.methods() and "setWebhook" not in h.methods() and "getUpdates" not in h.methods()
    assert all(tok == TOK for tok, _, _ in h.calls)


def test_dm_inline_button_callback_is_routed_to_subscribers():
    st, dbp, mirror = fresh()
    h = Http(); subs.HTTP = h; callsbot.HTTP = h
    with Pin():
        tgingress.route(st.db, dm("/start", 111), sub_token=TOK, calls_path=mirror)
        cb = {"update_id": 3, "callback_query": {"id": "cb1", "data": "t:average", "message": {"message_id": 9, "chat": {"id": 111, "type": "private"}}}}
        out = tgingress.route(st.db, cb, sub_token=TOK, calls_path=mirror)
    assert out["action"] == "dm" and "average" in subs.get(st.db, 111)["tiers"] and "answerCallbackQuery" in h.methods()


def test_without_a_dm_token_everything_goes_to_the_calls_bot_as_before():
    st, dbp, mirror = fresh()
    h = Http(); subs.HTTP = h; callsbot.HTTP = h
    with Pin():
        out = tgingress.route(st.db, grp("/start"), sub_token=None, calls_path=mirror)
        bad = tgingress.route(st.db, "junk", sub_token=TOK, calls_path=mirror)
        bad2 = tgingress.route(st.db, {"message": "x"}, sub_token=TOK, calls_path=mirror)
    assert out["action"] == "subscribed" and bad["ok"] is False and bad2["ok"] is True


def test_calls_webhook_is_the_single_ingress_for_dm_and_group_with_a_shared_token():
    import dashboard
    from http.server import ThreadingHTTPServer
    st, dbp, mirror = fresh()
    st.db.close()
    h = Http(); subs.HTTP = h; callsbot.HTTP = h
    with Pin():
        srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        srv.db_path, srv.client = dbp, None
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            base = f"http://127.0.0.1:{srv.server_address[1]}"
            def post(body):
                r = urllib.request.Request(base + f"/api/telegram/webhook/{SECRET}", data=json.dumps(body).encode(),
                                           headers={"Content-Type": "application/json", "X-Telegram-Bot-Api-Secret-Token": SECRET})
                resp = urllib.request.urlopen(r)
                return resp.status, json.load(resp)
            c1, o1 = post(dm("/start", 321))
            c2, o2 = post(grp("/start", -100777))
            assert c1 == 200 and o1["action"] == "dm" and c2 == 200 and o2["action"] == "subscribed"
            assert TOK not in json.dumps([o1, o2]) and SECRET not in json.dumps([o1, o2])
        finally:
            srv.shutdown()
    st2 = Store(dbp)
    assert subs.get(st2.db, 321) is not None
    assert "deleteWebhook" not in h.methods()


def test_poller_with_router_serves_dm_and_group_in_one_loop_without_deleting_a_webhook_it_does_not_own():
    st, dbp, mirror = fresh()
    h = Http([dm("/start", 555), grp("/start", -999)]); subs.HTTP = h; callsbot.HTTP = h
    with Pin():
        bot = subs.Bot(TOK, st.db)
        n = bot.poll_once(timeout=0, dispatch=lambda u: tgingress.route(st.db, u, sub_token=TOK, calls_path=mirror), allowed=tgingress.POLL_ALLOWED)
    assert n == 2
    gu = [p for _, m, p in h.calls if m == "getUpdates"][0]
    assert "my_chat_member" in gu["allowed_updates"] and "message" in gu["allowed_updates"] and "callback_query" in gu["allowed_updates"]
    assert subs.get(st.db, 555) is not None and any("calls are on" in t for t in h.texts(-999))
    # offset advanced, so nothing is delivered twice
    assert st.db.execute("SELECT v FROM tg_state WHERE k='offset'").fetchone()[0] == "3"


def test_the_calls_webhook_registration_asks_for_callbacks_too_and_run_poller_default_is_unchanged():
    h = Http(); callsbot.HTTP = h
    assert callsbot.set_webhook("https://tailwind-scanner.onrender.com", {"TELEGRAM_BOT_TOKEN": TOK, "TELEGRAM_BOT_USERNAME": "x", "TELEGRAM_WEBHOOK_SECRET": SECRET}) is True
    payload = h.calls[-1][2]
    assert {"message", "my_chat_member", "callback_query"} <= set(payload["allowed_updates"]) and payload["secret_token"] == SECRET
    # default DM-only poller (separate tokens): group updates are still ignored by Bot.handle, as before
    st, dbp, mirror = fresh()
    h2 = Http([grp("/start", -42)]); subs.HTTP = h2
    subs.Bot(TOK, st.db).poll_once(timeout=0)
    assert [p for _, m, p in h2.calls if m == "getUpdates"][0]["allowed_updates"] == ["message", "callback_query"] and "sendMessage" not in h2.methods()


def test_tg_status_reports_ingress_and_dry_run_without_secrets():
    import dashboard
    from http.server import ThreadingHTTPServer
    st, dbp, mirror = fresh()
    st.db.close()
    subs.HTTP = Http(); tgingress.MODE = "webhook-shared"
    with Pin():
        os.environ["TELEGRAM_LIVE"] = "1"; os.environ["ALERTS_DRY_RUN"] = "false"
        srv = ThreadingHTTPServer(("127.0.0.1", 0), dashboard.Handler)
        srv.db_path, srv.client = dbp, None
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            d = json.load(urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/api/tg/status"))
        finally:
            srv.shutdown(); os.environ.pop("TELEGRAM_LIVE"); os.environ.pop("ALERTS_DRY_RUN"); tgingress.MODE = "off"
    assert d["live"] is True and d["dry_run"] is False and d["ingress"] == "webhook-shared"
    assert TOK not in json.dumps(d) and SECRET not in json.dumps(d)


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
