"""Item clean-up: keep keyword matches, keep English, drop duplicates."""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Callable, Iterable

_TRACKING = re.compile(r"^(utm_|ref$|ref_src$|fbclid$|gclid$|mc_)")
_WORD = re.compile(r"[A-Za-z']+")
_STOPWORDS = {
    "the", "a", "an", "and", "or", "is", "are", "was", "to", "of", "in", "on", "for", "it",
    "this", "that", "with", "as", "be", "not", "but", "you", "i", "we", "they", "at", "by",
    "from", "have", "has", "what", "just", "so", "if", "my", "your", "will", "can", "about",
}


def normalize_url(url: str) -> str:
    """Lowercase scheme/host, drop tracking params, fragments and trailing slashes."""
    parts = urllib.parse.urlsplit(url.strip())
    query = urllib.parse.urlencode(
        [(k, v) for k, v in urllib.parse.parse_qsl(parts.query) if not _TRACKING.match(k)]
    )
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path.rstrip("/") or "/"
    return urllib.parse.urlunsplit((parts.scheme.lower(), host, path, query, ""))


def dedupe(items: Iterable[dict]) -> list[dict]:
    """First occurrence wins. Two items are the same if they share an id or a normalized URL."""
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    out = []
    for item in items:
        url = normalize_url(item["url"]) if item.get("url") else None
        if item["id"] in seen_ids or (url and url in seen_urls):
            continue
        seen_ids.add(item["id"])
        if url:
            seen_urls.add(url)
        out.append(item)
    return out


def is_english(item: dict) -> bool:
    """Trust the source's language tag when it has one; otherwise a simple text check."""
    lang = item.get("lang")
    if lang:
        return lang.lower().startswith("en")
    return looks_english(item.get("text", ""))


def looks_english(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    ascii_share = sum(c.isascii() for c in letters) / len(letters)
    if ascii_share < 0.9:
        return False
    words = [w.lower() for w in _WORD.findall(text)]
    if len(words) < 6:
        return True  # too short to judge; titles like "AI bubble talk" pass
    return sum(w in _STOPWORDS for w in words) / len(words) >= 0.08


def clean(items: Iterable[dict], matcher: Callable[[str], bool], *, english_only: bool = True) -> list[dict]:
    # Items a source already matched on full text it doesn't return (GDELT) skip the text check.
    kept = (i for i in items if i.get("text") and (i.get("source_matched") or matcher(i["text"])))
    if english_only:
        kept = (i for i in kept if is_english(i))
    return dedupe(kept)
