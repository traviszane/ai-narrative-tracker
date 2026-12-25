"""Read the engine's data files and turn them into findings: sentences with their numbers.

"This week" is the last 7 days that have data.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

FRAMINGS = ["doom", "utopia", "economic", "everyday", "regulation_ethics"]
FRAMING_NAMES = {"doom": "Doom", "utopia": "Utopia", "economic": "Economic", "everyday": "Everyday",
                 "regulation_ethics": "Regulation & ethics"}
SENTIMENTS = ["negative", "neutral", "positive"]
STANCES = ["skeptic", "booster", "analysis", "joke"]
SUBJECTS = ["valuations", "capex", "jobs", "capabilities", "other"]
WHERE_NAMES = {"search": "Search", "feeds": "Feeds", "marketing": "Marketing",
               "books_and_art": "Books & art", "code": "Code", "customer_support": "Customer support",
               "other": "Other"}


def load(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def short(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.strftime('%b')} {d.day}"


def span(days: list[str]) -> str:
    if not days:
        return ""
    a, b = date.fromisoformat(days[0]), date.fromisoformat(days[-1])
    if a.month == b.month:
        return f"{a.strftime('%b')} {a.day}–{b.day}"
    return f"{short(days[0])} – {short(days[-1])}"


def last_week(rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    end = date.fromisoformat(rows[-1]["date"])
    start = (end - timedelta(days=6)).isoformat()
    return [r for r in rows if r["date"] >= start]


@dataclass
class Finding:
    sentence: str
    number: str = ""
    kicker: str = ""
    detail: str = ""
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------- mood

def mood_week(series: dict) -> dict | None:
    return mood_summary(last_week(series.get("days", []) if series else []))


def mood_summary(week: list[dict]) -> dict | None:
    """Totals for any run of days (a week, 30 days, a year)."""
    if not week:
        return None
    total = sum(r.get("total_items") or 0 for r in week)
    framing = {f: sum(r["counts"]["framing"][f] for r in week) for f in FRAMINGS}
    sentiment = {s: sum(r["counts"]["sentiment"][s] for r in week) for s in SENTIMENTS}
    return {"rows": week, "days": [r["date"] for r in week], "total": total, "framing": framing,
            "sentiment": sentiment,
            "doom": framing["doom"] / total if total else None,
            "utopia": framing["utopia"] / total if total else None}


def top_framing(wk: dict) -> tuple[str, float]:
    name = max(wk["framing"], key=wk["framing"].get)
    return name, wk["framing"][name] / wk["total"] if wk["total"] else 0.0


def doom_days(series: dict) -> tuple[int, int]:
    return doom_days_in(last_week(series.get("days", []) if series else []))


def doom_days_in(week: list[dict]) -> tuple[int, int]:
    vals = [r.get("doom_utopia_balance") for r in week if r.get("doom_utopia_balance") is not None]
    return sum(1 for v in vals if v > 0), len(vals)


# ---------------------------------------------------------------- bubble / slop

def bubble_week(series: dict) -> dict | None:
    return bubble_summary(last_week(series.get("days", []) if series else []))


def bubble_summary(week: list[dict]) -> dict | None:
    if not week:
        return None
    labeled = sum(r.get("classified") or 0 for r in week)
    stance = {s: sum((r.get("labels") or {}).get("stance", {}).get(s, 0) for r in week) for s in STANCES}
    subject = {s: sum((r.get("labels") or {}).get("subject", {}).get(s, 0) for r in week) for s in SUBJECTS}
    posts = sum((r.get("on_topic") if r.get("on_topic") is not None else r.get("collected") or 0) for r in week)
    return {"rows": week, "days": [r["date"] for r in week], "labeled": labeled, "stance": stance,
            "subject": subject, "posts": posts}


def bubble_finding(series: dict) -> Finding | None:
    return bubble_sentence(bubble_week(series), "this week")


def bubble_sentence(wk: dict | None, phrase: str) -> Finding | None:
    """The Bubble Meter's headline for a period; `phrase` is e.g. "this week", "in the past 30 days"."""
    if not wk or not wk["labeled"]:
        return None
    sk, bo = wk["stance"]["skeptic"], wk["stance"]["booster"]
    n = wk["labeled"]
    if bo and sk / bo >= 2:
        s = f"Skeptical posts outnumbered boosters {sk / bo:.0f} to 1 in AI bubble talk {phrase}"
    elif sk and bo / sk >= 2:
        s = f"Booster posts outnumbered skeptics {bo / sk:.0f} to 1 in AI bubble talk {phrase}"
    else:
        s = f"Skeptics made up {sk / n:.0%} of AI bubble talk {phrase}, boosters {bo / n:.0%}"
    return Finding(s, f"{sk / n:.0%}", f"Bubble Meter · {span(wk['days'])}")


def slop_week(series: dict) -> dict | None:
    return slop_summary(last_week(series.get("days", []) if series else []))


def slop_summary(week: list[dict]) -> dict | None:
    if not week:
        return None
    where = {k: sum((r.get("labels") or {}).get("where", {}).get(k, 0) for r in week) for k in WHERE_NAMES}
    labeled = sum(where.values())
    posts = sum((r.get("on_topic") if r.get("on_topic") is not None else r.get("collected") or 0) for r in week)
    return {"rows": week, "days": [r["date"] for r in week], "where": where, "labeled": labeled, "posts": posts}


def slop_finding(series: dict) -> Finding | None:
    return slop_sentence(slop_week(series), "this week")


def slop_sentence(wk: dict | None, phrase: str) -> Finding | None:
    if not wk or not wk["labeled"]:
        return None
    named = {k: v for k, v in wk["where"].items() if k != "other"}
    top = max(named, key=named.get)
    share = named[top] / wk["labeled"]
    return Finding(f"{WHERE_NAMES[top]} came up most in posts about AI slop {phrase}: {share:.0%}",
                   f"{share:.0%}", f"Slop Index · {span(wk['days'])}", extra={"top": top})
