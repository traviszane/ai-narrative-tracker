"""Suggest launch candidates from official company feeds and the Hugging Face Hub.

Writes data/launches/candidates.json. Nothing here is tracked until a human copies a candidate
into launches/approved.toml (with 3-5 key claims). No AI calls: this is keyword filtering only.
"""

from __future__ import annotations

import logging
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .aggregate import read_json, write_json
from .config import Config
from .http import HttpClient, SourceError
from .modules import Launch, Module
from .sources.text import clean_html

log = logging.getLogger(__name__)
HF_API = "https://huggingface.co/api/models"
ATOM = "{http://www.w3.org/2005/Atom}"
FIRST_SIGHT_HTML_LINKS = 5  # an HTML page seen for the first time contributes its top N links
_ANCHOR = re.compile(r"<a\b[^>]*?href=\"([^\"#?]+)\"[^>]*>(.*?)</a>", re.IGNORECASE | re.DOTALL)


def parse_feed(xml_text: str) -> list[dict]:
    """RSS 2.0 or Atom -> [{"title", "url", "date"}] (date may be None)."""
    root = ET.fromstring(xml_text)
    posts = []
    for item in root.iter("item"):
        posts.append({"title": clean_html(item.findtext("title")),
                      "url": (item.findtext("link") or "").strip(),
                      "date": _rss_date(item.findtext("pubDate"))})
    for entry in root.iter(f"{ATOM}entry"):
        link = entry.find(f"{ATOM}link[@rel='alternate']")
        if link is None:  # (Elements without children are falsy, so no `or` here)
            link = entry.find(f"{ATOM}link")
        posts.append({"title": clean_html(entry.findtext(f"{ATOM}title")),
                      "url": (link.get("href") if link is not None else "") or "",
                      "date": _iso_date(entry.findtext(f"{ATOM}published") or entry.findtext(f"{ATOM}updated"))})
    return [p for p in posts if p["url"]]


def parse_html_links(html_text: str, base_url: str, pattern: str) -> list[dict]:
    """Links on an official news page whose path contains `pattern`, in page order."""
    seen, posts = set(), []
    for href, inner in _ANCHOR.findall(html_text):
        url = urllib.parse.urljoin(base_url, href)
        path = urllib.parse.urlsplit(url).path
        if pattern not in path or path.rstrip("/") == pattern.rstrip("/") or url in seen:
            continue
        seen.add(url)
        title = clean_html(inner)
        if not title or len(title) > 200:
            title = path.rstrip("/").rsplit("/", 1)[-1].replace("-", " ").strip()
        posts.append({"title": title, "url": url, "date": None})
    return posts


def parse_hf(models: list[dict]) -> list[dict]:
    return [{"title": m["id"], "url": f"https://huggingface.co/{m['id']}",
             "date": _iso_date(m.get("createdAt")), "likes": int(m.get("likes") or 0)}
            for m in models if m.get("id")]


def title_matches(title: str, terms: list[str]) -> bool:
    low = title.lower()
    return any(re.search(r"(?<![a-z0-9])" + re.escape(t.lower()) + r"(?![a-z0-9])", low) for t in terms)


def update_candidates(config: Config, client: HttpClient, module: Module,
                      approved: dict[str, Launch], today: date) -> dict:
    settings = config.section("launches")
    lookback = int(settings.get("candidate_lookback_days", 14))
    keep = int(settings.get("candidate_keep_days", 45))
    cand_settings = module.settings.get("candidates", {})
    terms = list(cand_settings.get("title_terms", []))
    min_likes = int(cand_settings.get("hf_min_likes", 20))

    path = config.path("data") / "launches" / "candidates.json"
    old = read_json(path, {}) or {}
    by_url = {c["url"]: c for c in old.get("candidates", [])}
    html_seen: dict[str, list[str]] = old.get("html_seen", {})
    errors: dict[str, str] = {}
    approved_urls = {launch.url for launch in approved.values() if launch.url}
    since = today - timedelta(days=lookback)

    for company in module.settings.get("companies", []):
        for feed in company.get("feeds", []):
            label = feed.get("url") or f"hf:{feed.get('org')}"
            try:
                posts = _fetch_feed(client, feed, html_seen)
            except (SourceError, ET.ParseError, ValueError, KeyError) as exc:
                errors[label] = str(exc)[:200]
                log.warning("candidates: %s: %s", label, exc)
                continue
            for post in posts:
                if feed["type"] == "hf":
                    if post.get("likes", 0) < min_likes:
                        continue
                elif not title_matches(post["title"], terms):
                    continue
                post_date = post["date"] or (date.fromisoformat(by_url[post["url"]]["first_seen"])
                                             if post["url"] in by_url else today)
                if post_date < since or post_date > today:
                    continue
                entry = by_url.get(post["url"], {"first_seen": today.isoformat()})
                entry.update({
                    "company": company["name"],
                    "title": post["title"],
                    "url": post["url"],
                    "date": post_date.isoformat(),
                    "source": feed["type"],
                })
                if "likes" in post:
                    entry["likes"] = post["likes"]
                by_url[post["url"]] = entry

    cutoff = (today - timedelta(days=keep)).isoformat()
    candidates = [c for c in by_url.values() if c["date"] >= cutoff]
    for c in candidates:
        c["approved"] = c["url"] in approved_urls
    candidates.sort(key=lambda c: (c["date"], c["company"], c["title"]), reverse=True)
    payload = {
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "how_to_approve": "Copy a candidate into launches/approved.toml with 3-5 key claims.",
        "candidates": candidates,
        "errors": errors,
        "html_seen": html_seen,
    }
    write_json(path, payload)
    return payload


def _fetch_feed(client: HttpClient, feed: dict, html_seen: dict[str, list[str]]) -> list[dict]:
    kind = feed["type"]
    if kind == "rss":
        return parse_feed(client.get_text(feed["url"], min_interval=1.0))
    if kind == "hf":
        models = client.get_json(HF_API, {"author": feed["org"], "sort": "createdAt",
                                          "direction": "-1", "limit": 30}, min_interval=1.0)
        return parse_hf(models)
    if kind == "html":
        posts = parse_html_links(client.get_text(feed["url"], min_interval=1.0), feed["url"],
                                 feed.get("link_pattern", "/"))
        known = set(html_seen.get(feed["url"], []))
        first_sight = feed["url"] not in html_seen
        html_seen[feed["url"]] = sorted(known | {p["url"] for p in posts})
        if first_sight:
            return posts[:FIRST_SIGHT_HTML_LINKS]  # don't flood the list with the page's archive
        return [p for p in posts if p["url"] not in known]
    raise ValueError(f"unknown feed type {kind!r}")


def _rss_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value.strip()).astimezone(timezone.utc).date()
    except (TypeError, ValueError):
        return None


def _iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).astimezone(timezone.utc).date()
    except ValueError:
        return None
