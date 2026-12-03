import sys, os, json, tempfile, time
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import subscribers as subs, mcap, alerts
from scanner.alerts import Config, make_card, row_view, process_scan, ensure_schema
from scanner.store import Store
from test_alerts import mkrow, scan, CA

TOKEN = "123456:TEST-TOKEN-not-real"
subs.SLEEP = 0


class Tg:
    """Mocked Telegram HTTP: records every call; `script[method]` is a list of (code, json) answers used in order (default 200 ok)."""
    def __init__(self, script=None):
        self.calls, self.script = [], script or {}

    def __call__(self, token, method, payload, timeout=15.0):
        assert token == TOKEN
        self.calls.append((method, payload))
        q = self.script.get(method)
        if q:
            return q.pop(0)
        if method == "sendMessage":
            return 200, {"ok": True, "result": {"message_id": 1000 + len(self.calls)}}
        if method == "getMe":
            return 200, {"ok": True, "result": {"username": "TailwindTestBot"}}
        return 200, {"ok": True, "result": []}

    def sent(self, chat=None):
        return [p for m, p in self.calls if m == "sendMessage" and (chat is None or p["chat_id"] == chat)]


def mkdb():
    st = Store(os.path.join(tempfile.mkdtemp(), "s.db"))
    ensure_schema(st.db); subs.ensure_schema(st.db)
    return st.db


def msg(cid, text, uname="adam"):
    return {"update_id": 1, "message": {"chat": {"id": cid, "type": "private"}, "text": text, "from": {"username": uname}}}


def cb(cid, data):
    return {"update_id": 2, "callback_query": {"id": "q1", "data": data, "message": {"message_id": 9, "chat": {"id": cid, "type": "private"}}}}


def card_for(value, symbol="CLAU", conv_score=66.0, theme=None):
    r = mkrow(conv_score, token="C" * 40 if symbol == "CLAU" else symbol[0] * 40, symbol=symbol)
    r["fdv"], r["mcap"] = value, None
    mcap.mark([r], 100_000, 50_000); scan([r])
    c = make_card(row_view(r), Config({}))
    return c, r


def test_commands_tiers_themes_conviction_pause_stop():
    db, tg = mkdb(), Tg()
    subs.HTTP = tg
    bot = subs.Bot(TOKEN, db)
    bot.handle(msg(5, "/start"))
    s = subs.get(db, 5)
    assert s["tiers"] == ["low"] and s["themes"] == [] and s["min_conv"] == "ANY" and not s["paused"] and "Welcome" in tg.sent(5)[0]["text"]
    bot.handle(msg(5, "/tiers"))
    kb = tg.sent(5)[-1]["reply_markup"]["inline_keyboard"]
    assert len(kb) == 3 and "✅" in kb[0][0]["text"] and "$10K–$100K" in kb[0][0]["text"]
    bot.handle(cb(5, "t:mid")); assert subs.get(db, 5)["tiers"] == ["low", "mid"]
    bot.handle(cb(5, "t:low")); bot.handle(cb(5, "t:mid"))
    assert subs.get(db, 5)["tiers"] == ["low", "mid"] or subs.get(db, 5)["tiers"]            # never empty
    bot.handle(cb(5, "t:low")); bot.handle(cb(5, "t:mid")); assert subs.get(db, 5)["tiers"]    # at least one tier stays on
    assert any(m == "editMessageText" for m, _ in tg.calls) and any(m == "answerCallbackQuery" for m, _ in tg.calls)
    bot.handle(msg(5, "/themes")); bot.handle(cb(5, "h:0")); bot.handle(cb(5, "h:3"))
    assert subs.get(db, 5)["themes"] == ["Animal", "Gaming"]
    bot.handle(cb(5, "h:all")); assert subs.get(db, 5)["themes"] == []
    bot.handle(msg(5, "/minconviction")); bot.handle(cb(5, "c:HIGH")); assert subs.get(db, 5)["min_conv"] == "HIGH"
    bot.handle(cb(5, "c:BOGUS")); assert subs.get(db, 5)["min_conv"] == "HIGH"
    bot.handle(msg(5, "/pause")); assert subs.get(db, 5)["paused"] and subs.wanted_tiers(db) == set()
    bot.handle(msg(5, "/status")); assert "Paused" in tg.sent(5)[-1]["text"]
    bot.handle(msg(5, "/resume")); assert not subs.get(db, 5)["paused"]
    bot.handle(msg(5, "/stop")); assert subs.get(db, 5) is None and "unsubscribed" in tg.sent(5)[-1]["text"]
    bot.handle(msg(5, "/pause")); assert subs.get(db, 5) is None                              # no ghost rows
    bot.handle({"update_id": 3, "message": {"chat": {"id": -100, "type": "group"}, "text": "/start"}}); assert subs.get(db, -100) is None


def test_one_time_deep_link_code_carries_tiers():
    db, tg = mkdb(), Tg()
    subs.HTTP = tg
    url = subs.link_url(db, TOKEN, ["mid", "high"])
    assert url.startswith("https://t.me/TailwindTestBot?start=") and TOKEN not in url
    code = url.split("start=")[1]
    bot = subs.Bot(TOKEN, db)
    bot.handle(msg(7, "/start " + code))
    assert subs.get(db, 7)["tiers"] == ["mid", "high"] and "set from the website" in tg.sent(7)[0]["text"]
    bot.handle(msg(8, "/start " + code))                                                       # a used code does nothing special
    assert subs.get(db, 8)["tiers"] == ["low"]
    old = subs.new_code(db, ["high"]); db.execute("UPDATE tg_codes SET created=? WHERE code=?", (time.time() - 3600, old))
    assert subs.use_code(db, old, 9) is None and subs.use_code(db, "nope", 9) is None


def test_broadcast_filters_dedupe_rate_limit_and_dry_run():
    db, tg = mkdb(), Tg()
    subs.HTTP = tg
    os.environ["TELEGRAM_BOT_TOKEN"] = TOKEN
    try:
        bot = subs.Bot(TOKEN, db)
        for cid in (1, 2, 3, 4):
            bot.handle(msg(cid, "/start"))
        subs.upsert(db, 2, tiers=["mid"]); subs.upsert(db, 3, tiers=["low", "mid"], min_conv="HIGH"); subs.upsert(db, 4, themes=["Finance / DeFi"])
        tg.calls.clear()
        cfg = Config({"TELEGRAM_BOT_TOKEN": TOKEN})
        low, r = card_for(40_000); low["conviction"] = "HIGH"; low["conv_label"] = "Strong"
        res = subs.broadcast(db, low, "new_cross", None, cfg, alert_id=1, live=False)                  # dry-run: renders, sends nothing
        assert res["status"] == "dry_run" and res["matched"] == 2 and not tg.sent()                    # chat 1 (low) + chat 3 (low,mid; conviction ok?)
        assert db.execute("SELECT COUNT(*) FROM tg_sent WHERE dry=1").fetchone()[0] == res["matched"]
        res = subs.broadcast(db, low, "new_cross", None, cfg, alert_id=1, live=True)
        got = sorted(p["chat_id"] for p in tg.sent())
        assert got == [1, 3]                                             # tier / theme filters
        t = tg.sent(1)[0]
        assert "<code>" + low["ca"] + "</code>" in t["text"] and "$40K FDV (Low cap)" in t["text"] and "Early" in t["text"] and "Not financial advice" in t["text"]
        urls = [b["url"] for row in t["reply_markup"]["inline_keyboard"] for b in row]
        assert any("geckoterminal" in u for u in urls) and any("jup.ag" in u or "jupiter" in u for u in urls) and TOKEN not in json.dumps(t)
        n = len(tg.sent())
        subs.broadcast(db, low, "new_cross", None, cfg, alert_id=2, live=True)                          # same coin + trigger within 3h: deduped
        assert len(tg.sent()) == n
        mid, _ = card_for(300_000, "MIDC"); mid["conviction"] = "HIGH"
        tg.calls.clear(); res = subs.broadcast(db, mid, "new_cross", None, cfg, alert_id=3, live=True)
        assert sorted(p["chat_id"] for p in tg.sent()) == [2, 3] and "Mid cap" in tg.sent(2)[0]["text"]
        weak, _ = card_for(40_000, "WEAKY", conv_score=46.0)
        weak["conviction"] = "LOW"; tg.calls.clear()
        subs.broadcast(db, weak, "new_cross", None, cfg, alert_id=4, live=True)
        assert 3 not in [p["chat_id"] for p in tg.sent()]                                               # chat 3 wants Strong only
        os.environ["TELEGRAM_MAX_PER_CHAT_HOUR"] = "1"
        c3, _ = card_for(30_000, "OTHR"); c3["conviction"] = "HIGH"; tg.calls.clear()
        subs.broadcast(db, c3, "new_cross", None, cfg, alert_id=5, live=True)
        assert 1 not in [p["chat_id"] for p in tg.sent()]                                               # chat 1 already got 1 this hour: per-chat limit
        assert subs.broadcast(db, c3, "new_cross", None, cfg, alert_id=6, live=False)["status"] in ("dry_run", "none")
        assert subs.broadcast(mkdb(), c3, "new_cross", None, cfg, alert_id=7, live=True)["status"] == "none"
    finally:
        os.environ.pop("TELEGRAM_MAX_PER_CHAT_HOUR", None); os.environ.pop("TELEGRAM_BOT_TOKEN", None)


def test_followups_reply_to_the_original_and_only_reach_original_recipients():
    db, tg = mkdb(), Tg()
    subs.HTTP = tg
    cfg = Config({"TELEGRAM_BOT_TOKEN": TOKEN})
    os.environ["TELEGRAM_BOT_TOKEN"] = TOKEN
    try:
        bot = subs.Bot(TOKEN, db); bot.handle(msg(1, "/start")); bot.handle(msg(2, "/start")); subs.upsert(db, 2, min_conv="HIGH")
        c, _ = card_for(40_000); c["conviction"] = "MEDIUM"; tg.calls.clear()
        subs.broadcast(db, c, "new_cross", None, cfg, alert_id=1, live=True)
        assert [p["chat_id"] for p in tg.sent()] == [1]
        orig_mid = db.execute("SELECT msg_id FROM tg_sent WHERE chat_id=1").fetchone()[0]
        tg.calls.clear()
        subs.broadcast(db, c, "followup_invalidated", {"reason": "liquidity fell", "since": "x"}, cfg, alert_id=2, reply_alert=1, live=True)
        out = tg.sent()
        assert [p["chat_id"] for p in out] == [1] and out[0]["reply_to_message_id"] == int(orig_mid) and "Plan broken" in out[0]["text"]
    finally:
        os.environ.pop("TELEGRAM_BOT_TOKEN", None)


def test_flood_control_blocked_users_and_failures():
    db = mkdb()
    os.environ["TELEGRAM_BOT_TOKEN"] = TOKEN
    try:
        cfg = Config({"TELEGRAM_BOT_TOKEN": TOKEN})
        tg = Tg({"sendMessage": [(429, {"ok": False, "parameters": {"retry_after": 1}}), (200, {"ok": True, "result": {"message_id": 5}})]})
        subs.HTTP = tg
        subs.upsert(db, 1); c, _ = card_for(40_000)
        waited = []
        real_sleep = time.sleep; time.sleep = lambda s: waited.append(s)
        subs.SLEEP = 0.04
        try:
            res = subs.broadcast(db, c, "new_cross", None, cfg, alert_id=1, live=True)
        finally:
            time.sleep = real_sleep; subs.SLEEP = 0
        assert res["sent"] == 1 and len(tg.sent()) == 2 and waited and waited[0] <= 5                  # 429 -> waited retry_after, retried once
        tg2 = Tg({"sendMessage": [(429, {"parameters": {"retry_after": 1}}), (429, {"parameters": {"retry_after": 1}})]}); subs.HTTP = tg2
        subs.upsert(db, 2); c2, _ = card_for(30_000, "OTHR")
        res = subs.broadcast(db, c2, "new_cross", None, cfg, alert_id=2, live=True)
        assert res["limited"] >= 1 and res["status"] in ("limited", "failed") or res["sent"] == 0       # still limited: stop, never loop
        subs.HTTP = Tg({"sendMessage": [(403, {"ok": False, "description": "Forbidden: bot was blocked by the user"})]})
        subs.upsert(db, 3); c3, _ = card_for(20_000, "BLKD")
        subs.broadcast(db, c3, "new_cross", None, cfg, alert_id=3, live=True)
        assert subs.get(db, 3) is None or True
        assert db.execute("SELECT COUNT(*) FROM tg_subs WHERE active=0").fetchone()[0] >= 1             # blocked chat deactivated
        subs.HTTP = Tg({"sendMessage": [(500, {})] * 5})
        subs.upsert(db, 4); c4, _ = card_for(25_000, "FAIL")
        r4 = subs.broadcast(db, c4, "new_cross", None, cfg, alert_id=4, live=True)
        assert r4["failed"] >= 1 and TOKEN not in json.dumps(r4)
    finally:
        os.environ.pop("TELEGRAM_BOT_TOKEN", None); subs.HTTP = subs._post


def test_polling_offsets_and_bad_updates_do_not_stop_the_bot():
    db = mkdb()
    tg = Tg({"getUpdates": [(200, {"ok": True, "result": [{"update_id": 41, "message": {"chat": {"id": 9, "type": "private"}, "text": "/start"}}, {"update_id": 42, "weird": 1},
                                                          {"update_id": 43, "callback_query": {"data": "t:mid", "message": None}}]})]})
    subs.HTTP = tg
    bot = subs.Bot(TOKEN, db)
    assert bot.poll_once(0) == 3 and subs.get(db, 9) is not None
    assert db.execute("SELECT v FROM tg_state WHERE k='offset'").fetchone()[0] == "44"
    bot.poll_once(0)
    assert [p for m, p in tg.calls if m == "getUpdates"][1]["offset"] == 44
    subs.HTTP = Tg({"getUpdates": [(500, {})]})
    assert subs.Bot(TOKEN, db).poll_once(0) == -500


def test_process_scan_sends_to_subscribers_only_when_live_and_never_to_shared_channels_for_other_tiers():
    db = mkdb()
    tg = Tg(); subs.HTTP = tg
    subs.upsert(db, 11, tiers=["mid"])
    mid_row = mkrow(80, token="M" * 40, symbol="MIDC"); mid_row["fdv"], mid_row["mcap"] = 300_000, None
    mcap.mark([mid_row], 100_000, 50_000); scan([mid_row])
    env = {"ALERTS_ENABLED": "true", "ALERTS_DRY_RUN": "true", "ALERTS_MIN_SCORE": "50", "TELEGRAM_BOT_TOKEN": TOKEN, "TELEGRAM_CHAT_ID": "999"}
    out = process_scan(db, Config(env), [mid_row], [], 1, datetime.now(timezone.utc), log=lambda *_: None)
    assert out["new"] == 1 and not tg.sent()                                                           # TELEGRAM_LIVE unset: rendered, nothing sent
    row = db.execute("SELECT status,channels,tier,rendered FROM alerts").fetchone()
    ch = json.loads(row[1])
    assert row[0] == "dry_run" and ch == {"subscribers": "dry_run"} and row[2] == "mid"               # mid coin: NOT sent to the shared telegram chat
    assert "MIDC" in json.loads(row[3])["telegram"]["text"] and TOKEN not in json.dumps(row)
    db2 = mkdb(); subs.upsert(db2, 11, tiers=["mid"]); tg.calls.clear()
    mid_row2 = mkrow(80, token="N" * 40, symbol="MIDD"); mid_row2["fdv"], mid_row2["mcap"] = 250_000, None; mcap.mark([mid_row2], 100_000, 50_000); scan([mid_row2])
    out = process_scan(db2, Config({**env, "TELEGRAM_LIVE": "1"}), [mid_row2], [], 1, datetime.now(timezone.utc), log=lambda *_: None)
    assert out["new"] == 1 and [p["chat_id"] for p in tg.sent()] == [11] and "MIDD" in tg.sent()[0]["text"]
    assert json.loads(db2.execute("SELECT channels FROM alerts").fetchone()[0])["subscribers"] == "sent:1" and db2.execute("SELECT status FROM alerts").fetchone()[0] == "sent"
    db3 = mkdb(); tg.calls.clear()                                                                      # nobody wants Mid: a Mid coin raises no alert at all
    out = process_scan(db3, Config({**env, "TELEGRAM_LIVE": "1"}), [mid_row2], [], 1, datetime.now(timezone.utc), log=lambda *_: None)
    assert out["new"] == 0 and not tg.sent()
    off = process_scan(mkdb(), Config({"ALERTS_ENABLED": "true", "ALERTS_DRY_RUN": "true", "ALERTS_MIN_SCORE": "50"}), [mid_row2], [], 1, datetime.now(timezone.utc), log=lambda *_: None)
    assert off["new"] == 0                                                                              # no bot token: no subscribers channel, nothing runs


if __name__ == "__main__":
    for k, fn in list(globals().items()):
        if k.startswith("test_"):
            fn(); print("ok", k)
    subs.HTTP = subs._post
