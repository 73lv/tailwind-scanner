"""Source-first lore lines for Telegram calls and DM alerts (Adam, 13 Dec 2026, mirroring the $FLOOR call).

  Lore: From an X post by @handle: "<short exact quote>"
  X: post by @handle (<post_url>)

Only the lore / source lines are built here. Scoring, tiers and the rest of the message layout are untouched.
Pure functions, no I/O, no network.
"""
from __future__ import annotations
import re

# "from an x post by @handle: ..." (a written thesis in Research's source-first format; the UI may have added "thesis:" in front)
SOURCE_FIRST = re.compile(r"(?is)^\s*(?:thesis:\s*)?from\s+an?\s+x\s+post\s+by\s+@([A-Za-z0-9_]{1,15})\s*:\s*(.*)$")
_URL = re.compile(r"(?i)https?://\S+|pic\.x\.com/\S+|\bt\.co/\S+")
_CA = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
_EMOJI = re.compile("[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F\u200d]+")
_HTTP = re.compile(r"(?i)^https?://[^\s<>\"']+$")
QUOTE_MAX = 140


def split_source_first(line):
    """('handle', 'rest after the colon') when the line starts source-first, else None."""
    m = SOURCE_FIRST.match(str(line or ""))
    return (m.group(1), m.group(2).strip()) if m else None


def safe_url(url):
    u = str(url or "").strip()
    return u if _HTTP.match(u) else None


def short_quote(text, n: int = QUOTE_MAX):
    """A short exact slice of a post: links, contract addresses and emoji dropped, whitespace collapsed, cut at a sentence or word end
    (never rewritten). None for a promo / call post or when nothing readable is left."""
    from . import writeup
    raw = str(text or "")
    if not raw.strip() or writeup.is_promo(raw):
        return None
    x = _EMOJI.sub(" ", _CA.sub(" ", _URL.sub(" ", raw)))
    x = re.sub(r"(?i)^\s*rt\s*@\w+\s*:\s*", "", x)
    x = " ".join(x.split()).strip(" •·-–—:")
    x = x.replace('"', "'")
    if len(x) < 8:
        return None
    if len(x) <= n:
        return x
    cut = x[:n]
    stop = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if stop >= 40:
        return cut[:stop + 1]
    return cut.rsplit(" ", 1)[0].rstrip(" ,;:-•") + "…"


def lore_line(handle, quote_or_rest):
    return f'Lore: From an X post by @{handle}: {quote_or_rest}'.rstrip()


def x_line(handle, url):
    u = safe_url(url)
    return f"X: post by @{handle} ({u})" if (u and handle) else None


def build(lines, post=None):
    """Lines for the lore part of a call.

    lines  the thesis lines (a written thesis, or the template lines), may be empty
    post   {handle, url, text} for the coin's X post (written thesis post first, else the raw catalyst post), may be None
    A source-first line becomes 'Lore: From an X post by @h: ...' (no doubled prefix); an older-format thesis keeps its 'thesis:' line and
    gains the 'X: post by @h (url)' line; no thesis but a clean post gives the Lore + X lines. None of them: returns [] (caller keeps its fallback)."""
    post = post if isinstance(post, dict) else {}
    ph = str(post.get("handle") or "").lstrip("@")
    purl = post.get("url")
    lines = [str(x).strip() for x in (lines or []) if str(x).strip()]
    if lines:
        sf = split_source_first(lines[0])
        if sf:
            h = ph if ph.lower() == sf[0].lower() else sf[0]
            out = [lore_line(h, sf[1])] + lines[1:]
            xl = x_line(h, purl) if (not ph or ph.lower() == sf[0].lower()) else None
            return out + ([xl] if xl else [])
        out = ["thesis: " + lines[0]] if not re.match(r"(?i)^thesis:", lines[0]) else [lines[0]]
        out += lines[1:]
        xl = x_line(ph, purl)
        return out + ([xl] if xl else [])
    q = short_quote(post.get("text"))
    if q and ph:
        out = [lore_line(ph, f'"{q}"')]
        xl = x_line(ph, purl)
        return out + ([xl] if xl else [])
    return []
