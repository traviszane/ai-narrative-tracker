"""Text helpers shared by the sources."""

from __future__ import annotations

import html
import re
from datetime import datetime, timezone

_TAGS = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


def clean_html(value: str | None) -> str:
    if not value:
        return ""
    text = _TAGS.sub(" ", value.replace("<p>", "\n"))
    return _SPACE.sub(" ", html.unescape(text)).strip()


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
