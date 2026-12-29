"""Test a claim against the data: "Negative posts make up more of the talk about OpenAI than Anthropic".

A claim is a measure, a subject, a direction and something to compare with: another subject, the
period just before, another measure, or a fixed share. The verdict comes from the 95% interval of
the difference (stats.py). Then the same test is repeated on slices of the data (each source
alone, one post per account per day, without the most influential day) and, where it matters, with the
labels a second reader would have given (agreement.py), to see if it holds.

Days a main source failed, or where most posts went unlabeled, are left out (`aggregate.left_out`).
A label added later (mood and framing for bubble and slop posts, from Nov 28) counts only on days
that have it.

`table()` builds the counts file the site ships (`/data/claims.json`); `site/static/claims.js`
runs the same test in the visitor's browser. Counts only: no post text is read or written.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from . import agreement, stats
from .aggregate import left_out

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


def posts(data: Path) -> dict[str, dict[str, list[dict]]]:
    """subject -> day -> labeled, on-topic rows (whitelisted fields only), without incomplete days."""
    out: dict[str, dict[str, list[dict]]] = {s: {} for s in SUBJECTS}
    for module in ("mood", "bubble", "slop"):
        folder = data / "labels" / module
        skip = left_out(data, module)
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            if path.stem in skip:
                continue
            for r in json.loads(path.read_text()):
                if r.get("off_topic") is not False or not r.get("labels"):
                    continue
                row = {"id": r["id"], "source": r["source"], "url": r.get("url") or "", "labels": r["labels"],
                       "account": _account(r)}
                for s in (["all", *r.get("topics", [])] if module == "mood" else [module]):
                    if s in out:
                        out[s].setdefault(path.stem, []).append(row)
    return out


def _count(rows: list[dict], measures: list[str]) -> list[int | None]:
    """[labeled posts, posts per measure...]; None where the day's posts don't carry that label at all."""
    got: list[int | None] = [len(rows)]
    for m in measures:
        fld, lab, _ = MEASURES[m]
        labels = [r["labels"].get(fld) for r in rows]
        got.append(None if rows and not any(labels) else labels.count(lab))
    return got


def _once(rows: list[dict]) -> list[dict]:
    """The first post of each account (by post id)."""
    seen: set[str] = set()
    return [r for r in sorted(rows, key=lambda r: r["id"]) if not (r["account"] in seen or seen.add(r["account"]))]


# ------------------------------------------------------------------ accounts that post a lot
WINDOWS = {"7": (7, 0), "7-before": (7, 1), "30": (30, 0), "30-before": (30, 1), "0": (0, 0)}
CUTS = ["any", "any-once", "bluesky", "bluesky-once"]      # Hacker News posts carry no account in our data


def pairs(measures: list[str]) -> list[tuple[str, str]]:
    """Measures that can be compared within the same posts, in the order the file stores them."""
    return [(a, b) for i, a in enumerate(measures) for b in measures[i + 1:] if MEASURES[a][0] == MEASURES[b][0]]


class _Voices:
    """Who posted what on which day, for stats.account_se() over many labels and periods at once.

    For one share v, account_se needs, over accounts, the products of (hits - v * posts) on different
    days. Multiplied out, that is three sums per label (and one more per pair of labels), collected in
    one pass. tests/test_claims.py checks it against the plain formula."""

    def __init__(self, by_day: dict[str, list[dict]]):
        cells: dict[str, dict[str, Counter]] = {}
        self.total: dict[str, Counter] = {}
        for day, rows in by_day.items():
            total = self.total.setdefault(day, Counter())
            for r in rows:
                keys = [k for fld, lab in r["labels"].items() for k in (fld, (fld, lab))]
                cells.setdefault(r["account"], {}).setdefault(day, Counter()).update(keys)
                total.update(keys)
        self.often = [days for days in cells.values() if len(days) > 1]      # the rest add nothing

    def lean(self, wanted: list[tuple[str, str, str | None]], span: tuple[str, str] = ("", "~")) -> list[float]:
        """The account part of the standard error of each (field, label, label to subtract or None)."""
        lo, hi = span
        total: Counter = Counter()
        for d, c in self.total.items():
            if lo <= d <= hi:
                total.update(c)
        across: Counter = Counter()       # (key, key) -> sum over accounts of the products on different days
        for by in self.often:
            days = [c for d, c in by.items() if lo <= d <= hi]
            if len(days) < 2:
                continue
            every = Counter()
            for c in days:
                every.update(c)
            fields: dict[str, list] = {}
            for k in every:
                fields.setdefault(k if isinstance(k, str) else k[0], []).append(k)
            for keys in fields.values():
                for x, a in enumerate(keys):
                    for b in keys[x:]:
                        v = every[a] * every[b] - sum(c[a] * c[b] for c in days if a in c and b in c)
                        across[a, b] += v
                        if a != b:
                            across[b, a] += v
        out = []
        for fld, lab, minus in wanted:
            n, a, b = total[fld], (fld, lab), (fld, minus)
            if not n:
                out.append(0.0)
                continue
            v = (total[a] - (total[b] if minus else 0)) / n
            shared = across[a, a] - 2 * v * across[a, fld] + v * v * across[fld, fld]
            if minus:
                shared += across[b, b] - 2 * across[a, b] + 2 * v * across[b, fld]
            out.append(shared ** 0.5 / n if shared > 0 else 0.0)
        return out


class Accounts:
    """What heavy posters add to the error of any label's share (stats.account_se), for any subject,
    span of days and source. Each combination is worked out once, for all of its labels."""

    def __init__(self, by_subject: dict[str, dict[str, list[dict]]]):
        self.posts = by_subject
        self._read: dict[tuple, _Voices] = {}
        self._known: dict[tuple, dict[tuple[str, str], float]] = {}

    def _voices(self, subject: str, source: str | None = None) -> _Voices:
        if (subject, source) not in self._read:
            self._read[subject, source] = _Voices(_only(self.posts.get(subject, {}), source))
        return self._read[subject, source]

    def gap(self, subject: str, fld: str, label: str, minus: str, span: tuple[str, str]) -> float:
        """The same for one label's share minus another's."""
        return self._voices(subject).lean([(fld, label, minus)], span)[0]

    def se(self, subject: str, fld: str, label: str, span: tuple[str, str], source: str | None = None) -> float:
        if (subject, source, span) not in self._known:
            voices = self._voices(subject, source)
            labels = sorted({k for c in voices.total.values() for k in c if isinstance(k, tuple)})
            self._known[subject, source, span] = dict(zip(labels, voices.lean([(*k, None) for k in labels], span)))
        return self._known[subject, source, span].get((fld, label), 0.0)


def _only(by_day: dict[str, list[dict]], source: str | None) -> dict[str, list[dict]]:
    return by_day if source is None else {d: [r for r in rows if r["source"] == source] for d, rows in by_day.items()}


def _accounts(tab: dict, by_day: dict[str, list[dict]], measures: list[str]) -> dict:
    """{"share": {window: [per cut: [per measure]]}, "gap": {window: [per cut: [per pair]]}}, in standard errors."""
    slices = []
    for cut in CUTS:
        source, _, once = cut.partition("-")
        mine = _only(by_day, None if source == "any" else source)
        slices.append(_Voices({d: _once(rows) for d, rows in mine.items()} if once else mine))
    shares = [(*MEASURES[m][:2], None) for m in measures]
    gaps = [(*MEASURES[a][:2], MEASURES[b][1]) for a, b in pairs(measures)]
    out: dict = {"share": {}, "gap": {}}
    for key, (days, back) in WINDOWS.items():
        got = [[round(x, 5) for x in v.lean(shares + ([] if back else gaps), window(tab, days, back))] for v in slices]
        out["share"][key] = [g[:len(shares)] for g in got]
        if not back:
            out["gap"][key] = [g[len(shares):] for g in got]
    return out


def accounts_se(tab: dict, subject: str, measures: list[str], days: int, back: int = 0, *, sources=None,
                once: bool = False, skip: str | None = None) -> float:
    """What heavy posters add to the error of one share, or of the gap between two measures. A slice
    without one day uses the whole period's value."""
    if sources and sources != ["bluesky"]:
        return 0.0
    s = tab["subjects"][subject]
    cut = CUTS.index(("bluesky" if sources else "any") + ("-once" if once else ""))
    key = f"{days}-before" if back else str(days)
    if len(measures) == 1:
        return s["accounts"]["share"][key][cut][s["measures"].index(measures[0])]
    a, b = sorted(measures, key=s["measures"].index)
    return s["accounts"]["gap"][key][cut][pairs(s["measures"]).index((a, b))]


def table(data: Path, by_subject: dict | None = None) -> tuple[dict, dict[str, list]]:
    """(the counts file, subject -> recent sample of post links with their labels)."""
    by_subject = by_subject or posts(data)
    days = sorted({d for s in by_subject.values() for d in s})
    calendar = {"days": days}
    subjects, samples = {}, {}
    for s, by_day in by_subject.items():
        ms = MEASURES_FOR[s]
        counts = {src: [] for src in SOURCES}
        once = {src: [] for src in SOURCES}
        sample = []
        total = Counter(r["account"] for rows in by_day.values() for r in rows)
        for k, d in enumerate(days):
            rows = by_day.get(d, [])
            uniq = _once(rows)
            for src in SOURCES:
                counts[src].append(_count([r for r in rows if r["source"] == src], ms))
                once[src].append(_count([r for r in uniq if r["source"] == src], ms))
            if k >= len(days) - SAMPLE_DAYS:
                linkable = [r for r in uniq if total[r["account"]] <= SAMPLE_MAX_POSTS]
                step = max(1, len(linkable) // SAMPLE_PER_DAY)     # evenly spaced by post id
                sample += [[k, r["source"], r["url"], [m for m in ms if r["labels"].get(MEASURES[m][0]) == MEASURES[m][1]]]
                           for r in linkable[::step][:SAMPLE_PER_DAY]]
        name, say = SUBJECTS[s]
        subjects[s] = {"name": name, "say": say, "measures": ms, "counts": counts, "once": once,
                       "accounts": _accounts(calendar, by_day, ms) if days else {}}
        samples[s] = sample
    audit = agreement.summary(data)
    second = {m: {f: {"agree": round(v["agree"], 3), "n": v["n"], "all": v["all"], "table": v["table"]} for f, v in fields.items()}
              for m, fields in audit.get("modules", {}).items()}
    return ({"updated": days[-1] if days else None, "days": days, "sources": SOURCES, "min_posts": MIN_POSTS,
             "audit": {"rater": audit.get("rater"), "modules": second},
             "measures": {m: {"name": v[2], "field": v[0], "label": v[1]} for m, v in MEASURES.items()},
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
            if any(c[i] is None for c in cells for i in cols):     # labeled before this label existed
                continue
            out.append((*[sum(c[i] for c in cells) for i in cols], sum(c[0] for c in cells)))
    return out


def compare(tab: dict, c: Claim, **cut) -> dict | None:
    """The two sides and their difference for one slice of the data; None without enough posts."""
    kind, _, arg = c.against.partition(":")

    def side(subject: str, measure: str, back: int = 0) -> stats.Estimate | None:
        return stats.share(rows(tab, subject, [measure], window(tab, c.days, back), **cut),
                           accounts_se(tab, subject, [measure], c.days, back, **cut))
    a = side(c.subject, c.measure)
    if kind == "topic":
        b = side(arg, c.measure)
        d = stats.difference(a, b)
    elif kind == "before":
        b = side(c.subject, c.measure, 1) if c.days else None
        d = stats.difference(a, b)
    elif kind == "measure":
        b = side(c.subject, arg)
        d = stats.paired(rows(tab, c.subject, [c.measure, arg], window(tab, c.days), **cut),
                         accounts_se(tab, c.subject, [c.measure, arg], c.days, **cut))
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


def module_of(subject: str) -> str:
    return subject if subject in ("bubble", "slop") else "mood"


def reread(tab: dict, c: Claim, d: stats.Estimate) -> stats.Estimate | None:
    """The same gap if the second reader had labeled every post, with the added error of knowing that
    from a sample only. A lean in the labels moves a level (against a fixed share, or against another
    label). Between two topics or two weeks labeled the same way it cancels out, so there it is None."""
    kind, _, arg = c.against.partition(":")
    shifts = []
    if kind in ("share", "measure"):
        shifts = [(1, c.subject, c.measure, arg if kind == "measure" else None)]
    elif kind == "topic" and module_of(arg) != module_of(c.subject):
        shifts = [(1, c.subject, c.measure, None), (-1, arg, c.measure, None)]
    value, square = d.value, d.se ** 2
    for sign, subject, measure, minus in shifts:
        fld, label, _ = MEASURES[measure]
        read = tab["audit"]["modules"].get(module_of(subject), {}).get(fld)
        if not read:
            return None
        shift, se = agreement.lean(read["table"], label, minus and MEASURES[minus][1])
        value, square = value - sign * shift, square + se ** 2
    return stats.Estimate(value, math.sqrt(square), d.df, d.n, d.days) if shifts else None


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


def doubt(c: Claim, r: dict) -> str:
    """Why an answer is unsettled. claims.js has the same wording (tested)."""
    kind, _, arg = c.against.partition(":")
    e = r["reread"]
    value, sign = (e.value + float(arg) / 100, 1) if kind == "share" else (e.value, 1 if r["d"].value > 0 else -1)
    what = f"the share would be {value * 100:.1f}%" if kind == "share" else f"the gap would be {sign * value * 100:.1f} points"
    return f"It depends on the labeler, though: by a second reader's labels {what}, give or take {e.margin() * 100:.1f}."


def standing(tab: dict) -> list[dict]:
    """The standing claims with tonight's answers, for the pages that show them without a script."""
    out = []
    for c in STANDING:
        r = test(tab, c)
        v = shown(r)
        out.append({"text": c.text, "slug": c.slug, "verdict": v, "name": VERDICTS[v],
                    "sentence": f"This needs {tab['min_posts']} labeled posts on each side." if v == "none" else
                    sentence(tab, c, r) + (f" {doubt(c, r)}" if v == "unsettled" else "")})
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


def test(tab: dict, c: Claim) -> dict:
    main = compare(tab, c) if tab["days"] else None
    if not main:
        return {"verdict": "none", "checks": [], "flips": [], "labels_matter": False, "reread": None}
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
    out["flips"] = [k["name"] for k in out["checks"] if opposite and k["verdict"] == opposite]
    # An answer the second reader's labels would not give is not settled.
    out["reread"] = reread(tab, c, main["d"])
    if out["reread"]:
        out["checks"].append({"name": "As a second reader would label it", "d": out["reread"],
                              "verdict": verdict(out["reread"], c.more)})
    out["labels_matter"] = bool(out["reread"] and opposite and verdict(out["reread"], c.more) != out["verdict"])
    return out
