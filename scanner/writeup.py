"""Write-up text for every coin (dashboard detail, Telegram, list row).

  thesis        2-3 lowercase sentences in this shape (easy to adjust in thesis()):
                '<context>, so i think $TICKER <could run / has room / is the play> as <angle>.
                 there\'s signs of <real data>, and most importantly, @handle posted about <what happened>.'
                (news: '..., <headline>, following a CoinDesk report'; a post that is not a clear, related event is skipped.)
                The meta is always a readable name (humanize_meta), 'a' / 'an' is picked by sound (_art).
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
 based launchpad bags launches pad vault token called calls call says said saying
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

    items = watch_items()
    # watchlist accounts first, then any other account whose post was matched to this coin (kind 'post', never 'watchlist')
    items.sort(key=lambda s: 0 if (s.get("handle") or "").lstrip("@").lower() in xwatch.WATCH_SET else 1)
    for s in items:
        text = s.get("text") or s.get("title") or ""
        hook = _trim(hook_of(text), 60).rstrip(".")
        handle = (s.get("handle") or "").lstrip("@")
        if hook and handle:
            kind = "watchlist" if handle.lower() in xwatch.WATCH_SET else "post"
            return {"kind": kind, "hook": hook, "handle": handle, "source": f"@{handle}", "text": text}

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


_VOWEL_SOUND_NO = re.compile(r"(?i)^(uni|use|usu|eu|one|once|ubi|ura)")
_CONSONANT_SOUND_YES = re.compile(r"(?i)^(hour|honest|honou?r|heir|x\b|f\b|l\b|m\b|n\b|r\b|s\b|h\b)")


def _art(phrase: str) -> str:
    """'a' or 'an' for the phrase that follows ('an ai play', 'a quantum play', 'an hour')."""
    w = (phrase or "").strip()
    if not w:
        return "a"
    if _CONSONANT_SOUND_YES.match(w):
        return "an"
    if re.match(r"(?i)[aeiou]", w) and not _VOWEL_SOUND_NO.match(w):
        return "an"
    return "a"


def _following(evd: dict | None) -> str | None:
    """Source clause for news / social evidence: 'following a CoinDesk report'. A post names its author inside the event instead."""
    if not evd:
        return None
    kind, src = evd.get("kind"), evd.get("source")
    if kind == "news":
        name = (src or "news").strip() or "news"
        return f"following {_art(name)} {name} report"
    if kind == "social" and src:
        return f"following {src}"
    return None


# ---- plain-word meta names and a plain-words event ------------------------------------------------------------------
_PLAIN = [(r"\babandoned (?:their )?employment\b", "quit their jobs"), (r"\bemployment\b", "jobs"), (r"\bcryptocurrenc(?:y|ies)\b", "crypto"),
          (r"\butili[sz]ing\b", "using"), (r"\bpurchas(?:e|ed|ing)\b", "buy")]
_AUX = set("your you our we their they my his her him them very important older newer new a an the is are was were be been it its it's this that these those now can will has have had of to in on at for and or but with as by from not just so very more most".split())
_SKIP_POST = re.compile(r"(?i)^(fun fact|did you know|gm\b|gn\b|good morning|good night|lol|lmao|\W*$)|\?\s*$")
_CAT_DROP = re.compile(r"(?i)\b(themed?|ecosystem|solana|memes?|coins?|tokens?|pump\.?fun|launchpad|bags|\(.*?\))\b|[()]")
_GENERIC_META = {"called", "something", "really", "thing", "things", "people", "today", "making", "using"}


def _camel_words(name: str) -> list[str]:
    return re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", name or "")


def _segment(kw: str, vocab: set[str]) -> list[str] | None:
    """Split a glued lowercase slug into known words (vocab = words seen in names / evidence), fewest words first."""
    n = len(kw)
    best: list[list[str] | None] = [None] * (n + 1)
    best[0] = []
    for i in range(1, n + 1):
        for j in range(max(0, i - 14), i):
            w = kw[j:i]
            if best[j] is not None and w in vocab and (best[i] is None or len(best[j]) + 1 < len(best[i])):
                best[i] = best[j] + [w]
    out = best[n]
    return out if out and 2 <= len(out) <= 4 else None


def category_label(t: dict | None, enrich: dict | None = None) -> str | None:
    """A plain category word from the coin's CoinGecko category names ('Quantum Themed' -> 'quantum'), else None."""
    names = list((t or {}).get("cg_categories") or []) + list((enrich or {}).get("cg_categories") or [])
    for n in names:
        s = _CAT_DROP.sub(" ", str(n))
        s = re.sub(r"\s*[/&]\s*", " and ", s)
        s = " ".join(s.lower().split()).strip(" -and")
        if 3 <= len(s) <= 24 and not s.startswith("pump"):
            return s
    return None


def humanize_meta(meta: dict | None, name: str | None = None, ev: dict | None = None) -> str | None:
    """A readable name for the meta, never a glued slug. Order: given label/display name, the slug itself when it is a plain word,
    the slug split on the CamelCase words of the coin / cluster names, a split on words seen in the evidence. None if still unreadable."""
    if not meta:
        return None
    for k in ("label", "display", "display_name"):
        if meta.get(k):
            return str(meta[k]).strip().lower()
    kw = str(meta.get("kw") or "").strip().lower()
    if not kw or kw in _GENERIC_META or re.search(r"(.)\1\1", kw):      # 'gyaaaat' is a ticker joke, not a meta name
        return None
    names = [name] + [m.get("name") or m.get("symbol") for m in (meta.get("members") or []) if isinstance(m, dict)]
    for nm in names:
        ws = [w.lower() for w in _camel_words(nm or "")]
        for i in range(len(ws)):
            for j in range(i + 1, len(ws) + 1):
                if "".join(ws[i:j]) == kw and j - i >= 2 and j - i <= 4:
                    return " ".join(ws[i:j])
    if len(kw) <= 12:
        return kw
    vocab = {w.lower() for nm in names for w in _camel_words(nm or "") if len(w) >= 2}
    texts = []
    evd = ev or {}
    for x in ((evd.get("post") or {}).get("text") if isinstance(evd.get("post"), dict) else None, evd.get("headline")):
        texts.append(x or "")
    vocab |= {w for tx in texts for w in re.findall(r"[a-z]{3,}", tx.lower())}
    vocab |= {"economically", "exploited", "traders", "trader", "quantum", "resistant", "security", "meta", "gold", "frog", "dog", "cat", "space", "cow"}
    seg = _segment(kw, vocab)
    return " ".join(seg) if seg else None


def _clause(text: str) -> str | None:
    """'about how gen z traders abandoned employment to trade ...' -> 'how gen z traders quit their jobs to trade' (plain words, no quotes)."""
    x = _tidy(text, 220)
    m = re.search(r"\babout\s+((?:how\s+)?.{12,}?)(?:\s+(?:only|but|and then|while|because)\b|[.!?;]|$)", x, re.I)
    if not m:
        return None
    c = scrub(m.group(1)).strip(" ,;:-")
    for pat, rep in _PLAIN:
        c = re.sub(pat, rep, c, flags=re.I)
    words = c.split()
    if len(words) < 4:
        return None
    if len(words) > 12:
        c = " ".join(words[:12])
    return c


def _topic_in(text: str, keys: set[str]) -> str | None:
    """A short noun phrase around the first related word of the text ('quantum security'), None when nothing related is there."""
    for seg in re.split(r"[.!?;:,\n]+|\s[-–—]\s", scrub(text).lower()):
        toks = re.findall(r"[a-z][a-z0-9'’-]*", seg)
        for i, tk in enumerate(toks):
            base = re.sub(r"['’]s$", "", tk).rstrip("s")
            if len(base) >= 4 and any(base.startswith(k) for k in keys):
                lo = i - 1 if i > 0 and toks[i - 1] not in _AUX and len(toks[i - 1]) >= 3 and not toks[i - 1].endswith(("ing", "ed", "ly")) else i
                hi = i + 1
                if i + 1 < len(toks) and not re.search(r"['’]s$", tk) and toks[i + 1] not in _AUX and len(toks[i + 1]) >= 4 and not toks[i + 1].endswith(("ing", "ed", "ly")):
                    hi = i + 2
                return " ".join(re.sub(r"['’]s$", "", w) for w in toks[lo:hi]) or None
    return None


def event_clause(evd: dict | None, name: str | None, sym: str | None, meta_label: str | None = None, meta: dict | None = None, topics: list | None = None) -> str | None:
    """What happened, in plain words, or None when the evidence is not a clear event about this coin.

    post / watchlist: '@handle posted about how gen z traders quit their jobs to trade' / '@elonmusk posted about quantum security'
    news / social:    the headline itself, then the caller adds 'following a CoinDesk report'.
    A fragment, a fun fact, a question or a post that says nothing related to the coin is skipped (None)."""
    if not evd:
        return None
    kind, text = evd.get("kind"), (evd.get("text") or "")
    handle = (evd.get("handle") or "").lstrip("@")
    if kind in ("news", "social"):
        h = (evd.get("hook") or "").strip()
        return h if len(h.split()) >= 4 else None
    t0 = _tidy(text, 220)
    if len(t0.split()) < 5 or _SKIP_POST.search(t0):
        return None
    own = [w.lower() for w in _camel_words(name or "") + [sym or ""] if len(w) >= 4]
    if handle and any(w in handle.lower() for w in own):          # the coin's own account talking about itself is not a catalyst
        return None
    who = f"@{handle} posted" if handle else "an X post was"
    c = _clause(text)
    if c:
        return f"{who} about {c}"
    keys = {k for k in (str((meta or {}).get("kw") or "").lower(), (meta_label or "").lower()) if len(k) >= 4}
    for w in re.findall(r"[A-Za-z]{4,}", " ".join(_camel_words(name or "")) + " " + (sym or "")):
        keys.add(w.lower())
    keys |= {str(x).lower() for x in (topics or []) if len(str(x)) >= 4}      # words the coin's own evidence is about ('cryptography')
    keys -= STOP | _GENERIC_META
    if not keys:
        return None
    ph = _topic_in(text, keys)
    return f"{who} about {ph}" if ph else None


def _topic_label(evd: dict | None) -> str | None:
    """A short subject phrase from a clear event, used only when the meta slug is unreadable ('gen z traders')."""
    c = _clause((evd or {}).get("text") or "")
    if not c:
        return None
    c = re.sub(r"(?i)^how\s+", "", c)
    m = re.match(r"(.+?)\s+(?:quit|left|are|is|were|was|just|have|has|had|will|can|can't|cannot|could|may|buy|bought|sell|sold|ended|end|plan|announced|launched)\b", c)
    subj = (m.group(1) if m else " ".join(c.split()[:3])).strip()
    return subj if 2 <= len(subj.split()) <= 5 else None


def _signs(t: dict | None, dex: dict | None = None) -> str | None:
    """The signs clause, with 'smart money, N tracked wallets hold it' folded in when tracked smart wallets really hold the coin."""
    from . import smartwallets
    base = _signs_core(t, dex)
    smart = smartwallets.signs_phrase((t or {}).get("smart"))
    if not smart:
        return base
    if not base:
        return f"there's signs of {smart}"
    pre = "there's signs of "
    return f"{pre}{smart}, and {base[len(pre):]}" if base.startswith(pre) else f"{pre}{smart}"


def _signs_core(t: dict | None, dex: dict | None = None) -> str | None:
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
        if buys >= sells * 1.15:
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


def _angle(name: str | None, sym: str, label: str | None) -> str:
    """'a quantum play' / 'an ai play'. label is the readable meta / topic / category, or None."""
    if label:
        return f"{_art(label)} {label} play"
    words = [w for w in _camel_words(name or "") if len(w) >= 2 and w.lower() not in {"the", "coin", "inu", "cat", "dog", "token"}]
    if words and len(" ".join(words[:2])) <= 20:
        ph = " ".join(w.lower() for w in words[:2])
        return f"{_art(ph)} {ph} play"
    return "the story on its chart"


def _context(label: str | None) -> str:
    return f"the {label} meta is picking up" if label else "attention is picking up around this one"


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
    tmp = re.sub(r"\$[A-Za-z0-9_]+(?:\.\d+[KMBkmb]?)?|@[A-Za-z0-9_]+", stash, s)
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


def thesis_lines(name: str, sym: str, meta: dict | None, tagline: str | None, t: dict, dex: dict | None, rug: dict | None, conviction: str | None, strength: str,
                 confirmed: bool, fresh_post: bool, vm: dict, peers: list[dict], kill_levels: dict, ev: dict | None = None) -> list[str]:
    """Up to 3 lowercase lines in Adam's thesis style. The vamp is a card badge, never a thesis line.

    1. '<context>, so i think $TICKER <could run|has room|is the play> as <a|an> <angle> play.'
    2. 'there's signs of <real data>.'
    3. 'most importantly, @handle posted about <what happened>.'  (news: '..., following a CoinDesk report')
    Thin or no-story coins: 1-2 lines only. Line 3 is omitted when there is no catalyst.
    """
    ev = ev or {}
    evd = pick_evidence(ev, name, sym, ev.get("token"))
    if evd and tagline and evd.get("hook") and _tidy(evd["hook"]).lower() == _tidy(tagline).lower():
        evd = None
    tick = f"${(sym or '').strip()}" if (sym or "").strip() else (name or "this token")
    proper = []
    if evd and evd.get("source") and evd["kind"] == "news":
        proper.append(str(evd["source"]))

    label = humanize_meta(meta, name, ev)
    event = event_clause(evd, name, sym, label, meta, ev.get('topics')) if evd else None
    if (not label or len(label) > 22) and event:
        label = _topic_label(evd) or label
    if not label and event:
        m_ = re.search(r"(?:posted|was) about (.+)$", event)
        if m_ and 1 <= len(m_.group(1).split()) <= 3:
            label = m_.group(1)
    if not label:
        label = category_label(t, ev.get("enrich") if isinstance(ev, dict) else None)

    def tidy(line: str) -> str:
        out = _lc_keep(line, proper)
        out = re.sub(r"\s{2,}", " ", out).strip()
        out = re.sub(r"\s+([,.])", r"\1", out)
        if _BANNED.search(out):
            out = _BANNED.sub("", out)
            out = re.sub(r"\s{2,}", " ", out).strip()
        return _trim(out, 220)

    if not evd or (not label and not event):
        kw = humanize_meta(meta, name, ev)
        line = f"no clear story yet, it's just trading on the {kw} meta." if kw else "no clear story yet."
        return [x for x in (tidy(line),) if x]

    ctx = _context(label)
    verb = _verb(t or {}, strength)
    if (strength or "") not in ("STRONG", "EMERGING") and label and not ((t or {}).get("buys_h1") and (t or {}).get("sells_h1")):
        verb = "is the play"
    lines = [f"{ctx}, so i think {tick} {verb} as {_angle(name, sym, label)}."]
    signs = _signs(t or {}, dex)
    if signs:
        lines.append(signs if signs.endswith(".") else signs + ".")
    if event:
        follow = _following(evd) if evd["kind"] in ("news", "social") else None
        lines.append(f"most importantly, {event}{', ' + follow if follow else ''}.")
    return [x for x in (tidy(x) for x in lines) if x][:3]


def thesis(name: str, sym: str, meta: dict | None, tagline: str | None, t: dict, dex: dict | None, rug: dict | None, conviction: str | None, strength: str,
           confirmed: bool, fresh_post: bool, vm: dict, peers: list[dict], kill_levels: dict, ev: dict | None = None) -> str:
    """Joined thesis text (for alerts and back-compat). Built from thesis_lines; never mentions the vamp."""
    return _trim(" ".join(thesis_lines(name, sym, meta, tagline, t, dex, rug, conviction, strength, confirmed, fresh_post, vm, peers, kill_levels, ev)), 320)


def more_payload(sources=None, smart=None, junk_reasons=None) -> dict | None:
    """Extra details under a card thesis: posts, news, tracked wallets, safety notes. None when there is nothing to show. The vamp stays off this list (it is already a badge on the card)."""
    posts, news = [], []
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        kind, title, url, label = s.get("kind") or "", (s.get("title") or "").strip(), s.get("url"), (s.get("label") or "").strip()
        if kind in ("post", "watchlist") or (kind == "watch" and "x post" in label.lower()):
            handle = None
            m = re.search(r"@([A-Za-z0-9_]+)", label) or re.search(r"@([A-Za-z0-9_]+)", title)
            if m:
                handle = m.group(1)
            elif s.get("handle"):
                handle = str(s.get("handle")).lstrip("@")
            posts.append({"handle": handle, "text": title, "url": url, "label": label})
        elif kind == "news" and title:
            news.append({"title": title, "source": label or s.get("source"), "url": url})
    wallets = []
    if isinstance(smart, dict):
        for w in smart.get("wallets") or []:
            if not isinstance(w, dict):
                continue
            wallets.append({"address": w.get("address"), "label": w.get("label"), "action": w.get("action")})
    notes = [str(x) for x in (junk_reasons or []) if x]
    if not (posts or news or wallets or notes):
        return None
    out = {"has": True}
    if posts:
        out["posts"] = posts[:5]
    if news:
        out["news"] = news[:5]
    if wallets:
        out["wallets"] = wallets[:8]
    if notes:
        out["notes"] = notes
    return out


def compose(name: str, sym: str, meta: dict | None, t: dict, dex: dict | None, rug: dict | None, strength: str,
            vm: dict | None, peers: list[dict] | None, kill_levels: dict | None, ev: dict | None = None,
            jup: dict | None = None, enrich: dict | None = None, tagline: str | None = None,
            conviction: str | None = None, confirmed: bool = False, fresh_post: bool = False) -> dict:
    """Build the write-up fields the UI reads: thesis, thesis_lines, thesis_short, first. lead is always empty (Lead was removed)."""
    lines = thesis_lines(name, sym, meta, tagline, t or {}, dex, rug, conviction, strength or "", confirmed, fresh_post, vm or {}, peers or [], kill_levels or {}, ev)
    th = _trim(" ".join(lines), 320)
    short = thesis_short(th)
    return {"thesis": th, "thesis_short": short, "thesis_lines": lines, "lead": "", "first": short}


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
