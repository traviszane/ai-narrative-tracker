"""Sources. Each one turns search queries plus a UTC time window into items:

    {"id": "hn:123", "source": "hn", "url": "...", "created": "2026-11-27T13:05:00Z",
     "text": "...", "lang": "en" | None, "score": 12}

`text` is raw collected text: it goes to data/raw/ (gitignored) and to the classifier, never into
committed files.
"""

from __future__ import annotations

from ..config import Config
from ..http import HttpClient, SourceError
from .bluesky import Bluesky
from .gdelt import Gdelt
from .hn import HackerNews

SOURCE_CLASSES = {"hn": HackerNews, "bluesky": Bluesky, "gdelt": Gdelt}


def build_sources(config: Config, client: HttpClient) -> dict:
    sources = {}
    for name, cls in SOURCE_CLASSES.items():
        if config.section("sources", name).get("enabled", True):
            sources[name] = cls(client, config.section("sources", name))
    return sources


__all__ = ["SOURCE_CLASSES", "SourceError", "build_sources"]
