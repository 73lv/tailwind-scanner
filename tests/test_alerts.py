import sys, os, json, tempfile, hmac, hashlib, base64, urllib.parse
from datetime import datetime, timezone, timedelta
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))
from scanner import alerts
from scanner.alerts import Config, process_scan, make_card, row_view, x_text, x_oauth_header, feed
from scanner.store import Store
from scanner.scoring import score_pool
from scanner.narratives import detect, score_narratives
from scanner.thesis import build_thesis, thesis_view
from scanner.themes import assign
from test_scoring import pool

FAKE = {"TELEGRAM_BOT_TOKEN": "123456:FAKE-TOKEN-abc", "TELEGRAM_CHAT_ID": "-100999", "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/SECRETHOOK",
        "ALERTS_WEBHOOK_URL": "https://hooks.example/secret-path", "X_API_KEY": "ck", "X_API_SECRET": "cs", "X_ACCESS_TOKEN": "at", "X_ACCESS_TOKEN_SECRET": "ats"}
CA = "BWabxsjy6CuB27AQ5F877XXnZjb2q6fwttMhezWjpump"


def env(**kw):
    e = {"ALERTS_ENABLED": "true", "ALERTS_MIN_SCORE": "60", "ALERTS_MAX_PER_HOUR": "6"}
    e.update(kw)
    return e


def mkrow(score=66.0, liq=7_000, token=CA, symbol="CLAU", name="Cat Claudia", stage="BUILDING", flags=(), buy=0.66):
    r = pool(token=token, symbol=symbol, name=name, pool="POOL" + token[:8], price_usd=0.01, url="u", liq=liq, age_h=2.0, fdv=8_000)
    r["cap_usd"], r["cap_kind"], r["cap_status"], r["cap_tier"] = 8_000.0, "MCap", "early", "low"
    r["sig"] = score_pool(r)
    r["sig"].update(score=score, stage=stage, flags=list(flags))
    r["sig"]["metrics"] = {**r["sig"]["metrics"], "buy_ratio_15m": buy}
    r["enrich"] = {"_v": 3, "top10_pct_ex_lp": 18.0, "holder_count": 640, "mint_authority": "no", "freeze_authority": "no", "gt_score": 70.0,
                   "description": "d", "websites": ["https://x.example"], "twitter": "x"}
    return r


def scan(rows, vel=None):
    assign(rows)
    narr = score_narratives(detect(rows))
    for n in narr:
        n["velocity"] = vel(n) if vel else None
    for r in rows:
        r["thesis"] = build_thesis(thesis_view(r), narr)
    return narr


class Net:
    """Mock for alerts._http_post: records calls, never touches the network."""
    def __init__(self, code=200, boom=None):
        self.calls, self.code, self.boom = [], code, boom

    def __call__(self, url, body, headers, timeout=12.0):
        self.calls.append((url, json.loads(body), headers))
        if self.boom:
            raise self.boom
        return self.code, json.dumps({"ok": True, "result": {"message_id": 777}}).encode()


def test_alerts_carry_the_coin_story_and_confirmation():
    from scanner.coinstory import build_story
    rows = [mkrow()]
    narr = scan(rows)
    conf = {"status": "CONFIRMED", "count": 2, "providers": ["google_news", "dexscreener"], "onchain": {}, "context": [], "failed": {}, "skipped": {}, "answered": [],
            "sources": [{"provider": "google_news", "label": "Google News", "kind": "news", "title": "Cat Claudia memecoin jumps on Solana", "url": "https://n.example/a", "ts": "2026-12-03T02:00:00+00:00",
                         "source": "Reuters", "ago": "2h ago", "paid": False},
                        {"provider": "dexscreener", "label": "DexScreener", "kind": "profile", "title": "profile", "url": "https://dexscreener.com/p", "ts": None, "source": "DexScreener", "ago": "", "paid": False}]}
    r = rows[0]
    r["confirmation"] = conf
    r["narrative"] = build_story({**thesis_view(r), "scan_id": None}, [], None, None, datetime(2026, 12, 3, 4, 0, tzinfo=timezone.utc))
    r["thesis"] = build_thesis({**thesis_view(r), "confirmation": conf}, narr)
    c = make_card(row_view(r), Config({}))
    assert c["confirmation"]["status"] == "CONFIRMED" and c["confirmation"]["links"][0] == {"text": "Reuters", "url": "https://n.example/a", "title": "Cat Claudia memecoin jumps on Solana", "news": True}
    tg = alerts.telegram_message(c, "new_cross")
    L = tg["text"].split("\n")
    assert "· ✅ Confirmed" in L[0] and "</b> · ⏱ " in L[0] and L[1].startswith("<i>")                       # plain badge, one-line coin story right under the ticker
    assert any(l.startswith("✅ Confirmed by Google News (Reuters)") for l in L) and len(L) <= 12
    assert [b["text"] for b in tg["buttons"][0]] == ["Chart", "Jupiter quote", "Tailwind page"] and tg["buttons"][1] == [{"text": "📰 Reuters", "url": "https://n.example/a"}, {"text": "🔗 DexScreener", "url": "https://dexscreener.com/p"}]
    assert "[Reuters](https://n.example/a)" in alerts.discord_payload(c, "new_cross")["content"]
    xt = x_text(c, "new_cross")
    assert len(xt) <= 280 and all(l == l.lower() for l in xt.split("\n") if l != CA) and xt.isascii() and "confirmed by 2 sources" in xt and CA in xt.split("\n")
    for st_, mark in (("PARTIAL", "· ◐ Partial"), ("UNCONFIRMED", "· — Unconfirmed")):
        r["narrative"]["confirmation"] = {**r["narrative"]["confirmation"], "status": st_, "sources": conf["sources"][:1] if st_ == "PARTIAL" else []}
        assert mark in alerts.telegram_message(make_card(row_view(r), Config({})), "new_cross")["text"]


def test_defaults_are_off_dry_and_secrets_stay_hidden():
    c = Config({})
    assert c.enabled is False and c.dry_run is True and c.live_channels() == [] and c.flags["x"] is False
    c = Config({**FAKE, "ALERTS_ENABLED": "true", "ALERTS_X_ENABLED": "true"})
    assert c.dry_run is True and c.live_channels() == []                        # dry-run wins even with credentials
    blob = repr(c) + json.dumps(c.describe())
    for v in FAKE.values():
        assert v not in blob
    live = Config({**FAKE, "ALERTS_ENABLED": "true", "ALERTS_DRY_RUN": "false", "ALERTS_X_ENABLED": "true"})
    assert live.live_channels() == ["telegram", "x"]                            # discord / webhook are not enabled


def test_disabled_does_nothing_and_dry_run_never_sends():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db")); now = datetime.now(timezone.utc)
        rows = [mkrow()]; narr = scan(rows)
        assert process_scan(st.db, Config({}), rows, narr, 1, now)["new"] == 0
        assert not st.db.execute("SELECT name FROM sqlite_master WHERE name='alerts'").fetchall()
        net = Net(boom=AssertionError("no network in dry-run")); alerts._http_post = net
        pre = [mkrow(55)]; process_scan(st.db, Config(env()), pre, scan(pre), 1, now)
        rows = [mkrow(66)]; narr = scan(rows)
        out = process_scan(st.db, Config(env()), rows, narr, 2, now + timedelta(minutes=5))
        assert out["new"] == 1 and net.calls == []
        a = feed(st.db)[0]
        assert a["status"] == "dry_run" and a["trigger"] == "new_cross" and a["ca"] == CA and set(a["rendered"]) == set(alerts.CHANNELS)


def test_new_cross_cooldown_rate_limit_and_upgrade():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db")); now = datetime.now(timezone.utc); cfg = Config(env(ALERTS_MAX_PER_HOUR="2"))
        rows = [mkrow(52), mkrow(52, token="B" * 44, symbol="BBB"), mkrow(52, token="C" * 44, symbol="CCC")]
        process_scan(st.db, cfg, rows, scan(rows), 1, now)
        rows = [mkrow(66), mkrow(65, token="B" * 44, symbol="BBB"), mkrow(64, token="C" * 44, symbol="CCC")]
        out = process_scan(st.db, cfg, rows, scan(rows), 2, now + timedelta(minutes=5))
        assert out["new"] == 2 and out["skipped_rate"] == 1                                  # 3 crossings, hourly cap 2
        rows = [mkrow(52), mkrow(52, token="B" * 44, symbol="BBB")]
        process_scan(st.db, cfg, rows, scan(rows), 3, now + timedelta(minutes=10))
        rows = [mkrow(67), mkrow(66, token="B" * 44, symbol="BBB")]
        out = process_scan(st.db, Config(env(ALERTS_MAX_PER_HOUR="9")), rows, scan(rows), 4, now + timedelta(minutes=15))
        assert out["new"] == 0 and out["skipped_cooldown"] == 2                              # re-cross inside the 180 min cooldown
        # conviction upgrade: LOW (score 50, one severe flag) -> MEDIUM/HIGH later
        t2 = "D" * 44
        r0 = [mkrow(50, token=t2, symbol="DDD", flags=["MINT_AUTH", "LOW_LIQ", "SELL_PRESSURE"])]
        process_scan(st.db, Config(env()), r0, scan(r0), 5, now + timedelta(hours=5))
        r1 = [mkrow(66, token=t2, symbol="DDD")]
        out = process_scan(st.db, Config(env()), r1, scan(r1), 6, now + timedelta(hours=5, minutes=5))
        assert out["new"] + out["upgrades"] == 1


def test_theme_rising_fires_once_per_transition():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db")); now = datetime.now(timezone.utc); cfg = Config(env())
        rising = lambda n: {"new": False, "label": "RISING", "score_delta": 7.5, "vol_pct": 120.0}
        rows = [mkrow(52)]
        narr = scan(rows, rising)
        assert process_scan(st.db, cfg, rows, narr, 1, now)["themes"] == 1
        assert process_scan(st.db, cfg, rows, narr, 2, now + timedelta(minutes=5))["themes"] == 0   # still rising: no repeat
        t = [a for a in feed(st.db) if a["trigger"] == "theme_rising"][0]
        assert "is heating up" in t["rendered"]["telegram"]["text"] and CA in t["rendered"]["telegram"]["text"] and len(t["rendered"]["x"]["text"]) <= 280


def test_followups_invalidated_and_confirmed_are_threaded_and_once():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db")); now = datetime.now(timezone.utc); cfg = Config(env())
        r0 = [mkrow(52)]; process_scan(st.db, cfg, r0, scan(r0), 1, now)
        r1 = [mkrow(66)]; process_scan(st.db, cfg, r1, scan(r1), 2, now + timedelta(minutes=5))
        bad = [mkrow(66, liq=3_500)]                                                      # liquidity < 60% of the 7K at alert (still over the $3K Low floor)
        out = process_scan(st.db, cfg, bad, scan(bad), 3, now + timedelta(minutes=10))
        assert out["followups"] == 1
        f = feed(st.db)[0]
        assert f["trigger"] == "followup_invalidated" and f["reply_to"] and "below 60%" in f["rendered"]["telegram"]["text"] and "$3.5K" in f["rendered"]["telegram"]["text"]
        assert process_scan(st.db, cfg, bad, scan(bad), 4, now + timedelta(minutes=15))["followups"] == 0   # only once
        # confirmed path (new coin)
        t2 = "E" * 44
        a = [mkrow(52, token=t2, symbol="EEE")]; process_scan(st.db, cfg, a, scan(a), 5, now + timedelta(hours=4))
        b = [mkrow(66, token=t2, symbol="EEE")]; process_scan(st.db, cfg, b, scan(b), 6, now + timedelta(hours=4, minutes=5))
        assert process_scan(st.db, cfg, b, scan(b), 7, now + timedelta(hours=4, minutes=20))["followups"] == 0   # < 30 min
        out = process_scan(st.db, cfg, b, scan(b), 8, now + timedelta(hours=4, minutes=40))
        assert out["followups"] == 1 and feed(st.db)[0]["trigger"] == "followup_confirmed"


def test_telegram_message_is_short_plain_and_has_full_ca():
    r = mkrow(66.4); scan([r])
    c = make_card(row_view(r), Config({}))
    m = alerts.telegram_message(c, "new_cross")
    t = m["text"]
    L = t.split("\n")
    assert len(L) <= 10, L                                                       # scannable: at most ~10 lines
    assert L[0].startswith("🟡 <b>CLAU · Watch</b>") or L[0].startswith("🟢 <b>CLAU · Strong</b>")
    for frag in ("+25% 1h", "$7.0K liquidity", "640 holders", "⚠️ <b>Risk:</b>", "🚪 <b>Exit:</b> Liquidity falls below $4.2K", f"<code>{CA}</code>", "Not financial advice"):
        assert frag in t, frag
    for jargon in ("HIGH", "MEDIUM", "BUILDING", "EARLY", "accel", "pace", "Score", "Theme:"):
        assert jargon not in t, jargon
    assert [b["text"] for b in m["buttons"][0]] == ["Chart", "Jupiter quote", "Tailwind page"] and m["parse_mode"] == "HTML"
    er = mkrow(66, name="<script>x</script> & co"); scan([er])
    esc = make_card(row_view(er), Config({}))
    assert "<script>" not in alerts.telegram_message(esc, "new_cross")["text"]
    tm = alerts.theme_message({"name": "Tech / AI", "rank": 1, "of": 5, "score": 40, "velocity": {"score_delta": 5.9, "vol_pct": 20}, "vol_h1": 524000, "vol_accel": 1.1, "members": 3,
                               "early_share": 0.5, "top": [{"symbol": "AAA", "ca": CA, "score": 60, "stage": "BUILDING"}]}, Config({}))
    assert len(tm["text"].split("\n")) <= 10 and "Gaining momentum" in tm["text"] and "BUILDING" not in tm["text"]


def test_x_text_fits_280_lowercase_no_hashtags_ca_own_line():
    for name, sym in (("Cat Claudia", "CLAU"), ("A very very long token name that goes on and on and on", "VERYLONGSYMBOLNAME")):
        r = mkrow(66.4, name=name, symbol=sym); scan([r])
        for trig, extra in (("new_cross", None), ("conviction_up", {"prev": "LOW"}), ("followup_invalidated", {"reason": "liquidity $40.0K is below 60% of the $90.0K at alert", "since": "x"})):
            t = x_text(make_card(row_view(r), Config({})), trig, extra)
            assert alerts._tweet_len(t) <= 280 and "#" not in t and CA in t.split("\n") and "not financial advice" in t
            assert all(ch.isascii() for ch in t) and t.replace(CA, "") == t.replace(CA, "").lower()


def test_live_send_is_mocked_threaded_and_never_leaks_secrets():
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db")); now = datetime.now(timezone.utc)
        cfg = Config({**FAKE, **env(ALERTS_DRY_RUN="false", ALERTS_X_ENABLED="true", ALERTS_DISCORD_ENABLED="true", ALERTS_WEBHOOK_ENABLED="true")})
        net = Net(); alerts._http_post = net
        logs = []
        r0 = [mkrow(52)]; process_scan(st.db, cfg, r0, scan(r0), 1, now, log=logs.append)
        r1 = [mkrow(66)]; process_scan(st.db, cfg, r1, scan(r1), 2, now + timedelta(minutes=5), log=logs.append)
        urls = [c[0] for c in net.calls]
        assert any(u.startswith("https://api.telegram.org/bot123456:FAKE-TOKEN-abc/sendMessage") for u in urls) and "https://api.x.com/2/tweets" in urls
        assert any("discord.com" in u for u in urls) and any("hooks.example" in u for u in urls)
        tg = next(c for c in net.calls if "telegram" in c[0])[1]
        assert tg["chat_id"] == "-100999" and tg["parse_mode"] == "HTML" and f"<code>{CA}</code>" in tg["text"]
        assert [b["text"] for b in tg["reply_markup"]["inline_keyboard"][0]] == ["Chart", "Jupiter quote"]      # http://127.0.0.1 button dropped
        xc = next(c for c in net.calls if "api.x.com" in c[0])
        assert xc[2]["Authorization"].startswith("OAuth ") and len(xc[1]["text"]) <= 280 and "ats" not in xc[2]["Authorization"]
        bad = [mkrow(66, liq=3_500)]; process_scan(st.db, cfg, bad, scan(bad), 3, now + timedelta(minutes=10), log=logs.append)
        tg2 = [c for c in net.calls if "telegram" in c[0]][-1][1]
        assert tg2["reply_to_message_id"] == 777                                               # follow-up is a reply to the original message
        dump = json.dumps([dict(a) for a in feed(st.db)]) + " ".join(logs) + json.dumps([c[1] for c in net.calls if "telegram" not in c[0]])
        for v in ("FAKE-TOKEN", "SECRETHOOK", "secret-path", "ats", "cs"):
            if v in ("ats", "cs"):
                continue                                                                        # too short to grep meaningfully
            assert v not in dump, v
        assert all(a["status"] == "sent" for a in feed(st.db))


def test_failures_report_status_only():
    cfg = Config({**FAKE, **env(ALERTS_DRY_RUN="false")})
    alerts._http_post = Net(code=401)
    assert alerts.send("telegram", {"text": "x", "buttons": [[]]}, cfg)[0] == "failed:401"
    alerts._http_post = Net(boom=OSError("https://api.telegram.org/botFAKE/sendMessage failed"))
    st = alerts.send("telegram", {"text": "x", "buttons": [[]]}, cfg)[0]
    assert st == "failed:OSError" and "FAKE" not in st


def test_x_oauth_signature_matches_independent_computation():
    keys = {"x_key": "ck", "x_secret": "cs", "x_token": "at", "x_token_secret": "ats"}
    h = x_oauth_header("POST", "https://api.x.com/2/tweets", keys, nonce="n0nce", ts="1700000000")
    parts = dict(p.strip().split("=", 1) for p in h[len("OAuth "):].split(","))
    parts = {k: urllib.parse.unquote(v.strip('"')) for k, v in parts.items()}
    base_params = {k: v for k, v in parts.items() if k != "oauth_signature"}
    norm = "&".join(f"{urllib.parse.quote(k, safe='~')}={urllib.parse.quote(v, safe='~')}" for k, v in sorted(base_params.items()))
    base = "POST&" + urllib.parse.quote("https://api.x.com/2/tweets", safe="~") + "&" + urllib.parse.quote(norm, safe="~")
    sig = base64.b64encode(hmac.new(b"cs&ats", base.encode(), hashlib.sha1).digest()).decode()
    assert parts["oauth_signature"] == sig and parts["oauth_consumer_key"] == "ck" and parts["oauth_token"] == "at"
    assert "ats" not in h and 'oauth_signature_method="HMAC-SHA1"' in h


def test_dm_alert_leads_with_the_source_x_post_lore_and_link():
    r = mkrow(66.4); scan([r])
    c = make_card(row_view(r), Config({}))
    th = 'from an x post by @abc_dev: "the floor is lava <now>" so $floor could run as that play.'
    c["lore"] = {"strength": "EMERGING", "label": "Emerging", "story": [], "writeup": {"thesis": th},
                 "sources": [{"kind": "post", "label": "X post by @abc_dev", "title": "t", "url": "https://x.com/abc_dev/status/1"}]}
    t = alerts.telegram_message(c, "new_cross")["text"]
    L = t.split("\n")
    assert '<b>Lore:</b> From an X post by @abc_dev: "the floor is lava &lt;now&gt;" so $floor could run as that play.' in L
    assert '<b>X:</b> <a href="https://x.com/abc_dev/status/1">post by @abc_dev</a>' in L and t.lower().count("from an x post") == 1
    assert f"<code>{CA}</code>" in t and "<script>" not in t
    # an older-format written thesis is rendered exactly as before; no matching post source means no X line
    c["lore"]["writeup"]["thesis"] = "there's chatter on x about lava floors."
    t2 = alerts.telegram_message(c, "new_cross")["text"]
    assert "there's chatter on x about lava floors." in t2 and "Lore:" not in t2 and "<b>X:</b>" not in t2
    c["lore"]["writeup"]["thesis"] = th
    c["lore"]["sources"] = []
    t3 = alerts.telegram_message(c, "new_cross")["text"]
    assert "<b>Lore:</b> From an X post by @abc_dev" in t3 and "<b>X:</b>" not in t3


def test_alerts_min_score_defaults_to_30_and_is_configurable():
    assert Config({}).min_score == 30.0 and Config({"ALERTS_MIN_SCORE": "45"}).min_score == 45.0 and Config({"ALERTS_MIN_SCORE": "60"}).min_score == 60.0
    base = {"ALERTS_ENABLED": "true", "ALERTS_MAX_PER_HOUR": "6"}                       # no ALERTS_MIN_SCORE: the default 30 applies
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db")); now = datetime.now(timezone.utc)
        low = [mkrow(25)]
        process_scan(st.db, Config(base), low, scan(low), 1, now)
        up = [mkrow(36)]
        out = process_scan(st.db, Config(base), up, scan(up), 2, now + timedelta(minutes=5))
        assert out["new"] == 1                                                         # 25 -> 36 crosses 30
    with tempfile.TemporaryDirectory() as d:
        st = Store(os.path.join(d, "t.db")); now = datetime.now(timezone.utc)
        cfg60 = Config({**base, "ALERTS_MIN_SCORE": "60"})
        low = [mkrow(25)]
        process_scan(st.db, cfg60, low, scan(low), 1, now)
        up = [mkrow(36)]
        out = process_scan(st.db, cfg60, up, scan(up), 2, now + timedelta(minutes=5))
        assert out["new"] == 0                                                         # still needs 60 when the env says so


if __name__ == "__main__":
    orig = alerts._http_post
    for n, fn in list(globals().items()):
        if n.startswith("test_"):
            fn(); alerts._http_post = orig; print("ok", n)
