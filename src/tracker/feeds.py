"""Official company news feeds (RSS/Atom or a news page) for the Launches page.

Feed posts are only candidates: a post becomes a launch on the site when Gemini's triage calls it
an announcement and it gets enough Hacker News attention (see launches.py). No AI calls here.
"""

from __future__ import annotations

import logging
import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime

from .http import HttpClient, SourceError
from .sources.text import clean_html

log = logging.getLogger(__name__)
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


def official_posts(client: HttpClient, companies: list[dict], since: date, today: date,
                   html_seen: dict[str, list[str]]) -> tuple[list[dict], dict[str, str]]:
    """Posts from every company's feeds dated since..today (an undated link on a news page is
    dated the day it is first seen). Returns (posts, errors by feed URL)."""
    posts, errors = [], {}
    for company in companies:
        for feed in company.get("feeds", []):
            try:
                found = fetch_feed(client, feed, html_seen)
            except (SourceError, ET.ParseError, ValueError, KeyError) as exc:
                errors[feed.get("url", "?")] = str(exc)[:200]
                log.warning("feeds: %s: %s", feed.get("url"), exc)
                continue
            for post in found:
                day = post["date"] or today
                if since <= day <= today:
                    posts.append({**post, "date": day, "company": company["name"]})
    return posts, errors


def fetch_feed(client: HttpClient, feed: dict, html_seen: dict[str, list[str]]) -> list[dict]:
    kind = feed["type"]
    if kind == "rss":
        return parse_feed(client.get_text(feed["url"], min_interval=1.0))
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
