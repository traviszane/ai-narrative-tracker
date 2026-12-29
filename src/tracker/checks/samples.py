"""Draw the reviews and posts the checks label. Text stays in data/raw/checks/ (gitignored)."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path

from ..aggregate import read_json, write_json
from ..config import Config
from ..http import HttpClient, SourceError
from ..items import looks_english
from ..sources.lookup import fetch_texts
from . import seed, shuffled

log = logging.getLogger("tracker.checks")

# ------------------------------------------------------------------ App Store reviews
# Apple's public review feed: https://itunes.apple.com/<store>/rss/customerreviews/... (no key).
APPS = {"openai": ("ChatGPT", 6448311069), "anthropic": ("Claude", 6473753684), "google_gemini": ("Gemini", 6477489729),
        "meta_ai": ("Meta AI", 1558240027), "xai_grok": ("Grok", 6670324846)}
STORES = ("us", "gb", "ca", "au")
FEED = "https://itunes.apple.com/{store}/rss/customerreviews/page={page}/id={app}/sortby=mostrecent/json"
PAGES = 10          # the feed's maximum: 50 reviews a page
MIN_WORDS = 8       # "Great app" is no test
_STARS = re.compile(r"\bstars?\b", re.I)


def parse_reviews(feed: dict) -> list[dict]:
    entries = (feed.get("feed") or {}).get("entry") or []
    out = []
    for e in entries if isinstance(entries, list) else [entries]:
        if "im:rating" in e:
            out.append({"id": e["id"]["label"], "stars": int(e["im:rating"]["label"]), "updated": e["updated"]["label"][:10],
                        "text": f"{e['title']['label']}\n{e['content']['label']}".strip()})
    return out


def usable(text: str) -> bool:
    """Long enough to carry a mood, in English, and not giving the stars away."""
    return len(text.split()) >= MIN_WORDS and looks_english(text) and not _STARS.search(text)


def reviews(client: HttpClient, stores=STORES, pages: int = PAGES) -> list[dict]:
    out, seen = [], set()
    for company, (_, app) in APPS.items():
        for store in stores:
            for page in range(1, pages + 1):
                url = FEED.format(store=store, page=page, app=app)
                rows = []
                for _ in range(3):   # the feed sometimes answers with an empty page
                    try:
                        rows = parse_reviews(client.get_json(url, min_interval=0.3))
                    except SourceError as exc:
                        log.warning("%s", exc)
                    if rows:
                        break
                if not rows:
                    break
                for r in rows:
                    if r["id"] not in seen and usable(r["text"]):
                        seen.add(r["id"])
                        out.append({**r, "company": company, "store": store})
    return out


# ------------------------------------------------------------------ posts already labeled by the nightly run
def labeled(data: Path, module: str, since: str | None = None) -> list[dict]:
    """On-topic labeled posts that can be looked up again (Bluesky, Hacker News), oldest first."""
    out = []
    for path in sorted((data / "labels" / module).glob("*.json")):
        if since and path.stem < since:
            continue
        out += [{**r, "module": module, "date": path.stem} for r in read_json(path, [])
                if r["off_topic"] is False and r.get("labels") and r["source"] in ("bluesky", "hn")]
    return out


def draw(data: Path, module: str, count: int, key: str, *, since: str | None = None, keep=lambda r: True) -> list[dict]:
    return shuffled([r for r in labeled(data, module, since) if keep(r)], f"{seed(key)}:{module}")[:count]


def with_text(rows: list[dict], config: Config, client: HttpClient) -> list[dict]:
    """The rows whose post still exists, with its current text."""
    texts = fetch_texts([r["id"] for r in rows], config, client)
    return [{**r, "text": texts[r["id"]]} for r in rows if r["id"] in texts]


def cached(config: Config, name: str, make) -> list[dict]:
    """make() once, then reuse the file: a check that stops halfway can go on without fetching again."""
    path = config.path("raw") / "checks" / f"{seed(name).replace(':', '-')}.json"
    if path.is_file():
        return json.loads(path.read_text())
    rows = make()
    write_json(path, rows)
    return rows
