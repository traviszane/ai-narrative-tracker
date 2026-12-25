"""Test a claim against the data: "Negative posts make up more of the talk about OpenAI than Anthropic".

A claim is a measure, a subject, a direction and something to compare with: another subject, the
period just before, another measure, or a fixed share. The verdict comes from the 95% interval of
the difference (stats.py). Then the same test is repeated on slices of the data (each source
alone, one post per account per day, without the most influential day) to see if it holds.

`table()` builds the counts file the site ships (`/data/claims.json`); `site/static/claims.js`
runs the same test in the visitor's browser. Counts only: no post text is read or written.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from . import agreement, stats

SOURCES = ["bluesky", "hn", "gdelt"]
SUBJECTS = {   # id -> (name in menus, "talk about ...")
    "all": ("All ten AI topics", "AI talk across all ten topics"), "ai_general": ("AI in general", "talk about AI in general"),
    "agi": ("AGI", "talk about AGI"), "ai_startups": ("AI startups", "talk about AI startups"),
    "data_centers": ("Data centers", "talk about data centers"), "ai_jobs": ("AI and jobs", "talk about AI and jobs"),
    "openai": ("OpenAI", "talk about OpenAI"), "anthropic": ("Anthropic", "talk about Anthropic"),
    "google_gemini": ("Google / Gemini", "talk about Google and Gemini"), "meta_ai": ("Meta AI", "talk about Meta AI"),
    "xai_grok": ("xAI / Grok", "talk about xAI and Grok"),
    "bubble": ("AI bubble and hype", "talk about AI hype and a bubble"), "slop": ("AI slop", "talk about AI slop"),
}
# id -> (label field, label value, name)
MEASURES = {
    "negative": ("sentiment", "negative", "Negative posts"), "positive": ("sentiment", "positive", "Positive posts"),
    "neutral": ("sentiment", "neutral", "Neutral posts"),
    "doom": ("framing", "doom", "Doom framing"), "utopia": ("framing", "utopia", "Utopia framing"),
    "economic": ("framing", "economic", "Economic framing"), "everyday": ("framing", "everyday", "Everyday-use framing"),
    "regulation": ("framing", "regulation_ethics", "Rules-and-ethics framing"),
    "skeptic": ("stance", "skeptic", "Skeptical posts"), "booster": ("stance", "booster", "Booster posts"),
    "analysis": ("stance", "analysis", "Analysis"), "joke": ("stance", "joke", "Jokes"),
    "valuations": ("subject", "valuations", "Posts on valuations"), "capex": ("subject", "capex", "Posts on AI spending"),
    "jobs": ("subject", "jobs", "Posts on jobs"), "capabilities": ("subject", "capabilities", "Posts on what AI can do"),
    "art": ("where", "books_and_art", "Slop in books and art"), "feeds": ("where", "feeds", "Slop in social feeds"),
    "marketing": ("where", "marketing", "Slop in marketing"), "code": ("where", "code", "Slop in code"),
    "search": ("where", "search", "Slop in search"), "support": ("where", "customer_support", "Slop in customer support"),
}
COMMON = [m for m, (f, _, _) in MEASURES.items() if f in ("sentiment", "framing")]
MEASURES_FOR = {s: COMMON for s in SUBJECTS}
MEASURES_FOR["bubble"] = COMMON + [m for m, v in MEASURES.items() if v[0] in ("stance", "subject")]
MEASURES_FOR["slop"] = COMMON + [m for m, v in MEASURES.items() if v[0] == "where"]
MIN_POSTS = 100          # labeled posts needed on each side
SAMPLE_DAYS, SAMPLE_PER_DAY = 30, 12
SAMPLE_MAX_POSTS = 20    # accounts with more labeled posts than this (often ads) are counted but not linked


@dataclass(frozen=True)
class Claim:
    text: str
    measure: str
    subject: str
    more: bool            # True: "more than", False: "less than"
    against: str          # "topic:<id>", "before", "measure:<id>" or "share:<percent>"
    days: int = 30        # 0 = all time

    @property
    def slug(self) -> str:
        return "/".join([self.measure, self.subject, "more" if self.more else "less", self.against,
                         str(self.days), "any"])


# Checked on every build and shown on the home page and /claims/. The list is fixed: a claim is not
# dropped or swapped when its answer is dull or changes.
STANDING = [
    Claim("Most talk about AI is negative", "negative", "all", True, "share:50"),
    Claim("There is more doom than utopia in AI talk", "doom", "all", True, "measure:utopia"),
    Claim("Talk about AI turned more negative this week", "negative", "all", True, "before", 7),
    Claim("Data centers draw more negativity than AI in general", "negative", "data_centers", True, "topic:ai_general"),
    Claim("AI startups get more positive talk than negative", "positive", "ai_startups", True, "measure:negative"),
    Claim("Most talk about AGI is doom", "doom", "agi", True, "share:50"),
    Claim("Most talk about an AI bubble is skeptical", "skeptic", "bubble", True, "share:50"),
    Claim("Talk about AI and jobs is mostly gloomy", "negative", "ai_jobs", True, "share:50"),
]


# ------------------------------------------------------------------ the counts file
def _account(row: dict) -> str:
    """The Bluesky account (Hacker News and news links don't carry one, so each post counts)."""
    m = re.search(r"bsky\.app/profile/([^/]+)/", row.get("url") or "")
    return m.group(1) if m else row["id"]


def _posts(data: Path) -> dict[str, dict[str, list[dict]]]:
    """subject -> day -> labeled, on-topic rows (whitelisted fields only)."""
    out: dict[str, dict[str, list[dict]]] = {s: {} for s in SUBJECTS}
    for module in ("mood", "bubble", "slop"):
        folder = data / "labels" / module
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            for r in json.loads(path.read_text()):
                if r.get("off_topic") is not False or not r.get("labels"):
                    continue
                row = {"id": r["id"], "source": r["source"], "url": r.get("url") or "", "labels": r["labels"],
                       "account": _account(r)}
                for s in (["all", *r.get("topics", [])] if module == "mood" else [module]):
                    if s in out:
                        out[s].setdefault(path.stem, []).append(row)
    return out


def _count(rows: list[dict], measures: list[str]) -> list[int]:
    got = [len(rows)]
    for m in measures:
        fld, lab, _ = MEASURES[m]
        got.append(sum(1 for r in rows if r["labels"].get(fld) == lab))
    return got


def table(data: Path) -> tuple[dict, dict[str, list]]:
    """(the counts file, subject -> recent sample of post links with their labels)."""
    posts = _posts(data)
    days = sorted({d for s in posts.values() for d in s})
    subjects, samples = {}, {}
    for s, by_day in posts.items():
        ms = MEASURES_FOR[s]
        counts = {src: [] for src in SOURCES}
        once = {src: [] for src in SOURCES}
        sample = []
        total = Counter(r["account"] for rows in by_day.values() for r in rows)
        for k, d in enumerate(days):
            rows = sorted(by_day.get(d, []), key=lambda r: r["id"])
            seen, uniq = set(), []
            for r in rows:
                if r["account"] not in seen:
                    seen.add(r["account"])
                    uniq.append(r)
            for src in SOURCES:
                counts[src].append(_count([r for r in rows if r["source"] == src], ms))
                once[src].append(_count([r for r in uniq if r["source"] == src], ms))
            if k >= len(days) - SAMPLE_DAYS:
                linkable = [r for r in uniq if total[r["account"]] <= SAMPLE_MAX_POSTS]
                step = max(1, len(linkable) // SAMPLE_PER_DAY)     # evenly spaced by post id
                sample += [[k, r["source"], r["url"], [m for m in ms if r["labels"].get(MEASURES[m][0]) == MEASURES[m][1]]]
                           for r in linkable[::step][:SAMPLE_PER_DAY]]
        name, say = SUBJECTS[s]
        subjects[s] = {"name": name, "say": say, "measures": ms, "counts": counts, "once": once}
        samples[s] = sample
    audit = agreement.summary(data)
    fields = {f: {"agree": round(v["agree"], 3), "n": v["n"]} for f, v in audit.get("fields", {}).items()}
    return ({"updated": days[-1] if days else None, "days": days, "sources": SOURCES, "min_posts": MIN_POSTS,
             "audit": {"rater": audit.get("rater"), "fields": fields},
             "measures": {m: {"name": v[2], "field": v[0], "shift": round(agreement.shift(audit, v[0], v[1]), 3)}
                          for m, v in MEASURES.items()},
             "subjects": subjects}, samples)


# ------------------------------------------------------------------ the test
def window(tab: dict, days: int, back: int = 0) -> tuple[str, str]:
    """First and last day (inclusive) of the last `days` calendar days, `back` periods ago."""
    if not days:
        return tab["days"][0], tab["days"][-1]
    end = date.fromisoformat(tab["days"][-1]) - timedelta(days=days * back)
    return (end - timedelta(days=days - 1)).isoformat(), end.isoformat()


def rows(tab: dict, subject: str, measures: list[str], span: tuple[str, str], *, sources=None,
         once: bool = False, skip: str | None = None) -> list[tuple]:
    """Per day: (hits for each measure..., labeled posts)."""
    s = tab["subjects"][subject]
    cols = [s["measures"].index(m) + 1 for m in measures]
    grid = s["once" if once else "counts"]
    out = []
    for k, d in enumerate(tab["days"]):
        if span[0] <= d <= span[1] and d != skip:
            cells = [grid[src][k] for src in (sources or SOURCES)]
            out.append((*[sum(c[i] for c in cells) for i in cols], sum(c[0] for c in cells)))
    return out


def compare(tab: dict, c: Claim, **cut) -> dict | None:
    """The two sides and their difference for one slice of the data; None without enough posts."""
    now = window(tab, c.days)
    kind, _, arg = c.against.partition(":")
    a = stats.share(rows(tab, c.subject, [c.measure], now, **cut))
    if kind == "topic":
        b = stats.share(rows(tab, arg, [c.measure], now, **cut))
        d = stats.difference(a, b)
    elif kind == "before":
        b = stats.share(rows(tab, c.subject, [c.measure], window(tab, c.days, 1), **cut)) if c.days else None
        d = stats.difference(a, b)
    elif kind == "measure":
        b = stats.share(rows(tab, c.subject, [arg], now, **cut))
        d = stats.paired(rows(tab, c.subject, [c.measure, arg], now, **cut))
    else:
        b = stats.Estimate(float(arg) / 100, 0.0, 1, MIN_POSTS)
        d = a and stats.Estimate(a.value - b.value, a.se, a.df, a.n, a.days)
    if not a or not b or not d or min(a.n, b.n) < MIN_POSTS:
        return None
    return {"a": a, "b": b, "d": d}


def verdict(d: stats.Estimate, more: bool) -> str:
    """"yes", "no" (the data points the other way) or "unclear" (the interval includes no difference)."""
    if abs(d.value) <= d.margin():
        return "unclear"
    return "yes" if (d.value > 0) == more else "no"


VERDICTS = {"yes": "Yes", "no": "No", "unclear": "Too close to call", "none": "Not enough posts",
            "unsettled": "Unsettled"}


def shown(result: dict) -> str:
    """The verdict to print: a yes or no that hangs on the labeler is "unsettled"."""
    return "unsettled" if result["labels_matter"] else result["verdict"]


def sentence(tab: dict, c: Claim, r: dict) -> str:
    """The answer in one or two sentences. claims.js has the same wording (tested)."""
    kind, _, arg = c.against.partition(":")
    name, say = tab["measures"][c.measure]["name"], tab["subjects"][c.subject]["say"]
    pct = lambda v: f"{v * 100:.1f}%"
    one = lambda v: f"{v * 100:.1f}"
    d = r["d"]
    end = f" The gap is {one(abs(d.value))} points, give or take {one(d.margin())}."
    start = f"{name} made up {pct(r['a'].value)} of {say}"
    if kind == "topic":
        return f"{start} and {pct(r['b'].value)} of {tab['subjects'][arg]['say']}.{end}"
    if kind == "before":
        return f"{start}, against {pct(r['b'].value)} in the period before.{end}"
    if kind == "measure":
        return f"{start}, against {pct(r['b'].value)} for {tab['measures'][arg]['name'].lower()}.{end}"
    return (f"{start}, give or take {one(r['a'].margin())} points. The claim needs "
            f"{'more' if c.more else 'less'} than {arg}%.")


def standing(tab: dict) -> list[dict]:
    """The standing claims with tonight's answers, for the pages that show them without a script."""
    out = []
    for c in STANDING:
        r = test(tab, c)
        v = shown(r)
        out.append({"text": c.text, "slug": c.slug, "verdict": v, "name": VERDICTS[v],
                    "sentence": sentence(tab, c, r) if r["verdict"] != "none" else
                    f"This needs {tab['min_posts']} labeled posts on each side."})
    return out


def problem(tab: dict, c: Claim) -> str | None:
    """Why a claim can't be tested, or None."""
    kind, _, arg = c.against.partition(":")
    has = lambda s, m: s in tab["subjects"] and m in tab["subjects"][s]["measures"]
    if not tab["days"]:
        return "no data yet"
    if not has(c.subject, c.measure):
        return f"no measure {c.measure!r} for subject {c.subject!r}"
    if c.days not in (0, 7, 30):
        return "days must be 7, 30 or 0 (all)"
    ok = {"topic": arg != c.subject and has(arg, c.measure), "before": c.days > 0,
          "measure": arg != c.measure and has(c.subject, arg) and MEASURES[arg][0] == MEASURES[c.measure][0],
          "share": arg.isdigit() and 0 < int(arg) < 100}.get(kind, False)
    return None if ok else f"can't compare with {c.against!r}"


def labels_matter(tab: dict, c: Claim, d: stats.Estimate) -> bool:
    """True when the second reader's labels would put a level on the other side of the line. A
    consistent lean in the labels cancels out between topics or weeks, but not against a fixed
    share or another measure."""
    kind, _, arg = c.against.partition(":")
    if kind not in ("share", "measure"):
        return False
    lean = tab["measures"][c.measure]["shift"] - (tab["measures"][arg]["shift"] if kind == "measure" else 0)
    return (d.value - lean) * d.value <= 0


def test(tab: dict, c: Claim) -> dict:
    main = compare(tab, c) if tab["days"] else None
    if not main:
        return {"verdict": "none", "checks": [], "flips": [], "labels_matter": False}
    out = {"verdict": verdict(main["d"], c.more), "a": main["a"], "b": main["b"], "d": main["d"], "checks": []}
    cuts = [("Bluesky only", {"sources": ["bluesky"]}), ("Hacker News only", {"sources": ["hn"]}),
            ("One post per account per day", {"once": True})]
    for name, cut in cuts:
        r = compare(tab, c, **cut)
        out["checks"].append({"name": name, "d": r and r["d"], "verdict": verdict(r["d"], c.more) if r else "none"})
    # Without the single day whose removal moves the result most toward the other answer.
    lo, hi = window(tab, c.days)
    sign = 1 if main["d"].value > 0 else -1
    drops = [r["d"] for day in tab["days"] if lo <= day <= hi and (r := compare(tab, c, skip=day))]
    if drops:
        worst = min(drops, key=lambda d: sign * d.value)
        out["checks"].append({"name": "Without its most influential day", "d": worst, "verdict": verdict(worst, c.more)})
    # A check that points the other way, beyond its own margin, qualifies the answer.
    opposite = {"yes": "no", "no": "yes"}.get(out["verdict"])
    out["labels_matter"] = labels_matter(tab, c, main["d"]) and out["verdict"] in ("yes", "no")
    out["flips"] = [k["name"] for k in out["checks"] if opposite and k["verdict"] == opposite]
    return out
