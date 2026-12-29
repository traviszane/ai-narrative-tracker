"""Read the engine's data files and turn them into findings: sentences with their numbers."""

from __future__ import annotations

import json
from datetime import date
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
# The same labels inside a sentence
WHERE_WORDS = {k: v.lower().replace("&", "and") for k, v in WHERE_NAMES.items()} | {"feeds": "social feeds"}
SUBJECT_WORDS = {"valuations": "valuations", "capex": "AI spending", "jobs": "jobs", "capabilities": "AI's abilities", "other": "other"}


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


def to_one(ratio: float) -> str:
    """2.41 -> "2.4 to 1", 4.67 -> "about 5 to 1"."""
    return f"{ratio:.1f} to 1" if ratio < 3 else f"about {ratio:.0f} to 1"


def ahead(a: str, b: str, x: int, y: int, clear: bool) -> str:
    """The short answer to "which is larger?": "Skeptics, by about 5 to 1". Not `clear`: the gap is within its margin."""
    (who, hi), (_, lo) = sorted([(a, x), (b, y)], key=lambda t: -t[1])
    return "About even" if not clear else f"{who}, by {to_one(hi / lo)}" if lo else who


def outnumber(a: str, b: str, x: int, y: int, total: int, phrase: str, what: str = "posts") -> str:
    """"Negative posts outnumbered positive ones 2.6 to 1 this week", or both shares when they run close."""
    if x < y:
        a, b, x, y = b, a, y, x
    if y and x / y >= 1.5:
        return f"{a.capitalize()} {what} outnumbered {b} ones {to_one(x / y)} {phrase}"
    return f"{a.capitalize()} and {b} {what} ran close {phrase}: {x / total:.0%} vs. {y / total:.0%}"


# ---------------------------------------------------------------- mood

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


def doom_days_in(week: list[dict]) -> tuple[int, int]:
    vals = [r.get("doom_utopia_balance") for r in week if r.get("doom_utopia_balance") is not None]
    return sum(1 for v in vals if v > 0), len(vals)


# ---------------------------------------------------------------- bubble / slop

def bubble_summary(week: list[dict]) -> dict | None:
    if not week:
        return None
    labeled = sum(r.get("classified") or 0 for r in week)
    stance = {s: sum((r.get("labels") or {}).get("stance", {}).get(s, 0) for r in week) for s in STANCES}
    subject = {s: sum((r.get("labels") or {}).get("subject", {}).get(s, 0) for r in week) for s in SUBJECTS}
    posts = sum((r.get("on_topic") if r.get("on_topic") is not None else r.get("collected") or 0) for r in week)
    return {"rows": week, "days": [r["date"] for r in week], "labeled": labeled, "stance": stance,
            "subject": subject, "posts": posts}


def bubble_sentence(wk: dict | None, phrase: str) -> str | None:
    """The Bubble Meter's headline for a period; `phrase` is e.g. "this week", "in the past 30 days"."""
    if not wk or not wk["labeled"]:
        return None
    sk, bo = wk["stance"]["skeptic"], wk["stance"]["booster"]
    n = wk["labeled"]
    if bo and sk / bo >= 2:
        return f"Skeptics outnumbered boosters {to_one(sk / bo)} in AI bubble talk {phrase}"
    if sk and bo / sk >= 2:
        return f"Boosters outnumbered skeptics {to_one(bo / sk)} in AI bubble talk {phrase}"
    return f"Skeptics made up {sk / n:.0%} of AI bubble talk {phrase}, boosters {bo / n:.0%}"


def slop_summary(week: list[dict]) -> dict | None:
    if not week:
        return None
    where = {k: sum((r.get("labels") or {}).get("where", {}).get(k, 0) for r in week) for k in WHERE_NAMES}
    labeled = sum(where.values())
    posts = sum((r.get("on_topic") if r.get("on_topic") is not None else r.get("collected") or 0) for r in week)
    return {"rows": week, "days": [r["date"] for r in week], "where": where, "labeled": labeled, "posts": posts}


def came_up(words: dict[str, str], counts: dict[str, int], total: int, what: str) -> tuple[str, str, str]:
    """Which named label came up most, as a sentence, and the first two labels. The first is set against the
    second only when it has twice as many posts; closer than that, both are named."""
    top, then = sorted((k for k in counts if k != "other"), key=counts.get, reverse=True)[:2]
    a, b, first = counts[top], counts[then], words[top][0].upper() + words[top][1:]
    if not b:
        return f"{first} came up most in {what}: {a / total:.0%} of posts", top, then
    if a >= 2 * b:
        return f"{first} came up {a / b:.1f} times as often as {words[then]} in {what}", top, then
    return f"{first} and {words[then]} came up most in {what}: {a / total:.0%} and {b / total:.0%} of posts", top, then
