"""Automatic briefings and spike notes, published only when the data shows something important.

Run: python -m tracker.autobrief [--date YYYY-MM-DD] [--dry-run] [--history] [--notify-file PATH]
(The nightly workflow runs it after the pipeline.)

Weekly (on `[briefings].weekday`, after the nightly run), for the 7 days ending yesterday:
1. Significance check (thresholds in config.toml [briefings]). A week qualifies if ANY:
   A. a share moved >= share_change_pp points week over week, with >= min_items_change labeled
      items in both weeks, AND the move clears its sampling noise after allowing for every share
      checked that week (Benjamini-Hochberg at change_fdr; day-clustered errors, see stats.py);
   B. a share is >= z_baseline standard deviations from its baseline of up to baseline_weeks
      earlier weeks (only with >= min_baseline_weeks of history), with p <= baseline_p for a new
      week from the same distribution;
   Post counts are never a finding: the sources cap results per query (see the Method page).
   C. a launch finished its 7-day reaction read this week with >= launch_min_points HN points;
   D. a spike this week was >= spike_z standard deviations above its baseline, >= spike_min_count.
   Findings are ranked by size (how many times over their threshold); the top max_findings stay.
   Changes in the talk come first in the text, launches after them.
2. Qualifying week: one ask("auto_briefing") from the findings' aggregated numbers only. The draft
   must pass the number check (every number matches the findings, and each paragraph's direction
   words match its finding) and the style check; otherwise a plain template built from the
   numbers is published instead. Quiet week: a one-line entry in data/briefings/log.json.
3. A briefing for the same week written by hand (briefings/*.md without auto metadata) wins.

Daily: a spike >= spike_z sd and >= spike_min_count gets a spike note from a fixed template (one
number needs no AI prose), at most notes_per_day per day and notes_per_week per week.

Each publish is written to briefings/ with an HTML-comment metadata line (type, findings, charts)
and listed in a notify file; tracker.notify opens the GitHub issue after the commit is pushed.
With [briefings].auto_publish = false (or --dry-run) nothing is written: the decision is printed.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import statistics
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import ai, claims, stats, usage
from .aggregate import read_json, write_json
from .config import Config, load_config
from .launches import read_state
from .web.findings import FRAMING_NAMES, WHERE_NAMES, short

log = logging.getLogger(__name__)
SITE = "https://eyesonai.traviszane.com"
META = re.compile(r"^<!-- eyesonai: (\{.*\}) -->$", re.M)
BRIEFING_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})(-spike)?\.md$")
DAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
PAGES = {"bubble": ("Bubble Meter", "/bubble/"), "slop": ("Slop Index", "/slop/"),
         "mood": ("Mood Index", "/mood/"), "launches": ("Launches", "/launches/")}
LABEL_NAMES = {
    "bubble": {"stance": {"skeptic": "skeptical takes", "booster": "booster takes", "analysis": "analysis",
                          "joke": "jokes"},
               "subject": {"valuations": "talk of valuations", "capex": "talk of AI spending",
                           "jobs": "talk of jobs", "capabilities": "talk of what AI can do"}},
    "slop": {"where": {k: f"slop in {v.lower()}" for k, v in WHERE_NAMES.items() if k != "other"}},
    "mood": {"sentiment": {"negative": "negative posts", "positive": "positive posts"},
             "framing": {k: f"{v.lower()} framing" for k, v in FRAMING_NAMES.items()}},
}

# Style rules for anything published automatically (house style: neutral, no causes, no ranking).
HYPE = ["delve", "tapestry", "testament", "game-changer", "game changer", "revolutionary", "revolutionize",
        "groundbreaking", "unprecedented", "skyrocket", "skyrocketed", "explode", "exploded", "explosive",
        "plummet", "plummeted", "massive", "staggering", "stunning", "shocking", "huge", "incredible",
        "incredibly", "truly", "seismic", "landscape", "paradigm", "transformative", "pivotal", "crucial",
        "unlock", "unleash", "supercharge", "fast-paced", "in a world where", "it's not just", "not just",
        "buckle up", "let's dive", "here's the thing", "this measure tracks", "is tracked on", "underscores",
        "highlights the", "notably", "delving", "sheds light"]
CAUSAL = ["because", "due to", "driven by", "thanks to", "caused", "as a result", "fueled", "fuelled",
          "triggered", "in response to", "led to", "sparked", "behind the", "the reason"]
RANKING = ["winner", "winners", "loser", "losers", "winning", "losing", "beat", "beats", "best", "worst",
           "outperform", "outperforms", "leads the", "ahead of", "falls behind", "dominat"]
UP = re.compile(r"\b(rose|rise|rising|risen|up|increase[ds]?|increasing|grew|grow|growing|higher|climb(ed|ing)?|jump(ed)?|gain(ed)?|above)\b", re.I)
DOWN = re.compile(r"\b(fell|fall|falling|fallen|down|decrease[ds]?|decreasing|drop(ped|ping)?|lower|declin(e|ed|ing)|shr[au]nk|below)\b", re.I)
WORDS = re.compile(r"\b[\w'.,%-]+\b")
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


# ------------------------------------------------------------------ settings
def settings(config: Config) -> dict:
    s = {"enabled": True, "auto_publish": False, "weekday": "friday", "share_change_pp": 5.0,
         "min_items_change": 100, "z_baseline": 2.0, "baseline_weeks": 8, "min_baseline_weeks": 4,
         "min_items_z": 100, "change_fdr": 0.10, "baseline_p": 0.01, "spike_z": 3.0, "spike_min_count": 30, "launch_min_points": 500,
         "max_findings": 3, "briefing_words": [60, 160], "notes_per_day": 1,
         "notes_per_week": 3, "issue_days_open": 7}
    s.update(config.section("briefings"))
    return s


# ------------------------------------------------------------------ measures
@dataclass
class Finding:
    id: str
    rule: str          # "change", "baseline", "launch", "spike"
    module: str
    size: float        # times over the threshold, for ranking
    facts: dict        # formatted numbers and words the text may use
    chart: dict        # what the site draws next to it
    direction: str = ""  # "up", "down" or "" (launches)
    sentence: str = ""   # the template sentence

    def public(self) -> dict:
        return {"id": self.id, "rule": self.rule, "module": self.module, "size": round(self.size, 2),
                "direction": self.direction, "facts": self.facts, "chart": self.chart}


def _pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def _pts(v: float) -> str:
    return f"{abs(v) * 100:.1f}"


def _week(rows: list[dict], end: date, weeks_back: int = 0) -> list[dict]:
    hi = end - timedelta(days=7 * weeks_back)
    lo = hi - timedelta(days=6)
    return [r for r in rows if lo.isoformat() <= r["date"] <= hi.isoformat()]


def weekly_values(data: Path, end: date, weeks: int, min_labeled: int) -> dict[str, list[dict | None]]:
    """measure id -> [this week, 1 week back, ...]: {"value", "n", "share", "label", "module", "chart"}.
    Shares need min_labeled items in a week (the minimum-sample rule); weeks without data are None.
    "share" is the week's stats.Estimate, with the same margin the site shows (None under 4 days)."""
    out: dict[str, list[dict | None]] = {}
    accounts = claims.Accounts(claims.posts(data))

    def put(mid: str, k: int, daily: list[tuple[int, int]], n: int, label: str, chart: dict) -> None:
        subject = chart.get("topic") or ("all" if chart["module"] == "mood" else chart["module"])
        hi = end - timedelta(days=7 * k)
        se = accounts.se(subject, chart["field"], chart["label"], ((hi - timedelta(days=6)).isoformat(), hi.isoformat()))
        out.setdefault(mid, [None] * (weeks + 1))[k] = {
            "value": sum(x for x, _ in daily) / n, "n": n, "share": stats.share(daily, se), "module": chart["module"],
            "label": label, "chart": chart}

    for module in ("bubble", "slop"):
        rows = (read_json(data / "series" / f"{module}.json", {}) or {}).get("days", [])
        for k in range(weeks + 1):
            wk = _week(rows, end, k)
            if not wk:
                continue
            for fld, names in LABEL_NAMES[module].items():
                got = [(r.get("labels") or {}).get(fld) or {} for r in wk]
                n = sum(sum(c.values()) for c in got)
                if n < min_labeled:
                    continue
                for lab, name in names.items():
                    put(f"{module}:{fld}:{lab}", k, [(c.get(lab, 0), sum(c.values())) for c in got], n, name,
                        {"module": module, "kind": "share", "field": fld, "label": lab})
    rows = (read_json(data / "series" / "mood.json", {}) or {}).get("days", [])
    for k in range(weeks + 1):
        wk = _week(rows, end, k)
        n = sum(r.get("total_items") or 0 for r in wk)
        if not wk or n < min_labeled:
            continue
        for fld, names in LABEL_NAMES["mood"].items():
            for lab, name in names.items():
                put(f"mood:{fld}:{lab}", k, [(r["counts"][fld].get(lab, 0), r.get("total_items") or 0) for r in wk], n, name,
                    {"module": "mood", "kind": "share", "field": fld, "label": lab})
        topics = wk[-1].get("topics", {})
        for tid, t in topics.items():
            tn = sum(((r.get("topics") or {}).get(tid) or {}).get("labeled", 0) for r in wk)
            if tn < min_labeled:
                continue
            for fld, lab, what in (("sentiment", "negative", "negative posts"), ("framing", "doom", "doom framing")):
                got = [(r.get("topics") or {}).get(tid) or {} for r in wk]
                daily = [(((t.get("counts") or {}).get(fld) or {}).get(lab, 0), t.get("labeled", 0)) for t in got]
                put(f"mood:{tid}:{lab}", k, daily, tn, f"{what} about {_in_sentence(t['name'])}",
                    {"module": "mood", "kind": "topic", "topic": tid, "field": fld, "label": lab})
    return out


def _in_sentence(name: str) -> str:
    """'Data centers' -> 'data centers' mid-sentence; names (Anthropic, Meta AI, AI startups) stay."""
    words = name.split()
    if len(words) > 1 and words[0][1:].islower() and all(w.islower() for w in words[1:]):
        return name[0].lower() + name[1:]
    return name


def find(config: Config, end: date) -> list[Finding]:
    """All findings for the week ending `end` (inclusive), ranked, before the top-N cut."""
    s = settings(config)
    data = config.path("data")
    values = weekly_values(data, end, int(s["baseline_weeks"]), config.min_labeled)
    found: dict[str, Finding] = {}

    def keep(f: Finding) -> None:
        if f.id not in found or f.size > found[f.id].size:
            found[f.id] = f

    moves = {}
    for mid, weeks in values.items():
        now, prev = weeks[0], weeks[1]
        if now and prev and min(now["n"], prev["n"]) >= int(s["min_items_change"]):
            d = stats.difference(now["share"], prev["share"])
            if d:
                moves[mid] = d
    real = stats.discoveries({mid: d.p for mid, d in moves.items()}, float(s["change_fdr"]))

    for mid, weeks in values.items():
        now, prev = weeks[0], weeks[1]
        if not now:
            continue
        page = PAGES[now["module"]][0]
        # A. week-over-week share change, larger than the noise
        if mid in real and abs(moves[mid].value) * 100 >= float(s["share_change_pp"]):
            delta = moves[mid].value
            d = "up" if delta > 0 else "down"
            facts = {"measure": now["label"], "page": page, "this_week": _pct(now["value"]),
                     "last_week": _pct(prev["value"]), "change_points": _pts(delta),
                     "margin_points": _pts(moves[mid].margin()),
                     "labeled_this_week": f"{now['n']:,}", "labeled_last_week": f"{prev['n']:,}"}
            keep(Finding(mid, "change", now["module"], abs(delta) * 100 / float(s["share_change_pp"]), facts,
                         now["chart"], d, (
                f"On the {page}, {now['label']} {'rose' if d == 'up' else 'fell'} from {facts['last_week']} to "
                f"{facts['this_week']} of labeled posts, a change of {facts['change_points']} points, give or take "
                f"{facts['margin_points']} ({facts['labeled_this_week']} posts this week, "
                f"{facts['labeled_last_week']} last week).")))
        # B. distance from the baseline of earlier weeks
        base = [w["value"] for w in weeks[1:] if w]
        if len(base) >= int(s["min_baseline_weeks"]) and now["n"] >= int(s["min_items_z"]):
            # Four similar weeks can look steadier than any one week can be measured, so the spread
            # is never taken as smaller than this week's own sampling error.
            sd = max(statistics.stdev(base), now["share"].se) if now["share"] else 0
            if sd > 0:
                z = (now["value"] - statistics.mean(base)) / sd
                p = stats.t_two_sided(z / math.sqrt(1 + 1 / len(base)), len(base) - 1)
                if abs(z) >= float(s["z_baseline"]) and p <= float(s["baseline_p"]):
                    d = "up" if z > 0 else "down"
                    facts = {"measure": now["label"], "page": page, "this_week": _pct(now["value"]),
                             "baseline_average": _pct(statistics.mean(base)), "baseline_weeks": str(len(base)),
                             "standard_deviations": f"{abs(z):.1f}"}
                    keep(Finding(mid, "baseline", now["module"], abs(z) / float(s["z_baseline"]), facts, now["chart"], d, (
                        f"On the {page}, {now['label']} came to {facts['this_week']} of labeled posts this week, "
                        f"{facts['standard_deviations']} standard deviations {'above' if d == 'up' else 'below'} "
                        f"the average of the previous {facts['baseline_weeks']} weeks ({facts['baseline_average']}).")))
    # C. launches that finished their 7-day read this week
    lo, hi = (end - timedelta(days=6)).isoformat(), end.isoformat()
    for rec in read_state(config).values():
        a = rec.get("analysis") or {}
        if not (rec.get("listed") and a.get("status") == "final" and a.get("shares") and lo <= a.get("analyzed", "") <= hi):
            continue
        if (rec.get("attention") or 0) < int(s["launch_min_points"]):
            continue
        c = a["counts"]
        facts = {"company": rec["company"], "name": rec["name"], "page": "Launches", "announced": short(rec["date"]),
                 "what_happened_this_week": "its 7-day reaction read finished", "verdict": a["verdict"],
                 "labeled": f"{a['labeled']:,}", "positive": f"{c['positive']:,}", "negative": f"{c['negative']:,}",
                 "neutral_or_mixed": f"{c['mixed']:,}", "hacker_news_points": f"{rec['attention']:,}"}
        keep(Finding(f"launch:{rec['id']}", "launch", "launches", min(rec["attention"] / int(s["launch_min_points"]), 3.0),
                     facts, {"module": "launches", "kind": "launch", "id": rec["id"]}, "", (
            f"{launch_name(rec)} (announced {facts['announced']}) drew {facts['positive']} positive and {facts['negative']} "
            f"negative posts in its first week, among {facts['labeled']} labeled. The rest were neutral or mixed.")))
    # D. spikes this week
    for f in spike_findings(config, end - timedelta(days=6), end):
        keep(f)
    return sorted(found.values(), key=lambda f: (-f.size, f.direction != "up", f.id))


def launch_name(rec: dict) -> str:
    """"Anthropic's Claude Ship", but "Amazon Ergo" when the name already carries the company."""
    name, company = rec["name"], rec["company"]
    return name if name.lower().startswith(company.lower()) else f"{company}'s {name}"


def top(ranked: list[Finding], n: int) -> list[Finding]:
    """The n biggest findings, at most one per field and rule: when one label's share rises, its
    neighbours' shares fall by the same points, and the mirror image adds nothing. What changed in the
    talk leads; launches happen every week, so they follow."""
    out, groups = [], set()
    for f in ranked:
        group = (f.id.rsplit(":", 1)[0], f.rule)
        if group in groups:
            continue
        groups.add(group)
        out.append(f)
        if len(out) == n:
            break
    return sorted(out, key=lambda f: f.rule == "launch")


def spike_findings(config: Config, start: date, end: date) -> list[Finding]:
    s = settings(config)
    out = []
    folder = config.path("data") / "spikes"
    for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
        if not start.isoformat() <= path.stem <= end.isoformat():
            continue
        for sp in (read_json(path, {}) or {}).get("spikes", []):
            sd = max(float(sp.get("baseline_stdev") or 0), 1.0)  # a flat baseline counts as 1 post of spread
            z = (sp["count"] - float(sp.get("baseline_mean") or 0)) / sd
            if sp["count"] < int(s["spike_min_count"]) or z < float(s["spike_z"]):
                continue
            module, fld, lab = sp["module"], sp["field"], sp["label"]
            page = PAGES.get(module, (module, "/"))[0]
            name = LABEL_NAMES.get(module, {}).get(fld, {}).get(lab)
            if not name:     # total counts (capped by the sources) and side labels no page charts
                continue
            # A day with a few posts unlabeled is scaled up to the whole day, so its count is an estimate.
            facts = {"measure": name, "page": page, "date": short(path.stem),
                     "count": f"{'about ' if sp.get('estimated') else ''}{sp['count']:,}",
                     "baseline_average": f"{float(sp.get('baseline_mean') or 0):.1f}",
                     "standard_deviations": f"{z:.1f}"}
            out.append(Finding(f"spike:{path.stem}:{module}:{fld}:{lab}", "spike", module, z / float(s["spike_z"]), facts,
                               {"module": module, "kind": "spike", "field": fld, "label": lab, "date": path.stem}, "up", (
                f"{name[0].upper() + name[1:]} on the {page} came to {facts['count']} posts on {facts['date']}. The daily "
                f"average over the days before was {facts['baseline_average']}, which puts this one "
                f"{facts['standard_deviations']} standard deviations above normal. One busy day is not a trend; a "
                f"single thread or news story can do it.")))
    return out


# ------------------------------------------------------------------ checks
def _numbers(text: str) -> list[str]:
    return [n.replace(",", "") for n in NUMBER.findall(text)]


def allowed_numbers(facts: dict) -> set[str]:
    return {n for v in facts.values() if isinstance(v, str) for n in _numbers(v)}


def check_numbers(paragraphs: list[tuple[Finding | None, str]], headline: str, top: Finding,
                  period: str) -> list[str]:
    """Problems with the numbers and claims; empty means it passes. Each paragraph may only use its
    own finding's numbers, and its direction words must agree with that finding."""
    problems = []
    period_numbers = set(_numbers(period))
    for finding, text in [(top, headline), *paragraphs]:
        allowed = (allowed_numbers(finding.facts) if finding else set()) | period_numbers
        for n in _numbers(text):
            if n not in allowed:
                problems.append(f"number {n} not in the data")
        if finding and finding.direction:
            ups, downs = bool(UP.search(text)), bool(DOWN.search(text))
            wrong = (finding.direction == "up" and downs and not ups) or (finding.direction == "down" and ups and not downs)
            if wrong:
                problems.append(f"direction contradicts the data for {finding.id}")
    if not set(_numbers(headline)) & allowed_numbers(top.facts):
        problems.append("headline has no number from the top finding")
    return problems


def check_style(text: str, words: tuple[int, int] | None) -> list[str]:
    low = text.lower()
    problems = [f'"{w}"' for w in HYPE + CAUSAL + RANKING
                if re.search(r"(?<![a-z])" + re.escape(w) + (r"" if w == "dominat" else r"(?![a-z])"), low)]
    if re.search(r"[\"“”]", text):
        problems.append("quotation marks")
    if "http" in low or "](" in text:
        problems.append("links in the text")
    if "!" in text:
        problems.append("exclamation mark")
    if words:
        n = len(WORDS.findall(text))
        if not words[0] <= n <= words[1]:
            problems.append(f"{n} words (needs {words[0]}-{words[1]})")
    return problems


# ------------------------------------------------------------------ drafting
@dataclass
class Draft:
    title: str
    body: str            # Markdown, no title line
    source: str          # "ai" or "template"
    problems: list[str] = field(default_factory=list)
    linkedin: str = ""
    first_comment: str = ""
    rejected: str = ""   # the AI draft that failed a check, for the owner's issue


def _links(findings: list[Finding]) -> str:
    pages = []
    for f in findings:
        name, url = PAGES.get(f.module, ("", ""))
        if url and (name, url) not in pages:
            pages.append((name, url))
    return " · ".join(f"[{n}]({SITE}{u})" for n, u in pages)


def reaction_title(f: Finding) -> str:
    """How people took a launch. That it was "read" or "labeled" is our news, not the reader's."""
    return f"Reaction to {launch_name(f.facts)}: {f.facts['positive']} positive posts, {f.facts['negative']} negative"


def template(kind: str, findings: list[Finding], period: str, url: str) -> Draft:
    top = findings[0]
    if kind == "spike":
        m = top.facts["measure"]
        title = (f"{m[0].upper() + m[1:]}: {top.facts['count']} posts on {top.facts['date']}, "
                 f"against a daily average of {top.facts['baseline_average']}")
    elif top.rule == "launch":
        title = reaction_title(top)
    else:
        title = top.sentence.rstrip(".")
        title = re.sub(r"^On (the )?[A-Z][\w ]+?, ", "", title)
        title = title[0].upper() + title[1:]
        title = re.sub(r" \(.*\)$", "", title)
    paras = [f.sentence for f in findings]
    body = "\n\n".join(paras) + f"\n\nSee {_links(findings)}."
    more = [re.sub(r" \(.*\)\.$", ".", p) for p in paras[1:3]]
    li = (f"{title}.\n\nThat's from Eyes on AI, the tracker I keep on how people talk about AI, mostly on "
          f"Bluesky and Hacker News ({period})." + ("\n\nAlso this week:\n\n" + "\n\n".join(more) if more else "") +
          "\n\nCounts, not quotes, and the method is public. Link in the first comment.")
    return Draft(title, body, "template", linkedin=li, first_comment=url)


def draft(kind: str, findings: list[Finding], period: str, url: str, s: dict) -> Draft:
    """ask() for a draft; the template if the reply fails the number, claim or style check."""
    if kind == "spike":
        return template(kind, findings, period, url)
    words = tuple(s["briefing_words"])
    facts = {"kind": "weekly briefing", "period": period,
             "findings": [{"id": f.id, "rule": f.rule, "direction": f.direction, **f.facts} for f in findings]}
    by_id = {f.id: f for f in findings}
    feedback, problems, rejected = "", [], ""
    for attempt in range(2):   # one second try, with the check's findings
        try:
            reply = ai.ask("auto_briefing", {"kind_hint": facts["kind"],
                                             "facts": json.dumps(facts, ensure_ascii=False, indent=1),
                                             "words": f"{words[0]}-{words[1]}",
                                             "paragraphs": str(len(findings)),
                                             "feedback": feedback}, "auto_briefing")
        except Exception as exc:  # cap reached, quota, bad reply, server error: the template still publishes
            log.warning("autobrief: no draft (%s); using the template", str(exc).splitlines()[0][:200])
            break
        paras = [(by_id.get(p["finding_id"]), p["text"].strip()) for p in reply["paragraphs"]]
        problems = [f"paragraph tied to unknown finding {p['finding_id']}" for p in reply["paragraphs"]
                    if p["finding_id"] not in by_id]
        problems += check_numbers(paras, reply["headline"], findings[0], period)
        body_text = "\n\n".join(t for _, t in paras)
        problems += check_style(reply["headline"] + "\n\n" + body_text, words)
        rejected = f"# {reply['headline']}\n\n{body_text}"
        if not problems:
            break
        log.warning("autobrief: AI draft rejected (%s)", "; ".join(problems))
        feedback = ("YOUR PREVIOUS DRAFT FAILED THESE CHECKS; fix them all:\n- " + "\n- ".join(problems) +
                    f"\n(Previous draft: {len(WORDS.findall(rejected))} words.)")
    if problems or not rejected:
        log.warning("autobrief: publishing the template")
        fallback = template(kind, findings, period, url)
        fallback.problems, fallback.rejected = problems or ["no draft"], rejected
        return fallback
    title = reaction_title(findings[0]) if findings[0].rule == "launch" else reply["headline"].strip().rstrip(".")
    d = Draft(title, body_text + f"\n\nSee {_links(findings)}.", "ai")
    li_allowed = set().union(*(allowed_numbers(f.facts) for f in findings)) | set(_numbers(period))
    li_problems = [f"LinkedIn number {n}" for n in _numbers(reply["linkedin"]) if n not in li_allowed]
    li_problems += check_style(reply["linkedin"], None)
    t = template(kind, findings, period, url)
    d.linkedin, d.first_comment = (t.linkedin, url) if li_problems else (reply["linkedin"].strip(), url)
    return d


# ------------------------------------------------------------------ files and log
def meta(path: Path) -> dict | None:
    m = META.search(path.read_text()) if path.is_file() else None
    return json.loads(m.group(1)) if m else None


def manual_briefing(folder: Path, start: date, end: date) -> Path | None:
    """A briefing written by hand for the week starting `start`: dated after its first day (one
    dated on the first day was written about the week before) and up to `end`."""
    for path in sorted(folder.glob("*.md")) if folder.is_dir() else []:
        m = BRIEFING_NAME.match(path.name)
        if m and not m.group(2) and start.isoformat() < m.group(1) <= end.isoformat() and meta(path) is None:
            return path
    return None


def render(kind: str, d: Draft, findings: list[Finding], period: str) -> str:
    info = {"type": "spike" if kind == "spike" else "auto", "period": period, "draft": d.source,
            "findings": [f.public() for f in findings]}
    return (f"# {d.title}\n\n<!-- eyesonai: {json.dumps(info, ensure_ascii=False)} -->\n\n{d.body.strip()}\n")


def read_log(data: Path) -> dict:
    return read_json(data / "briefings" / "log.json", {}) or {"weeks": [], "notes": []}


def write_log(data: Path, logd: dict) -> None:
    logd["weeks"] = sorted({w["date"]: w for w in logd["weeks"]}.values(), key=lambda w: w["date"])
    logd["notes"] = sorted(logd["notes"], key=lambda n: n["date"])
    write_json(data / "briefings" / "log.json", logd)


# ------------------------------------------------------------------ the run
def weekly(config: Config, today: date, *, publish: bool, ignore_manual: bool = False) -> dict:
    s = settings(config)
    end = today - timedelta(days=1)
    start = end - timedelta(days=6)
    period = f"{short(start.isoformat())}–{short(end.isoformat())}"
    folder = config.root / "briefings"
    data = config.path("data")
    logd = read_log(data)
    result = {"date": today.isoformat(), "period": period, "kind": "weekly"}
    done = next((w for w in logd["weeks"] if w["date"] == today.isoformat()), None)
    if done:
        return {**result, "status": "already_done", "previous": done["status"]}
    manual = None if ignore_manual else manual_briefing(folder, start, today)
    if manual:
        entry = {"date": today.isoformat(), "period": period, "status": "manual", "file": manual.name}
        if publish:
            logd["weeks"].append(entry)
            write_log(data, logd)
        return {**result, "status": "manual", "file": manual.name}
    ranked = find(config, end)
    chosen = top(ranked, int(s["max_findings"]))
    if not chosen:
        entry = {"date": today.isoformat(), "period": period, "status": "quiet"}
        if publish:
            logd["weeks"].append(entry)
            write_log(data, logd)
        return {**result, "status": "quiet"}
    path = folder / f"{today.isoformat()}.md"
    url = f"{SITE}/briefing/{today.isoformat()}/"
    d = draft("weekly", chosen, period, url, s)
    text = render("weekly", d, chosen, period)
    out = {**result, "status": "published" if publish else "would_publish", "file": path.name, "url": url,
           "draft": d.source, "problems": d.problems, "rejected": d.rejected, "findings": [f.public() for f in chosen], "text": text,
           "linkedin": d.linkedin, "first_comment": d.first_comment}
    if publish:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        logd["weeks"].append({"date": today.isoformat(), "period": period, "status": "published",
                              "file": path.name, "draft": d.source})
        write_log(data, logd)
    return out


def notes(config: Config, today: date, *, publish: bool) -> list[dict]:
    """Spike notes for spikes found in yesterday's data, inside the daily and weekly limits."""
    s = settings(config)
    data = config.path("data")
    logd = read_log(data)
    day = today - timedelta(days=1)
    week_ago = (today - timedelta(days=6)).isoformat()
    published_today = sum(1 for n in logd["notes"] if n["date"] == today.isoformat())
    published_week = sum(1 for n in logd["notes"] if n["date"] >= week_ago)
    out = []
    for f in sorted(spike_findings(config, day, day), key=lambda f: -f.size):
        if published_today >= int(s["notes_per_day"]) or published_week >= int(s["notes_per_week"]):
            out.append({"kind": "spike", "status": "over_limit", "finding": f.id})
            continue
        path = config.root / "briefings" / f"{today.isoformat()}-spike.md"
        if path.exists() or any(n.get("finding") == f.id for n in logd["notes"]):
            continue
        url = f"{SITE}/briefing/{today.isoformat()}-spike/"
        period = short(day.isoformat())
        d = draft("spike", [f], period, url, s)
        text = render("spike", d, [f], period)
        item = {"kind": "spike", "date": today.isoformat(), "status": "published" if publish else "would_publish",
                "file": path.name, "url": url, "draft": d.source, "problems": d.problems, "rejected": d.rejected, "finding": f.id,
                "text": text, "linkedin": d.linkedin, "first_comment": d.first_comment}
        out.append(item)
        published_today += 1
        published_week += 1
        if publish:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            logd["notes"].append({"date": today.isoformat(), "file": path.name, "finding": f.id, "draft": d.source})
            write_log(data, logd)
    return out


def run(config: Config, today: date, *, dry_run: bool = False) -> dict:
    s = settings(config)
    publish = bool(s["auto_publish"]) and not dry_run
    ai.reset_requests()
    ai.set_limit(usage.run_limit(config))
    report: dict = {"date": today.isoformat(), "publish": publish, "notes": [], "weekly": None}
    try:
        if s["enabled"]:
            report["notes"] = notes(config, today, publish=publish)
            if DAYS[today.weekday()] == str(s["weekday"]).lower():
                report["weekly"] = weekly(config, today, publish=publish)
    finally:
        if config.provider not in usage.OFFLINE_PROVIDERS and ai.requests_used():
            usage.record(config, "autobrief", ai.requests_used())
    report["requests"] = ai.requests_used()
    return report


def catch_up(config: Config, week_ending: date, *, dry_run: bool = False) -> dict:
    """The weekly check for a week the schedule missed; the briefing is dated the day after."""
    s = settings(config)
    publish = bool(s["auto_publish"]) and not dry_run
    ai.reset_requests()
    ai.set_limit(usage.run_limit(config))
    try:
        weekly_report = weekly(config, week_ending + timedelta(days=1), publish=publish)
    finally:
        if config.provider not in usage.OFFLINE_PROVIDERS and ai.requests_used():
            usage.record(config, "autobrief", ai.requests_used())
    return {"date": weekly_report["date"], "publish": publish, "notes": [], "weekly": weekly_report,
            "requests": ai.requests_used()}


def history(config: Config, today: date) -> list[dict]:
    """What would have been published on each past weekday-run and day with data (nothing is
    written; Gemini drafts count against the daily cap like any run)."""
    s = settings(config)
    data = config.path("data")
    days = sorted(p.stem for p in (data / "spikes").glob("*.json")) if (data / "spikes").is_dir() else []
    if not days:
        return []
    first = date.fromisoformat(days[0])
    target = DAYS.index(str(s["weekday"]).lower())
    out = []
    ai.reset_requests()
    ai.set_limit(usage.run_limit(config))
    try:
        d = first + timedelta(days=1)
        seen_notes: list[dict] = []
        while d <= today:
            for n in notes_preview(config, d, seen_notes):
                out.append(n)
            if d.weekday() == target and d - timedelta(days=7) >= first:
                w = weekly(config, d, publish=False)
                if w["status"] == "manual":  # show what auto would have said, too
                    w = {**weekly(config, d, publish=False, ignore_manual=True), "manual_file": w["file"]}
                out.append(w)
            d += timedelta(days=1)
    finally:
        if config.provider not in usage.OFFLINE_PROVIDERS and ai.requests_used():
            usage.record(config, "autobrief-history", ai.requests_used())
    return out


def notes_preview(config: Config, today: date, seen: list[dict]) -> list[dict]:
    """Like notes() without writing, applying the limits to earlier previews in `seen`."""
    s = settings(config)
    day = today - timedelta(days=1)
    out = []
    for f in sorted(spike_findings(config, day, day), key=lambda f: -f.size):
        week = [n for n in seen if n["date"] >= (today - timedelta(days=6)).isoformat()]
        if sum(1 for n in seen if n["date"] == today.isoformat()) >= int(s["notes_per_day"]) or len(week) >= int(s["notes_per_week"]):
            out.append({"kind": "spike", "date": today.isoformat(), "status": "over_limit", "finding": f.id})
            continue
        url = f"{SITE}/briefing/{today.isoformat()}-spike/"
        d = draft("spike", [f], short(day.isoformat()), url, s)
        item = {"kind": "spike", "date": today.isoformat(), "status": "would_publish", "draft": d.source,
                "problems": d.problems, "rejected": d.rejected, "finding": f.id, "text": render("spike", d, [f], short(day.isoformat())),
                "linkedin": d.linkedin, "url": url}
        seen.append(item)
        out.append(item)
    return out


def notify_items(report: dict) -> list[dict]:
    items = [n for n in report.get("notes", []) if n.get("status") == "published"]
    if (report.get("weekly") or {}).get("status") == "published":
        items.append(report["weekly"])
    return items


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Automatic briefings and spike notes")
    p.add_argument("--date", type=date.fromisoformat, help="pretend today is this UTC date")
    p.add_argument("--dry-run", action="store_true", help="decide and draft, but write nothing")
    p.add_argument("--history", action="store_true", help="show what each past week would have published")
    p.add_argument("--week-ending", type=date.fromisoformat,
                   help="catch up: run the weekly check (and publish) for the 7 days ending this date, any weekday")
    p.add_argument("--notify-file", type=Path, help="write the published items here for tracker.notify")
    p.add_argument("--out", type=Path, help="with --history: write the report (JSON) here")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    config = load_config()
    today = args.date or datetime.now(timezone.utc).date()
    if args.history:
        rows = history(config, today)
        if args.out:
            args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
        for r in rows:
            extra = f" (owner's {r['manual_file']} would win)" if r.get("manual_file") else ""
            print(f"{r.get('date')} {r.get('kind')}: {r.get('status')} {r.get('file', '')} {r.get('draft', '')}{extra}")
        return 0
    if args.week_ending:
        report = catch_up(config, args.week_ending, dry_run=args.dry_run)
    else:
        report = run(config, today, dry_run=args.dry_run)
    if args.notify_file:
        args.notify_file.write_text(json.dumps(notify_items(report), ensure_ascii=False, indent=1))
    w = report["weekly"]
    print(f"autobrief {today} (publish={report['publish']}, {report['requests']} requests): "
          f"weekly={w['status'] if w else 'not today'}; notes={[n['status'] for n in report['notes']]}")
    if not report["publish"]:
        for item in ([w] if w and w.get("text") else []) + [n for n in report["notes"] if n.get("text")]:
            print("\n" + item["text"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
