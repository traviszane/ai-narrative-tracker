"""Read the engine's data files and turn them into findings: sentences with their numbers.

"This week" is the last 7 days that have data. Wording stays honest about short history: a
"3-month high" is only claimed with at least 12 earlier weeks of data.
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


def weekly_doom_history(series: dict) -> list[float]:
    """Doom share for each complete 7-day block before the latest week, oldest first."""
    rows = series.get("days", []) if series else []
    if not rows:
        return []
    end = date.fromisoformat(rows[-1]["date"])
    out = []
    for k in range(1, 53):
        lo, hi = end - timedelta(days=7 * k + 6), end - timedelta(days=7 * k)
        block = [r for r in rows if lo.isoformat() <= r["date"] <= hi.isoformat()]
        if len(block) < 4:
            break
        tot = sum(r.get("total_items") or 0 for r in block)
        if tot:
            out.append(sum(r["counts"]["framing"]["doom"] for r in block) / tot)
    return list(reversed(out))


def mood_headline(series: dict) -> Finding | None:
    wk = mood_week(series)
    if not wk or not wk["total"]:
        return None
    doom, utopia = wk["doom"], wk["utopia"]
    hist = weekly_doom_history(series)
    when = span(wk["days"])
    kicker = f"AI Mood Index · {when}"
    detail = (f"Share of {wk['total']:,} sampled AI posts and headlines framed as doom vs. utopia, "
              f"Hacker News, Bluesky and news.")
    if len(hist) >= 12 and doom > max(hist[-12:]):
        return Finding(f"Doom talk about AI hit a 3-month high this week: {doom:.0%} of AI talk",
                       f"{doom:.0%}", kicker, detail)
    if len(hist) >= 4 and doom > max(hist):
        return Finding(f"Doom talk about AI reached its highest share in {len(hist) + 1} weeks: {doom:.0%}",
                       f"{doom:.0%}", kicker, detail)
    if hist:
        prev = hist[-1]
        verb = "rose" if doom > prev else ("fell" if doom < prev else "held")
        return Finding(f"Doom talk about AI {verb} to {doom:.1%} of AI talk this week, "
                       f"from {prev:.1%} the week before", f"{doom:.1%}", kicker, detail)
    ratio = doom / utopia if utopia else None
    if ratio and ratio >= 1.15:
        sentence = (f"Doom talk outweighed utopian talk about AI this week: "
                    f"{doom:.1%} of posts vs. {utopia:.1%}")
    elif ratio and ratio <= 0.87:
        sentence = (f"Utopian talk outweighed doom talk about AI this week: "
                    f"{utopia:.1%} of posts vs. {doom:.1%}")
    else:
        sentence = f"Doom and utopian talk about AI ran close this week: {doom:.1%} vs. {utopia:.1%}"
    return Finding(sentence, f"{doom:.1%}", kicker, detail)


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
        s = f"Skeptics outnumbered boosters {sk / bo:.0f} to 1 in AI bubble talk {phrase}"
    elif sk and bo / sk >= 2:
        s = f"Boosters outnumbered skeptics {bo / sk:.0f} to 1 in AI bubble talk {phrase}"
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
    return Finding(f"{WHERE_NAMES[top]} drew the most AI slop complaints {phrase}: {share:.0%}",
                   f"{share:.0%}", f"Slop Index · {span(wk['days'])}", extra={"top": top})


def home_headline(mood: dict, bubble: dict, slop: dict) -> Finding:
    for f in (mood_headline(mood), bubble_finding(bubble), slop_finding(slop)):
        if f:
            return f
    return Finding("Eyes on AI is collecting its first week of data", "", "Starting up")
