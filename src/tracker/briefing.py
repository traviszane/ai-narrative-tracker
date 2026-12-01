"""Draft the weekly briefing with Gemini, for Travis to edit before it goes live.

Run: python -m tracker.briefing [--date YYYY-MM-DD] [--days 7] [--facts-only]

1. Collect the period's facts from the public data files only (series and spikes: counts, shares,
   labels; never post text), with every number pre-formatted.
2. One ask() call ("draft_briefing"): headline, synthesis, takeaway and a Signal of the Week pick,
   written as a strategist's analysis, using only those numbers. The code assembles the four
   parts under fixed headings; with no pick it leaves TASTEMAKER_PLACEHOLDER for Travis.
3. Check every number in the draft against the facts. Anything that doesn't match is listed for
   review, never silently published.
4. Write briefings/<date>.md (marked as an AI draft) and a PR description. The weekly workflow
   opens a pull request; nothing goes live until Travis edits and merges it (rule 6).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import ai, usage
from .aggregate import read_json
from . import launches
from .config import Config, load_config
from .mood import period as mood_period
from .web import findings
from .web.findings import FRAMING_NAMES, WHERE_NAMES

SITE = "https://eyesonai.traviszane.com"
DRAFT_MARK = "<!-- AI draft: edit before merging. Delete this line when it reads like you. -->"
TASTEMAKER_PLACEHOLDER = "<!-- TASTEMAKER PICK: Add 1 high-craft AI launch, campaign, or tool from this week -->"
POSITIVE_VERDICTS = ("Mostly positive", "Leaning positive")


def _p(v: float | None, digits: int = 1) -> str | None:
    return None if v is None else f"{v * 100:.{digits}f}%"


def _window(rows: list[dict], start: date, end: date) -> list[dict]:
    return [r for r in rows if start.isoformat() <= r["date"] <= end.isoformat()]


def collect_facts(config: Config, end: date, days: int = 7) -> dict:
    """Everything the draft may say, as numbers already formatted for print."""
    data = config.path("data")
    start = end - timedelta(days=days - 1)
    prev_start, prev_end = start - timedelta(days=days), start - timedelta(days=1)
    facts: dict = {"period": {"start": start.isoformat(), "end": end.isoformat(), "days": days,
                              "label": findings.span([start.isoformat(), end.isoformat()])},
                   "links": {"home": SITE, "mood": f"{SITE}/mood/", "bubble": f"{SITE}/bubble/",
                             "slop": f"{SITE}/slop/", "launches": f"{SITE}/launches/",
                             "methodology": f"{SITE}/methodology/"}}

    mood = read_json(data / "series" / "mood.json", {}) or {}
    rows = _window(mood.get("days", []), start, end)
    total = sum(r.get("total_items") or 0 for r in rows)
    if total:
        fr = {f: sum(r["counts"]["framing"][f] for r in rows) for f in FRAMING_NAMES}
        se = {s: sum(r["counts"]["sentiment"][s] for r in rows) for s in ("positive", "negative", "neutral")}
        prev = _window(mood.get("days", []), prev_start, prev_end)
        ptotal = sum(r.get("total_items") or 0 for r in prev)
        ids = list(rows[-1].get("topics", {}))
        per = mood_period(rows, ids, config.min_labeled)
        facts["mood"] = {
            "posts_sampled": f"{total:,}",
            "doom_share": _p(fr["doom"] / total), "utopia_share": _p(fr["utopia"] / total),
            "previous_period_doom_share": _p(sum(r["counts"]["framing"]["doom"] for r in prev) / ptotal) if ptotal else None,
            "previous_period_utopia_share": _p(sum(r["counts"]["framing"]["utopia"] for r in prev) / ptotal) if ptotal else None,
            "days_doom_outweighed_utopia": f"{sum(1 for r in rows if (r.get('doom_utopia_balance') or 0) > 0)} of {len(rows)}",
            "framing_shares": {FRAMING_NAMES[f]: _p(c / total) for f, c in fr.items()},
            "sentiment_shares": {s: _p(c / total) for s, c in se.items()},
            "topics": [{"topic": t["name"], "posts_labeled": t["labeled"],
                        "negative": _p(t["shares"]["sentiment"]["negative"]),
                        "positive": _p(t["shares"]["sentiment"]["positive"]),
                        "doom": _p(t["doom_share"]), "utopia": _p(t["utopia_share"]),
                        "main_framing": FRAMING_NAMES[max(t["counts"]["framing"], key=t["counts"]["framing"].get)]}
                       for t in per.values() if t["enough_data"]],
            "topics_without_enough_data": [t["name"] for t in per.values() if not t["enough_data"]],
            "note": "Company topics describe how a company is talked about, never a ranking or a quality score.",
        }

    bubble = read_json(data / "series" / "bubble.json", {}) or {}
    rows = _window(bubble.get("days", []), start, end)
    stance = {s: sum((r.get("labels") or {}).get("stance", {}).get(s, 0) for r in rows) for s in findings.STANCES}
    subject = {s: sum((r.get("labels") or {}).get("subject", {}).get(s, 0) for r in rows) for s in findings.SUBJECTS}
    n = sum(stance.values()) or sum(r.get("classified") or 0 for r in rows)
    if n:
        top = max((s for s in subject if s != "other"), key=subject.get)
        facts["bubble"] = {
            "posts": f"{sum((r.get('on_topic') or r.get('collected') or 0) for r in rows):,}",
            "stance_shares": {s: _p(c / n) for s, c in stance.items()},
            "skeptics_per_booster": f"{stance['skeptic'] / stance['booster']:.0f} to 1" if stance["booster"] else None,
            "top_subject": top, "top_subject_share": _p(subject[top] / n)}

    slop = read_json(data / "series" / "slop.json", {}) or {}
    rows = _window(slop.get("days", []), start, end)
    where = {k: sum((r.get("labels") or {}).get("where", {}).get(k, 0) for r in rows) for k in WHERE_NAMES}
    m = sum(where.values())
    if m:
        facts["slop"] = {"posts": f"{sum((r.get('on_topic') or r.get('collected') or 0) for r in rows):,}",
                         "where_shares": {WHERE_NAMES[k]: _p(c / m) for k, c in where.items()}}

    rows = [r for r in launches.listed(launches.read_state(config), start.isoformat())
            if r["date"] <= end.isoformat()]
    facts["launches"] = [_launch_fact(r) for r in rows[:12]]
    good = [r for r in rows if (r.get("analysis") or {}).get("verdict") in POSITIVE_VERDICTS
            and (r.get("analysis") or {}).get("shares")]
    good.sort(key=lambda r: -r["analysis"]["shares"]["positive"])
    facts["signal_candidates"] = [{"id": r["id"], **_launch_fact(r)} for r in good[:2]]

    spikes = []
    for path in sorted((data / "spikes").glob("*.json")) if (data / "spikes").is_dir() else []:
        if start.isoformat() <= path.stem <= end.isoformat():
            for s in (read_json(path, {}) or {}).get("spikes", []):
                spikes.append({"date": path.stem, "module": s["module"], "what": f"{s['field']}: {s['label']}",
                               "count": s["count"], "usual": s["baseline_mean"]})
    facts["spikes"] = spikes
    return facts


def _launch_fact(r: dict) -> dict:
    a = r.get("analysis") or {}
    counts = a.get("counts") or {}
    return {"company": r["company"], "name": r["name"], "date": findings.short(r["date"]),
            "kind": r.get("kind"), "summary": r.get("summary"),
            "hacker_news_points": f"{r.get('attention', 0):,}",
            "reaction": ({"verdict": a["verdict"], "posts_labeled": a["labeled"],
                          "positive": counts.get("positive"), "negative": counts.get("negative"),
                          "neutral_or_mixed": counts.get("mixed"),
                          "summary": a.get("reaction_summary")} if a.get("shares") else "not enough data yet")}


def signal_link(facts: dict, launch_id: str, config: Config) -> str | None:
    rec = launches.read_state(config).get(launch_id) or {}
    if (rec.get("official") or {}).get("url"):
        return rec["official"]["url"]
    hn = sorted((m for m in rec.get("members", []) if m.get("source") == "hn"), key=lambda m: -(m.get("points") or 0))
    return next((m["url"] for m in hn if m.get("url") and m["url"] != m.get("hn_url")), None)


BANNED = ["delve", "tapestry", "testament", "navigate", "landscape", "realm", "journey", "embark",
          "unlock", "unleash", "elevate", "empower", "foster", "resonate", "leverage", "seamless",
          "robust", "vibrant", "nuanced", "multifaceted", "profound", "transformative", "pivotal",
          "crucial", "game-changer", "game changer", "paradigm", "synergy", "fast-paced",
          "in a world where", "in an era of", "proving that", "showing that", "speaks volumes",
          "a reminder that", "more than just", "not just", "at the end of the day", "ultimately",
          "let's dive", "here's the thing", "buckle up", "honestly", "truly", "deeply", "incredibly"]
_NOT_X = re.compile(r"\b(it'?s|this is)( not|n'?t) (just )?[^.]{1,60}[,;—-]+ (it'?s|but)\b", re.I)
_SPELLED = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)\b"
                      r"(?= (to|of|out|percent|times)\b)", re.I)


def style_issues(text: str) -> list[str]:
    """Banned phrases, "it's not X, it's Y", and spelled-out numbers, for the PR checklist."""
    low = text.lower()
    hits = [f'"{w}"' for w in BANNED if re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", low)]
    hits += [f'"{m.group(0)}"' for m in _NOT_X.finditer(text)]
    hits += [f'"{m.group(0)}" (use digits)' for m in _SPELLED.finditer(text)]
    return hits


def tidy_numbers(text: str) -> str:
    """"38.9 percent" -> "38.9%", "nine to one" -> "9 to 1"."""
    text = re.sub(r"(\d(?:[\d,]*\d)?(?:\.\d+)?) percent\b", r"\1%", text)
    return re.sub(r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve) to one\b",
                  lambda m: f"{_WORDS[m.group(1).lower()]} to 1", text, flags=re.I)


_WORDS = {w: n for n, w in enumerate("two three four five six seven eight nine ten eleven twelve".split(), 2)}


NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|\d+(?:\.\d+)?%?")
LINK = re.compile(r"\]\((https?://[^)\s]+)\)")


def unverified_numbers(text: str, facts: dict) -> list[str]:
    """Numbers in the draft that don't appear anywhere in the facts (dates and years excluded)."""
    known = set(NUMBER.findall(json.dumps(facts, ensure_ascii=False)))
    known |= {k.rstrip("%") for k in known}
    out = []
    for token in NUMBER.findall(text):
        bare = token.rstrip("%")
        if token in known or bare in known or re.fullmatch(r"(19|20)\d\d", bare):
            continue
        if bare.isdigit() and int(bare) <= 31:  # days of the month, "7 days", "3 of 7"...
            continue
        out.append(token)
    return sorted(set(out))


def fix_links(text: str, facts: dict, extra: list[str] | None = None) -> tuple[str, list[str]]:
    """Every link must be one of the site's own (facts["links"]). A link to the same page on a
    misspelled host is corrected; anything else is flagged."""
    allowed = set(facts["links"].values()) | set(extra or [])
    by_path = {re.sub(r"^https?://[^/]+", "", u) or "/": u for u in allowed}
    flagged = []

    def repl(m: re.Match) -> str:
        url = m.group(1)
        if url in allowed or url.rstrip("/") + "/" in allowed:
            return m.group(0)
        path = re.sub(r"^https?://[^/]+", "", url) or "/"
        if path in by_path:
            return f"]({by_path[path]})"
        flagged.append(url)
        return m.group(0)
    return LINK.sub(repl, text), flagged


def draft(config: Config, facts: dict) -> dict:
    return ai.ask("draft_briefing", {"facts": json.dumps(facts, ensure_ascii=False, indent=1),
                                     "period": facts["period"]["label"]}, "draft_briefing")


def assemble(result: dict, facts: dict, config: Config) -> tuple[str, str]:
    """(title, Markdown body) from the four parts. The signal must be one of the candidates;
    otherwise the placeholder goes in for Travis's own pick."""
    def clean(text: str) -> str:
        return re.sub(r"^#+\s+.*\n+", "", text.strip())  # headings are ours
    ids = {c["id"]: c for c in facts.get("signal_candidates", [])}
    pick = ids.get(result.get("signal_id") or "")
    if pick and result.get("signal_text", "").strip():
        link = signal_link(facts, pick["id"], config)
        name = f"[{pick['name']}]({link})" if link else pick["name"]
        signal = f"**{pick['company']}: {name}.** {clean(result['signal_text'])}"
    else:
        signal = TASTEMAKER_PLACEHOLDER
    body = (f"{clean(result['synthesis'])}\n\n## What this means for AI teams\n\n{clean(result['takeaway'])}"
            f"\n\n## Signal of the week\n\n{signal}")
    return tidy_numbers(result["headline"].strip()), tidy_numbers(body)


def write_draft(folder: Path, day: date, title: str, body: str) -> Path:
    path = folder / f"{day.isoformat()}.md"
    path.write_text(f"# {title}\n\n{DRAFT_MARK}\n\n{body}\n")
    return path


def pr_body(path: Path, facts: dict, flagged: list[str], requests: int, style: list[str] | None = None) -> str:
    lines = [f"Draft of this week's briefing ({facts['period']['label']}), written by Gemini from the "
             f"site's public numbers. **Nothing is published until you merge.**", "",
             "**To publish:** edit `" + path.as_posix() + "` (on GitHub: Files changed → ⋯ → Edit file), "
             "delete the `AI draft` line, then merge. The site rebuilds in about two minutes.", "",
             "**To skip this week:** close the pull request.", ""]
    if flagged:
        lines += ["**Check these numbers:** they don't match the week's facts exactly: "
                  + ", ".join(f"`{f}`" for f in flagged), ""]
    else:
        lines += ["Every number in the draft matches the week's facts.", ""]
    if style:
        lines += ["**Rewrite these (banned phrasing):** " + ", ".join(style), ""]
    lines += ["**Signal of the week:** if the draft has the `TASTEMAKER PICK` placeholder, replace it "
              "with your own pick (a well-made AI launch, campaign or tool) or delete the section.", ""]
    lines += ["Still read it for meaning: the check can't tell whether a number is attached to the "
              "right thing (e.g. a share of all posts described as a share of skeptics).", ""]
    lines += [f"Gemini requests used: {requests}.", "",
              "<details><summary>The facts the draft was written from</summary>", "",
              "```json", json.dumps(facts, ensure_ascii=False, indent=1), "```", "</details>"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Draft the weekly Eyes on AI briefing")
    parser.add_argument("--date", type=date.fromisoformat, help="briefing date (default: today, UTC)")
    parser.add_argument("--days", type=int, default=7, help="period length (7 = weekly, 30 = monthly)")
    parser.add_argument("--facts-only", action="store_true", help="print the facts and stop (no AI call)")
    parser.add_argument("--pr-body", type=Path, help="also write a pull-request description here")
    args = parser.parse_args(argv)

    config = load_config()
    today = args.date or datetime.now(timezone.utc).date()
    end = today - timedelta(days=1)  # the last complete day
    facts = collect_facts(config, end, args.days)
    if args.facts_only:
        print(json.dumps(facts, ensure_ascii=False, indent=1))
        return 0
    if "mood" not in facts and "bubble" not in facts:
        print("No data for this period; nothing to draft.", file=sys.stderr)
        return 1
    folder = config.root / "briefings"
    target = folder / f"{today.isoformat()}.md"
    if target.exists():
        print(f"{target} already exists; not overwriting.", file=sys.stderr)
        return 1

    ai.reset_requests()
    ai.set_limit(usage.run_limit(config))
    try:
        result = draft(config, facts)
    except ai.RequestCapReached as exc:
        print(f"Not drafted: {exc}. Try again tomorrow (UTC).", file=sys.stderr)
        return 2
    finally:
        if config.provider not in usage.OFFLINE_PROVIDERS and ai.requests_used():
            usage.record(config, "briefing", ai.requests_used())
    title, body = assemble(result, facts, config)
    picks = [u for c in facts.get("signal_candidates", []) if (u := signal_link(facts, c["id"], config))]
    body, bad_links = fix_links(body, facts, picks)
    path = write_draft(folder, today, title, body)
    flagged = unverified_numbers(title + "\n" + body, facts) + bad_links
    style = style_issues(title + "\n" + body)
    if args.pr_body:
        args.pr_body.write_text(pr_body(path.relative_to(config.root), facts, flagged, ai.requests_used(), style))
    print(f"Wrote {path}" + (f" (check numbers: {', '.join(flagged)})" if flagged else "")
          + (f" (style: {', '.join(style)})" if style else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
