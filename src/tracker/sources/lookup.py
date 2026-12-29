"""Look up the current text of posts by id, from the official APIs.

Post text is never committed, so anything that needs to read a labeled post again (the checks in
tracker/checks/, relabel.py) asks Bluesky or Hacker News for it. Deleted posts are missing from the
result, and news headlines can't be looked up: GDELT has no ids. If a source is down the lookup fails
as a whole, so an outage is never mistaken for deleted posts.
"""

from __future__ import annotations

import logging

from ..config import Config
from ..http import HttpClient, SourceError
from .bluesky import HOST as BLUESKY, Bluesky
from .text import clean_html

log = logging.getLogger(__name__)
HN_ITEM = "https://hacker-news.firebaseio.com/v0/item/{}.json"
PER_REQUEST = 25   # most posts app.bsky.feed.getPosts takes at once


def fetch_texts(ids: list[str], config: Config, client: HttpClient) -> dict[str, str]:
    """Text by post id ("bluesky:at://..." or "hn:123")."""
    texts: dict[str, str] = {}
    sky = [i.removeprefix("bluesky:") for i in ids if i.startswith("bluesky:")]
    if sky:
        source = Bluesky(client, config.section("sources", "bluesky"))
        head = {"Authorization": f"Bearer {source._login()}"}
        for n in range(0, len(sky), PER_REQUEST):
            reply = client.get_json(f"{BLUESKY}/app.bsky.feed.getPosts", {"uris": sky[n:n + PER_REQUEST]},
                                    headers=head, min_interval=source.min_interval)
            texts.update({f"bluesky:{p['uri']}": p.get("record", {}).get("text", "") for p in reply.get("posts", [])})
    news = [i for i in ids if i.startswith("hn:")]
    failed = 0
    for i in news:
        try:
            item = client.get_json(HN_ITEM.format(int(i.removeprefix("hn:"))), min_interval=0.1)
        except SourceError as exc:
            log.warning("%s", exc)
            failed += 1
            if failed > max(3, len(news) // 10):
                raise SourceError(f"Hacker News: {failed} of {len(news)} lookups failed") from exc
            continue
        if item and not item.get("deleted") and not item.get("dead"):
            texts[i] = "\n".join(p for p in (item.get("title"), clean_html(item.get("text"))) if p)
    return {i: t for i, t in texts.items() if t.strip()}
