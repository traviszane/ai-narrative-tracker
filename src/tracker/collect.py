"""Collect items from every source for one set of queries and one UTC day.

A failing source never stops the run: the error is logged and recorded in SourceHealth, and
after `trip_after` failures in a row the source is skipped for the rest of the run.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from .http import SourceError

log = logging.getLogger(__name__)


@dataclass
class SourceHealth:
    trip_after: int = 3
    requests_ok: dict[str, int] = field(default_factory=dict)
    errors: dict[str, list[str]] = field(default_factory=dict)
    _streak: dict[str, int] = field(default_factory=dict)
    down: set[str] = field(default_factory=set)

    def ok(self, source: str) -> None:
        self.requests_ok[source] = self.requests_ok.get(source, 0) + 1
        self._streak[source] = 0

    def fail(self, source: str, message: str) -> None:
        self.errors.setdefault(source, []).append(message)
        self._streak[source] = self._streak.get(source, 0) + 1
        if self._streak[source] >= self.trip_after and source not in self.down:
            self.down.add(source)
            log.warning("%s: %d failures in a row; skipping it for the rest of this run",
                        source, self._streak[source])

    def status(self, source: str) -> str:
        if source in self.down:
            return "down"
        if self.errors.get(source) and not self.requests_ok.get(source):
            return "error"
        if self.errors.get(source):
            return "partial"
        return "ok"

    def summary(self) -> dict:
        names = sorted(set(self.requests_ok) | set(self.errors))
        return {n: {"status": self.status(n), "ok_queries": self.requests_ok.get(n, 0),
                    "errors": self.errors.get(n, [])[:5], "error_count": len(self.errors.get(n, []))}
                for n in names}


def day_window(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time(0), timezone.utc)
    return start, start + timedelta(days=1)


def collect_day(sources: dict, source_names: list[str], queries: list[str] | dict[str, list[str]],
                day: date, health: SourceHealth, max_pages: int | None = None) -> tuple[list[dict], dict[str, str]]:
    """Return (items, per-source status for this day). `queries` is one list for every source,
    or {source: list} when sources get different queries (GDELT gets AI-specific phrases)."""
    start, end = day_window(day)
    per_source = queries if isinstance(queries, dict) else {n: queries for n in source_names}
    items: list[dict] = []
    status: dict[str, str] = {}
    for name in source_names:
        source = sources.get(name)
        if source is None:
            status[name] = "disabled"
            continue
        source_queries = per_source.get(name, [])
        if not source_queries:
            status[name] = "no_queries"
            continue
        groups = [source_queries] if source.batch_queries else [[q] for q in source_queries]
        succeeded = 0
        for group in groups:
            if name in health.down:
                break
            try:
                found = source.search(group, start, end, max_pages=max_pages)
            except SourceError as exc:
                log.warning("%s %s %s: %s", name, day, group[0] if len(group) == 1 else "(batch)", exc)
                health.fail(name, str(exc))
                continue
            except Exception as exc:  # a parsing bug in one source must not stop the others
                log.exception("%s %s: unexpected error", name, day)
                health.fail(name, f"{type(exc).__name__}: {exc}")
                continue
            health.ok(name)
            succeeded += 1
            # Sources filter by time, but keep only items that really fall in the window.
            items.extend(i for i in found if start <= _parse(i["created"]) < end)
        if succeeded == len(groups):
            status[name] = "ok"
        elif succeeded:
            status[name] = "partial"
        else:
            status[name] = "down" if name in health.down else "error"
    return items, status


STATUS_ORDER = ["ok", "partial", "error", "down", "disabled", "no_queries"]


def merge_status(statuses: list[dict[str, str]]) -> dict[str, str]:
    """One status per source over several collections (e.g. all topics of a day)."""
    out: dict[str, str] = {}
    for name in sorted({n for s in statuses for n in s}):
        seen = {s[name] for s in statuses if name in s}
        if len(seen) == 1:
            out[name] = seen.pop()
        elif seen <= {"no_queries", "ok"}:
            out[name] = "ok"
        elif "ok" in seen or "partial" in seen:
            out[name] = "partial"
        else:
            out[name] = max(seen, key=STATUS_ORDER.index)
    return out


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
