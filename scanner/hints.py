"""NARRATIVE HINTS: an optional, READ-ONLY feed of human-quality narrative context (what the story is, why now, which coins were
pinged early, which ones broke or were skipped and why) that Tailwind matches against the coins it scans.

Set NARRATIVE_HINTS_PATH in .env to a JSON file (unset = feature off; nothing else changes). The file is re-read on every scan / API call
whenever its modification time changes, and Tailwind NEVER writes to it. Two shapes are understood (docs/hints-format.md):
  * the simple generic format  {"metas": [...], "hints": [{time, type, narrative, ca|cas, ticker, mc, note, urls}]}
  * the log written by the 'Early memecoin narrative watch' bot  {"alerts": [], "active_metas": [], "reviewed_skipped": [], "deep_dive_covered": []}
(a file may mix both).

Matching, per coin:
  STRONG  the coin's exact CA appears in an entry: any CA-like field or anywhere in the free text (base58 / 0x regex).
          Counts as ONE independent confirmation source ('Narrative watch') unless the entry says the thesis broke or the coin is a copy / was skipped
          for a risk (then it is a risk and lowers conviction instead).
  WEAK    the ticker or name appears (whole word) in an active meta or a recent alert narrative, the coin launched around the same time or later,
          and the theme agrees. Generic words (SAFE, MOON, CAT ...) never match on the ticker alone: they need the full coin name. Context only.
Recency: a hint is full strength for 24h, fades linearly to half at 48h and counts as 'faded' after that (shown, never counted)."""
from __future__ import annotations
import json, os, re
from datetime import datetime, timezone, timedelta
from .themes import classify, OTHER

CA_RX = re.compile(r"\b(?:0x[0-9a-fA-F]{40}|[1-9A-HJ-NP-Za-km-z]{32,44})\b")
X_URL_RX = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/[^\s)\]\"'>,;]+", re.I)
POST_ID_RX = re.compile(r"(?<!\d)(\d{18,19})(?!\d)")
POST_FIELDS = ("post", "source", "possible_source", "also_posts", "posts", "x_posts")
COPY_FIELDS = ("copies", "copies_warned", "avoid", "rival", "copy")
ALT_FIELDS = ("alt", "alts", "alt_ca", "bsc_ca", "secondary", "lead", "lead_ca", "top_solana", "watch")
FRESH_H, FADED_H = 24.0, 48.0
RISK_RX = re.compile(r"\b(paid|shill\w*|bots?|botted|rug\w*|scam\w*|dump\w*|dead|faded|fading|cooling|copy|copies|copycat\w*|vamp\w*|late|past early|honeypot|"
                     r"unlock\w*|fragmented|zero-liq|flagged|farm\w*|risky|spam|old|broken|crashed)\b", re.I)
NOSTORY_RX = re.compile(r"\b(no story|no narrative|generic|no catalyst|nothing memeable|no traction|small)\b", re.I)
GENERIC = set("""safe moon cat dog pepe doge ai sol usd coin token meme memes baby elon trump god king based bull bear pump fun gold love win wif the one
new top buy hold now quantum agent agi gpt btc eth bnb tech game play pay free cash money rich real true best good bad big small mini mega
super hyper ultra alpha beta omega sigma chad wojak frog hippo duck fish whale bird horse wolf lion tiger fox pig cow sheep goat panda ape monkey
hamster rabbit bunny snake dragon wrapped charity spin year news live max pro plus""".split())
LABEL = {"EARLY": "Early ping", "CATALYST": "Catalyst", "UPDATE": "Update", "THESIS_BROKEN": "Thesis broken", "SKIPPED": "Skipped",
         "COPY": "Copycat / avoid", "META": "Active meta", "DEEP_DIVE": "Deep-dive item", "NOTE": "Note"}
_CACHE: dict = {}


# ------------------------------------------------------------------------------------------------------------------ parsing
def _dt(s):
    if not s:
        return None
    try:
        d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone(timedelta(hours=1)))      # naive times are Lagos time (UTC+1)
    except ValueError:
        return None


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for k, x in v.items():
            yield str(k)
            yield from _strings(x)
    elif isinstance(v, (list, tuple)):
        for x in v:
            yield from _strings(x)


def _cas(v) -> list[str]:
    out = []
    for s in _strings(v):
        out += CA_RX.findall(s)
    return list(dict.fromkeys(out))


def _x_urls(e: dict) -> list[str]:
    urls = []
    for s in _strings({k: v for k, v in e.items()}):
        urls += [u.rstrip(".,") for u in X_URL_RX.findall(s)]
    for f in POST_FIELDS:
        for s in _strings(e.get(f)):
            urls += [f"https://x.com/i/status/{i}" for i in POST_ID_RX.findall(s)]
    for k in ("items", "note", "narrative"):
        for s in _strings(e.get(k)):
            urls += [f"https://x.com/i/status/{i}" for i in POST_ID_RX.findall(s)]
    for u in list(urls):
        urls.append(u)
    return list(dict.fromkeys(urls))[:4]


def _ntype(raw, narrative: str) -> str:
    t = re.sub(r"[\s_-]+", " ", str(raw or "")).strip().upper()
    n = (narrative or "").lower()
    if "BROKEN" in t or "thesis broken" in n or "thesis-broken" in n:
        return "THESIS_BROKEN"
    if "CATALYST" in t or "catalyst" in n:
        return "CATALYST"
    if t.startswith("EARLY") or t in ("", "PING", "ALERT"):
        return "EARLY"
    if "UPDATE" in t:
        return "UPDATE"
    if t in ("SKIPPED", "SKIP", "REVIEWED"):
        return "SKIPPED"
    if t in ("DEEP DIVE", "DEEP DIVE COVERED"):
        return "DEEP_DIVE"
    return "NOTE" if t == "NOTE" else "UPDATE"


def _mc(e: dict):
    for k in ("mc", "mc_at_alert", "mcap"):
        v = e.get(k)
        if isinstance(v, (int, float)):
            return float(v)
        if isinstance(v, str):
            m = re.search(r"([\d.]+)\s*([KkMm])?", v.replace(",", ""))
            if m:
                try:
                    return float(m.group(1)) * {"k": 1e3, "m": 1e6}.get((m.group(2) or "").lower(), 1)
                except ValueError:
                    pass
    return None


class Hints:
    """Parsed feed. entries: normalised dicts {kind, type, time, narrative, text, cas: {ca: role}, urls, mc, tickers}."""

    def __init__(self, data: dict | None = None, path: str | None = None, mtime: float | None = None):
        self.path, self.mtime = path, mtime
        self.entries: list[dict] = []
        self.metas: list[str] = []
        d = data if isinstance(data, dict) else {}
        self.metas = [str(m).strip() for m in (d.get("active_metas") or d.get("metas") or []) if isinstance(m, (str, int)) and str(m).strip()]
        for e in list(d.get("alerts") or []) + list(d.get("hints") or []):
            if isinstance(e, dict):
                self._add_alert(e)
        for e in d.get("reviewed_skipped") or []:
            self._add_text(e, "SKIPPED")
        for e in d.get("deep_dive_covered") or []:
            self._add_text(e, "DEEP_DIVE")
        self.index: dict[str, list[dict]] = {}
        for en in self.entries:
            for ca in en["cas"]:
                self.index.setdefault(ca.lower() if ca.startswith("0x") else ca, []).append(en)

    # -- entries ------------------------------------------------------------------------------------------------------
    def _roles(self, e: dict) -> dict[str, str]:
        roles: dict[str, str] = {}
        for k, v in e.items():
            role = "copy" if k in COPY_FIELDS else "alt" if k in ALT_FIELDS else "main"
            for ca in _cas(v):
                if ca not in roles or role == "main":
                    roles[ca] = role
        return roles

    def _add_alert(self, e: dict):
        nar = str(e.get("narrative") or e.get("title") or "").strip()
        t = _ntype(e.get("type"), nar)
        note = e.get("note") or e.get("reason") or e.get("items")
        text = " ".join(_strings(note)) if note else ""
        tk = [str(x) for x in ([e.get("ticker")] if isinstance(e.get("ticker"), str) else e.get("ticker") or []) if x] + [str(x) for x in e.get("tickers") or []]
        cas = self._roles(e)
        if "ca" in e and isinstance(e["ca"], str):
            for ca in CA_RX.findall(e["ca"]):
                cas[ca] = "main"
        kind = {"SKIPPED": "skipped", "DEEP_DIVE": "deep_dive"}.get(t, "alert")
        if kind != "alert":                                   # a generic-format 'skipped' hint: its narrative + note are the review text
            text, nar = f"{nar} {text}".strip(), ""
        self.entries.append({"kind": kind, "type": t, "time": _dt(e.get("time") or e.get("at")), "narrative": nar, "text": text, "cas": cas,
                             "urls": [str(u) for u in (e.get("urls") or []) if isinstance(u, str) and X_URL_RX.match(u)] + _x_urls(e), "mc": _mc(e), "tickers": tk,
                             "conviction": e.get("conviction")})

    def _add_text(self, e, kind: str):
        if isinstance(e, dict):
            when = _dt(e.get("time") or e.get("at"))
            items = e.get("items")
            parts = items if isinstance(items, list) else [items] if items else [e.get("note") or e.get("text") or ""]
        else:
            return                                    # bare strings (deep_dive_covered topics) have no time and no coin: nothing to match
        for it in parts:
            for s in _strings(it):
                cas = {ca: "main" for ca in CA_RX.findall(s)}
                if cas:
                    self.entries.append({"kind": kind.lower(), "type": kind, "time": when, "narrative": "", "text": s.strip(), "cas": cas,
                                         "urls": _x_urls({"items": [s]}), "mc": None, "tickers": [], "conviction": None})

    # -- matching -----------------------------------------------------------------------------------------------------
    def match(self, t: dict, now: datetime | None = None) -> dict | None:
        """t: token (mint), symbol, name, theme, age_h. -> hint dict or None."""
        now = now or datetime.now(timezone.utc)
        tok = t.get("token") or t.get("ca") or ""
        ens = self.index.get(tok.lower() if tok.startswith("0x") else tok, [])
        metas = self.meta_matches(t)
        if ens:
            return _strong(ens, tok, now, metas)
        w = self._weak(t, now, metas)
        if w:
            return w
        if metas:
            return {"level": "weak", "type": "META", "label": LABEL["META"], "story": f"Active meta: {_short(metas[0])}", "narrative": metas[0], "metas": metas,
                    "risk": False, "risk_text": None, "confirms": False, "faded": False, "weight": 1.0, "age_h": None, "when": None, "mc": None, "urls": [],
                    "history": [], "reason": None}
        return None

    def meta_matches(self, t: dict) -> list[str]:
        return [m for m in self.metas if _text_hits(m, t, None, 48)]

    def _weak(self, t: dict, now: datetime, metas: list[str]):
        best = None
        for en in self.entries:
            if en["kind"] != "alert" or en["type"] not in ("EARLY", "CATALYST", "UPDATE") or not en["time"]:
                continue
            ah = (now - en["time"]).total_seconds() / 3600
            if ah < 0 or ah > FADED_H:
                continue
            if not _text_hits(en["narrative"] + " " + " ".join(en["tickers"]), t, ah, 3):
                continue
            if best is None or en["time"] > best[0]["time"]:
                best = (en, ah)
        if not best:
            return None
        en, ah = best
        w = _weight(ah)
        return {"level": "weak", "type": "META", "label": "Related narrative", "story": f"Possibly related: “{_clean(en['narrative'])}” (matched by name, not by address)",
                "narrative": en["narrative"], "metas": metas, "risk": False, "risk_text": None, "confirms": False, "faded": ah > FADED_H, "weight": w, "age_h": round(ah, 1),
                "when": en["time"].isoformat(), "mc": en["mc"], "urls": en["urls"][:2], "history": [], "reason": None}


def _weight(ah: float | None) -> float:
    if ah is None or ah <= FRESH_H:
        return 1.0
    return round(max(0.25, 1 - 0.5 * (ah - FRESH_H) / (FADED_H - FRESH_H)), 2) if ah <= FADED_H else 0.25


def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", (s or "").lower()))


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def _short(meta: str) -> str:
    m = re.split(r"\s*[(;]", meta, 1)[0].strip()
    return (m if len(m) >= 4 else meta)[:60]


def _text_hits(text: str, t: dict, ah, coin_slack_h: float) -> bool:
    """Weak match: whole-word ticker or full name inside `text`, plus recency (coin not launched long before the story) and theme agreement."""
    if not text:
        return False
    sym, name = (t.get("symbol") or "").strip(), (t.get("name") or "").strip()
    nt = f" {_norm(text)} "
    ok = False
    for ns in (_norm(sym),):
        if len(ns) >= 3 and " " not in ns and ns not in GENERIC and f" {ns} " in nt:
            ok = True
    nn = _norm(name)
    if not ok and nn and (len(nn.split()) >= 2 or len(nn) >= 6) and nn not in GENERIC and f" {nn} " in nt:
        ok = True
    if not ok:
        return False
    coin_age = t.get("age_h")
    if coin_age is not None and ah is not None and coin_age > ah + coin_slack_h:
        return False                                  # the coin is older than the story: not about it
    if coin_age is not None and ah is None and coin_age > coin_slack_h:
        return False
    th = classify(text, "", None)["theme"]
    return th == OTHER or not t.get("theme") or t["theme"] == OTHER or th == t["theme"]


def _strong(ens: list[dict], tok: str, now: datetime, metas: list[str]) -> dict:
    def age(en):
        return None if not en["time"] else max((now - en["time"]).total_seconds() / 3600, 0)

    ens = sorted(ens, key=lambda en: en["time"] or datetime.min.replace(tzinfo=timezone.utc), reverse=True)
    alerts = [en for en in ens if en["kind"] == "alert"]
    role = lambda en: en["cas"].get(tok) or "main"
    mains = [en for en in alerts if role(en) in ("main", "alt")]
    copies = [en for en in alerts if role(en) == "copy"]
    skips = [en for en in ens if en["kind"] == "skipped"]
    dive = [en for en in ens if en["kind"] == "deep_dive"]
    latest = mains[0] if mains else None
    first = next((en for en in reversed(mains) if en["type"] in ("EARLY", "CATALYST")), None) or (mains[-1] if mains else None)
    primary = first or (copies[0] if copies else None) or (skips[0] if skips else None) or (dive[0] if dive else None)
    ah = age(latest or primary)
    weight = _weight(ah)
    faded = ah is not None and ah > FADED_H
    risk, risk_text, typ, story = False, None, "NOTE", ""
    urls = list(dict.fromkeys(u for en in ens for u in en["urls"]))[:3]
    if latest and latest["type"] == "THESIS_BROKEN":
        typ, risk = "THESIS_BROKEN", True
        risk_text = f"Narrative watch marked this thesis broken: “{_clean(latest['narrative'])}”" + (f" (market cap {_k(latest['mc'])})" if latest.get("mc") else "")
        story = _clean((first or latest)["narrative"])
        cat = next((en for en in mains if en["type"] == "CATALYST"), None)
        if cat and cat is not first:
            story += f"; catalyst: {_clean(cat['narrative'])}"
    elif mains:
        typ = (first or latest)["type"] if (first or latest)["type"] in ("EARLY", "CATALYST") else latest["type"]
        cat = next((en for en in mains if en["type"] == "CATALYST"), None)
        story = _clean((first or latest)["narrative"])
        if cat and cat is not first:
            story += f"; catalyst: {_clean(cat['narrative'])}"
        if first and first["type"] == "EARLY" and first.get("mc"):
            story += f" (pinged at ~{_k(first['mc'])})"
    reason = None
    if copies and not mains:
        typ, risk = "COPY", True
        story = _clean(copies[0]["narrative"])
        risk_text = f"Narrative watch lists this address as a copy / to avoid for “{story}”."
    for en in skips:
        if latest and en["time"] and latest["time"] and en["time"] < latest["time"]:
            continue
        reason = _skip_reason(en["text"], tok)
        if not mains and not copies:
            typ = "SKIPPED"
        if RISK_RX.search(reason or ""):
            risk = True
            risk_text = risk_text or f"Narrative watch looked at this coin and skipped it: {_short_reason(reason)}"
        elif NOSTORY_RX.search(reason or "") and not risk_text:
            risk_text = f"Narrative watch looked at this coin and found no real story: {_short_reason(reason)}"
        break
    if not mains and not copies and not skips and dive:
        reason = _skip_reason(dive[0]["text"], tok)
        typ = "DEEP_DIVE"
        if re.search(r"EARLY[ -]?PING", dive[0]["text"], re.I):
            typ = "EARLY"
        elif RISK_RX.search(reason):
            risk, risk_text = True, f"Narrative watch noted: {_short_reason(reason)}"
    soft = typ in ("SKIPPED", "NOTE", "DEEP_DIVE") and not risk
    confirms = typ in ("EARLY", "CATALYST", "UPDATE") and not risk and not faded
    hist = [{"type": en["type"], "when": en["time"].isoformat() if en["time"] else None, "text": _clean(en["narrative"] or en["text"])[:160]} for en in ens[:5]]
    return {"level": "strong", "type": typ, "label": LABEL.get(typ, typ.title()), "story": story if (story or typ in ("SKIPPED", "DEEP_DIVE")) else _clean(ens[0]["narrative"] or ens[0]["text"])[:200],
            "narrative": story, "metas": metas, "risk": risk, "risk_text": risk_text, "confirms": confirms, "faded": faded, "weight": weight,
            "age_h": None if ah is None else round(ah, 1), "when": (latest or primary)["time"].isoformat() if (latest or primary) and (latest or primary)["time"] else None,
            "mc": (first or latest or {}).get("mc") if (first or latest) else None, "urls": urls, "history": hist, "reason": reason, "reason_short": _short_reason(reason) if reason else None, "gist": _gist(reason) if reason else "", "soft": soft,
            "conviction": (first or {}).get("conviction") if first else None}


def _skip_reason(text: str, tok: str) -> str:
    """The clause of a free-text review line that talks about this CA (split on ';' / newlines), starting shortly before the CA, address shortened."""
    parts = re.split(r";|\n", text)
    hit = next((p for p in parts if tok in p or tok.lower() in p.lower()), text)
    i = hit.lower().find(tok.lower())
    if i > 60:
        hit = hit[hit.rfind(" ", 0, i - 40) + 1:]
    hit = re.sub(re.escape(tok), tok[:4] + "…", hit, flags=re.I)
    return _clean(hit)[:200]


def _short_reason(reason: str) -> str:
    """The verdict part of a free-text review line: after the last ' - ', else the first parenthesis, else the line cut short."""
    r = reason or ""
    m = re.search(r"\s-\s(.{6,})$", r) or re.search(r"\(([a-z][^()]{6,80})\)", r)
    return _clean(m.group(1))[:90] if m else _clean(r)[:90]


def _gist(reason: str) -> str:
    """What the story is, from a free-text review line: the first parenthesis ('(CLAUDIA AI-girl meta spin-off)'), else nothing (the raw line stays in 'reason')."""
    m = re.search(r"\(([^()]{8,90})\)", reason or "")
    return _clean(m.group(1)) if m and re.match(r"[A-Za-z]", m.group(1)) and len(re.findall(r"[A-Za-z]", m.group(1))) >= 8 else ""


def _k(v) -> str:
    return "$%.0fK" % (v / 1e3) if v and v < 1e6 else ("$%.1fM" % (v / 1e6) if v else "?")


# ------------------------------------------------------------------------------------------------------------------ loading
def current(path: str | None = None, env=None) -> Hints | None:
    """The parsed feed, re-read only when the file's mtime/size changes. None when NARRATIVE_HINTS_PATH is unset, missing or unreadable."""
    path = path or (env if env is not None else os.environ).get("NARRATIVE_HINTS_PATH") or ""
    if not path:
        return None
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime, st.st_size)
    hit = _CACHE.get(path)
    if hit and hit[0] == key:
        return hit[1]
    try:
        with open(path, "r", encoding="utf-8") as f:                    # read-only open, nothing here ever writes to the feed
            data = json.load(f)
        h = Hints(data, path, st.st_mtime)
    except (OSError, ValueError):
        h = None
    _CACHE[path] = (key, h)
    return h


def apply(t: dict, hints: Hints | None = None, now: datetime | None = None) -> dict:
    """Attach t['hint'] and fold a counted hint into t['confirmation'] (as the provider 'narrative_watch'). Mutates and returns t."""
    h = hints if hints is not None else current()
    if not h:
        return t
    hit = h.match(t, now)
    if not hit:
        return t
    t["hint"] = hit
    t["confirmation"] = merge_conf(t.get("confirmation"), hit, now)
    return t


def merge_conf(conf: dict | None, hint: dict, now: datetime | None = None) -> dict:
    """Copy of a confirmation dict with the hint added: a counted (strong, fresh, not risky) hint is one independent source; everything
    else goes to 'context' (shown, not counted)."""
    c = json.loads(json.dumps(conf)) if conf else {"status": "UNKNOWN", "count": 0, "providers": [], "sources": [], "context": [], "onchain": {}, "answered": [],
                                                     "failed": {}, "skipped": {}, "checked_at": None}
    ago = _ago(hint.get("age_h"))
    url = (hint.get("urls") or [""])[0]
    title = f"{hint['label']}: {hint.get('story') or hint.get('narrative') or ''}"[:200]
    base = {"provider": "narrative_watch", "label": "Narrative watch", "title": title, "url": url, "ts": hint.get("when"), "source": "Narrative watch",
            "why": hint["level"] + " hint", "paid": False, "ago": ago}
    if hint.get("confirms") and hint["level"] == "strong":
        c["sources"] = [{**base, "kind": "hint"}] + [{**base, "kind": "post", "title": "X post cited by Narrative watch", "url": u} for u in hint["urls"][1:3]] + c.get("sources", [])
        provs = set(c.get("providers") or []) | {"narrative_watch"}
        from .confirm import PROVIDERS
        c["providers"] = sorted(provs, key=PROVIDERS.index)
        c["count"] = len(provs)
        c["status"] = "CONFIRMED" if len(provs) >= 2 else "PARTIAL"
        c["answered"] = list(dict.fromkeys(list(c.get("answered") or []) + ["narrative_watch"]))
    else:
        c["context"] = [{**base, "kind": "hint", "title": (title if not hint.get("risk_text") else hint["risk_text"])[:200]}] + c.get("context", [])
    return c


def _ago(h) -> str | None:
    if h is None:
        return None
    return f"{h * 60:.0f}m ago" if h < 1 else f"{h:.0f}h ago" if h < 48 else f"{h / 24:.0f}d ago"


# ------------------------------------------------------------------------------------------------------------------ views
def card(hint: dict | None) -> dict | None:
    """Small version for the coin card: label, level, risk, one line of text."""
    if not hint or hint.get("type") == "META" and hint["level"] == "weak" and not hint.get("narrative"):
        return None
    return {"level": hint["level"], "type": hint["type"], "label": hint["label"], "risk": bool(hint.get("risk")), "confirms": bool(hint.get("confirms")),
            "faded": bool(hint.get("faded")), "text": (hint.get("risk_text") if hint.get("risk") else hint.get("story")) or ""}


META_BOOST = 5.0


def boost_themes(narr: list[dict], rows: list[dict], h: Hints | None) -> int:
    """Active metas heat their themes: +5 theme score (max 100) for every real theme that has a coin matching an active meta. Re-sorts narr in place.
    Returns how many themes were boosted."""
    if not h or not h.metas:
        return 0
    themes = {r.get("theme") for r in rows if r.get("theme") and r["theme"] != OTHER and h.meta_matches(
        {"token": r.get("token"), "symbol": r.get("symbol"), "name": r.get("name"), "age_h": r.get("age_h"), "theme": r.get("theme")})}
    n_ = 0
    for n in narr:
        if n["narrative"] in themes and not n.get("unthemed"):
            n["score"] = round(min(100.0, n["score"] + META_BOOST), 1)
            n["meta_boost"] = META_BOOST
            n_ += 1
    narr.sort(key=lambda n: n["score"], reverse=True)
    return n_


def rank_boost(hint: dict | None) -> float:
    """Ranking nudge: a counted strong hint +6 (x recency weight), an active-meta match +3, a risky hint -8."""
    if not hint:
        return 0.0
    if hint.get("risk") and hint["level"] == "strong" and not hint.get("faded"):
        return -8.0
    if hint.get("confirms"):
        return round(6 * hint.get("weight", 1), 1)
    if hint.get("metas"):
        return 3.0
    return 0.0


def header(h: Hints | None, rows: list[dict] | None = None) -> dict | None:
    """Overview block: the active metas (short labels), feed age, and how many of the shown coins matched."""
    if not h:
        return None
    rows = rows or []
    return {"enabled": True, "metas": [{"label": _short(m), "full": m} for m in h.metas[:12]], "n_metas": len(h.metas), "n_entries": len(h.entries),
            "updated": datetime.fromtimestamp(h.mtime, timezone.utc).isoformat() if h.mtime else None,
            "matched": sum(1 for r in rows if r.get("hint")), "strong": sum(1 for r in rows if (r.get("hint") or {}).get("level") == "strong"),
            "source_name": os.path.basename(h.path or "") or None}
