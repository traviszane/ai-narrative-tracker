"""Build the Eyes on AI website into _site/ (static HTML, no JavaScript needed to read it).

Run: python -m tracker.web.build [--out _site]   (or: make site)

Reads only public engine outputs (data/series, data/spikes, data/launches/launches.json), the methodology,
briefings/*.md and site/. Raw post text (data/raw) is never read, and per-post label files are
used only for links, so no post text can reach a page.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import shutil
from collections import Counter
from html import unescape
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import markdown
from jinja2 import Environment, FileSystemLoader, select_autoescape

from .. import agreement, claims, relabel, stats
from ..checks import results as check_results
from ..config import load_config
from ..autobrief import LABEL_NAMES, launch_name
from ..launches import listed
from ..mood import period as mood_period
from . import charts, checks, findings, og, periods
from .charts import Series, pct
from .findings import FRAMING_NAMES, FRAMINGS, SENTIMENTS, STANCES, SUBJECT_WORDS, SUBJECTS, WHERE_NAMES, WHERE_WORDS, load, short

SITE_NAME = "Eyes on AI"
BASE_URL = "https://eyesonai.traviszane.com"
DOMAIN = "eyesonai.traviszane.com"
REPO_URL = "https://github.com/traviszane/ai-narrative-tracker"
AUTHOR = {"name": "Travis Zane", "site": "https://traviszane.com",
          "linkedin": "https://www.linkedin.com/in/traviszane/", "x": "https://x.com/travontheweb"}
NAV = [("/claims/", "Test a claim"), ("/mood/", "Mood"), ("/bubble/", "Bubble"), ("/slop/", "Slop"),
       ("/launches/", "Launches"), ("/briefing/", "Briefings"), ("/checks/", "Checks"), ("/methodology/", "Method")]
TAGLINE = "How people talk about AI, measured every day"
MODULE_NAMES = {"mood": "Mood Index", "bubble": "Bubble Meter", "slop": "Slop Index"}
# Words the claim box understands, one per kind of question. Links to the claim, so they work as examples.
EXAMPLES = ["Everyone hates AI", "Skeptics outnumber boosters", "People are scared of AGI",
            "Data centers are more hated than AI overall"]
HOME_CLAIMS = 8
COMPANIES = {"openai", "anthropic", "google_gemini", "meta_ai", "xai_grok"}
SOURCE_NAMES = {"hn": "Hacker News", "bluesky": "Bluesky", "gdelt": "News (GDELT)"}
SPIKE_FIELDS = ("module", "field", "label", "count", "estimated", "baseline_mean", "baseline_stdev", "ratio")
BRIEFING_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})(-spike)?\.md$")
BRIEFING_META = re.compile(r"^<!-- eyesonai: (\{.*\}) -->\n?", re.M)
BRIEFING_TYPES = {"auto": "Weekly briefing", "spike": "Spike note", "owner": "Briefing", "quiet": "Quiet week"}
QUIET = "Quiet week: nothing moved by more than its margin of error"


class Site:
    def __init__(self, repo: Path, data: Path, out: Path, min_labeled: int, relabeling: dict | None = None):
        self.repo, self.data, self.out, self.min_labeled = repo, data, out, min_labeled
        # module -> relabel.progress(), while a new definition is on its way
        self.relabeling = {m: state for m, state in (relabeling or {}).items() if state["days"]}
        self.site_dir = repo / "site"
        self.env = Environment(loader=FileSystemLoader(self.site_dir / "templates"),
                               autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True)
        self.env.globals.update(site_name=SITE_NAME, base_url=BASE_URL, nav=NAV, author=AUTHOR,
                                repo_url=REPO_URL, pct=pct, short=short, year=date.today().year)
        tokens = json.loads((self.site_dir / "design-tokens.json").read_text())
        # Every font is preloaded so it arrives before the first paint (no fallback-font flash).
        self.env.globals["font_preloads"] = [f"/fonts/{web_font(f)}" for f in tokens["font"].values()]
        self.mood = load(data / "series" / "mood.json", {}) or {}
        self.bubble = load(data / "series" / "bubble.json", {}) or {}
        self.slop = load(data / "series" / "slop.json", {}) or {}
        self.launches = (load(data / "launches" / "launches.json", {}) or {}).get("launches", {})
        by_subject = claims.posts(data)
        self.accounts = claims.Accounts(by_subject)
        self.claims, self.claim_posts = claims.table(data, by_subject)
        self.standing = claims.standing(self.claims) if self.claims["days"] else []
        self.audit = agreement.summary(data)
        self.relabeled = {m: r for m in MODULE_NAMES if (r := relabel.record(data, m))}
        self.checks = checks.build(check_results(data), self.audit, agreement.rewordings(data), self.relabeling, self.relabeled,
                                   {k: v[0] for k, v in claims.SUBJECTS.items()}, REPO_URL)
        self.today = datetime.now(timezone.utc).date()
        self.pages: list[str] = []

    # ---------------------------------------------------------------- output helpers
    def write(self, url_path: str, template: str, **ctx) -> None:
        ctx.setdefault("path", url_path)
        ctx.setdefault("og_image", f"{BASE_URL}/og/home.png")
        html = external_links_new_tab(safe_urls(self.env.get_template(template).render(**ctx)))
        target = self.out / url_path.strip("/") / "index.html" if url_path.endswith("/") else self.out / url_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(html)
        if url_path.endswith("/"):
            self.pages.append(url_path)

    # ---------------------------------------------------------------- pages
    def build(self) -> None:
        if self.out.exists():
            shutil.rmtree(self.out)
        (self.out / "assets").mkdir(parents=True)
        self.assets()
        self.home()
        self.claims_page()
        self.checks_page()
        self.module_pages()
        self.briefings()
        self.methodology()
        self.about()
        self.write("404.html", "404.html", title="Page not found", path="/404.html")
        self.extras()

    def home(self) -> None:
        rows = periods.on_calendar(self.mood.get("days", []))[-14:]
        og_series = [("Doom", [r.get("doom_share") for r in rows], True),
                     ("Utopia", [r.get("utopia_share") for r in rows], False)] if rows else []
        og.render(self.out / "og" / "home.png", headline=TAGLINE, kicker=SITE_NAME, series=og_series,
                  site_dir=self.site_dir)
        # Spike notes cover one odd day, so they stay off the front page's lead.
        briefing = next((b for b in self.briefing_items() if b["type"] in ("auto", "owner") and not b["corrected"]), None)
        labeled = sum(sum(c[0] for c in col) for s in ("all", "bubble", "slop")
                      for col in self.claims["subjects"][s]["counts"].values())
        days = self.claims["days"]
        # The home page has room for the clear answers; /claims/ lists every one.
        clear = [c for c in self.standing if c["clear"]][:HOME_CLAIMS]
        self.write("/", "home.html", title=None, standing=clear or self.standing, clear=len(clear), claims_checked=len(self.standing),
                   examples=EXAMPLES, briefing=briefing,
                   labeled=labeled, first=short(days[0]) if days else None, updated=short(days[-1]) if days else None,
                   cards=[self.mood_card(), self.bubble_card(), self.slop_card(), self.launch_card()],
                   checks=[c for c in self.checks if c.id in ("ratings", "names", "second-reader")], all_checks=checks.word(len(self.checks)),
                   spikes=self.recent_spikes(), scripts=["/assets/claims.js"],
                   description="Type a claim about how people talk about AI and test it against labeled posts from "
                               "Bluesky and Hacker News, with margins of error.")

    def claims_page(self) -> None:
        self.write("/claims/", "claims.html", title="Test a claim about AI talk", standing=self.standing,
                   examples=EXAMPLES, min_posts=claims.MIN_POSTS, audit=self.audit, loose="mood" in self.relabeling, scripts=["/assets/claims.js"],
                   updated=short(self.claims["days"][-1]) if self.claims["days"] else None,
                   description="Say what you think about AI talk. Get an answer from labeled posts, with a margin of "
                               "error, checks that try to break it, and links to the posts.")
        out = self.out / "data"
        (out / "posts").mkdir(parents=True, exist_ok=True)
        (out / "claims.json").write_text(json.dumps(self.claims, separators=(",", ":"), ensure_ascii=False))
        for s, rows in self.claim_posts.items():
            (out / "posts" / f"{s}.json").write_text(json.dumps(rows, separators=(",", ":")))

    def checks_page(self) -> None:
        wrong = render_markdown((self.site_dir / "content" / "corrections.md").read_text(), ["smarty"])
        self.write("/checks/", "checks.html", title="How we tried to break these numbers", checks=self.checks, corrections=wrong,
                   description="Tests of the AI model that labels the posts and of the margins of error, with every result.")

    # ---------------------------------------------------------------- shares with margins
    def points(self, rows: list[dict], module: str, fld: str, label: str, topic: str | None = None) -> list[tuple[int, int]]:
        """Daily (posts with the label, labeled posts), the input of stats.share()."""
        out = []
        for r in rows:
            if module == "mood":
                src = (r.get("topics") or {}).get(topic) or {} if topic else r
                n = (src.get("labeled") if topic else src.get("total_items")) or 0
                got = (src.get("counts") or {}).get(fld) or {}
            else:
                got = (r.get("labels") or {}).get(fld) or {}
                n = sum(got.values())
            out.append((got.get(label, 0), n))
        return out

    def side(self, rows: list[dict], module: str, fld: str, label: str, topic: str | None = None) -> periods.Side:
        """The two inputs of stats.share(): the daily points, and what heavy posters add to the error."""
        if not rows:
            return [], 0.0
        subject = topic or ("all" if module == "mood" else module)
        return (self.points(rows, module, fld, label, topic),
                self.accounts.se(subject, fld, label, (rows[0]["date"], rows[-1]["date"])))

    def share(self, rows: list[dict], module: str, fld: str, label: str, topic: str | None = None) -> stats.Estimate | None:
        return stats.share(*self.side(rows, module, fld, label, topic))

    def lean(self, module: str, fld: str, label: str) -> tuple[float, dict] | None:
        """(how far our labels sit above the second reader's, the reading), when that is more than chance."""
        read = self.audit.get("modules", {}).get(module, {}).get(fld)
        shift, se = agreement.lean(read["table"], label) if read else (0.0, 0.0)
        return (shift, read) if abs(shift) > 1.96 * se else None

    def gap(self, rows: list[dict], module: str, fld: str, label: str, minus: str) -> stats.Estimate | None:
        """One label's share less another's among the same posts, over a period."""
        if not rows:
            return None
        both = zip(self.points(rows, module, fld, label), self.points(rows, module, fld, minus))
        return stats.paired([(x, y, n) for (x, n), (y, _) in both],
                            self.accounts.gap("all" if module == "mood" else module, fld, label, minus, (rows[0]["date"], rows[-1]["date"])))

    def second(self, rows: list[dict], module: str, fld: str, label: str, minus: str | None = None) -> stats.Estimate | None:
        """A share, or the gap between two, if the second reader had labeled these days: worked out the way the
        claim tester does (claims.reread)."""
        ours = self.gap(rows, module, fld, label, minus) if minus else self.share(rows, module, fld, label)
        read = self.audit.get("modules", {}).get(module, {}).get(fld)
        if not ours or not read:
            return None
        counts = Counter()
        for r in rows:
            counts.update((r["counts"] if module == "mood" else r.get("labels") or {}).get(fld) or {})
        mix = {k: v / counts.total() for k, v in counts.items() if v}
        value, variance = agreement.reread([(1, mix, read["table"], None)], label, minus)
        return stats.Estimate(value, math.hypot(ours.se, math.sqrt(variance)), ours.df, ours.n, ours.days)

    def leads(self, rows: list[dict], module: str, fld: str, label: str, minus: str) -> dict | None:
        """Does one label lead another by both readers' labels? The same judgment as a claim's."""
        d = self.gap(rows, module, fld, label, minus)
        return d and claims.judged(d, self.second(rows, module, fld, label, minus))

    def second_line(self, rows: list[dict], module: str, fld: str, label: str, name: str, rivals: dict[str, str]) -> str | None:
        """Small print under a page's answer when the two readers differ on its main number by more than chance:
        the second reader's version of it, and of its closest rival."""
        read = self.audit.get("modules", {}).get(module, {}).get(fld)
        theirs = self.second(rows, module, fld, label)
        if not theirs or not self.lean(module, fld, label):
            return None
        others = {k: self.second(rows, module, fld, k).value for k in rivals}
        then = max(others, key=others.get)
        return (f"A second AI model read {read['all']} random posts from our archive without seeing our labels. "
                f"It would put {name} nearer {pct(theirs.value)}, with {rivals[then]} at {pct(others[then])}.")

    def topic_gap(self, rows: list[dict], topic: str) -> dict | None:
        """How far one topic's negative share is from AI talk overall, judged by both readers' labels."""
        d = stats.difference(self.share(rows, "mood", "sentiment", "negative", topic), self.share(rows, "mood", "sentiment", "negative"))
        read = self.audit.get("modules", {}).get("mood", {}).get("sentiment")
        if not d or not read:
            return d and claims.judged(d, None)
        sides = []
        for sign, own, counts in ((1, self.audit["topics"].get(topic, {}).get("sentiment"),
                                   [r["topics"][topic]["counts"]["sentiment"] for r in rows if topic in (r.get("topics") or {})]),
                                  (-1, None, [r["counts"]["sentiment"] for r in rows])):
            n = sum((Counter(c) for c in counts), Counter())
            sides.append((sign, {k: v / n.total() for k, v in n.items()}, read["table"], own))
        value, variance = agreement.reread(sides, "negative")
        return claims.judged(d, stats.Estimate(value, math.hypot(d.se, math.sqrt(variance)), d.df, d.n, d.days))

    def gap_note(self, rows: list[dict], module: str, fld: str, label: str, minus: str) -> str:
        """For a chart that sets one label against another: the gap over the whole period with its margin,
        and the second reader's when that is what keeps it from being clear."""
        r = self.leads(rows, module, fld, label, minus)
        if not r:
            return ""
        ahead, size = label if r["d"].value > 0 else minus, f"{abs(r['d'].value) * 100:.1f} points, give or take {r['d'].margin() * 100:.1f}"
        if r["verdict"] == "unclear":
            return f"Over the whole period the gap is {size}, so it could be chance."
        ids = {(f, lab): k for k, (f, lab, _) in claims.MEASURES.items()}
        aside = claims.aside(claims.Claim("", ids[fld, label], "all", True, f"measure:{ids[fld, minus]}"), r) if r["labels_matter"] else ""
        return f"Over the whole period {ahead} leads by {size}. {aside}".strip()

    def by_source(self, subject: str, measure: str, p: periods.Period, word: str) -> tuple[str, str, str] | None:
        """One measure on each source alone: does a number rest on one site? `word` finishes "posts were ..."."""
        by, (fld, label, _) = {}, claims.MEASURES[measure]
        for src in claims.SOURCES:
            e = stats.share(claims.rows(self.claims, subject, [measure], (p.start, p.end), sources=[src]),
                            self.accounts.se(subject, fld, label, (p.start, p.end), src))
            if e and e.n >= self.min_labeled:
                by[src] = e
        if len(by) < 2:
            return None
        title, gap = f"Posts that were {word}, site by site", ""
        d = stats.difference(by["bluesky"], by["hn"]) if {"bluesky", "hn"} <= by.keys() else None
        if d:
            bs, hn = by["bluesky"].value, by["hn"].value
            gap = f" Bluesky and Hacker News are {abs(d.value) * 100:.1f} points apart, give or take {d.margin() * 100:.1f}."
            hi, lo = ("Bluesky", "Hacker News") if bs > hn else ("Hacker News", "Bluesky")
            title = (f"Bluesky and Hacker News looked alike {p.phrase}: {pct(bs)} and {pct(hn)} of posts were {word}" if abs(d.value) <= d.margin()
                     else f"More posts were {word} on {hi} than on {lo} {p.phrase}: {pct(max(bs, hn))} against {pct(min(bs, hn))}")
        return (title, charts.intervals([(f"{SOURCE_NAMES[src]} ({e.n:,})", e.value, e.margin(), False) for src, e in by.items()], label=title),
                f"Labeled posts in brackets; bars are 95% margins of error.{gap} The sites draw different crowds, so an "
                "overall number partly reflects how many posts each one supplies.")

    # ---------------------------------------------------------------- home page cards
    def this_week(self, series: dict) -> list[dict]:
        """The days behind a module page's "this week", so a card and the page it opens give the same numbers."""
        ranges, _ = self.time_frames()
        return ranges[0].rows(series.get("days", [])) if ranges else []

    def card(self, module: str, rows: list[dict], series: dict, title: str, text: str, chart: str, fld: str, label: str, minus: str) -> dict:
        """A finding from the past week, its numbers, and one label's share by day. The second reader gets a word
        only when it would change the finding."""
        lead, days = self.leads(rows, module, fld, label, minus), series["days"]
        if lead and lead["labels_matter"]:
            ids = {(f, lab): k for k, (f, lab, _) in claims.MEASURES.items()}
            text += " " + claims.aside(claims.Claim("", ids[fld, label], module, True, f"measure:{ids[fld, minus]}"), lead)
        share = _mshare if module == "mood" else _share
        return {"href": f"/{module}/", "module": MODULE_NAMES[module], "title": title, "text": text,
                "chart": charts.spark([share(r, fld, label) for r in periods.on_calendar(days)], label=chart),
                "note": f"{chart}, {short(days[0]['date'])} to {short(days[-1]['date'])}"}

    def no_card(self, module: str) -> dict:
        return {"href": f"/{module}/", "module": MODULE_NAMES[module], "title": "Not enough data yet", "chart": ""}

    def two(self, rows: list[dict], module: str, fld: str, a: str, b: str, total: int, counts: dict) -> tuple[str, str]:
        """Two shares of the same posts with their margins."""
        return tuple(with_margin(self.share(rows, module, fld, x), counts[x] / total) for x in (a, b))

    def mood_card(self) -> dict:
        wk = findings.mood_summary(self.this_week(self.mood))
        if not wk or not wk["total"]:
            return self.no_card("mood")
        n = wk["sentiment"]
        neg, posv = self.two(wk["rows"], "mood", "sentiment", "negative", "positive", wk["total"], n)
        return self.card("mood", wk["rows"], self.mood,
                         findings.outnumber("negative", "positive", n["negative"], n["positive"], wk["total"], "this week", "posts about AI"),
                         f"{neg} were negative and {posv} positive. The rest were neutral.", "Negative share by day", "sentiment", "negative", "positive")

    def bubble_card(self) -> dict:
        wk = findings.bubble_summary(self.this_week(self.bubble))
        headline = findings.bubble_sentence(wk, "this week")
        if not headline:
            return self.no_card("bubble")
        sk, bo = self.two(wk["rows"], "bubble", "stance", "skeptic", "booster", wk["labeled"], wk["stance"])
        return self.card("bubble", wk["rows"], self.bubble, headline, f"{sk} of posts doubted the AI boom and {bo} defended it.",
                         "Skeptical share by day", "stance", "skeptic", "booster")

    def slop_card(self) -> dict:
        wk = findings.slop_summary(self.this_week(self.slop))
        if not wk or not wk["labeled"]:
            return self.no_card("slop")
        title, top, then = findings.came_up(WHERE_WORDS, wk["where"], wk["labeled"], "posts about AI slop this week")
        a, b = self.two(wk["rows"], "slop", "where", top, then, wk["labeled"], wk["where"])
        name = f"{WHERE_WORDS[top][0].upper()}{WHERE_WORDS[top][1:]}"
        return self.card("slop", wk["rows"], self.slop, title, f"{a} of posts named {WHERE_WORDS[top]}. Next came {WHERE_WORDS[then]} at {b}.",
                         f"{name} by day", "where", top, then)

    def launch_card(self) -> dict:
        week = self.recent_launches(7)
        if not week:
            return {"href": "/launches/", "module": "Launches", "title": "No widely discussed AI announcements this week",
                    "chart": ""}
        top = max(week, key=lambda r: r.get("attention", 0))
        lean = (top.get("analysis") or {}).get("verdict")
        return {"href": "/launches/", "module": "Launches", "chart": "",
                "title": f"{len(week)} AI announcement{'s' if len(week) != 1 else ''} drew real discussion this week",
                "text": f"Most discussed: {launch_name(top)}." + (f" Reaction: {lean.lower()}." if lean else "")}

    def recent_spikes(self, days: int = 14, limit: int = 5) -> list[dict]:
        """The biggest unusual days lately, for labels the site shows (post totals are capped by the
        sources, so they say nothing)."""
        out = []
        for path in sorted((self.data / "spikes").glob("*.json"))[-days:]:
            payload = load(path, {}) or {}
            for s in payload.get("spikes", []):
                name = LABEL_NAMES.get(s["module"], {}).get(s["field"], {}).get(s["label"])
                if not name:
                    continue
                out.append({"date": payload.get("date"), "module": MODULE_NAMES.get(s["module"], s["module"]),
                            "what": name[0].upper() + name[1:], "count": f"{'about ' if s.get('estimated') else ''}{s['count']:,}", "baseline": round(s["baseline_mean"]),
                            "size": s["count"] / (s["baseline_mean"] or 1),
                            "links": [{"url": l["url"], "source": SOURCE_NAMES.get(l["source"], l["source"])}
                                      for l in s.get("links", [])[:3]]})
        top = sorted(out, key=lambda s: -s["size"])[:limit]
        return sorted(top, key=lambda s: s["date"], reverse=True)

    # ---------------------------------------------------------------- time frames
    def time_frames(self) -> tuple[list[periods.Period], list[periods.Period]]:
        dates = [r["date"] for series in (self.mood, self.bubble, self.slop) for r in series.get("days", [])]
        if not dates:
            return [], []
        return periods.all_periods(date.fromisoformat(min(dates)), date.fromisoformat(max(dates)))

    def module_pages(self) -> None:
        """Every module page once per time frame: /mood/ (past 7 days), /mood/30-days/,
        /mood/week/2026-11-30/, ... Launches default to the past 30 days."""
        ranges, weeks = self.time_frames()
        if not ranges:  # no data yet: the default pages still exist, with "no data" messages
            day = self.today.isoformat()
            ranges = [periods.Period("", "Past 7 days", day, day, "this week", None),
                      periods.Period("30-days", "Past 30 days", day, day, "in the past 30 days", None)]
        for p in [x for x in ranges if x.available] + weeks:
            self.mood_page(p, ranges, weeks)
            self.bubble_page(p, ranges, weeks)
            self.slop_page(p, ranges, weeks)
            self.launches_page(p, ranges, weeks)

    def launch_path(self, p: periods.Period) -> str:
        if p.slug == "30-days":
            return "/launches/"
        return f"/launches/{p.slug or 'past-7-days'}/"

    def picker(self, base: str, p: periods.Period, ranges, weeks, rows, prev_rows) -> dict:
        path = self.launch_path if base == "/launches/" else (lambda x: x.path(base))
        first = min((r["date"] for s in (self.mood, self.bubble, self.slop) for r in s.get("days", [])), default=p.start)
        return {"ranges": [{"label": x.label, "url": path(x), "current": x.slug == p.slug, "available": x.available}
                           for x in ranges],
                "weeks": [{"label": f"{w.label} ({findings.span([w.start, w.end])})", "url": path(w),
                           "current": w.slug == p.slug} for w in weeks],
                "week_open": p.kind == "week", "when": periods.describe(p, rows), "label": p.label,
                "since_start": p.slug == "all" or p.start <= first,
                "first": short(first), "phrase": p.phrase,
                "compare": periods.describe(periods.Period("", "", *p.prev, "", None), prev_rows) if prev_rows else None,
                "weekly_points": p.weekly_points}

    def chart_rows(self, p: periods.Period, rows: list[dict], module: str) -> tuple[list[dict], list[str], str]:
        """Rows to draw, x labels, and a note: daily points, or weekly ones for long periods."""
        if p.weekly_points:
            wk = periods.weekly(rows, module)
            return wk, [short(r["date"]) for r in wk], "Weekly points (week starting)."
        full = periods.on_calendar(rows)
        gaps = len(full) - len(rows)
        note = f" {gaps} day{'s' if gaps > 1 else ''} without data left blank." if gaps else ""
        return full, [short(r["date"]) for r in full], "Daily points." + note

    def mood_page(self, p: periods.Period, ranges, weeks) -> None:
        days = self.mood.get("days", [])
        rows, prev_rows = p.rows(days), p.prev_rows(days)
        wk, before = findings.mood_summary(rows), findings.mood_summary(prev_rows)
        url = p.path("/mood/")
        ctx = {"title": "Is AI talk more negative or positive?" if not p.slug else f"AI Mood Index · {p.label}",
               "description": "Sentiment and doom-vs-utopia framing of public talk about AI, for ten topics, with margins of error.",
               "period": self.picker("/mood/", p, ranges, weeks, rows, prev_rows)}
        if not wk or not wk["total"]:
            self.write(url, "mood.html", empty=True, **ctx)
            return
        phrase = p.phrase
        crows, xs, point_note = self.chart_rows(p, rows, "mood")
        framing_title = findings.outnumber("everyday-use", "doom", wk["framing"]["everyday"], wk["framing"]["doom"], wk["total"], phrase)
        framing_chart = charts.line([Series(FRAMING_NAMES[f], [_mshare(r, "framing", f) for r in crows], f == "doom")
                                     for f in FRAMINGS], xs, label=framing_title)
        neg, posv = wk["sentiment"]["negative"], wk["sentiment"]["positive"]
        finding, answer = self.mood_answer(rows, prev_rows, wk, phrase)
        sent_title = findings.outnumber("negative", "positive", neg, posv, wk["total"], phrase)
        sent_chart = charts.line([Series(s.capitalize(), [_mshare(r, "sentiment", s) for r in crows], s == "negative")
                                  for s in SENTIMENTS], xs, label=sent_title)
        up, n = findings.doom_days_in(rows)
        bal_title = f"Doom outweighed utopia on {up} of {n} days {phrase}"
        bal_chart = charts.diverging([r.get("doom_utopia_balance") for r in crows], xs, label=bal_title,
                                     fmt=lambda v: f"{v * 100:.1f}".removesuffix(".0") + " pt")
        topic_ids = list(rows[-1].get("topics", {}).keys())
        per = mood_period(rows, topic_ids, self.min_labeled)
        per_before = mood_period(prev_rows, topic_ids, self.min_labeled) if prev_rows else {}
        overall = self.share(rows, "mood", "sentiment", "negative")
        topics, spread = [], []
        for tid in topic_ids:
            t = per[tid]
            item = {"id": tid, "name": t["name"], "labeled": t["labeled"], "enough": t["enough_data"]}
            if t["enough_data"]:
                est = {k: self.share(rows, "mood", f, k, tid) for f, k in
                       (("sentiment", "negative"), ("sentiment", "positive"), ("framing", "doom"), ("framing", "utopia"))}
                item.update(negative=with_margin(est["negative"], t["shares"]["sentiment"]["negative"]),
                            positive=with_margin(est["positive"], t["shares"]["sentiment"]["positive"]),
                            doom=with_margin(est["doom"], t["doom_share"]), utopia=with_margin(est["utopia"], t["utopia_share"]),
                            top_framing=max(t["counts"]["framing"], key=t["counts"]["framing"].get),
                            test=f"/claims/#negative/{tid}/more/topic:ai_general/30/any" if tid != "ai_general"
                            else "/claims/#negative/ai_general/more/share:50/30/any")
                if est["negative"] and overall:
                    gap = self.topic_gap(rows, tid)
                    spread.append((t["name"], est["negative"].value, est["negative"].margin(), claims.shown(gap) in ("yes", "no")))
            topics.append(item)
        topics_title = _topics_title(spread, overall, phrase)
        topics_chart = charts.intervals(spread, label=f"Negative share by topic. {topics_title}", ref=overall.value,
                                        ref_name="All topics") if spread and overall else ""

        def change(name, fld, label, topic=None, ok=True):
            return periods.share_change(name, self.side(rows, "mood", fld, label, topic),
                                        self.side(prev_rows if ok else [], "mood", fld, label, topic))
        changes = [change(f"{s.capitalize()} posts", "sentiment", s) for s in ("negative", "positive")]
        changes += [change(f"{FRAMING_NAMES[f]} framing", "framing", f) for f in FRAMINGS]
        for tid in topic_ids:  # topics only where both periods meet the minimum sample (fixed order, not a ranking)
            t, b = per[tid], per_before.get(tid)
            if t["enough_data"]:
                ok = bool(b and b["enough_data"])
                changes.append(change(f"{t['name']}: negative", "sentiment", "negative", tid, ok))
                changes.append(change(f"{t['name']}: doom framing", "framing", "doom", tid, ok))
        self.write(url, "mood.html", empty=False, week=wk, when=ctx["period"]["when"], phrase=phrase,
                   framing_title=framing_title, framing_chart=framing_chart, sent_title=sent_title,
                   sent_chart=sent_chart, bal_title=bal_title, bal_chart=bal_chart, bal_note=self.gap_note(rows, "mood", "framing", "doom", "utopia"), topics=topics,
                   point_note=point_note, changes=changes, min_labeled=self.min_labeled,
                   topics_title=topics_title, topics_chart=topics_chart,
                   finding=finding, answer=answer,
                   audit=self.audit.get("topics"), second=self.second_line(rows, "mood", "sentiment", "negative", "the negative share", {"positive": "the positive share"}),
                   source=self.by_source("all", "negative", p, "negative"),
                   framing_names=FRAMING_NAMES, **ctx)

    def mood_answer(self, rows, prev_rows, wk, phrase) -> tuple[str, str]:
        """The Mood page's question answered in a few words, then the shares and whether they have changed."""
        neg, posv = wk["sentiment"]["negative"], wk["sentiment"]["positive"]
        now, before = (self.share(r, "mood", "sentiment", "negative") for r in (rows, prev_rows))
        lead = self.leads(rows, "mood", "sentiment", "negative", "positive")
        if not lead:
            return "", f"Too few days {phrase} to say."
        a, b = self.two(rows, "mood", "sentiment", "negative", "positive", wk["total"], wk["sentiment"])
        head = findings.ahead("Negative", "Positive", neg, posv, lead["verdict"] != "unclear")
        out = f"{a} of {wk['total']:,} labeled posts {phrase} were negative and {b} positive. The rest were neutral."
        d = stats.difference(now, before)
        if not d:
            return head, out
        size, margin = f"{abs(d.value) * 100:.1f}", f"{d.margin() * 100:.1f}"
        if abs(d.value) <= d.margin():
            return head, f"{out} The period before was {pct(before.value, 1)} negative, and the {size}-point difference is within its margin of {margin}."
        return head, f"{out} That is {size} points {'more' if d.value > 0 else 'less'} negative than the period before, give or take {margin}."

    def bubble_page(self, p: periods.Period, ranges, weeks) -> None:
        days = self.bubble.get("days", [])
        rows, prev_rows = p.rows(days), p.prev_rows(days)
        wk, before = findings.bubble_summary(rows), findings.bubble_summary(prev_rows)
        headline = findings.bubble_sentence(wk, p.phrase)
        url = p.path("/bubble/")
        ctx = {"title": "Who is louder on the AI bubble: skeptics or believers?" if not p.slug else f"Bubble Meter · {p.label}",
               "question": "Who is louder on the AI bubble: skeptics or believers?",
               "description": "Is talk about an AI bubble skeptical or bullish, and what is it about?",
               "period": self.picker("/bubble/", p, ranges, weeks, rows, prev_rows)}
        if not headline:
            self.write(url, "module.html", empty=True, **ctx)
            return
        crows, xs, point_note = self.chart_rows(p, rows, "bubble")
        stance = charts.line([Series(s.capitalize(), [_share(r, "stance", s) for r in crows], s == "skeptic")
                              for s in STANCES], xs, label=headline)
        subj = {s: wk["subject"][s] / wk["labeled"] for s in SUBJECTS}
        subj_title, top, then = findings.came_up(SUBJECT_WORDS, wk["subject"], wk["labeled"], f"AI bubble talk {p.phrase}")
        name = {s: f"{w[0].upper()}{w[1:]}" for s, w in SUBJECT_WORDS.items()}
        subj_chart = charts.bars([(name[s], subj[s]) for s in sorted(SUBJECTS, key=subj.get, reverse=True)], label=subj_title, accent=name[top])
        theirs = [self.second(rows, "bubble", "subject", s) for s in (top, then)]
        sections = [(headline, stance, f"Share of labeled posts by stance. {point_note}"),
                    (subj_title, subj_chart, f"What {wk['labeled']:,} labeled posts were mainly about, {ctx['period']['when']}."
                     + (f" A second AI model's labels would put {SUBJECT_WORDS[top]} nearer {pct(theirs[0].value)} and {SUBJECT_WORDS[then]} nearer {pct(theirs[1].value)}."
                        if all(theirs) and self.lean("bubble", "subject", top) else "")),
                    self.by_source("bubble", "skeptic", p, "skeptical")]
        changes = [periods.share_change(f"{what}: {words[s]}", self.side(rows, "bubble", fld, s), self.side(prev_rows, "bubble", fld, s))
                   for fld, what, words in (("stance", "Stance", {s: s for s in STANCES}), ("subject", "About", SUBJECT_WORDS)) for s in words]
        sk, bo = (self.share(rows, "bubble", "stance", s) for s in ("skeptic", "booster"))
        n = wk["stance"]
        lead = self.leads(rows, "bubble", "stance", "skeptic", "booster")
        finding = lead and findings.ahead("Skeptics", "Believers", n["skeptic"], n["booster"], lead["verdict"] != "unclear")
        rest = " Most of the rest were analysis." if n["analysis"] * 2 > wk["labeled"] - n["skeptic"] - n["booster"] else ""
        answer = (f"{with_margin(sk, n['skeptic'] / wk['labeled'])} of {wk['labeled']:,} labeled posts {p.phrase} "
                  f"doubted the AI boom and {with_margin(bo, n['booster'] / wk['labeled'])} defended it.{rest}")
        self.write(url, "module.html", empty=False, kicker=f"Bubble Meter · {ctx['period']['when']}", finding=finding, answer=answer,
                   second=self.second_line(rows, "bubble", "stance", "skeptic", "skeptics", {"booster": "boosters"}), sections=[s for s in sections if s], changes=changes,
                   tests=[("Skeptics outnumber boosters", "skeptic/bubble/more/measure:booster/30/any"),
                          ("Bubble talk is getting more skeptical", "skeptic/bubble/more/before/7/any"),
                          ("It's more about valuations than AI spending", "valuations/bubble/more/measure:capex/30/any")], **ctx)

    def slop_page(self, p: periods.Period, ranges, weeks) -> None:
        days = self.slop.get("days", [])
        rows, prev_rows = p.rows(days), p.prev_rows(days)
        wk, before = findings.slop_summary(rows), findings.slop_summary(prev_rows)
        url = p.path("/slop/")
        ctx = {"title": "Where do people run into AI slop?" if not p.slug else f"Slop Index · {p.label}",
               "question": "Where do people run into AI slop?",
               "description": "Where people run into AI slop: search, feeds, marketing, books and art, code, support.",
               "period": self.picker("/slop/", p, ranges, weeks, rows, prev_rows)}
        if not wk or not wk["labeled"]:
            self.write(url, "module.html", empty=True, **ctx)
            return
        crows, xs, point_note = self.chart_rows(p, rows, "slop")
        title, top, then = findings.came_up(WHERE_WORDS, wk["where"], wk["labeled"], f"posts about AI slop {p.phrase}")
        lines = charts.line([Series(WHERE_NAMES[k], [_share(r, "where", k) for r in crows], k == top)
                             for k in WHERE_NAMES if k != "other"], xs, label=title)
        shares = {k: v / wk["labeled"] for k, v in wk["where"].items()}
        bars_title = f"What posts about AI slop pointed at {p.phrase}"
        bar_chart = charts.bars([(WHERE_NAMES[k], shares[k]) for k in sorted(shares, key=shares.get, reverse=True)],
                                label=bars_title, accent=WHERE_NAMES[top])
        tops = self.share(rows, "slop", "where", top)
        sections = [(title, lines, f"Share of labeled posts about AI slop, by place. {point_note}"),
                    (bars_title, bar_chart, f"{wk['labeled']:,} labeled posts. “Other” covers several places or none named."),
                    self.by_source("slop", {v[1]: k for k, v in claims.MEASURES.items() if v[0] == "where"}[top], p,
                                   f"about {WHERE_WORDS[top]}")]
        changes = [periods.share_change(WHERE_NAMES[k], self.side(rows, "slop", "where", k),
                                        self.side(prev_rows, "slop", "where", k)) for k in WHERE_NAMES]
        answer = (f"{with_margin(tops, shares[top])} of {wk['labeled']:,} labeled posts about AI slop {p.phrase} named {WHERE_WORDS[top]}, more than any "
                  f"other place. {WHERE_WORDS[then].capitalize()} came next at {pct(shares[then])}. "
                  f"Another {pct(shares['other'])} named several places or none.")
        self.write(url, "module.html", empty=False, kicker=f"Slop Index · {ctx['period']['when']}", finding=WHERE_WORDS[top].capitalize(), answer=answer,
                   second=self.second_line(rows, "slop", "where", top, WHERE_WORDS[top],
                                           {k: f"{v} next" for k, v in WHERE_WORDS.items() if k not in (top, "other")}), sections=[s for s in sections if s], changes=changes,
                   tests=[("Slop is more about art than code", "art/slop/more/measure:code/30/any"),
                          ("Slop talk is more negative than AI talk overall", "negative/slop/more/topic:all/30/any"),
                          ("Code is a growing part of slop talk", "code/slop/more/before/7/any")], **ctx)

    def recent_launches(self, days: int) -> list[dict]:
        since = (self.today - timedelta(days=days)).isoformat()
        return listed(self.launches, since)

    def launches_page(self, p: periods.Period, ranges, weeks) -> None:
        in_period = [r for r in listed(self.launches, p.start) if r["date"] <= p.end]
        before = [r for r in listed(self.launches, p.prev[0]) if r["date"] <= p.prev[1]] if p.prev else []
        prev_covered = bool(p.prev) and p.prev_rows(self.bubble.get("days", []) or self.mood.get("days", []))
        cards = [launch_view(r, self.today, self.min_labeled) for r in in_period]
        picker = self.picker("/launches/", p, ranges, weeks, p.rows(self.bubble.get("days", []) or self.mood.get("days", [])),
                             p.prev_rows(self.bubble.get("days", []) or self.mood.get("days", [])))
        self.write(self.launch_path(p), "launches.html", title="Launches" if p.slug == "30-days" else f"Launches · {p.label}",
                   launches=cards, period=picker,
                   before=len(before) if prev_covered else None, min_labeled=self.min_labeled,
                   description="Recent announcements from AI companies, big and small: what they were, "
                               "what they mean, and how people reacted.")

    def briefing_items(self) -> list[dict]:
        """Every published briefing (auto, spike note, the owner's) plus quiet weeks, newest first."""
        folder = self.repo / "briefings"
        items = []
        for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
            m = BRIEFING_FILE.match(path.name)
            if not m:
                continue
            text = path.read_text()
            meta_match = BRIEFING_META.search(text)
            info = json.loads(meta_match.group(1)) if meta_match else {"type": "owner"}
            text = BRIEFING_META.sub("", text)
            title_match = re.match(r"\s*#\s+(.+)", text)
            title = title_match.group(1).strip() if title_match else f"Briefing: {short(m.group(1))}"
            body = text[title_match.end():] if title_match else text
            slug = path.stem
            items.append({"date": m.group(1), "slug": slug, "type": info.get("type", "owner"),
                          "type_name": BRIEFING_TYPES[info.get("type", "owner")], "title": title,
                          "html": render_markdown(body, ["tables", "smarty"]),
                          "corrected": "**Correction," in body, "findings": info.get("findings", []), "period": info.get("period"),
                          "url": f"/briefing/{slug}/", "summary": _first_paragraph(body)})
        log = load(self.data / "briefings" / "log.json", {}) or {}
        for w in log.get("weeks", []):
            if w.get("status") == "quiet":
                items.append({"date": w["date"], "slug": None, "type": "quiet", "type_name": "Quiet week",
                              "title": QUIET, "period": w.get("period"), "url": None, "corrected": False, "summary": QUIET})
        items.sort(key=lambda b: (b["date"], b["type"] != "spike"), reverse=True)
        return items

    def relabeled_since(self, b: dict) -> list[str]:
        """Modules this briefing reports on whose posts were all labeled again after it was written."""
        return [m for m, rec in self.relabeled.items() if b["date"] <= rec["swapped_on"]
                and (f"/{m}/" in b["html"] or any(f.get("module") == m for f in b["findings"]))]

    def finding_chart(self, spec: dict, upto: str, title: str) -> str:
        """The daily line behind one finding, for the 8 weeks up to the briefing."""
        mod, kind = spec.get("module"), spec.get("kind")
        series = {"bubble": self.bubble, "slop": self.slop, "mood": self.mood}.get(mod)
        if not series or kind not in ("share", "topic", "spike"):
            return ""
        rows = periods.on_calendar([r for r in series.get("days", []) if r["date"] <= upto][-56:])
        fld, lab = spec.get("field"), spec.get("label")
        fmt = pct
        if kind == "spike":
            vals = [((r.get("labels") or {}).get(fld) or {}).get(lab) for r in rows]
            fmt, name = (lambda v: "–" if v is None else f"{round(v):,}"), "Posts per day"
        elif kind == "topic":
            vals = []
            for r in rows:
                t = (r.get("topics") or {}).get(spec["topic"]) or {}
                n = t.get("labeled") or 0
                c = ((t.get("counts") or {}).get(fld) or {}).get(lab, 0)
                vals.append(c / n if n >= self.min_labeled else None)
            name = "Daily share"
        elif mod == "mood":
            vals = [_mshare(r, fld, lab) for r in rows]
            name = "Daily share"
        else:
            vals = [_share(r, fld, lab) for r in rows]
            name = "Daily share"
        if not any(v is not None for v in vals):
            return ""
        if kind == "spike":
            top = max(v for v in vals if v is not None) * 1.15 or 1
            return charts.line([Series(name, vals, True)], [short(r["date"]) for r in rows], label=title, fmt=fmt,
                               ymax=top)
        return charts.line([Series(name, vals, True)], [short(r["date"]) for r in rows], label=title)

    def briefings(self) -> list[dict]:
        items = self.briefing_items()
        pages = [b for b in items if b["url"]]
        for b in pages:
            img = f"briefing-{b['slug']}.png"
            stale = self.relabeled_since(b)      # their charts would draw the new labels under the old numbers
            b["relabeled"] = [MODULE_NAMES[m] for m in stale]
            current = [f for f in b["findings"] if f.get("module") not in stale]
            b["charts"] = [c for c in (self.finding_chart(f.get("chart", {}), b["date"], _chart_title(f)) for f in current) if c]
            og_series = self.og_series(current[0].get("chart", {}), b["date"]) if current else []
            if not og_series:
                rows = [r for r in self.mood.get("days", []) if r["date"] <= b["date"]][-14:]
                og_series = [("Doom", [r.get("doom_share") for r in rows], True),
                             ("Utopia", [r.get("utopia_share") for r in rows], False)] if rows else []
            og.render(self.out / "og" / img, headline=b["title"], kicker=f"{b['type_name']} · {short(b['date'])}",
                      series=og_series, site_dir=self.site_dir)
            self.write(b["url"], "briefing.html", title=b["title"], briefing=b, archive=items,
                       og_image=f"{BASE_URL}/og/{img}", description=b["summary"])
        latest = pages[0] if pages else None
        self.write("/briefing/", "briefing.html", title="Briefings", briefing=latest, archive=items, is_index=True,
                   og_image=f"{BASE_URL}/og/briefing-{latest['slug']}.png" if latest else f"{BASE_URL}/og/home.png",
                   description="What moved in how people talk about AI, by more than its margin of error. "
                               "Weeks when nothing did are listed as quiet.")
        return items

    def og_series(self, spec: dict, upto: str) -> list:
        mod, fld, lab = spec.get("module"), spec.get("field"), spec.get("label")
        series = {"bubble": self.bubble, "slop": self.slop, "mood": self.mood}.get(mod)
        if not series or spec.get("kind") not in ("share", "spike"):
            return []
        rows = [r for r in series.get("days", []) if r["date"] <= upto][-14:]
        if spec["kind"] == "spike":
            vals = [((r.get("labels") or {}).get(fld) or {}).get(lab) for r in rows]
            top = max([v for v in vals if v] or [1])
            vals = [v / top if v is not None else None for v in vals]
        else:
            vals = [(_mshare if mod == "mood" else _share)(r, fld, lab) for r in rows]
        return [(lab.replace("_", " ").capitalize(), vals, True)] if any(v is not None for v in vals) else []

    def methodology(self) -> None:
        text = (self.repo / "docs" / "methodology.md").read_text()
        text = re.sub(r"^# .*\n", "", text, count=1)
        text = re.sub(r"\]\(\.\./([^)]+)\)", lambda m: f"]({REPO_URL}/blob/main/{m.group(1)})", text)
        html = render_markdown(text, ["tables", "smarty", "toc"])
        self.write("/methodology/", "page.html", title="How this works, and where it can be wrong", body=html,
                   description="How Eyes on AI collects, labels and counts public talk about AI.")

    def about(self) -> None:
        html = render_markdown((self.site_dir / "content" / "about.md").read_text(), ["smarty"])
        self.write("/about/", "page.html", title="About", body=html, about=True,
                   description="Eyes on AI is a data project by Travis Zane.")

    # ---------------------------------------------------------------- assets and extras
    def assets(self) -> None:
        tokens = json.loads((self.site_dir / "design-tokens.json").read_text())
        (self.out / "assets" / "tokens.css").write_text(tokens_css(tokens))
        for f in (self.site_dir / "static").iterdir():
            shutil.copy(f, self.out / "assets" / f.name)
        # WOFF2 for the site; the TTFs stay in site/fonts/ for the share images only.
        shutil.copytree(self.site_dir / "fonts", self.out / "fonts", ignore=shutil.ignore_patterns("*.ttf"))
        for icon in ("favicon.ico", "apple-touch-icon.png"):  # same mark as traviszane.com
            shutil.copy(self.site_dir / icon, self.out / icon)

    def extras(self) -> None:
        (self.out / "CNAME").write_text(DOMAIN + "\n")
        (self.out / ".nojekyll").write_text("")
        (self.out / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {BASE_URL}/sitemap.xml\n")
        today = datetime.now(timezone.utc).date().isoformat()
        urls = "".join(f"<url><loc>{BASE_URL}{p}</loc><lastmod>{today}</lastmod></url>" for p in self.pages)
        (self.out / "sitemap.xml").write_text(
            f'<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')
        (self.out / "llms.txt").write_text(
            f"# {SITE_NAME}\n\n> Daily measurements of how people talk about AI (mostly Bluesky and Hacker News, plus some news headlines), by "
            f"{AUTHOR['name']}. Counts and links only, never quotes.\n\n"
            + "".join(f"- [{label}]({BASE_URL}{href})\n" for href, label in NAV)
            + f"- [About]({BASE_URL}/about/)\n- [Daily counts by topic, label and source (JSON)]({BASE_URL}/data/claims.json)\n- [Data (JSON)]({BASE_URL}/data/series/mood.json)\n- [Source code]({REPO_URL})\n")
        # Public data copies. Spikes are rebuilt from known fields only, so nothing else (and no
        # post text, ever) can pass through.
        data_out = self.out / "data"
        if (self.data / "series").is_dir():
            shutil.copytree(self.data / "series", data_out / "series")
        for path in sorted((self.data / "spikes").glob("*.json")) if (self.data / "spikes").is_dir() else []:
            payload = load(path, {}) or {}
            clean = {"date": payload.get("date"), "rule": payload.get("rule"), "checked": payload.get("checked"),
                     "spikes": [{**{k: s.get(k) for k in SPIKE_FIELDS},
                                 "links": [{k: l.get(k) for k in ("url", "source", "score")} for l in s.get("links", [])]}
                                for s in payload.get("spikes", [])]}
            target = data_out / "spikes" / path.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(clean, indent=2) + "\n")


_ANCHOR = re.compile(r"<a\b([^>]*)>", re.IGNORECASE)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_URL_ATTR = re.compile(r'\b(href|src|action|formaction|xlink:href)=(["\'])(.*?)\2', re.IGNORECASE | re.S)
_SAFE_URL = re.compile(r"^(https?://|mailto:|/|#|\?|\.{0,2}/)", re.IGNORECASE)


def render_markdown(text: str, extensions: list[str]) -> str:
    """Markdown with raw HTML turned off: any HTML in a briefing (including an AI-written one) is
    shown as text, never run. HTML comments (notes and metadata) are dropped first."""
    md = markdown.Markdown(extensions=extensions)
    md.preprocessors.deregister("html_block")
    md.inlinePatterns.deregister("html")
    return md.convert(_COMMENT.sub("", text))


def safe_urls(html: str) -> str:
    """Every link and source on the site is http(s), mailto or on-site. Anything else (javascript:,
    data:, vbscript:, ...), say from a scraped link or a Markdown link, becomes "#"."""
    def fix(m: re.Match) -> str:
        url = unescape(m.group(3))
        url = re.sub(r"[\x00-\x20\x7f]", "", url)  # browsers ignore these inside a scheme
        return m.group(0) if not url or _SAFE_URL.match(url) else f"{m.group(1)}={m.group(2)}#{m.group(2)}"
    return _URL_ATTR.sub(fix, html)


def external_links_new_tab(html: str) -> str:
    """Links that leave the site open in a new tab (with rel=noopener), so readers keep their
    place. Links between Eyes on AI pages stay in the same tab."""
    def fix(m: re.Match) -> str:
        attrs = m.group(1)
        href = re.search(r'href="([^"]*)"', attrs)
        if not href or not re.match(r"https?://", href.group(1)) or href.group(1).startswith(BASE_URL):
            return m.group(0)
        if "target=" not in attrs:
            attrs += ' target="_blank"'
        rel = re.search(r'rel="([^"]*)"', attrs)
        if rel:
            words = rel.group(1).split()
            if "noopener" not in words:
                attrs = attrs.replace(rel.group(0), f'rel="{" ".join(words + ["noopener"])}"')
        else:
            attrs += ' rel="noopener"'
        return f"<a{attrs}>"
    return _ANCHOR.sub(fix, html)


def web_font(f: dict) -> str:
    """The site serves Latin-subset WOFF2 copies of the fonts (the TTFs are for share images)."""
    return Path(f["file"]).with_suffix(".woff2").name


def tokens_css(tokens: dict) -> str:
    def block(colors: dict) -> str:
        return "".join(f"--{k}:{v};" for k, v in colors.items())
    fonts = tokens["font"]
    root = [block(tokens["color"]["light"]), "color-scheme:light;"]
    for role, f in fonts.items():
        root.append(f"--font-{role}:'{f['family']}',{f['fallback']};")
    for group in ("size", "space", "radius", "layout"):
        root.extend(f"--{group}-{k}:{v};" for k, v in tokens[group].items())
    dark = block(tokens["color"]["dark"]) + "color-scheme:dark;"
    faces = "".join(
        f"@font-face{{font-family:'{f['family']}';src:url(/fonts/{web_font(f)}) format('woff2');"
        f"font-weight:{'100 900' if role != 'display' else '400'};font-display:swap}}" for role, f in fonts.items())
    return (f"/* Generated from site/design-tokens.json. Edit that file, not this one. */\n{faces}\n"
            f":root{{{''.join(root)}}}\n"
            f"@media (prefers-color-scheme:dark){{:root:not([data-theme=light]){{{dark}}}}}\n"
            f":root[data-theme=dark]{{{dark}}}\n")


def _topics_title(spread: list[tuple[str, float, float, bool]], overall: stats.Estimate | None, phrase: str) -> str:
    """Which topics sit clear of AI talk overall. Companies are only counted: this is no ranking of them."""
    out = [x for x in spread if x[3]]
    if not out:
        return "No topic differs from AI talk overall by more than its margin of error"
    names = [v[0] for k, v in claims.SUBJECTS.items() if k not in COMPANIES]
    inside = lambda name: f"“{name}”" if " and " in name else name[0].lower() + name[1:] if name[1].islower() else name
    more, less = ([inside(x[0]) for x in out if x[0] in names and (x[1] > overall.value) == up] for up in (True, False))
    both = [f"{checks.listed(who)} drew {word} negative talk than AI overall" for who, word in ((more, "more"), (less, "less")) if who]
    if not both:
        return f"{len(out)} of {len(spread)} topics differ from AI talk overall by more than the margin of error"
    return f"{both[0][0].upper()}{both[0][1:]} {phrase}" + (f", and {checks.listed(less)} less" if len(both) == 2 else "")


def with_margin(e: stats.Estimate | None, value: float | None = None) -> str:
    """"42.6% (±3.2)", or just the share when there are too few days for a margin."""
    return f"{e.value * 100:.1f}% (±{e.margin() * 100:.1f})" if e else pct(value, 1)


def _share(row: dict, field: str, label: str) -> float | None:
    shares = (row.get("shares") or {}).get(field) or {}
    return shares.get(label)


def _mshare(row: dict, field: str, label: str) -> float | None:
    total = row.get("total_items") or 0
    if not total:
        return None
    return row["counts"][field][label] / total


def _chart_title(f: dict) -> str:
    """A finding's chart title: the finding as a sentence with its number (website rule)."""
    x = f.get("facts", {})
    if f.get("rule") == "change":
        return f"{x['measure'].capitalize()}: {x['last_week']} last week, {x['this_week']} this week ({x['page']})"
    if f.get("rule") == "baseline":
        return (f"{x['measure'].capitalize()}: {x['this_week']} this week, {x['standard_deviations']} standard "
                f"deviations from the previous {x['baseline_weeks']} weeks ({x['page']})")
    if f.get("rule") == "spike":
        return f"{x['measure'].capitalize()}: {x['count']} posts on {x['date']} ({x['page']})"
    return ""


def _first_paragraph(text: str) -> str:
    for block in re.split(r"\n\s*\n", text.strip()):
        block = block.strip()
        if block and not block.startswith("#"):
            text = re.sub(r"[*_`>\[\]]|\((?:http|/)[^)]*\)", "", block)
            if len(text) <= 240:
                return text
            cut = text[:240]       # whole sentences if one fits, else whole words
            end = max(cut.rfind(". "), cut.rfind("? "))
            return cut[:end + 1] if end > 80 else cut[:cut.rfind(" ")] + "…"
    return ""


KIND_NAMES = {"model": "New model", "product": "New product", "feature": "New feature",
              "open_source": "Open-source release", "pricing_policy": "Pricing and policy",
              "research": "Research", "other": "Announcement"}


def launch_view(r: dict, today: date, min_labeled: int) -> dict:
    """Everything the Launches page shows for one announcement (no post text exists in `r`)."""
    a = r.get("analysis") or {}
    official = (r.get("official") or {}).get("url")
    hn = [m for m in r.get("members", []) if m.get("source") == "hn"]
    coverage = next((m["url"] for m in sorted(hn, key=lambda m: -(m.get("points") or 0))
                     if m.get("url") and m["url"] != m.get("hn_url")), None)
    age = (today - date.fromisoformat(r["date"])).days
    counts = a.get("counts") or {}
    labeled = a.get("labeled", 0)
    view = {"id": r["id"], "company": r["company"], "name": r["name"], "date": r["date"],
            "kind": KIND_NAMES.get(r.get("kind"), "Announcement"), "summary": r.get("summary"),
            "link": official or coverage, "link_label": "Read the announcement" if official else "Read the coverage",
            "conversations": [{**c, "label": SOURCE_NAMES.get(c["source"], c["source"])} for c in r.get("conversations", [])],
            "status": a.get("status"), "labeled": labeled, "verdict": a.get("verdict"),
            "reaction": a.get("reaction_summary"), "enough": bool(a.get("shares")), "counts": counts,
            "title": launch_name(r), "window": a.get("window"), "age": age, "chart": ""}
    if view["enough"]:
        view["shares"] = {k: v for k, v in (a.get("shares") or {}).items()}
        view["chart"] = charts.stacked([("Reaction", counts)], ["positive", "mixed", "negative"],
                                       label=f"Reaction to {r['name']}: {counts.get('positive', 0)} positive, "
                                             f"{counts.get('negative', 0)} negative, {counts.get('mixed', 0)} neutral or mixed",
                                       accent="positive", strong="negative", compact=True)
    return view


def build(out: Path | None = None, data: Path | None = None, repo: Path | None = None) -> Path:
    config = load_config()
    repo = repo or config.root
    out = out or repo / "_site"
    data = data or config.path("data")
    Site(repo, data, out, config.min_labeled, {m.id: relabel.progress(data, m) for m, _ in relabel.waiting(config)}).build()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Eyes on AI website")
    parser.add_argument("--out", type=Path, help="output folder (default: _site)")
    args = parser.parse_args(argv)
    print(f"Built {build(args.out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
