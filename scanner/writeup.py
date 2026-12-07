"""Write-up text for every coin (dashboard detail, Telegram, list row).

  thesis        2-3 lowercase sentences in this shape (easy to adjust in thesis()):
                '<context>, so i think $TICKER <could run / has room / is the play> as <angle>.
                 there\'s signs of <real data>, and most importantly, <catalyst> following <source>.'
                A vamp adds: 'it\'s a vamp of $OG, so check the ca.'
  thesis_short  the first clause up to and including the 'so i think' opportunity, <=110 chars.
  lead          always empty: the Lead block was removed. The card still shows the four numbers.
  first         alias of thesis_short.

Evidence, in order: a watchlist X post, a cited X post, a news headline, then a meta link.
Website and token-page taglines are never the story. Thin evidence is one honest line
('no clear story yet, it\'s just trading on the quantum meta.') — never a fake 'i think'.
No labels, no 'holds if', no 'dies if', no conviction, no timestamps, no invented numbers.
"""
from __future__ import annotations
import re
from . import mcap as mc

BACKDROP: dict = {}           # {'btc': pct24h, 'sol': pct24h}, set by the caller (scan / dashboard) from the cached CoinGecko price

STOP = set("""coin coins token tokens meme memes memecoin memecoins solana sol pump pumpfun fun official the and for with this that from your have will just into about
 more than what when they their there been were would could should only over some very like also than then them here after before good best new now one two inu cat dog ai
 crypto cryptocurrency bitcoin btc market price live news breaking today people world first time year years week days next last
 right around corner work works worked finished started starting getting ups downs everything nothing something anything while still never always every other those these being make made makes build building built community project projects launch launched launching join welcome together future home love life power money free much many most well even back going come coming take look need want know think feel see seen way ways keep made let lets make real true big small hold holding holders buy buying sell selling moon trade trading chart charts team dev devs
 based launchpad bags launches pad vault token
 http https www com org net app io xyz site page twitter status telegram discord github medium""".split())
VENUES = {"pumpswap": "PumpSwap", "pumpfun": "pump.fun", "raydium": "Raydium", "meteora": "Meteora", "orca": "Orca", "fluxbeam": "FluxBeam", "lifinity": "Lifinity",
          "moonshot": "Moonshot", "heaven": "Heaven", "bonk": "Bonk", "letsbonk": "LetsBONK.fun"}


def _tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z][a-z0-9]{3,}", (text or "").lower()) if w not in STOP}


def keywords(name: str, symbol: str, texts: list[str]) -> list[str]:
    """Keyword set of a coin: words of its cited post / headlines / site text and of its name (a word glued into the name, 'Quantumglow', is found by prefix later)."""
    ws = set()
    for t in texts:
        ws |= _tokens(t)
    ws |= _tokens(re.sub(r"[^A-Za-z0-9 ]", " ", name or ""))
    return sorted(ws)


_CACHE: dict = {}


def clusters(comps: list[dict]) -> dict:
    """Meta clusters of the scan: keywords that at least 3 coins share (and no more than half of the scan). -> {kw: {'members': [comp...], 'n', 'cat', 'lead'}}"""
    key = (id(comps), len(comps))
    if _CACHE.get("key") == key:
        return _CACHE["val"]
    docs = [(c, set(c.get("kw") or ()), re.sub(r"[^a-z0-9]", "", (c.get("name") or c.get("symbol") or "").lower())) for c in comps if c.get("token")]
    n = len(docs)
    df: dict[str, list] = {}
    for c, kws, nm in docs:
        for k in kws:
            df.setdefault(k, []).append(c)
    out = {}
    for k, mem in df.items():
        if k in STOP:
            continue
        if len(k) < 5 and k not in ("gold", "iran", "fart", "pepe", "doge"):
            continue
        # a word glued into another coin's name ('Quantumglow') counts too
        extra = [c for c, kws, nm in docs if k not in kws and len(k) >= 5 and k in nm]
        mem = mem + extra
        if len(mem) < 3 or len(mem) > max(8, n * 0.5):
            continue
        cat = next((c for c in sorted(mem, key=lambda c: -(c.get("cap") or 0)) if c.get("cat") and k in c["cat"].lower()), None)
        lead = max(mem, key=lambda c: (c.get("vol_h1") or 0, c.get("cap") or 0))
        out[k] = {"kw": k, "members": mem, "n": len(mem), "cat": cat["cat"] if cat else None, "lead": lead}
    _CACHE["key"], _CACHE["val"] = key, out
    return out


def meta_of(token: str, comps: list[dict]) -> dict | None:
    """The biggest cluster this coin belongs to (None if it is alone on its story)."""
    best = None
    for k, c in clusters(comps).items():
        if any(m.get("token") == token for m in c["members"]):
            if best is None or (c["n"], len(k)) > (best["n"], len(best["kw"])):
                best = c
    return best


def top_meta(comps: list[dict]) -> dict | None:
    cl = list(clusters(comps).values())
    if not cl:
        return None
    c = max(cl, key=lambda c: (c["n"], sum((m.get("vol_h1") or 0) for m in c["members"])))
    lead = c["lead"]
    return {"kw": c["kw"], "name": f"{c['kw']} meta", "n": c["n"], "cat": c["cat"], "lead": {"symbol": lead.get("symbol"), "ca": lead.get("token"), "cap": lead.get("cap"),
            "vol_h1": lead.get("vol_h1"), "liq": lead.get("liq")}}


# ------------------------------------------------------------------------------------------------------------------------------ helpers
def pct(x, signed=True) -> str:
    return f"{x:+.0f}%" if signed else f"{x:.0f}%"


def _claim(text: str) -> bool:
    """A post that states a figure (a % move, a price, an amount) is a claim nobody checked."""
    return bool(re.search(r"\d+(\.\d+)?\s*(%|x\b|k\b|m\b|bn|million|billion)|\$\s?\d|\bup \d|\bdown \d", text or "", re.I))


def venue_name(dex_id: str | None) -> str | None:
    if not dex_id:
        return None
    return VENUES.get(dex_id.lower(), dex_id.replace("-", " ").title() if dex_id.islower() else dex_id)


def backdrop_line() -> str | None:
    b = BACKDROP or {}
    bits = []
    for k, lab, thr in (("btc", "BTC", 3.0), ("sol", "SOL", 4.0)):
        v = b.get(k)
        if v is not None and abs(v) >= thr:
            bits.append(f"{lab} {'up' if v > 0 else 'down'} {abs(v):.1f}%")
    return ("Market backdrop: " + " and ".join(bits) + " over 24 hours.") if bits else None


def trend_line(hit: dict | None) -> str | None:
    """Google Trends sentence for a term (meta keyword / the coin's reference). Only what the feed says: the query, the approximate searches."""
    if not hit:
        return None
    n = f" ({hit['traffic']} searches)" if hit.get("traffic") else ""
    if hit.get("in_query"):
        return f"Google searches for “{hit['term']}” are rising{n}."
    return f"Google Trends has “{hit['term']}” in the news behind the rising search “{hit['query']}”{n}."


def press_line(term: str | None, hits: list[dict]) -> str | None:
    pubs = list(dict.fromkeys(h["source"] for h in hits))[:3]
    if not term or not pubs:
        return None
    who = pubs[0] if len(pubs) == 1 else ", ".join(pubs[:-1]) + " and " + pubs[-1]
    return f"{who} {'is' if len(pubs) == 1 else 'are'} covering “{term}”."


def tg_line(n_ca: int, n_ticker: int) -> str | None:
    n = n_ca + n_ticker
    if not n:
        return None
    if n_ca:
        return f"Mentioned in {n} public Telegram channel{'s' if n != 1 else ''}."
    return f"Its ticker is mentioned in {n} public Telegram channels."


THEME_DESC = {"Tech / AI": "a tech and AI token", "Animal": "an animal-themed token", "Politics / Celebrity": "a politics and celebrity token", "Gaming": "a gaming token",
              "Finance / DeFi": "a DeFi token", "Viral": "a token born from a viral moment"}



def punchy(c: str | None) -> bool:
    """Kept for older callers. Taglines are never used as the story."""
    if not c:
        return False
    words = c.split()
    return 2 <= len(words) <= 8 and not re.search(
        r"[()]|\b(is|are|was|were)\s+(a|an|the|first|one|our|your)\b|\blaunch(es|ed|ing)?\b|pump\.fun|launchpad|first-of-its|\bplatform\b|https?:",
        c, re.I)


# words that must never appear in the write-up
_MEME = re.compile(r"\bmeme[\s-]?coins?\b", re.I)
_BANNED = re.compile(r"meme\s?coin|memecoin|why now|\bearly:|\bago\b|\bholds if\b|\bdies if\b|\bconviction\b|^\s*(thesis|lead|narrative):", re.I)


def scrub(text: str) -> str:
    """Drop banned phrases from source wording so a headline like 'quantum meme coins surge' can still be used honestly."""
    x = _MEME.sub("", text or "")
    x = re.sub(r"\s{2,}", " ", x).strip(" ,;:-–—")
    return x


def _tidy(text: str, n: int = 160) -> str:
    x = re.sub(r"https?://\S+|pic\.x\.com/\S+", " ", str(text or ""))
    x = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]+", " ", x)
    x = re.sub(r"(?i)^\s*(?:\W*)(just in|breaking(?: news)?|alert|update|news)\s*[:\-–—!]*\s*", "", x.strip())
    x = " ".join(x.split()).strip(" •·-–—:")
    x = re.sub(r"\s*(?:…|\.\.\.)+\s*$", "", x)
    x = x if len(x) <= n else x[:n].rsplit(" ", 1)[0].rstrip(" ,;:-•")
    x = x.rstrip(".!") if x.count(".") <= 1 else x
    return scrub(x)


def short_hook(text: str, limit: int = 70) -> str:
    """A short hook made only of words from the source (no invented details)."""
    t = _tidy(text, limit + 40)
    if not t:
        return ""
    m = re.search(r"\b(?:on|about|over|regarding)\s+(.{8,})$", t, re.I)
    tail = m.group(1).rstrip(".!") if m else ""
    # only a tight noun phrase: 'on quantum-resistant encryption', not 'on Solana after ...'
    if tail and 8 <= len(tail) <= limit and not re.search(r"\b(after|before|as|when|while|because|and|but|then)\b", tail, re.I) \
            and not re.match(r"(solana|ethereum|bitcoin|pump\.fun|raydium)\b", tail, re.I):
        return tail
    if len(t) <= limit:
        return t
    return t[:limit].rsplit(" ", 1)[0].rstrip(",;:")


def about_token(text: str, name: str | None, symbol: str | None, mint: str | None = None) -> bool:
    """True when the text is actually about this token (name, ticker or CA), not a related-but-not-about item."""
    from .confirm import title_matches
    return bool(title_matches(text, name, symbol, mint))


def pick_evidence(ev: dict | None, name: str | None = None, symbol: str | None = None, token: str | None = None) -> dict | None:
    """Top token-specific evidence, in priority: watchlist X post, cited X post, news headline.

    A watchlist catalyst or mention (and a cited post whose handle is on the watchlist)
    ranks above a generic cited X post. Returns a dict {kind, hook, handle, source, text}
    or None. Meta-only is not returned here; the thesis treats that as a thin story.
    Website and token-page taglines are never the story.
    """
    ev = ev or {}
    from . import xwatch

    def hook_of(text: str | None) -> str:
        return short_hook(text or "") or ""

    def watch_items():
        xw = ev.get("x_watch") or {}
        items = list(xw.get("catalysts") or []) + list(xw.get("mentions") or [])
        post = ev.get("post") or {}
        handle = (post.get("handle") or "").lstrip("@") if isinstance(post, dict) else ""
        text = (post.get("text") if isinstance(post, dict) else None) or ev.get("post_text")
        if handle and handle.lower() in xwatch.WATCH_SET and text and hook_of(text):
            already = {(x.get("handle") or "").lower() for x in items if isinstance(x, dict)}
            if handle.lower() not in already:
                items = [{"handle": handle, "text": text, "kind": "mention", "title": text}] + items
        return [x for x in items if isinstance(x, dict)]

    for s in watch_items():
        text = s.get("text") or s.get("title") or ""
        hook = _trim(hook_of(text), 60).rstrip(".")
        handle = (s.get("handle") or "").lstrip("@")
        if hook and handle:
            return {"kind": "watchlist", "hook": hook, "handle": handle, "source": f"@{handle}", "text": text}

    post = ev.get("post") or {}
    text = (post.get("text") if isinstance(post, dict) else None) or ev.get("post_text")
    hook = hook_of(text) if text else ""
    if hook:
        handle = (post.get("handle") or "").lstrip("@") if isinstance(post, dict) else ""
        return {"kind": "post", "hook": hook, "handle": handle, "source": "an X post", "text": text}

    headline = ev.get("headline")
    marked = ev.get("headline_about")
    if headline and marked is not False and (marked or about_token(headline, name, symbol, token)):
        hook = hook_of(headline)
        if hook:
            src_name = ev.get("news_src") or ev.get("source")
            return {"kind": "news", "hook": hook, "handle": None, "source": src_name, "text": headline}

    for s in ev.get("social") or []:
        if not isinstance(s, dict):
            continue
        kind = (s.get("kind") or s.get("provider") or "").lower()
        if kind in ("telegram", "tg", "pumpfun"):
            continue
        title = s.get("title") or s.get("text") or ""
        if re.search(r"^mentioned in \d+|^live-streaming on pump|^live on pump", title, re.I) or len(title.strip()) < 8:
            continue
        if not (s.get("about") or about_token(title, name, symbol, token)):
            continue
        hook = hook_of(title)
        if not hook:
            continue
        if kind == "reddit":
            who = s.get("source") or s.get("label")
            src = who if who and str(who).startswith("r/") else "a Reddit post"
        elif kind == "x":
            src = "an X post"
        else:
            src = s.get("source") or s.get("label") or "a social mention"
        return {"kind": "social", "hook": hook, "handle": s.get("handle"), "source": src, "text": title}
    return None


def _following(evd: dict | None) -> str | None:
    """Source clause only (the hook sits in 'most importantly, <hook>'): 'following @elonmusk's post' / 'following a CoinDesk report'."""
    if not evd:
        return None
    kind, handle, src = evd.get("kind"), evd.get("handle"), evd.get("source")
    if kind == "watchlist" and handle:
        return f"following @{handle.lstrip('@')}'s post"
    if kind == "post":
        if handle:
            return f"following @{handle.lstrip('@')}'s post"
        return "following an X post"
    if kind == "news":
        name = (src or "news").strip() or "news"
        art = "an" if re.match(r"(?i)[aeiou]", name) else "a"
        return f"following {art} {name} report"
    if kind == "social" and src:
        return f"following {src}"
    return None


def _signs(t: dict | None, dex: dict | None = None) -> str | None:
    """A signs clause built only from real scan numbers. None when there is nothing solid to say."""
    t, dex = t or {}, dex or {}
    buys = t.get("buys_h1")
    sells = t.get("sells_h1")
    if buys is None:
        tx = (dex.get("txns") or {})
        buys, sells = tx.get("buys"), tx.get("sells")
    vol = t.get("vol_h1")
    if vol is None:
        vol = dex.get("vol_h1")
    try:
        buys = int(buys) if buys is not None else None
        sells = int(sells) if sells is not None else None
    except (TypeError, ValueError):
        buys = sells = None
    try:
        vol = float(vol) if vol is not None else None
    except (TypeError, ValueError):
        vol = None
    if buys is not None and sells is not None and sells >= 0 and buys + sells > 0:
        if sells == 0 and buys >= 4:
            return f"there's signs of strong demand, {buys} buys and no sells in the last hour"
        if sells > 0 and buys >= int(sells * 1.7):
            return f"there's signs of real buying, buys almost double sells in the last hour"
        if buys > sells:
            return f"there's signs of real buying, {buys} buys vs {sells} sells in the last hour"
        if vol:
            return f"there's signs of fresh attention, {mc.fmt(vol)} traded in the last hour"
        return None
    if vol and vol >= 1000:
        return f"there's signs of fresh attention, {mc.fmt(vol)} traded in the last hour"
    return None


def _verb(t: dict | None, strength: str | None) -> str:
    t = t or {}
    buys, sells = t.get("buys_h1"), t.get("sells_h1")
    try:
        if buys is not None and sells is not None and int(sells) >= 0 and int(buys) > int(sells):
            return "could run"
    except (TypeError, ValueError):
        pass
    if (strength or "") in ("STRONG", "EMERGING"):
        return "could run"
    return "has room"


def _angle(name: str | None, sym: str, meta: dict | None, evd: dict | None) -> str:
    if meta and meta.get("kw"):
        return f"a {meta['kw']} play"
    hook = (evd or {}).get("hook") or ""
    # a short noun phrase from the hook, already paraphrased
    if hook and len(hook.split()) <= 6:
        return f"a {hook} play"
    # last distinctive word of the name
    words = [w for w in re.findall(r"[A-Za-z][A-Za-z0-9-]*", name or "") if w.lower() not in {"the", "coin", "inu", "cat", "dog", "token"}]
    if words and len(words[0]) >= 4:
        return f"a {words[0].lower()} play"
    return "the story on its chart"


def _context(meta: dict | None, evd: dict | None) -> str:
    if meta and meta.get("kw"):
        return f"the {meta['kw']} meta is picking up"
    hook = (evd or {}).get("hook") or ""
    if hook and len(hook) <= 40:
        return f"talk of {hook} is picking up"
    return "attention is picking up around this one"


def _vamp_sentence(vm: dict | None) -> str | None:
    if not vm or vm.get("role") != "vamp" or not vm.get("og"):
        return None
    o = vm["og"]
    tick = o.get("symbol") or "OG"
    cap = f" ({mc.fmt(o['cap'])})" if o.get("cap") else ""
    return f"it's a vamp of ${tick}{cap}, so check the ca."


def _lc_keep(s: str, proper: list[str] | None = None) -> str:
    """Lowercase the thesis, but keep $TICKER, @handles, and given proper names as written."""
    hold: dict[str, str] = {}
    def stash(m):
        k = f"\x00{len(hold)}\x00"
        hold[k] = m.group(0)
        return k
    tmp = re.sub(r"\$[A-Za-z0-9_]+|@[A-Za-z0-9_]+", stash, s)
    for name in sorted({n for n in (proper or []) if n and len(n) > 1}, key=len, reverse=True):
        tmp = re.sub(re.escape(name), stash, tmp, flags=re.I)
    tmp = tmp.lower()
    for k, v in hold.items():
        tmp = tmp.replace(k, v)
    tmp = re.sub(r"\ban x post\b", "an X post", tmp)
    tmp = re.sub(r"\ban x mention\b", "an X mention", tmp)
    return tmp


def _trim(s: str, n: int) -> str:
    s = " ".join((s or "").split()).strip()
    if len(s) <= n:
        return s
    cut = s[:n].rsplit(" ", 1)[0].rstrip(",;:–—-")
    return cut + ("." if s.rstrip().endswith(".") and not cut.endswith(".") else "")


def thesis_short(text: str, limit: int = 110) -> str:
    """The first clause up to and including the 'so i think' opportunity, clipped to `limit` characters."""
    text = (text or "").strip()
    if not text:
        return ""
    m = re.search(r"(.*?so i think\b[^.!?]*)", text, re.I | re.S)
    if m:
        clause = m.group(1).strip().rstrip(",;:")
        if not clause.endswith("."):
            clause += "."
        return _trim(clause, limit)
    first = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0].strip()
    return _trim(first, limit)


def lead(name: str, t: dict, dex: dict | None, jup: dict | None, rug: dict | None, e: dict) -> str | None:
    """Deprecated: the Lead block was removed. Kept so older callers do not break. Always returns empty."""
    return ""


def _copy_note(sym: str, vm: dict, peers: list[dict]) -> str | None:
    """peers: other tokens with this ticker or a near-identical name [{symbol, name, cap}]. Unused in the short thesis; kept for callers."""
    if vm and vm.get("role") == "vamp":
        o = vm["og"]
        return f"It is a vamp of ${o['symbol']}" + (f" ({mc.fmt(o['cap'])})" if o.get("cap") else "") + "; the original is linked in the sources, so check the CA before buying."
    if vm and vm.get("role") == "og":
        uniq = list(dict.fromkeys(f"${c['symbol']}" for c in vm["copies"]))
        names = ", ".join(uniq[:3])
        n = len(vm["copies"])
        if n > 3:
            return f"It is the OG: {n} vamps, including {names}, came after it, so use only this CA."
        return f"It is the OG: the vamp{'s' if n != 1 else ''} {names} came after it, so use only this CA."
    ps = [p for p in peers if p.get("name") or p.get("symbol")][:4]
    if not ps:
        return None
    labs = ", ".join(p.get("name") or p.get("symbol") for p in ps)
    if all((p.get("cap") or 0) < 2000 for p in ps):
        return f"Other copycat tickers ({labs}) are all under $2K and dead, so use only this CA."
    return "Copycats: " + ", ".join(f"{p.get('name') or p.get('symbol')} ({mc.fmt(p['cap']) if p.get('cap') else 'cap unknown'})" for p in ps) + ". Use only this CA."


def thesis(name: str, sym: str, meta: dict | None, tagline: str | None, t: dict, dex: dict | None, rug: dict | None, conviction: str | None, strength: str,
           confirmed: bool, fresh_post: bool, vm: dict, peers: list[dict], kill_levels: dict, ev: dict | None = None) -> str:
    """2-3 lowercase sentences in Adam's thesis style. tagline / conviction / confirmation are ignored (signature kept).

    Structure, easy to adjust in one place:
      1. '<context>, so i think $TICKER <could run|has room|is the play> as <angle>.'
      2. 'there's signs of <real data>, and most importantly, <catalyst> following <source>.'
      3. optional vamp: 'it's a vamp of $OG ($cap), so check the ca.'
    Thin evidence (no watchlist / cited post / news): one honest line, never a fake 'i think'.
    """
    ev = ev or {}
    evd = pick_evidence(ev, name, sym, ev.get("token"))
    if evd and tagline and evd.get("hook") and _tidy(evd["hook"]).lower() == _tidy(tagline).lower():
        evd = None
    tick = f"${(sym or '').strip()}" if (sym or "").strip() else (name or "this token")
    vamp = _vamp_sentence(vm)
    proper = []
    if evd and evd.get("source") and evd["kind"] == "news":
        proper.append(str(evd["source"]))

    if not evd:
        if meta and meta.get("kw"):
            line = f"no clear story yet, it's just trading on the {meta['kw']} meta."
        else:
            line = "no clear story yet."
        if vamp:
            line = line.rstrip(".") + ". " + vamp
        out = _lc_keep(line, proper)
        return _trim(_BANNED.sub("", out), 320)

    ctx = _context(meta, evd)
    verb = _verb(t or {}, strength)
    # 'is the play' when we have a named meta and weaker numbers
    if (strength or "") not in ("STRONG", "EMERGING") and meta and not ((t or {}).get("buys_h1") and (t or {}).get("sells_h1")):
        verb = "is the play"
    angle = _angle(name, sym, meta, evd)
    s1 = f"{ctx}, so i think {tick} {verb} as {angle}."

    signs = _signs(t or {}, dex)
    follow = _following(evd)
    # 'and most importantly, <catalyst> following <source>'
    important = f"and most importantly, {evd['hook']}, {follow}" if follow else None
    if signs and important:
        s2 = f"{signs}, {important}."
    elif important:
        s2 = f"most importantly, the story is {evd['hook']} {follow}."
    elif signs:
        s2 = f"{signs}."
    else:
        s2 = None

    parts = [s1] + ([s2] if s2 else []) + ([vamp] if vamp else [])
    if evd and evd.get("kind") in ("post",):
        proper = list(proper) + ["X"]
    out = _lc_keep(" ".join(parts), proper)
    out = re.sub(r"\s{2,}", " ", out).strip()
    out = re.sub(r"\s+([,.])", r"\1", out)
    if _BANNED.search(out):
        out = _BANNED.sub("", out)
        out = re.sub(r"\s{2,}", " ", out).strip()
    return _trim(out, 320)


def compose(name: str, sym: str, meta: dict | None, t: dict, dex: dict | None, rug: dict | None, strength: str,
            vm: dict | None, peers: list[dict] | None, kill_levels: dict | None, ev: dict | None = None,
            jup: dict | None = None, enrich: dict | None = None, tagline: str | None = None,
            conviction: str | None = None, confirmed: bool = False, fresh_post: bool = False) -> dict:
    """Build the write-up fields the UI reads: thesis, thesis_short, first. lead is always empty (Lead was removed)."""
    th = thesis(name, sym, meta, tagline, t or {}, dex, rug, conviction, strength or "", confirmed, fresh_post, vm or {}, peers or [], kill_levels or {}, ev)
    short = thesis_short(th)
    return {"thesis": th, "thesis_short": short, "lead": "", "first": short}


def narrative(name: str, tagline: str | None, meta: dict | None, symbol: str, post: dict | None, headline: str | None, news_src: str | None,
              own_account: bool | None, followers: int | None, handle: str | None, strength: str, descriptor: str | None = None,
              meta_extra: list | None = None, coin_extra: list | None = None, ev: dict | None = None, **kw) -> tuple[str, str]:
    """Backward-compatible shim: returns (thesis, thesis_short). Taglines, follower counts and 'who is pushing it' are ignored."""
    ev = dict(ev or {})
    if post and not ev.get("post"):
        ev["post"] = post if isinstance(post, dict) else {"text": post}
        if handle and isinstance(ev["post"], dict) and not ev["post"].get("handle"):
            ev["post"]["handle"] = handle
    if headline and not ev.get("headline"):
        ev["headline"] = headline
        ev["news_src"] = news_src
        ev["headline_about"] = True  # caller already chose this headline
    t = kw.get("t") or {}
    packed = compose(name, symbol, meta, t, kw.get("dex"), kw.get("rug"), strength, kw.get("vm"), kw.get("peers") or [], kw.get("kill_levels") or {}, ev)
    return packed["thesis"], packed["thesis_short"]
