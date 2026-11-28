"""Hacker News via the Algolia HN Search API (https://hn.algolia.com/api). No key needed.

Quoted phrases return nothing on search_by_date (checked 2026-11-28), so queries are sent
unquoted (all words must appear) and the pipeline checks the exact phrase afterwards.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .text import clean_html, iso

API = "https://hn.algolia.com/api/v1/search_by_date"


class HackerNews:
    name = "hn"
    batch_queries = False

    def __init__(self, client, settings: dict) -> None:
        self.client = client
        self.min_interval = float(settings.get("min_interval", 0.5))
        self.per_page = int(settings.get("hits_per_page", 100))
        self.max_pages = int(settings.get("max_pages", 5))

    def search(self, queries: list[str], start: datetime, end: datetime,
               max_pages: int | None = None) -> list[dict]:
        items = []
        for query in queries:
            for page in range(max_pages or self.max_pages):
                data = self.client.get_json(API, {
                    "query": query.replace('"', ""),
                    "tags": "(story,comment)",
                    "numericFilters": f"created_at_i>={int(start.timestamp())},created_at_i<{int(end.timestamp())}",
                    "typoTolerance": "false",
                    "hitsPerPage": self.per_page,
                    "page": page,
                }, min_interval=self.min_interval)
                items.extend(parse_hit(h) for h in data.get("hits", []))
                if page + 1 >= int(data.get("nbPages", 0)):
                    break
        return items


def parse_hit(hit: dict) -> dict:
    title = hit.get("title")  # stories have a title; comments only their own text
    body = clean_html(hit.get("comment_text") or hit.get("story_text"))
    text = "\n".join(part for part in (title, body) if part)
    object_id = str(hit["objectID"])
    created = datetime.fromtimestamp(int(hit["created_at_i"]), timezone.utc)
    return {
        "id": f"hn:{object_id}",
        "source": "hn",
        "url": f"https://news.ycombinator.com/item?id={object_id}",
        "created": iso(created),
        "text": text,
        "lang": None,
        "score": int(hit.get("points") or 0),
    }
