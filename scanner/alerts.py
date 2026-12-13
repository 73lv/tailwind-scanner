"""Optional social alerts (OFF by default). Telegram is the primary, richest channel (HTML, inline buttons, threaded follow-ups);
Discord webhook, a generic JSON webhook and X (API v2, your own OAuth 1.0a keys, stdlib signing) are secondary opt-in channels.

Safety model
- ALERTS_ENABLED=false by default: nothing is evaluated. ALERTS_DRY_RUN=true by default: alerts are rendered, stored in SQLite
  (table `alerts`, shown in the dashboard Alerts tab) and logged, and NOTHING is sent anywhere.
- A real send needs ALERTS_ENABLED=true AND ALERTS_DRY_RUN=false AND the channel's own enable flag AND its credentials.
- Credentials come from the environment only. They are never logged, stored in SQLite, or put into rendered text; errors log the
  channel and HTTP status only (never a URL: Telegram and Discord URLs contain secrets).

Triggers (all numbers are real scan fields): `new_cross` (score crosses ALERTS_MIN_SCORE), `conviction_up`, `theme_rising`,
and follow-ups on a flagged coin: `followup_invalidated` / `followup_confirmed`. Per-token cooldown + dedupe and an hourly rate
limit are kept in SQLite. Messages are deterministic templates; no LLM."""
from __future__ import annotations
import base64, hashlib, hmac, html, json, os, re, secrets, time, urllib.parse, urllib.request
from datetime import datetime, timezone, timedelta
from .explain import money, age
from .jupiter import swap_link
from . import plain
from . import lore
from . import loresrc
from . import mcap as mc
from . import filter as filt

DISCLAIMER = "Not financial advice. Paper trade first."
ATTRIB = "Data by CoinGecko API"
CONV_RANK = {"AVOID": 0, "LOW": 1, "MEDIUM": 2, "HIGH": 3}
CHANNELS = ["telegram", "discord", "webhook", "x"]            # shared channels; 'subscribers' (per-user Telegram) is added by Config.render_channels()
TRIGGERS = ["new_cross", "conviction_up", "theme_rising", "followup"]
FOLLOWUPS = ("followup_invalidated", "followup_confirmed", "followup_paper")
TITLES = {"new_cross": "NEW SIGNAL", "conviction_up": "CONVICTION UP", "theme_rising": "THEME RISING",
          "followup_invalidated": "INVALIDATED", "followup_confirmed": "CONFIRMED", "followup_paper": "PAPER RESULT"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts(id INTEGER PRIMARY KEY, ts TEXT, trigger TEXT, token TEXT, symbol TEXT, theme TEXT, score REAL,
  conviction TEXT, status TEXT, channels TEXT, rendered TEXT, card TEXT, reply_to INTEGER);
CREATE TABLE IF NOT EXISTS alert_state(token TEXT PRIMARY KEY, last_conviction TEXT, last_score REAL, last_seen TEXT, last_alert_ts REAL);
CREATE TABLE IF NOT EXISTS alert_theme(theme TEXT PRIMARY KEY, last_label TEXT, last_alert_ts REAL);
CREATE TABLE IF NOT EXISTS alert_watch(token TEXT, alert_id INTEGER, ts REAL, symbol TEXT, liq REAL, score REAL, conviction TEXT,
  price REAL, theme TEXT, status TEXT, msg_id TEXT, last_seen REAL);
CREATE INDEX IF NOT EXISTS ix_alert_ts ON alerts(id);
"""


def ensure_schema(db) -> None:
    db.executescript(SCHEMA)
    try:
        db.execute("ALTER TABLE alerts ADD COLUMN tier TEXT")
    except Exception:
        pass


class Config:
    """Alert settings from the environment. Values of secrets are held privately and never printed (see __repr__)."""

    def __init__(self, env=None):
        e = env if env is not None else os.environ
        g = lambda k, d="": (e.get(k) or d).strip()
        bb = lambda k, d: d if not g(k) else g(k).lower() in ("1", "true", "yes", "on")
        ff = lambda k, d: float(g(k) or d) if g(k).replace(".", "", 1).isdigit() else d
        self.enabled = bb("ALERTS_ENABLED", False)
        self.dry_run = bb("ALERTS_DRY_RUN", True)
        self.min_score = ff("ALERTS_MIN_SCORE", 30.0)
        self.min_conviction = g("ALERTS_MIN_CONVICTION", "MEDIUM").upper()
        self.cooldown_min = ff("ALERTS_COOLDOWN_MIN", 180.0)
        self.theme_cooldown_min = ff("ALERTS_THEME_COOLDOWN_MIN", 180.0)
        self.max_per_hour = int(ff("ALERTS_MAX_PER_HOUR", 6))
        self.triggers = {t.strip() for t in (g("ALERTS_TRIGGERS") or ",".join(TRIGGERS)).split(",") if t.strip()}
        self.dashboard_url = (g("ALERTS_DASHBOARD_URL") or g("PUBLIC_URL") or g("RENDER_EXTERNAL_URL") or "http://127.0.0.1:8787").rstrip("/")
        self.channel_tiers = mc.parse_tiers(g("ALERTS_TIERS") or "low")          # market-cap tiers the shared channels (chat/Discord/X/webhook) get; subscribers choose their own
        from . import subscribers as _subs
        self.channel_bands = _subs.parse_tiers(g("ALERTS_TIERS") or "low")      # the same setting in Tailwind's current tiers (low / average / higher; legacy mid -> average, high -> higher)
        self.subscribers = bool(g("TELEGRAM_BOT_TOKEN")) and bb("TELEGRAM_SUBSCRIPTIONS", True)   # live sending additionally needs TELEGRAM_LIVE=1
        self.telegram_live = bb("TELEGRAM_LIVE", False)                          # subscriber alerts really send only when this is on (and a bot token is set)
        self.flags = {"telegram": bb("ALERTS_TELEGRAM_ENABLED", True), "discord": bb("ALERTS_DISCORD_ENABLED", False),
                      "webhook": bb("ALERTS_WEBHOOK_ENABLED", False), "x": bb("ALERTS_X_ENABLED", False)}
        self._secret = {"tg_token": g("TELEGRAM_BOT_TOKEN"), "tg_chat": g("TELEGRAM_CHAT_ID"), "discord": g("DISCORD_WEBHOOK_URL"),
                        "webhook": g("ALERTS_WEBHOOK_URL"), "x_key": g("X_API_KEY"), "x_secret": g("X_API_SECRET"),
                        "x_token": g("X_ACCESS_TOKEN"), "x_token_secret": g("X_ACCESS_TOKEN_SECRET")}

    def secret(self, k):
        return self._secret.get(k, "")

    def credentials_ok(self, ch) -> bool:
        s = self._secret
        return {"telegram": bool(s["tg_token"] and s["tg_chat"]), "discord": bool(s["discord"]), "webhook": bool(s["webhook"]),
                "x": all(s[k] for k in ("x_key", "x_secret", "x_token", "x_token_secret"))}[ch]

    def live_channels(self) -> list[str]:
        """Channels that would really send: enabled flag + credentials, and only when not in dry-run."""
        return [] if self.dry_run else [c for c in CHANNELS if self.flags[c] and self.credentials_ok(c)]

    def render_channels(self) -> list[str]:
        """Dry-run renders every channel as a preview; a live run renders only the live ones."""
        ch = list(CHANNELS) if self.dry_run else self.live_channels()
        return ch + (["subscribers"] if self.subscribers else [])               # Telegram subscribers: dry-run until TELEGRAM_LIVE=1

    def describe(self) -> dict:
        return {"enabled": self.enabled, "dry_run": self.dry_run, "tiers": list(self.channel_tiers), "subscribers": self.subscribers, "subscribers_live": self.telegram_live, "min_score": self.min_score, "cooldown_min": self.cooldown_min,
                "max_per_hour": self.max_per_hour, "triggers": sorted(self.triggers),
                "channels": {c: {"enabled": self.flags[c], "credentials_set": self.credentials_ok(c)} for c in CHANNELS}}

    def __repr__(self):
        return f"AlertsConfig({self.describe()})"


# ---------------------------------------------------------------- cards
def row_view(r: dict) -> dict:
    """Adapter: a scanner row (scan.py) -> the flat dict make_card expects."""
    return {"token": r["token"], "symbol": r["symbol"], "name": r.get("name"), "pool": r.get("pool"), "price": r.get("price_usd"),
            "score": r["sig"]["score"], "stage": r["sig"]["stage"], "liq": r["liq"], "age_h": r["age_h"], "flags": r["sig"]["flags"],
            "chg": r.get("chg") or {}, "vol": r.get("vol") or {}, "metrics": r["sig"]["metrics"], "enrich": r.get("enrich") or {},
            "thesis": r["thesis"], "narrative": r.get("narrative"), "lore": r.get("lore_view"),
            "cap_usd": r.get("cap_usd"), "cap_kind": r.get("cap_kind"), "cap_status": r.get("cap_status")}


def detail_view(td: dict) -> dict:
    """Adapter: dashboard_data.token_detail() -> the same flat dict."""
    d = td.get("detail") or {}
    return {"token": td["token"], "symbol": td["symbol"], "name": td.get("name"), "pool": td.get("pool"), "price": td.get("price"),
            "score": td["score"], "stage": td["stage"], "liq": td["liq"], "age_h": td["age_h"], "flags": td["flags"],
            "chg": d.get("chg") or {}, "vol": d.get("vol") or {}, "metrics": d.get("metrics") or {}, "enrich": td.get("enrich") or {},
            "thesis": td["thesis"], "narrative": td.get("narrative"), "lore": td.get("lore"),
            "cap_usd": td.get("cap_usd"), "cap_kind": td.get("cap_kind"), "cap_status": td.get("cap_status")}


def _conf_view(nv: dict | None) -> dict:
    cf = (nv or {}).get("confirmation") or {}
    srcs = [x for x in (cf.get("sources") or []) if x.get("url")]
    srcs.sort(key=lambda x: (x["kind"] != "news", x["paid"]))             # real headlines first, paid boosts last
    names, links, seen = [], [], set()
    for x in cf.get("sources") or []:
        n = f"{x['label']} ({x['source']})" if x["kind"] == "news" and x["source"] not in (None, x["label"]) else \
            f"{x['label']} boost (paid promo)" if x["kind"] == "boost" else f"{x['label']} {x['kind']}" if x["kind"] == "profile" else x["label"]
        if n not in names:
            names.append(n)
    for x in srcs:
        if x["url"] not in seen:
            seen.add(x["url"])
            links.append({"text": x["source"] if x["kind"] == "news" else x["label"], "url": x["url"], "title": x["title"], "news": x["kind"] == "news"})
    return {"status": cf.get("status") or "UNKNOWN", "count": cf.get("count", 0), "names": names, "links": links[:2]}


def _risk1(v: dict, th: dict) -> str:
    """The single most relevant risk, in plain words (first real risk from the detail-panel list)."""
    try:
        t = {"metrics": v["metrics"], "enrich": v["enrich"], "flags": v["flags"], "liq": v["liq"], "age_h": v["age_h"], "stage": v["stage"],
             "chg_h1": v["chg"].get("h1"), "vol_h1": v["vol"].get("h1")}
        rk = plain.plain_view(v["narrative"], th, t)["risks"] if v.get("narrative") else []
    except Exception:
        rk = []
    rk = [r for r in rk if not r.startswith("Coins like this")]
    return rk[0] if rk else "Coins like this can go to zero."


def lore_card(lv: dict | None) -> dict | None:
    """Compact narrative + thesis stored on an alert card (what the Telegram message and the X text show)."""
    if not lv:
        return None
    th = lv.get("thesis") or {}
    return {"strength": lv["strength"], "label": lv["label"], "story": lv.get("story") or [], "play": th.get("play"), "why": (th.get("why") or [])[:2],
            "next": (th.get("next") or [])[:2], "kills": [k for k in (th.get("kills") or []) if not k.startswith(("Liquidity", "Price falls"))][:2],
            "sources": [{"kind": x["kind"], "label": x["label"], "title": x["title"], "url": x["url"]} for x in (lv.get("sources") or []) if x.get("url")][:5],
            "writeup": {k: (lv.get("writeup") or {}).get(k) for k in ("first", "narrative", "lead", "thesis", "thesis_short")},
            "vamp": {"role": (lv.get("vamp") or {}).get("role"), "og_symbol": ((lv.get("vamp") or {}).get("og") or {}).get("symbol"), "copies_n": (lv.get("vamp") or {}).get("copies_n") or 0}}


def make_card(v: dict, cfg: Config | None = None) -> dict:
    th, m, e, chg, vol = v["thesis"], v["metrics"], v["enrich"], v["chg"], v["vol"]
    cfg = cfg or Config({})
    prim = (th.get("theme_context") or {}).get("primary") or {}
    vel = prim.get("velocity") or {}
    flagged = [b for b in th["bear"] if b.split(":")[0] in (v["flags"] or [])]
    bear1 = (flagged or th["bear"])[0]
    bull1 = th["bull"][0] if th["bull"] and not th["bull"][0].startswith("No strong") else None
    h1, h6 = vol.get("h1"), vol.get("h6")
    prior = (h6 - h1) / 5 if (h1 is not None and h6 and h6 > h1 and (v["age_h"] or 0) >= 6) else None
    liq = v["liq"]
    return {"ca": th["ca"], "symbol": v["symbol"], "name": v.get("name"), "pool": v.get("pool"), "price": v.get("price"),
            "theme": (th["theme_context"] or {}).get("theme"), "rank": prim.get("rank"), "of": prim.get("of"),
            "theme_label": prim.get("label"), "theme_delta": vel.get("score_delta"), "theme_vol_pct": vel.get("vol_pct"),
            "score": v["score"], "stage": v["stage"], "conviction": th["conviction"], "conviction_basis": "; ".join(th["conviction_basis"]),
            "chg_h1": chg.get("h1"), "chg_h6": chg.get("h6"), "vol_h1": h1, "vol_m15": vol.get("m15"),
            "vol_accel": m.get("vol_accel_15m_vs_1h") if (v["age_h"] or 0) >= 0.25 else None,
            "vol_vs_prior5h": (h1 / prior) if prior else None, "buy15": m.get("buy_ratio_15m"), "liq": liq,
            "top10": e.get("top10_pct_ex_lp"), "holders": e.get("holder_count"), "age_h": v["age_h"], "flags": list(v["flags"] or []),
            "bull1": bull1, "bear1": bear1, "invalid_liq": (liq * 0.6) if liq else None,
            "invalid1": next((x for x in th["invalidate"] if x.startswith("Liquidity")), th["invalidate"][0]),
            "headline": th["headline"],
            "story": list((v.get("narrative") or {}).get("short") or []), "hook": (v.get("narrative") or {}).get("hook"),
            "confirmation": _conf_view(v.get("narrative")), "lore": lore_card(v.get("lore")),
            "cap_usd": v.get("cap_usd"), "cap_kind": v.get("cap_kind"), "cap_status": v.get("cap_status"), "cap_label": mc.label(v.get("cap_kind")) if v.get("cap_kind") else "MCap",
            "cap_txt": mc.fmt(v.get("cap_usd")), "early": v.get("cap_status") == "early",
            "tier": mc.tier(v.get("cap_usd")), "tier_label": mc.tier_label(mc.tier(v.get("cap_usd"))) if v.get("cap_usd") else "",
            "conv_label": plain.CONV.get(th["conviction"], th["conviction"]), "stage_label": plain.STAGE.get(v["stage"], v["stage"]),
            "conf_label": plain.CONF_SHORT.get(((v.get("narrative") or {}).get("confirmation") or {}).get("status") or "UNKNOWN", "— Unconfirmed"),
            "line": plain.story_line(v["narrative"], {"chg_h1": chg.get("h1"), "age_h": v["age_h"]}) if v.get("narrative") else None,
            "risk1": _risk1(v, th), "exit1": f"Liquidity falls below {money(liq * 0.6)}" if liq else None,
            "links": {"chart": f"https://www.geckoterminal.com/solana/pools/{v['pool']}" if v.get("pool") else None,
                      "jupiter": swap_link(th["ca"]), "dashboard": f"{cfg.dashboard_url}/#t={th['ca']}"}}


# ---------------------------------------------------------------- renderers
def _p(x, d=0, sign=False):
    return "n/a" if x is None else (f"{x:+.{d}f}%" if sign else f"{x:.{d}f}%")


def _cut(x, n):
    x = " ".join(str(x or "").split())
    return x if len(x) <= n else x[:n].rsplit(" ", 1)[0].rstrip(" ,;:-") + "…"


def _esc(x):
    return html.escape(str(x), quote=False)


def _norm(c: dict) -> dict:
    """Fill the plain-English fields on cards stored before they existed (so old alerts can be re-rendered in the current format)."""
    if c.get("conv_label") and "risk1" in c:
        return c
    c = dict(c)
    st = ((c.get("confirmation") or {}).get("status")) or "UNKNOWN"
    c.setdefault("conv_label", plain.CONV.get(c.get("conviction"), c.get("conviction") or ""))
    c.setdefault("stage_label", plain.STAGE.get(c.get("stage"), c.get("stage") or ""))
    c.setdefault("conf_label", plain.CONF_SHORT.get(st, "— Unconfirmed"))
    c.setdefault("line", c.get("hook"))
    c.setdefault("cap_txt", mc.fmt(c.get("cap_usd")))
    c.setdefault("tier", mc.tier(c.get("cap_usd")))
    c.setdefault("tier_label", mc.tier_label(c["tier"]) if c.get("cap_usd") else "")
    c.setdefault("risk1", c.get("bear1") or "Coins like this can go to zero.")
    c.setdefault("exit1", f"Liquidity falls below {money(c['invalid_liq'])}" if c.get("invalid_liq") else None)
    return c


def telegram_message(c: dict, trigger: str, extra: dict | None = None) -> dict:
    """Short Telegram HTML (about 9 lines) + inline buttons: ticker, plain conviction, confirmed badge, one-line story, 3 numbers,
    one risk, the exit, the full CA. Only <b>, <i>, <code> are used. The full detail sits behind the Dashboard/Chart buttons."""
    x = extra or {}
    c = _norm(c)
    icon = plain.CONV_ICON.get({"Strong": "HIGH", "Watch": "MEDIUM", "Weak": "LOW", "Avoid": "AVOID"}.get(c["conv_label"], ""), "•")
    cf = c.get("confirmation") or {"status": "UNKNOWN", "names": [], "links": []}
    badge = c.get("conf_label") or "— Unconfirmed"
    sym = _esc(c["symbol"])
    if trigger == "conviction_up":
        head = f"🔼 <b>{sym} · {plain.CONV.get(x.get('prev'), x.get('prev', '?'))} → {c['conv_label']}</b> · {badge}"
    elif trigger == "followup_invalidated":
        head = f"🔴 <b>{sym} · Plan broken</b>"
    elif trigger == "followup_confirmed":
        head = f"✅ <b>{sym} · Holding up</b> · {c['conv_label']}"
    elif trigger == "followup_paper":
        head = f"{'🟢' if (x.get('return_pct') or 0) > 0 else '🔴'} <b>{sym} · {_esc(x.get('result') or 'paper result')}</b> · {c['conv_label']}"
    else:
        head = f"{icon} <b>{sym} · {c['conv_label']}</b> · {badge}"
    vp = ((c.get("lore") or {}).get("vamp") or {})
    tag = [plain.age_badge(c.get("age_h"))]          # the coin's age (and Vamp / OG) sit in the header line, right after the ticker and conviction
    if vp.get("role") and trigger not in FOLLOWUPS:
        tag.append(f"🧛 Vamp of ${_esc(vp.get('og_symbol') or 'OG')}" if vp["role"] == "vamp" else
                   "👑 OG" + (f" · {vp['copies_n']} vamp{'s' if vp['copies_n'] != 1 else ''}" if vp.get("copies_n") else ""))
    if any(tag):
        head = head.replace("</b>", "</b> · " + " · ".join(x for x in tag if x), 1)
    if c.get("early") and trigger not in FOLLOWUPS:
        head += " · 🌱 Early"
    if (c.get("lore") or {}).get("label") and trigger not in FOLLOWUPS:
        head += f" · {_esc(c['lore']['label'])}"
    L = [head]
    story = _esc(c.get("line") or (c.get("hook") or ""))
    lv = c.get("lore")
    if trigger == "followup_invalidated":
        L += [f"<b>Why:</b> {_esc(x.get('reason', ''))}", f"<b>Since alert:</b> {_esc(x.get('since', ''))}"]
    elif trigger == "followup_paper":
        L += [f"<b>Paper result:</b> {_esc(x.get('detail', ''))}", f"<b>Why it closed:</b> {_esc(x.get('reason', ''))}", "<i>Paper trade, no real money. Rules: tailwind-scanner.onrender.com, Track record.</i>"]
    elif trigger == "followup_confirmed":
        L += [f"<b>After {_esc(x.get('mins', '?'))} min:</b> {_esc(x.get('reason', ''))}", f"<b>Since alert:</b> {_esc(x.get('since', ''))}"]
    elif lv and (lv.get("writeup") or {}).get("thesis"):
        w = lv["writeup"]
        def _strip_lab(s, lab):
            s = s or ""
            return s[len(lab):].strip() if s.startswith(lab) else s
        th = _strip_lab(w["thesis"], "Thesis:")
        sf = loresrc.split_source_first(th)
        if sf:                                           # source-first thesis: 'Lore: From an X post by @h: "..."' + 'X: post by @h' link
            L.append("<b>Lore:</b> " + _esc(_cut(f"From an X post by @{sf[0]}: {sf[1]}", 760)))
            src = next((s_ for s_ in (lv.get("sources") or []) if s_.get("kind") == "post" and loresrc.safe_url(s_.get("url"))
                        and f"@{sf[0].lower()}" in (str(s_.get("label") or "") + str(s_.get("title") or "")).lower()), None)
            if src:
                L.append(f'<b>X:</b> <a href="{html.escape(loresrc.safe_url(src["url"]), quote=True)}">post by @{_esc(sf[0])}</a>')
        else:
            L.append(_esc(_cut(th, 760)))
    elif lv and lv.get("story"):                     # 'thesis: <narrative and play>' first, then why, what confirms it, what kills it; sources last as buttons
        play = lv.get("play") if lv.get("strength") != "NONE" else None
        L.append("<b>thesis:</b> " + _esc(_cut(" ".join(list(lv["story"][:3]) + ([play] if play else [])), 640)))
        if play:
            if lv.get("why"):
                L.append(f"📈 <b>Why it can run:</b> {_esc(_cut(lv['why'][0], 160))}")
            if lv.get("next"):
                L.append(f"✅ <b>Confirms:</b> {_esc(_cut(lv['next'][0], 120))}")
            if lv.get("kills"):
                L.append(f"☠️ <b>Kills it:</b> {_esc(_cut(lv['kills'][0], 150))}")
    elif story:
        L.append(f"<i>{story}</i>")
    if cf["status"] == "CONFIRMED" and cf.get("names") and trigger not in ("followup_invalidated",):
        L[-1] += f"\n✅ Confirmed by {_esc(', '.join(cf['names'][:2]))}"
    has_wu = bool(lv and (lv.get("writeup") or {}).get("thesis")) and trigger not in FOLLOWUPS
    if not has_wu:
      L += ["", (f"{c['cap_txt']} {c.get('cap_label', 'MCap')}" + (f" ({c['tier_label']})" if c.get("tier_label") else "") + " · " if c.get("cap_usd") else "mcap ? · ") + f"{_p(c['chg_h1'], 0, True)} 1h · {money(c['liq'])} liquidity · "
          + (f"{c['holders']:,} holders" if c.get("holders") else "holders unknown")]
    if trigger not in FOLLOWUPS and not has_wu:
        L.append(f"⚠️ <b>Risk:</b> {_esc(c.get('risk1') or c['bear1'])}")
        if c.get("exit1"):
            L.append(f"🚪 <b>Exit:</b> {_esc(c['exit1'])}")
    L += ["", f"<code>{_esc(c['ca'])}</code>", f"<i>{DISCLAIMER} {ATTRIB}.</i>"]
    btn = [{"text": "Chart", "url": c["links"]["chart"]}, {"text": "Jupiter quote", "url": c["links"]["jupiter"]},
           {"text": "Tailwind page", "url": c["links"]["dashboard"]}]
    rows = [[b for b in btn if b["url"]]]
    if lv and lv.get("sources") and trigger not in FOLLOWUPS:     # clickable proof for the narrative
        ic = {"og": "↩ ", "post": "𝕏 ", "news": "📰 ", "trending": "📈 ", "site": "🌐 ", "watch": "👁 "}
        rows.append([{"text": (ic.get(x["kind"], "🔗 ") + {"post": "post", "site": "website", "link": x["label"].split(" (")[0]}.get(x["kind"], x["label"].split(" (")[0]))[:26], "url": x["url"]}
                        for x in lv["sources"][:4]])
    elif cf.get("links"):
        rows.append([{"text": ("📰 " if l.get("news") else "🔗 ") + l["text"][:24], "url": l["url"]} for l in cf["links"]])
    return {"text": "\n".join(L), "parse_mode": "HTML", "buttons": rows}


def theme_message(t: dict, cfg: Config) -> dict:
    """t: theme dict {name, rank, of, score, velocity, vol_h1, vol_accel, members, top: [{symbol, ca, score, stage}]}"""
    v = t["velocity"]
    L = [f"🔥 <b>{_esc(t['name'])} is heating up</b>",
         f"{t['members']} coins · {money(t['vol_h1'])} traded in 1h · score {v['score_delta']:+.1f} vs 30m", "", "<b>Coins to watch</b>"]
    for x in t["top"][:2]:
        L += [f"{_esc(x['symbol'])} · {plain.STAGE.get(x['stage'], x['stage'])}", f"<code>{_esc(x['ca'])}</code>"]
    L += ["", f"<i>{DISCLAIMER} {ATTRIB}.</i>"]
    return {"text": "\n".join(L), "parse_mode": "HTML",
            "buttons": [[{"text": "Dashboard", "url": f"{cfg.dashboard_url}/"}]]}


def _tweet_len(s: str) -> int:
    import re
    return len(re.sub(r"https?://\S+", "x" * 23, s))          # X counts every link as 23 characters


def _ascii(t: str) -> str:
    for a, b in (("“", '"'), ("”", '"'), ("’", "'"), ("‘", "'"), ("→", "->"), ("…", "..."), ("·", "|"), ("–", "-"), ("—", "-")):
        t = t.replace(a, b)
    return t.encode("ascii", "ignore").decode()


def x_text(c: dict, trigger: str, extra: dict | None = None) -> str:
    """<= 280 chars, lowercase, short lines, no hashtags or emoji, full CA on its own line. Optional lines are dropped, never the CA."""
    x = extra or {}
    c = _norm(c)
    lead = {"new_cross": "new signal", "conviction_up": f"upgraded {plain.CONV.get(x.get('prev'), '').lower()} to {c['conv_label'].lower()}",
            "followup_invalidated": "invalidated", "followup_confirmed": "confirmed", "followup_paper": "paper result"}.get(trigger, trigger.replace("_", " "))
    th = (c["theme"] or "unthemed").lower() + (f" {c['rank']}/{c['of']}" if c["rank"] else "") + (f" {c['theme_label'].lower()}" if c["theme_label"] else "")
    mk = (f"{c.get('cap_label', 'mcap').lower()} {mc.fmt(c['cap_usd']).lower()} | " if c.get("cap_usd") else "") + f"liq {money(c['liq']).lower()} | vol1h {money(c['vol_h1']).lower()}"
    if c["buy15"] is not None:
        mk += f" | buys {c['buy15'] * 100:.0f}%"
    if c["top10"] is not None:
        mk += f" | top10 {c['top10']:.0f}%"
    # (priority: higher is dropped first when over 280 chars; None = never dropped)
    cf = c.get("confirmation") or {}
    hook = _ascii((c.get("hook") or "").lower())[:78].rstrip(" |.-,:;")
    parts = [(None, f"{lead}: {c['symbol'].lower()} | {th}"),
             (5, hook),
             (3, f"{cf['status'].lower()} by {cf['count']} source{'s' if cf['count'] != 1 else ''}" if cf.get("status") in ("CONFIRMED", "PARTIAL") else ""),
             (1, x["reason"].lower()[:90] if trigger.startswith("followup") and x.get("reason") else ""),
             (3, f"{c['conv_label'].lower()} | {c['stage_label'].lower()}"),
             (None, mk),
             (2, f"1h {_p(c['chg_h1'], 0, True)} | 6h {_p(c['chg_h6'], 0, True)} | age {age(c['age_h'] or 0)}"),
             (4, f"invalid if liq < {money(c['invalid_liq']).lower()}" if c["invalid_liq"] else ""),
             (None, c["ca"]), (None, "not financial advice")]
    parts = [(p, l) for p, l in parts if l]
    while _tweet_len("\n".join(l for _, l in parts)) > 280:
        droppable = [i for i, (p, _) in enumerate(parts) if p is not None]
        if not droppable:
            break
        parts.pop(max(droppable, key=lambda i: parts[i][0]))
    out = "\n".join(l for _, l in parts)
    if _tweet_len(out) > 280:                                  # last resort: trim the first line, never the CA
        first = parts[0][1]
        parts[0] = (None, first[:max(10, len(first) - (_tweet_len(out) - 280))])
        out = "\n".join(l for _, l in parts)
    return out


def discord_payload(c: dict, trigger: str, extra: dict | None = None) -> dict:
    tg = telegram_message(c, trigger, extra)["text"]
    md = tg.replace("<b>", "**").replace("</b>", "**").replace("<i>", "*").replace("</i>", "*").replace("<code>", "`").replace("</code>", "`")
    md = html.unescape(md) + f"\n[Chart]({c['links']['chart']}) · [Jupiter]({c['links']['jupiter']}) · [Dashboard]({c['links']['dashboard']})" + "".join(f" · [{l['text']}]({l['url']})" for l in (c.get("confirmation") or {}).get("links", []))
    return {"content": md[:1990], "allowed_mentions": {"parse": []}}


def webhook_payload(c: dict, trigger: str, extra: dict | None = None) -> dict:
    return {"source": "tailwind", "attribution": ATTRIB, "disclaimer": DISCLAIMER, "trigger": trigger, "extra": extra or {}, "alert": c}


def render_all(c: dict, trigger: str, extra: dict | None, channels: list[str], cfg: Config) -> dict:
    out = {}
    for ch in channels:
        if ch == "telegram":
            out[ch] = telegram_message(c, trigger, extra) if trigger != "theme_rising" else theme_message(c, cfg)
        elif ch == "x":
            out[ch] = {"text": x_text(c, trigger, extra)} if trigger != "theme_rising" else {"text": x_theme_text(c)}
        elif ch == "discord":
            out[ch] = discord_payload(c, trigger, extra) if trigger != "theme_rising" else {"content": html.unescape(theme_message(c, cfg)["text"].replace("<b>", "**").replace("</b>", "**").replace("<i>", "*").replace("</i>", "*").replace("<code>", "`").replace("</code>", "`"))[:1990]}
        elif ch == "webhook":
            out[ch] = webhook_payload(c, trigger, extra)
    return out


def x_theme_text(t: dict) -> str:
    v = t["velocity"]
    lines = [f"theme rising: {t['name'].lower()} {t['rank']}/{t['of']}", f"score {t['score']:.0f} ({v['score_delta']:+.0f} pts) | vol1h {money(t['vol_h1']).lower()} | {t['members']} tokens"]
    for x in t["top"][:2]:
        lines += [f"{x['symbol'].lower()} {x['score']:.0f}", x["ca"]]
    lines.append("not financial advice")
    out = "\n".join(lines)
    while _tweet_len(out) > 280 and len(lines) > 4:
        lines.pop(-3 if len(lines) > 5 else 2)
        out = "\n".join(lines)
    return out


# ---------------------------------------------------------------- transport (mock _http_post in tests)
def _http_post(url: str, body: bytes, headers: dict, timeout: float = 12.0) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def _pct(s: str) -> str:
    return urllib.parse.quote(str(s), safe="~-._")


def x_oauth_header(method: str, url: str, keys: dict, nonce: str | None = None, ts: str | None = None) -> str:
    """OAuth 1.0a (HMAC-SHA1) Authorization header. JSON bodies are not part of the signature base string."""
    p = {"oauth_consumer_key": keys["x_key"], "oauth_nonce": nonce or secrets.token_hex(16), "oauth_signature_method": "HMAC-SHA1",
         "oauth_timestamp": ts or str(int(time.time())), "oauth_token": keys["x_token"], "oauth_version": "1.0"}
    norm = "&".join(f"{_pct(k)}={_pct(v)}" for k, v in sorted(p.items()))
    base = "&".join([method.upper(), _pct(url), _pct(norm)])
    key = f"{_pct(keys['x_secret'])}&{_pct(keys['x_token_secret'])}"
    p["oauth_signature"] = base64.b64encode(hmac.new(key.encode(), base.encode(), hashlib.sha1).digest()).decode()
    return "OAuth " + ", ".join(f'{_pct(k)}="{_pct(v)}"' for k, v in sorted(p.items()))


def send(ch: str, rendered: dict, cfg: Config, reply_to: str | None = None) -> tuple[str, str | None]:
    """Really send one rendered alert. Returns (status, message_id). Never logs URLs or credentials."""
    try:
        if ch == "telegram":
            btns = [[b for b in row if b["url"].startswith("https://")] for row in rendered["buttons"]]   # Telegram rejects http/localhost buttons
            body = {"chat_id": cfg.secret("tg_chat"), "text": rendered["text"], "parse_mode": "HTML", "disable_web_page_preview": True}
            if any(btns):
                body["reply_markup"] = {"inline_keyboard": [r for r in btns if r]}
            if reply_to:
                body["reply_to_message_id"] = int(reply_to)
            code, data = _http_post(f"https://api.telegram.org/bot{cfg.secret('tg_token')}/sendMessage", json.dumps(body).encode(),
                                    {"Content-Type": "application/json"})
            mid = None
            if code == 200:
                try:
                    mid = str(json.loads(data)["result"]["message_id"])
                except Exception:
                    pass
            return ("sent" if code == 200 else f"failed:{code}"), mid
        if ch == "discord":
            code, _ = _http_post(cfg.secret("discord"), json.dumps(rendered).encode(), {"Content-Type": "application/json"})
            return ("sent" if code in (200, 204) else f"failed:{code}"), None
        if ch == "webhook":
            code, _ = _http_post(cfg.secret("webhook"), json.dumps(rendered).encode(), {"Content-Type": "application/json"})
            return ("sent" if 200 <= code < 300 else f"failed:{code}"), None
        if ch == "x":
            url = "https://api.x.com/2/tweets"
            hdr = {"Authorization": x_oauth_header("POST", url, cfg._secret), "Content-Type": "application/json"}
            code, _ = _http_post(url, json.dumps({"text": rendered["text"]}).encode(), hdr)
            return ("sent" if code in (200, 201) else f"failed:{code}"), None
    except Exception as e:                                   # type name only: exception text could contain a URL
        return f"failed:{type(e).__name__}", None
    return "failed:unknown_channel", None


# ---------------------------------------------------------------- engine
def _now_ts(now: datetime) -> float:
    return now.timestamp()


def _store_alert(db, now, trigger, token, symbol, theme, score, conviction, statuses, rendered, card, reply_to=None) -> int:
    live = [s for s in statuses.values()]
    overall = "dry_run" if all(s == "dry_run" for s in live) else ("sent" if all(s == "sent" for s in live) else
              ("failed" if not any(s == "sent" for s in live) else "partial"))
    cur = db.execute("INSERT INTO alerts(ts,trigger,token,symbol,theme,score,conviction,status,channels,rendered,card,reply_to) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                     (now.isoformat(), trigger, token, symbol, theme, score, conviction, overall, json.dumps(statuses),
                      json.dumps(rendered), json.dumps(card, default=str), reply_to))
    return cur.lastrowid


def _dispatch(db, cfg, now, trigger, token, symbol, theme, score, conviction, card, extra=None, reply_alert=None, log=print):
    ch = cfg.render_channels()
    from . import subscribers as subs
    tier = subs.card_tier(card) if isinstance(card, dict) and "theme_rising" != trigger else ""
    if tier != "" and tier not in cfg.channel_bands:            # shared channels only get their current tiers; the subscribers channel filters per user
        ch = [c for c in ch if c == "subscribers"]
    if not ch:
        return None
    rendered = render_all(card, trigger, extra, [c for c in ch if c != "subscribers"], cfg)
    reply_msg = None
    if reply_alert:
        r = db.execute("SELECT channels FROM alerts WHERE id=?", (reply_alert,)).fetchone()
        reply_msg = (json.loads(r[0]).get("_msg_id") if r else None)
    statuses, msg_id = {}, None
    for c in ch:
        if c == "subscribers":
            continue
        if cfg.dry_run:
            statuses[c] = "dry_run"
        else:
            statuses[c], mid = send(c, rendered[c], cfg, reply_msg if c == "telegram" else None)
            if c == "telegram" and mid:
                msg_id = mid
    aid_pre = None
    if msg_id:
        statuses["_msg_id"] = msg_id
    aid = _store_alert(db, now, trigger, token, symbol, theme, score, conviction,
                       {k: v for k, v in statuses.items() if not k.startswith("_")} or {"subscribers": "pending"}, rendered, card, reply_alert)
    db.execute("UPDATE alerts SET tier=? WHERE id=?", (tier, aid))
    if "subscribers" in ch:
        from . import subscribers as subs
        res = subs.broadcast(db, card, trigger, extra, cfg, alert_id=aid, reply_alert=reply_alert, live=cfg.telegram_live, now=now)
        statuses["subscribers"] = res["status"]
        s = json.loads(db.execute("SELECT channels FROM alerts WHERE id=?", (aid,)).fetchone()[0])
        s["subscribers"] = res["status"]
        s.pop("pending", None)
        if res.get("sample"):
            r2 = json.loads(db.execute("SELECT rendered FROM alerts WHERE id=?", (aid,)).fetchone()[0])
            r2.setdefault("telegram", res["sample"]); db.execute("UPDATE alerts SET rendered=? WHERE id=?", (json.dumps(r2), aid))
        vis = {k: v for k, v in s.items()}
        sts = [v for k, v in vis.items() if k != "_msg_id"]
        overall = "none" if sts and all(x == "none" for x in sts) else "dry_run" if all(x in ("dry_run", "none", "paused") or str(x).startswith("dry_run") for x in sts) else ("failed" if not any(str(x).startswith("sent") for x in sts) else ("sent" if all(str(x).startswith("sent") or x == "none" for x in sts) else "partial"))
        db.execute("UPDATE alerts SET channels=?, status=? WHERE id=?", (json.dumps({**s, **({"_msg_id": msg_id} if msg_id else {})}), overall, aid))
    elif msg_id:
        s = json.loads(db.execute("SELECT channels FROM alerts WHERE id=?", (aid,)).fetchone()[0]); s["_msg_id"] = msg_id
        db.execute("UPDATE alerts SET channels=? WHERE id=?", (json.dumps(s), aid))
    log(f"[alerts] {'DRY-RUN' if cfg.dry_run else 'LIVE'} {trigger} {symbol} #{aid} -> {','.join(ch)}")
    return aid


def _prev_score(db, sid, token):
    r = db.execute("SELECT score FROM signals WHERE scan_id=(SELECT MAX(id) FROM scans WHERE id<?) AND token=?", (sid, token)).fetchone()
    return r[0] if r else None


def process_scan(db, cfg: Config, rows: list[dict], narr: list[dict], sid: int, now: datetime, log=print) -> dict:
    """Evaluate triggers for one finished scan. rows need r['thesis']; narr is the theme list with velocity. Idempotent per scan."""
    out = {"new": 0, "upgrades": 0, "themes": 0, "followups": 0, "skipped_rate": 0, "skipped_cooldown": 0}
    if not cfg.enabled:
        return out
    ensure_schema(db)
    ts = _now_ts(now)
    from . import subscribers as subs
    tiers_on = set(cfg.channel_bands) | (subs.wanted_tiers(db) if cfg.subscribers else set())     # current tiers someone wants alerts for
    since = (now - timedelta(hours=1)).isoformat()

    def sent_last_hour(tier=None):
        """New / upgrade / theme alerts in the last hour (follow-ups are exempt). Rate limit is per tier, so Mid / High do not starve Low."""
        if tier:
            return db.execute("SELECT COUNT(*) FROM alerts WHERE ts>? AND trigger NOT LIKE 'followup%' AND (tier=? OR tier IS NULL)", (since, tier)).fetchone()[0]
        return db.execute("SELECT COUNT(*) FROM alerts WHERE ts>? AND trigger NOT LIKE 'followup%'", (since,)).fetchone()[0]

    by_token = {r["token"]: r for r in rows}
    cands = []
    for r in sorted(rows, key=lambda r: -(r["sig"]["score"] + lore.RANK_BOOST.get(r.get("narr_strength") or "", 0.0))):      # best story first
        filt.apply(r, rug=filt.rug_from(r), jup=filt.jup_from(r), vamp=filt.vamp_from(r))
        if not filt.in_range(r):                    # outside the live $2K–$20K window (or the env override): never alert
            out["skipped_cap"] = out.get("skipped_cap", 0) + 1
            continue
        if "junk" not in r:
            filt.stamp(r, rug=filt.rug_from(r), jup=filt.jup_from(r), vamp=filt.vamp_from(r))
        if r.get("junk"):                           # junk coins (no story, bundled/insiders, mint/freeze, concentrated holders) never alert
            out["skipped_junk"] = out.get("skipped_junk", 0) + 1
            if r.get("narr_strength") == "NONE" or filt.REASON_NO_STORY in (r.get("junk_reasons") or []):
                out["skipped_nostory"] = out.get("skipped_nostory", 0) + 1
            continue
        rt = (r.get("band") or filt.band_of(r)) if "cap_status" in r else "low"     # current tier: low / average / higher
        if rt not in tiers_on:                      # alerts only for tiers somebody wants (default Low cap); unknown market cap never alerts
            out["skipped_tier"] = out.get("skipped_tier", 0) + 1
            continue
        th, score, tok = r["thesis"], r["sig"]["score"], r["token"]
        st = db.execute("SELECT last_conviction,last_score,last_alert_ts FROM alert_state WHERE token=?", (tok,)).fetchone()
        prev = st[1] if st else _prev_score(db, sid, tok)
        conv = th["conviction"]
        trig, extra = None, {}
        if "new_cross" in cfg.triggers and score >= cfg.min_score and (prev is None or prev < cfg.min_score) and conv != "AVOID" and r["sig"]["stage"] not in ("EXTENDED", "FADING"):
            trig = "new_cross"
        elif ("conviction_up" in cfg.triggers and st and st[0] and CONV_RANK.get(conv, 0) > CONV_RANK.get(st[0], 0)
              and CONV_RANK.get(conv, 0) >= CONV_RANK.get(cfg.min_conviction, 2)):
            trig, extra = "conviction_up", {"prev": st[0]}
        if trig:
            if st and st[2] and ts - st[2] < cfg.cooldown_min * 60:
                out["skipped_cooldown"] += 1
            else:
                cands.append((trig, r, extra))
    for trig, r, extra in cands:
        if sent_last_hour(r.get("cap_tier") or "low") >= cfg.max_per_hour:
            out["skipped_rate"] += 1
            continue
        card = make_card(row_view(r), cfg)
        aid = _dispatch(db, cfg, now, trig, r["token"], r["symbol"], card["theme"], r["sig"]["score"], card["conviction"], card, extra, log=log)
        if aid:
            db.execute("INSERT INTO alert_state(token,last_conviction,last_score,last_seen,last_alert_ts) VALUES(?,?,?,?,?) "
                       "ON CONFLICT(token) DO UPDATE SET last_alert_ts=excluded.last_alert_ts", (r["token"], card["conviction"], r["sig"]["score"], now.isoformat(), ts))
            if "followup" in cfg.triggers:
                db.execute("INSERT INTO alert_watch(token,alert_id,ts,symbol,liq,score,conviction,price,theme,status,msg_id,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (r["token"], aid, ts, r["symbol"], r["liq"], r["sig"]["score"], card["conviction"], r.get("price_usd"), card["theme"], "open", None, ts))
            out["new" if trig == "new_cross" else "upgrades"] += 1
    # theme turning RISING
    if "theme_rising" in cfg.triggers:
        for i, n in enumerate([x for x in narr if not x.get("unthemed")], 1):
            lab = (n.get("velocity") or {}).get("label")
            st = db.execute("SELECT last_label,last_alert_ts FROM alert_theme WHERE theme=?", (n["narrative"],)).fetchone()
            fire = (lab == "RISING" and (not st or st[0] != "RISING") and not (st and st[1] and ts - st[1] < cfg.theme_cooldown_min * 60)
                    and sent_last_hour() < cfg.max_per_hour)
            if fire:
                top = [{"symbol": x["symbol"], "ca": x["token"], "score": x["score"], "stage": x["stage"]} for x in (n.get("tokens") or [])[:3]]
                card = {"name": n["narrative"], "rank": i, "of": len([x for x in narr if not x.get("unthemed")]), "score": n["score"],
                        "velocity": n["velocity"], "vol_h1": n["vol_h1"], "vol_accel": n["vol_accel"], "members": n["members"],
                        "early_share": n.get("early_share") or 0, "top": top}
                if _dispatch(db, cfg, now, "theme_rising", None, n["narrative"], n["narrative"], n["score"], None, card, log=log):
                    out["themes"] += 1
                    db.execute("INSERT INTO alert_theme(theme,last_label,last_alert_ts) VALUES(?,?,?) ON CONFLICT(theme) DO UPDATE SET last_label=excluded.last_label,last_alert_ts=excluded.last_alert_ts", (n["narrative"], lab, ts))
                    continue
            db.execute("INSERT INTO alert_theme(theme,last_label,last_alert_ts) VALUES(?,?,NULL) ON CONFLICT(theme) DO UPDATE SET last_label=excluded.last_label", (n["narrative"], lab))
    # follow-ups on flagged coins
    if "followup" in cfg.triggers:
        for token, aid, t0, sym, liq0, sc0, conv0, p0, theme, msg_id in db.execute(
                "SELECT token,alert_id,ts,symbol,liq,score,conviction,price,theme,msg_id FROM alert_watch WHERE status='open'").fetchall():
            r = by_token.get(token)
            if ts - t0 > 24 * 3600 or (not r and ts - t0 > 6 * 3600):
                db.execute("UPDATE alert_watch SET status='expired' WHERE token=? AND alert_id=?", (token, aid))
                continue
            if not r:
                continue
            liq, sc, fl = r["liq"], r["sig"]["score"], r["sig"]["flags"]
            reasons = []
            if liq0 and liq < 0.6 * liq0:
                reasons.append(f"liquidity {money(liq)} is below 60% of the {money(liq0)} at alert")
            if "DUMPING" in fl:
                reasons.append("price fell 30%+ in an hour (DUMPING)")
            if "HONEYPOT" in fl:
                reasons.append("HONEYPOT flag appeared")
            if sc < 40:
                reasons.append(f"score {sc:.1f} fell below 40")
            price = r.get("price_usd")
            since = f"score {sc0:.1f} → {sc:.1f}, liquidity {money(liq0)} → {money(liq)}" + (f", price {100 * (price / p0 - 1):+.0f}%" if p0 and price else "")
            card = make_card(row_view(r), cfg)
            mins = round((ts - t0) / 60)
            th_label = card["theme_label"]
            buy = card["buy15"]
            if reasons:
                done = _dispatch(db, cfg, now, "followup_invalidated", token, sym, card["theme"], sc, card["conviction"], card,
                                 {"reason": "; ".join(reasons), "since": since}, reply_alert=aid, log=log)
                status = "invalidated"
            elif (mins >= 30 and liq0 and liq >= 0.8 * liq0 and sc >= sc0 - 10 and buy is not None and buy > 0.5 and th_label != "COOLING"):
                done = _dispatch(db, cfg, now, "followup_confirmed", token, sym, card["theme"], sc, card["conviction"], card,
                                 {"reason": f"liquidity held at {money(liq)} (≥80% of {money(liq0)}), buys {buy * 100:.0f}%, score {sc:.1f} vs {sc0:.1f}"
                                            + (f", theme {th_label}" if th_label else ""), "since": since, "mins": mins}, reply_alert=aid, log=log)
                status = "confirmed"
            else:
                continue
            if done:
                db.execute("UPDATE alert_watch SET status=? WHERE token=? AND alert_id=?", (status, token, aid))
                out["followups"] += 1
    # remember state for every decent coin (drives upgrade + new-cross detection next scan)
    for r in rows:
        if r["sig"]["score"] >= 40 and ((r.get("band") or filt.band_of(r)) if "cap_status" in r else "low") in tiers_on:
            db.execute("INSERT INTO alert_state(token,last_conviction,last_score,last_seen,last_alert_ts) VALUES(?,?,?,?,NULL) "
                       "ON CONFLICT(token) DO UPDATE SET last_conviction=excluded.last_conviction,last_score=excluded.last_score,last_seen=excluded.last_seen",
                       (r["token"], r["thesis"]["conviction"], r["sig"]["score"], now.isoformat()))
    db.commit()
    return out


def paper_followups(db, cfg: Config, tracker, now: datetime, log=print) -> int:
    """Reply to the original alert with the auto-paper result once a call has closed ('+42% since alert'). Dry-run like every alert."""
    if not cfg.enabled:
        return 0
    ensure_schema(db)
    n = 0
    for c in tracker.follow_ups():
        row = db.execute("SELECT card FROM alerts WHERE id=?", (c["alert_id"],)).fetchone()
        tracker.mark_reported(c["id"])                       # one result per call, even if no channel is on
        if not row or c["return_pct"] is None:
            continue
        try:
            card = json.loads(row[0])
        except Exception:
            continue
        ret = c["return_pct"]
        cap = (f", market cap {mc.fmt(c['entry_cap'])} → {mc.fmt(c['exit_cap'])}" if c.get("entry_cap") and c.get("exit_cap") else "")
        extra = {"result": f"{ret:+.0f}% since alert", "return_pct": ret, "reason": c["exit_reason"] or "",
                 "detail": f"{ret:+.0f}% after {c['held_h']:g}h{cap} (net of an assumed 1% cost)"}
        if _dispatch(db, cfg, now, "followup_paper", c["token"], c["symbol"], card.get("theme"), card.get("score"), card.get("conviction"), card, extra, reply_alert=c["alert_id"], log=log):
            n += 1
    db.commit()
    return n


def feed(db, limit: int = 40, trigger: str | None = None) -> list[dict]:
    """Recent alerts (newest first) with their rendered text per channel, for the dashboard Alerts tab."""
    ensure_schema(db)
    q = "SELECT id,ts,trigger,token,symbol,theme,score,conviction,status,channels,rendered,reply_to FROM alerts"
    args: list = []
    if trigger:
        q += " WHERE trigger=?"; args.append(trigger)
    q += " ORDER BY id DESC LIMIT ?"; args.append(limit)
    out = []
    for i, ts, trig, tok, sym, theme, sc, conv, st, ch, rend, rep in db.execute(q, args):
        rend = json.loads(rend)
        if st == "dry_run":                                              # previews only: always show the current short format
            rend = _rerender(db, i, trig, rend)
        out.append({"id": i, "ts": ts, "trigger": trig, "title": TITLES.get(trig, trig), "token": tok, "ca": tok, "symbol": sym, "theme": theme,
                    "score": sc, "conviction": conv, "status": st, "channels": {k: v for k, v in json.loads(ch).items() if not k.startswith("_")},
                    "rendered": rend, "reply_to": rep})
    return out


def _rerender(db, aid: int, trig: str, rend: dict) -> dict:
    """Re-render an old DRY-RUN alert from its stored card with the current templates (nothing was ever sent for these)."""
    try:
        if "telegram" not in rend or trig == "followup_paper":
            return rend
        card = json.loads(db.execute("SELECT card FROM alerts WHERE id=?", (aid,)).fetchone()[0])
        old = rend["telegram"].get("text", "")
        if "<b>Risk:</b>" in old or "is heating up" in old or ("followup" in trig and "Plan broken" in old or "Holding up" in old):
            return rend                                                   # already the short format
        import re
        extra = {}
        m = re.search(r"CONVICTION UP (\w+) →", old)
        if m:
            extra["prev"] = m.group(1)
        for k, pat in (("reason", r"(?:<b>Why:</b>|<b>Confirmed after [^<]*</b>) ([^\n]*)"), ("since", r"<b>Since alert:</b> ([^\n]*)"), ("mins", r"Confirmed after (\d+) min")):
            m = re.search(pat, old)
            if m:
                extra[k] = html.unescape(m.group(1))
        cfg = Config({})
        return render_all(card, trig, extra, list(rend.keys()), cfg)
    except Exception:
        return rend
