"""GDELT DOC 2.0 API (https://api.gdeltproject.org/api/v2/doc/doc), news articles. No key.

GDELT asks for at most one request every 5 seconds, so all of a module's queries go in one
OR query per day, at least `min_interval` seconds apart, with backoff on HTTP 429.

GDELT matches keywords in the full article but returns only the title, so its items are marked
`source_matched` and skip the pipeline's title keyword check. To keep that safe, modules send
GDELT only AI-specific phrases (`gdelt_keywords`), and Gemini marks anything not about AI as
off_topic.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from ..http import SourceError
from .text import iso

API = "https://api.gdeltproject.org/api/v2/doc/doc"


class Gdelt:
    name = "gdelt"
    batch_queries = True

    def __init__(self, client, settings: dict) -> None:
        self.client = client
        self.min_interval = max(float(settings.get("min_interval", 6.0)), 5.0)  # GDELT's published limit
        self.max_records = int(settings.get("max_records", 250))
        self.retry = {"max_retries": int(settings.get("max_retries", 3)),
                      "retry_delay": float(settings.get("retry_delay", 15.0))}

    def search(self, queries: list[str], start: datetime, end: datetime,
               max_pages: int | None = None) -> list[dict]:  # one page per query: max_pages unused
        if not queries:
            return []
        # GDELT rejects unquoted dashes ("AI-generated") and needs quotes around phrases.
        terms = [q if q.isalnum() else f'"{q}"' for q in queries]
        query = terms[0] if len(terms) == 1 else "(" + " OR ".join(terms) + ")"
        body = self.client.get_text(API, {
            "query": f"{query} sourcelang:english",
            "mode": "artlist",
            "format": "json",
            "sort": "datedesc",
            "maxrecords": self.max_records,
            "startdatetime": start.strftime("%Y%m%d%H%M%S"),
            "enddatetime": end.strftime("%Y%m%d%H%M%S"),
        }, min_interval=self.min_interval, **self.retry)
        body = body.strip()
        if not body or body == "{}":
            return []
        if not body.startswith("{"):
            raise SourceError(f"gdelt: {body[:150]}")  # GDELT answers errors as plain text
        data = json.loads(body)
        return [parse_article(a) for a in data.get("articles", [])]


def parse_article(article: dict) -> dict:
    seen = datetime.strptime(article["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    language = (article.get("language") or "").lower()
    return {
        "id": f"gdelt:{article['url']}",
        "source": "gdelt",
        "url": article["url"],
        "created": iso(seen),
        "text": article.get("title", ""),
        "lang": "en" if language == "english" else (language or None),
        "score": 0,
        "domain": article.get("domain"),
        "source_matched": True,  # GDELT matched the keywords in the full text
    }
