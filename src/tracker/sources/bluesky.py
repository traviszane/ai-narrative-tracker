"""Bluesky post search (app.bsky.feed.searchPosts).

The public AppView endpoint answers 403 without login (checked 2026-11-28), so this signs in
with an app password: BLUESKY_HANDLE and BLUESKY_APP_PASSWORD from .env or GitHub secrets.
"""

from __future__ import annotations

import os
from datetime import datetime

from ..http import SourceError
from .text import iso, parse_iso

HOST = "https://bsky.social/xrpc"


class Bluesky:
    name = "bluesky"
    batch_queries = False

    def __init__(self, client, settings: dict) -> None:
        self.client = client
        self.min_interval = float(settings.get("min_interval", 1.0))
        self.limit = int(settings.get("limit", 100))
        self.max_pages = int(settings.get("max_pages", 3))
        self._token: str | None = None

    def _login(self) -> str:
        if self._token:
            return self._token
        handle = os.environ.get("BLUESKY_HANDLE")
        password = os.environ.get("BLUESKY_APP_PASSWORD")
        if not handle or not password:
            raise SourceError("bluesky: BLUESKY_HANDLE / BLUESKY_APP_PASSWORD not set")
        session = self.client.post_json(
            f"{HOST}/com.atproto.server.createSession",
            {"identifier": handle, "password": password},
            min_interval=self.min_interval,
        )
        self._token = session["accessJwt"]
        return self._token

    def search(self, queries: list[str], start: datetime, end: datetime,
               max_pages: int | None = None) -> list[dict]:
        token = self._login()
        items = []
        for query in queries:
            q = f'"{query}"' if " " in query and not query.endswith(" AI") else query
            cursor = None
            for _ in range(max_pages or self.max_pages):
                params = {"q": q, "sort": "latest", "lang": "en", "since": iso(start),
                          "until": iso(end), "limit": self.limit}
                if cursor:
                    params["cursor"] = cursor
                data = self.client.get_json(f"{HOST}/app.bsky.feed.searchPosts", params,
                                            headers={"Authorization": f"Bearer {token}"},
                                            min_interval=self.min_interval)
                items.extend(parse_post(p) for p in data.get("posts", []))
                cursor = data.get("cursor")
                if not cursor or not data.get("posts"):
                    break
        return items


def parse_post(post: dict) -> dict:
    record = post.get("record", {})
    rkey = post["uri"].rsplit("/", 1)[-1]
    handle = post.get("author", {}).get("handle") or post.get("author", {}).get("did", "")
    langs = record.get("langs") or []
    created = parse_iso(record.get("createdAt") or post["indexedAt"])
    return {
        "id": f"bluesky:{post['uri']}",
        "source": "bluesky",
        "url": f"https://bsky.app/profile/{handle}/post/{rkey}",
        "created": iso(created),
        "text": record.get("text", ""),
        "lang": langs[0] if langs else None,
        "score": int(post.get("likeCount") or 0) + int(post.get("repostCount") or 0),
    }
