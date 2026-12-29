"""Time frames for the module pages: the past 7 days, the 7 before, 30 days, 90 days, a year, all
time, and every calendar week (Monday to Sunday). Each one gets its own static page and is compared
with the period of the same length just before it.

A range is offered only once at least half of it has data (so "Past year" appears when tracking
is six months old); "All time" and the past 7 days are always offered. Long ranges are charted
in weekly points so a year of days stays readable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .. import stats
from .findings import short, span

# slug, picker label, length in days (None = all), days back from the latest day, phrase
RANGES = [
    ("", "Past 7 days", 7, 0, "this week"),
    ("previous-7-days", "Previous 7 days", 7, 7, "in the previous 7 days"),
    ("30-days", "Past 30 days", 30, 0, "in the past 30 days"),
    ("90-days", "Past 90 days", 90, 0, "in the past 90 days"),
    ("year", "Past year", 365, 0, "in the past year"),
    ("all", "All time", None, 0, "since tracking began"),
]
WEEKLY_POINTS_AFTER = 120  # days: longer periods are charted as weekly points


@dataclass
class Period:
    slug: str                    # "" for the default page, "30-days", "week/2026-11-30", ...
    label: str                   # picker label
    start: str                   # first day (ISO), inclusive
    end: str                     # last day (ISO), inclusive
    phrase: str                  # for headline sentences: "this week", "in the past 30 days"
    prev: tuple[str, str] | None  # the period just before, same length
    kind: str = "range"          # "range" or "week"
    available: bool = True

    def path(self, base: str) -> str:
        return f"{base}{self.slug}/" if self.slug else base

    def rows(self, days: list[dict]) -> list[dict]:
        return [r for r in days if self.start <= r["date"] <= self.end]

    def prev_rows(self, days: list[dict]) -> list[dict]:
        if not self.prev:
            return []
        rows = [r for r in days if self.prev[0] <= r["date"] <= self.prev[1]]
        length = (date.fromisoformat(self.prev[1]) - date.fromisoformat(self.prev[0])).days + 1
        return rows if len(rows) * 2 >= length else []   # compare only with a mostly-covered period

    @property
    def days(self) -> int:
        return (date.fromisoformat(self.end) - date.fromisoformat(self.start)).days + 1

    @property
    def weekly_points(self) -> bool:
        return self.days > WEEKLY_POINTS_AFTER


def all_periods(first: date, latest: date) -> tuple[list[Period], list[Period]]:
    """(ranges for the picker, calendar weeks newest first), for data from `first` to `latest`."""
    ranges = []
    for slug, label, length, back, phrase in RANGES:
        end = latest - timedelta(days=back)
        start = first if length is None else end - timedelta(days=length - 1)
        covered = (end - max(start, first)).days + 1
        available = slug in ("", "all") or (end >= first and covered * 2 >= (end - start).days + 1)
        prev = None if length is None else ((start - timedelta(days=length)).isoformat(),
                                            (start - timedelta(days=1)).isoformat())
        ranges.append(Period(slug, label, max(start, first).isoformat(), end.isoformat(), phrase, prev,
                             available=available))
    weeks = []
    monday = first - timedelta(days=first.weekday())
    while monday + timedelta(days=6) <= latest:   # complete calendar weeks only
        sunday = monday + timedelta(days=6)
        weeks.append(Period(f"week/{monday.isoformat()}", f"Week of {short(monday.isoformat())}",
                            max(monday, first).isoformat(), sunday.isoformat(),
                            f"in the week of {short(monday.isoformat())}",
                            ((monday - timedelta(days=7)).isoformat(), (monday - timedelta(days=1)).isoformat()),
                            kind="week"))
        monday += timedelta(days=7)
    return ranges, weeks[::-1]


def describe(p: Period, rows: list[dict]) -> str:
    """The span a page actually covers, e.g. "Nov 21 – Dec 12", with a note when the range reaches
    back before tracking began."""
    days = [r["date"] for r in rows]
    return span(days) if days else f"{short(p.start)} – {short(p.end)}"


# ---------------------------------------------------------------- weekly points for long ranges
def _monday(day: str) -> str:
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def weekly(rows: list[dict], module: str) -> list[dict]:
    """Days summed into Monday-start weeks, shaped like daily rows so the same chart code works.
    Counts are summed and shares recomputed; post volume becomes a per-day average."""
    groups: dict[str, list[dict]] = {}
    for r in rows:
        groups.setdefault(_monday(r["date"]), []).append(r)
    return [(_mood_week if module == "mood" else _label_week)(day, rs) for day, rs in sorted(groups.items())]


def _label_week(day: str, rs: list[dict]) -> dict:
    labels: dict[str, dict[str, int]] = {}
    for r in rs:
        for fld, counts in (r.get("labels") or {}).items():
            for lab, n in counts.items():
                labels.setdefault(fld, {}).setdefault(lab, 0)
                labels[fld][lab] += n
    shares = {fld: {lab: n / sum(c.values()) for lab, n in c.items()} if sum(c.values()) else {}
              for fld, c in labels.items()}

    def per_day(key):
        vals = [r.get(key) for r in rs if r.get(key) is not None]
        return sum(vals) / len(vals) if vals else None
    return {"date": day, "labels": labels, "shares": shares, "on_topic": per_day("on_topic"),
            "collected": per_day("collected"), "classified": sum(r.get("classified") or 0 for r in rs)}


def _mood_week(day: str, rs: list[dict]) -> dict:
    counts = {f: {} for f in ("sentiment", "framing")}
    for r in rs:
        for f in counts:
            for k, v in r["counts"][f].items():
                counts[f][k] = counts[f].get(k, 0) + v
    total = sum(r.get("total_items") or 0 for r in rs)
    doom, utopia = counts["framing"].get("doom", 0), counts["framing"].get("utopia", 0)
    topics: dict[str, dict] = {}
    for r in rs:
        for tid, t in (r.get("topics") or {}).items():
            agg = topics.setdefault(tid, {"name": t.get("name", tid), "labeled": 0,
                                          "counts": {"sentiment": {}, "framing": {}}})
            agg["labeled"] += t.get("labeled", 0)
            for f in ("sentiment", "framing"):
                for k, v in ((t.get("counts") or {}).get(f) or {}).items():
                    agg["counts"][f][k] = agg["counts"][f].get(k, 0) + v
    return {"date": day, "total_items": total, "counts": counts, "topics": topics,
            "doom_share": doom / total if total else None, "utopia_share": utopia / total if total else None,
            "doom_utopia_balance": (doom - utopia) / total if total else None}


def on_calendar(rows: list[dict]) -> list[dict]:
    """Rows on a true calendar: a missing day becomes a row with only its date, so a chart leaves a
    gap there instead of drawing through it."""
    if not rows:
        return []
    have = {r["date"]: r for r in rows}
    first, last = date.fromisoformat(rows[0]["date"]), date.fromisoformat(rows[-1]["date"])
    days = [(first + timedelta(days=n)).isoformat() for n in range((last - first).days + 1)]
    return [have.get(d, {"date": d}) for d in days]


# ---------------------------------------------------------------- what changed
Side = tuple[list[tuple[int, int]], float]     # daily (hits, posts), and what heavy posters add to the error


def share_change(name: str, now: Side, before: Side) -> dict:
    """A "What changed" line, saying whether the move clears its margin."""
    def value(rows):
        n = sum(r[1] for r in rows)
        return sum(r[0] for r in rows) / n if n else None
    row = change_row(name, value(now[0]), value(before[0]))
    d = stats.difference(stats.share(*now), stats.share(*before))
    if row["change"] and d:
        row["margin"] = f"± {d.margin() * 100:.1f}"
        row["clear"] = abs(d.value) > d.margin()
    return row


def change_row(name: str, now: float | None, before: float | None, *, kind: str = "share") -> dict:
    """One line of the "What changed" table. Shares change in percentage points; volumes in %."""
    if now is None:
        return {"name": name, "now": "–", "before": "–", "change": "", "direction": ""}
    fmt = (lambda v: f"{v * 100:.1f}%") if kind == "share" else (lambda v: f"{v:,.0f}")
    row = {"name": name, "now": fmt(now), "before": fmt(before) if before is not None else "–",
           "change": "", "direction": ""}
    if before is None:
        return row
    if kind == "share":
        d = (now - before) * 100
        row["change"] = "no change" if abs(d) < 0.05 else f"{'+' if d > 0 else '−'}{abs(d):.1f} pts"
    elif before:
        d = (now - before) / before * 100
        row["change"] = "no change" if abs(d) < 0.5 else f"{'+' if d > 0 else '−'}{abs(d):.0f}%"
    else:
        return row
    row["direction"] = "" if row["change"] == "no change" else ("up" if d > 0 else "down")
    return row
