"""Build the Eyes on AI website into _site/ (static HTML, no JavaScript needed to read it).

Run: python -m tracker.web.build [--out _site]   (or: make site)

Reads only public engine outputs (data/series, data/spikes, data/launches/launches.json), the methodology,
briefings/*.md and site/. Raw post text (data/raw) is never read, and per-post label files are
used only for links, so no post text can reach a page.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from html import unescape
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import markdown
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..config import load_config
from ..launches import listed
from ..mood import period as mood_period
from . import charts, findings, og, periods
from .charts import Series, pct
from .findings import FRAMING_NAMES, FRAMINGS, SENTIMENTS, STANCES, SUBJECTS, WHERE_NAMES, load, short

SITE_NAME = "Eyes on AI"
BASE_URL = "https://eyesonai.traviszane.com"
DOMAIN = "eyesonai.traviszane.com"
REPO_URL = "https://github.com/traviszane/ai-narrative-tracker"
AUTHOR = {"name": "Travis Zane", "site": "https://traviszane.com",
          "linkedin": "https://www.linkedin.com/in/traviszane/", "x": "https://x.com/travontheweb"}
NAV = [("/mood/", "Mood Index"), ("/bubble/", "Bubble Meter"), ("/slop/", "Slop Index"),
       ("/launches/", "Launches"), ("/briefing/", "Briefings"), ("/methodology/", "Methodology"),
       ("/about/", "About")]
SOURCE_NAMES = {"hn": "Hacker News", "bluesky": "Bluesky", "gdelt": "News (GDELT)"}
SPIKE_FIELDS = ("module", "field", "label", "count", "baseline_mean", "baseline_stdev", "ratio")
BRIEFING_FILE = re.compile(r"^(\d{4}-\d{2}-\d{2})(-spike)?\.md$")
BRIEFING_META = re.compile(r"^<!-- eyesonai: (\{.*\}) -->\n?", re.M)
BRIEFING_TYPES = {"auto": "Auto briefing", "spike": "Spike note", "owner": "Briefing", "quiet": "Quiet week"}
QUIET = "Quiet week: no measure moved beyond its usual range"


class Site:
    def __init__(self, repo: Path, data: Path, out: Path, min_labeled: int):
        self.repo, self.data, self.out, self.min_labeled = repo, data, out, min_labeled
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
        headline = self.briefing_headline() or findings.home_headline(self.mood, self.bubble, self.slop)
        self.home(headline)
        self.module_pages()
        self.briefings()
        self.methodology()
        self.about()
        self.write("404.html", "404.html", title="Page not found", path="/404.html")
        self.extras()

    def briefing_headline(self) -> findings.Finding | None:
        """The latest briefing or spike note from the last 7 days leads the home page. Otherwise
        (a quiet week) the home page shows the biggest current measure."""
        recent = (self.today - timedelta(days=7)).isoformat()
        for b in self.briefing_items():
            if b["url"] and b["date"] >= recent:
                return findings.Finding(sentence=b["title"], kicker=f"{b['type_name']} · {short(b['date'])}",
                                        detail=b["summary"], extra={"href": b["url"]})
            if b["date"] < recent:
                break
        return None

    def home(self, headline) -> None:
        mood_wk = findings.mood_week(self.mood)
        if mood_wk:
            rows = self.mood["days"][-90:]
            feature = charts.line(
                [Series("Doom", [r.get("doom_share") for r in rows], True),
                 Series("Utopia", [r.get("utopia_share") for r in rows])],
                [short(r["date"]) for r in rows],
                label=(findings.mood_headline(self.mood) or headline).sentence if headline.extra.get("href")
                else headline.sentence)
            og_series = [("Doom", [r.get("doom_share") for r in rows][-14:], True),
                         ("Utopia", [r.get("utopia_share") for r in rows][-14:], False)]
        else:
            feature, og_series = "", []
        og.render(self.out / "og" / "home.png", headline=headline.sentence, kicker=headline.kicker or SITE_NAME,
                  series=og_series, site_dir=self.site_dir)
        cards = [self.mood_card(), self.bubble_card(), self.slop_card(), self.launch_card()]
        self.write("/", "home.html", title=None, headline=headline, feature=feature, cards=cards,
                   spikes=self.recent_spikes(), description=headline.sentence)

    def mood_card(self) -> dict:
        wk = findings.mood_week(self.mood)
        if not wk:
            return {"href": "/mood/", "module": "AI Mood Index", "title": "Not enough data yet", "chart": ""}
        up, n = findings.doom_days(self.mood)
        bal = [r.get("doom_utopia_balance") for r in self.mood["days"][-30:]]
        return {"href": "/mood/", "module": "AI Mood Index",
                "title": f"Doom outweighed utopia on {up} of {n} days this week",
                "chart": charts.spark(bal, label="Daily doom-vs-utopia balance, last 30 days"),
                "note": f"{wk['total']:,} sampled posts · 10 topics"}

    def bubble_card(self) -> dict:
        f = findings.bubble_finding(self.bubble)
        if not f:
            return {"href": "/bubble/", "module": "Bubble Meter", "title": "Not enough data yet", "chart": ""}
        rows = self.bubble["days"][-30:]
        wk = findings.bubble_week(self.bubble)
        return {"href": "/bubble/", "module": "Bubble Meter", "title": f.sentence,
                "chart": charts.spark([_share(r, "stance", "skeptic") for r in rows],
                                      label="Skeptic share of AI bubble talk, last 30 days"),
                "note": f"{wk['posts']:,} posts this week"}

    def slop_card(self) -> dict:
        f = findings.slop_finding(self.slop)
        if not f:
            return {"href": "/slop/", "module": "Slop Index", "title": "Not enough data yet", "chart": ""}
        rows = self.slop["days"][-30:]
        wk = findings.slop_week(self.slop)
        return {"href": "/slop/", "module": "Slop Index", "title": f.sentence,
                "chart": charts.spark([_share(r, "where", f.extra["top"]) for r in rows],
                                      label=f"{WHERE_NAMES[f.extra['top']]} share of slop complaints, last 30 days"),
                "note": f"{wk['posts']:,} posts this week"}

    def launch_card(self) -> dict:
        week = self.recent_launches(7)
        if not week:
            return {"href": "/launches/", "module": "Launches", "title": "No major AI announcements this week",
                    "chart": "", "note": "Announcements with real discussion on Hacker News"}
        top = max(week, key=lambda r: r.get("attention", 0))
        a = top.get("analysis") or {}
        mood = f" ({a['verdict'].lower()} reaction)" if a.get("verdict") else ""
        return {"href": "/launches/", "module": "Launches",
                "title": f"{len(week)} AI announcement{'s' if len(week) != 1 else ''} this week; most discussed: "
                         f"{top['company']}'s {top['name']}{mood}",
                "chart": "", "note": "What was announced, and how people reacted"}

    def recent_spikes(self, days: int = 14) -> list[dict]:
        out = []
        for path in sorted((self.data / "spikes").glob("*.json"))[-days:][::-1]:
            payload = load(path, {}) or {}
            for s in payload.get("spikes", []):
                out.append({
                    "date": payload.get("date"), "module": {"bubble": "Bubble Meter", "slop": "Slop Index"}.get(s["module"], s["module"]),
                    "what": "All posts" if s["field"] == "total" else f"{s['field']}: {s['label'].replace('_', ' ')}",
                    "count": s["count"], "baseline": s["baseline_mean"], "ratio": s.get("ratio"),
                    "links": [{"url": l["url"], "source": SOURCE_NAMES.get(l["source"], l["source"]),
                               "score": l.get("score", 0)} for l in s.get("links", [])[:3]],
                })
        return out[:12]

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
        return rows, [short(r["date"]) for r in rows], "Daily points."

    def mood_page(self, p: periods.Period, ranges, weeks) -> None:
        days = self.mood.get("days", [])
        rows, prev_rows = p.rows(days), p.prev_rows(days)
        wk, before = findings.mood_summary(rows), findings.mood_summary(prev_rows)
        url = p.path("/mood/")
        ctx = {"title": "AI Mood Index" if not p.slug else f"AI Mood Index · {p.label}",
               "description": "Sentiment and doom-vs-utopia framing of public talk about AI, by topic.",
               "period": self.picker("/mood/", p, ranges, weeks, rows, prev_rows)}
        if not wk or not wk["total"]:
            self.write(url, "mood.html", empty=True, **ctx)
            return
        phrase = p.phrase
        crows, xs, point_note = self.chart_rows(p, rows, "mood")
        top, top_share = findings.top_framing(wk)
        framing_title = (f"{FRAMING_NAMES[top]} framing leads AI talk at {top_share:.0%} {phrase}; "
                         f"doom is {wk['doom']:.1%}, utopia {wk['utopia']:.1%}")
        framing_chart = charts.line([Series(FRAMING_NAMES[f], [_mshare(r, "framing", f) for r in crows], f == "doom")
                                     for f in FRAMINGS], xs, label=framing_title)
        neg, posv = wk["sentiment"]["negative"], wk["sentiment"]["positive"]
        if posv and neg / posv >= 1.5:
            sent_title = f"Negative posts outnumbered positive ones {neg / posv:.1f} to 1 {phrase}"
        elif neg and posv / neg >= 1.5:
            sent_title = f"Positive posts outnumbered negative ones {posv / neg:.1f} to 1 {phrase}"
        else:
            sent_title = f"Positive and negative posts ran close {phrase}: {posv / wk['total']:.0%} vs. {neg / wk['total']:.0%}"
        sent_chart = charts.line([Series(s.capitalize(), [_mshare(r, "sentiment", s) for r in crows], s == "negative")
                                  for s in SENTIMENTS], xs, label=sent_title)
        up, n = findings.doom_days_in(rows)
        bal_title = f"Doom outweighed utopia on {up} of {n} days {phrase}"
        bal_chart = charts.diverging([r.get("doom_utopia_balance") for r in crows], xs, label=bal_title,
                                     fmt=lambda v: f"{v * 100:.1f} pt")
        topic_ids = list(rows[-1].get("topics", {}).keys())
        per = mood_period(rows, topic_ids, self.min_labeled)
        per_before = mood_period(prev_rows, topic_ids, self.min_labeled) if prev_rows else {}
        topics = []
        for tid in topic_ids:
            t = per[tid]
            item = {"id": tid, "name": t["name"], "labeled": t["labeled"], "enough": t["enough_data"]}
            if t["enough_data"]:
                item["chart"] = charts.stacked([(t["name"], t["counts"]["sentiment"])], ["negative", "neutral", "positive"],
                                               label=f"{t['name']}: sentiment of {t['labeled']} labeled posts", accent="negative",
                                               strong="positive", compact=True)
                item.update(negative=t["shares"]["sentiment"]["negative"], positive=t["shares"]["sentiment"]["positive"],
                            doom=t["doom_share"], utopia=t["utopia_share"], top_framing=max(t["counts"]["framing"], key=t["counts"]["framing"].get))
            topics.append(item)
        changes = [periods.change_row(f"{FRAMING_NAMES[f]} framing", wk["framing"][f] / wk["total"],
                                      before["framing"][f] / before["total"] if before and before["total"] else None)
                   for f in FRAMINGS]
        changes += [periods.change_row(f"{s.capitalize()} posts", wk["sentiment"][s] / wk["total"],
                                       before["sentiment"][s] / before["total"] if before and before["total"] else None)
                    for s in ("negative", "positive")]
        for tid in topic_ids:  # topics only where both periods meet the minimum sample (fixed order, not a ranking)
            t, b = per[tid], per_before.get(tid)
            if t["enough_data"]:
                ok = bool(b and b["enough_data"])
                changes.append(periods.change_row(f"{t['name']}: negative", t["shares"]["sentiment"]["negative"],
                                                  b["shares"]["sentiment"]["negative"] if ok else None))
                changes.append(periods.change_row(f"{t['name']}: doom framing", t["doom_share"], b["doom_share"] if ok else None))
        self.write(url, "mood.html", empty=False, week=wk, when=ctx["period"]["when"], phrase=phrase,
                   framing_title=framing_title, framing_chart=framing_chart, sent_title=sent_title,
                   sent_chart=sent_chart, bal_title=bal_title, bal_chart=bal_chart, topics=topics,
                   point_note=point_note, changes=changes, min_labeled=self.min_labeled,
                   framing_names=FRAMING_NAMES, **ctx)

    def bubble_page(self, p: periods.Period, ranges, weeks) -> None:
        days = self.bubble.get("days", [])
        rows, prev_rows = p.rows(days), p.prev_rows(days)
        wk, before = findings.bubble_summary(rows), findings.bubble_summary(prev_rows)
        f = findings.bubble_sentence(wk, p.phrase)
        url = p.path("/bubble/")
        ctx = {"title": "Bubble Meter" if not p.slug else f"Bubble Meter · {p.label}",
               "description": "Is talk about an AI bubble skeptical or bullish, and about what?",
               "period": self.picker("/bubble/", p, ranges, weeks, rows, prev_rows)}
        if not f:
            self.write(url, "module.html", empty=True, **ctx)
            return
        crows, xs, point_note = self.chart_rows(p, rows, "bubble")
        stance = charts.line([Series(s.capitalize(), [_share(r, "stance", s) for r in crows], s == "skeptic")
                              for s in STANCES], xs, label=f.sentence)
        subj = {s: wk["subject"][s] / wk["labeled"] for s in SUBJECTS}
        top = max((s for s in SUBJECTS if s != "other"), key=subj.get)
        subj_title = f"{top.capitalize()} came up most in AI bubble talk {p.phrase}: {subj[top]:.0%} of posts"
        subj_chart = charts.bars([(s.capitalize(), subj[s]) for s in sorted(SUBJECTS, key=subj.get, reverse=True)],
                                 label=subj_title, accent=top.capitalize())
        vol = [r.get("on_topic") if r.get("on_topic") is not None else r.get("collected") for r in crows]
        vol_title = f"{wk['posts']:,} posts about an AI bubble {p.phrase}, across three sources"
        vol_chart = charts.line([Series("Posts", vol, True)], xs, label=vol_title, fmt=lambda v: f"{v:,.0f}",
                                ymax=max(v or 0 for v in vol) * 1.2 or 1)
        sections = [(f.sentence, stance, f"Share of labeled posts by stance (analysis and jokes in grey). {point_note}"),
                    (subj_title, subj_chart, f"What {wk['labeled']:,} labeled posts were mainly about, {ctx['period']['when']}."),
                    (vol_title, vol_chart, "On-topic posts per day (weekly points: the daily average). "
                                           "Off-topic matches are excluded.")]
        changes = [periods.change_row(f"{s.capitalize()} stance", wk["stance"][s] / wk["labeled"],
                                      before["stance"][s] / before["labeled"] if before and before["labeled"] else None)
                   for s in STANCES]
        changes += [periods.change_row(f"Subject: {s}", subj[s],
                                       before["subject"][s] / before["labeled"] if before and before["labeled"] else None)
                    for s in SUBJECTS]
        changes.append(periods.change_row("Posts per day", wk["posts"] / len(rows),
                                          before["posts"] / len(prev_rows) if before else None, kind="count"))
        self.write(url, "module.html", empty=False, kicker=f"Bubble Meter · {ctx['period']['when']}",
                   sections=sections, changes=changes, **ctx)

    def slop_page(self, p: periods.Period, ranges, weeks) -> None:
        days = self.slop.get("days", [])
        rows, prev_rows = p.rows(days), p.prev_rows(days)
        wk, before = findings.slop_summary(rows), findings.slop_summary(prev_rows)
        f = findings.slop_sentence(wk, p.phrase)
        url = p.path("/slop/")
        ctx = {"title": "Slop Index" if not p.slug else f"Slop Index · {p.label}",
               "description": "Where people run into AI slop: search, feeds, marketing, books and art, code, support.",
               "period": self.picker("/slop/", p, ranges, weeks, rows, prev_rows)}
        if not f:
            self.write(url, "module.html", empty=True, **ctx)
            return
        crows, xs, point_note = self.chart_rows(p, rows, "slop")
        top = f.extra["top"]
        lines = charts.line([Series(WHERE_NAMES[k], [_share(r, "where", k) for r in crows], k == top)
                             for k in WHERE_NAMES if k != "other"], xs, label=f.sentence)
        shares = {k: v / wk["labeled"] for k, v in wk["where"].items()}
        bars_title = f"Where AI slop complaints landed {p.phrase} ({ctx['period']['when']})"
        bar_chart = charts.bars([(WHERE_NAMES[k], shares[k]) for k in sorted(shares, key=shares.get, reverse=True)],
                                label=bars_title, accent=WHERE_NAMES[top])
        sections = [(f.sentence, lines, f"Share of labeled slop complaints by place. {point_note}"),
                    (bars_title, bar_chart, f"{wk['labeled']:,} labeled posts. “Other” covers several places or none named.")]
        changes = [periods.change_row(WHERE_NAMES[k], shares[k],
                                      before["where"][k] / before["labeled"] if before and before["labeled"] else None)
                   for k in WHERE_NAMES]
        changes.append(periods.change_row("Posts per day", wk["posts"] / len(rows),
                                          before["posts"] / len(prev_rows) if before else None, kind="count"))
        self.write(url, "module.html", empty=False, kicker=f"Slop Index · {ctx['period']['when']}",
                   sections=sections, changes=changes, **ctx)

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
        changes = [periods.change_row("Announcements listed", len(in_period), len(before) if prev_covered else None,
                                      kind="count")]
        self.write(self.launch_path(p), "launches.html", title="Launches" if p.slug == "30-days" else f"Launches · {p.label}",
                   launches=cards, period=picker, changes=changes, min_labeled=self.min_labeled,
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
                          "findings": info.get("findings", []), "period": info.get("period"),
                          "url": f"/briefing/{slug}/", "summary": _first_paragraph(body)})
        log = load(self.data / "briefings" / "log.json", {}) or {}
        for w in log.get("weeks", []):
            if w.get("status") == "quiet":
                items.append({"date": w["date"], "slug": None, "type": "quiet", "type_name": "Quiet week",
                              "title": QUIET, "period": w.get("period"), "url": None, "summary": QUIET})
        items.sort(key=lambda b: (b["date"], b["type"] != "spike"), reverse=True)
        return items

    def finding_chart(self, spec: dict, upto: str, title: str) -> str:
        """The daily line behind one finding, for the 8 weeks up to the briefing."""
        mod, kind = spec.get("module"), spec.get("kind")
        series = {"bubble": self.bubble, "slop": self.slop, "mood": self.mood}.get(mod)
        if not series or kind not in ("share", "topic", "volume", "spike"):
            return ""
        rows = [r for r in series.get("days", []) if r["date"] <= upto][-56:]
        fld, lab = spec.get("field"), spec.get("label")
        fmt = pct
        if kind == "volume":
            vals = [r.get("on_topic") if r.get("on_topic") is not None else r.get("collected") for r in rows]
            fmt, name = (lambda v: "–" if v is None else f"{round(v):,}"), "Posts per day"
        elif kind == "spike":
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
        if kind in ("volume", "spike"):
            top = max(v for v in vals if v is not None) * 1.15 or 1
            return charts.line([Series(name, vals, True)], [short(r["date"]) for r in rows], label=title, fmt=fmt,
                               ymax=top)
        return charts.line([Series(name, vals, True)], [short(r["date"]) for r in rows], label=title)

    def briefings(self) -> list[dict]:
        items = self.briefing_items()
        pages = [b for b in items if b["url"]]
        for b in pages:
            img = f"briefing-{b['slug']}.png"
            b["charts"] = [c for c in (self.finding_chart(f.get("chart", {}), b["date"], _chart_title(f))
                                       for f in b["findings"]) if c]
            og_series = []
            if b["findings"]:
                spec = b["findings"][0].get("chart", {})
                og_series = self.og_series(spec, b["date"])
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
                   description="Short reads on what moved in how people talk about AI: automatic briefings "
                               "when the data shows something important, spike notes, and the owner's own.")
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
        self.write("/methodology/", "page.html", title="Methodology", body=html,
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
            f"# {SITE_NAME}\n\n> Daily measurements of how people talk about AI (Hacker News, Bluesky, news), by "
            f"{AUTHOR['name']}. Counts and links only, never quotes.\n\n"
            + "".join(f"- [{label}]({BASE_URL}{href})\n" for href, label in NAV)
            + f"- [Data (JSON)]({BASE_URL}/data/series/mood.json)\n- [Source code]({REPO_URL})\n")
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
            return re.sub(r"[*_`>\[\]]|\(http[^)]*\)", "", block)[:200]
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
            "window": a.get("window"), "age": age, "chart": ""}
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
    Site(repo, data or config.path("data"), out, config.min_labeled).build()
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the Eyes on AI website")
    parser.add_argument("--out", type=Path, help="output folder (default: _site)")
    args = parser.parse_args(argv)
    print(f"Built {build(args.out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
