"""Draft the weekly briefing with Gemini, for Travis to edit before it goes live.

Run: python -m tracker.briefing [--date YYYY-MM-DD] [--days 7] [--facts-only]

1. Collect the period's facts from the public data files only (series and spikes: counts, shares,
   labels; never post text), with every number pre-formatted.
2. One ask() call ("draft_briefing"): a title and a Markdown body in Travis's voice, using only
   those numbers.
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
from .config import Config, load_config
from .mood import period as mood_period
from .web import findings
from .web.findings import FRAMING_NAMES, WHERE_NAMES

SITE = "https://eyesonai.traviszane.com"
DRAFT_MARK = "<!-- AI draft: edit before merging. Delete this line when it reads like you. -->"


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

    launches = (read_json(data / "series" / "launches.json", {}) or {}).get("launches", {})
    facts["launches"] = [{"name": l["name"], "company": l["company"], "date": l["date"], "claims": l["claims"],
                          "reactions_labeled": (l.get("totals") or {}).get("classified", 0)}
                         for l in launches.values() if start.isoformat() <= l["date"] <= end.isoformat()
                         or any(start.isoformat() <= d["date"] <= end.isoformat() for d in l.get("days", []))]

    spikes = []
    for path in sorted((data / "spikes").glob("*.json")) if (data / "spikes").is_dir() else []:
        if start.isoformat() <= path.stem <= end.isoformat():
            for s in (read_json(path, {}) or {}).get("spikes", []):
                spikes.append({"date": path.stem, "module": s["module"], "what": f"{s['field']}: {s['label']}",
                               "count": s["count"], "usual": s["baseline_mean"]})
    facts["spikes"] = spikes
    return facts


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


def fix_links(text: str, facts: dict) -> tuple[str, list[str]]:
    """Every link must be one of the site's own (facts["links"]). A link to the same page on a
    misspelled host is corrected; anything else is flagged."""
    allowed = set(facts["links"].values())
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


def write_draft(folder: Path, day: date, result: dict) -> Path:
    path = folder / f"{day.isoformat()}.md"
    body = result["body"].strip()
    body = re.sub(r"^#\s+.*\n+", "", body)  # the title line is ours
    path.write_text(f"# {result['title'].strip()}\n\n{DRAFT_MARK}\n\n{body}\n")
    return path


def pr_body(path: Path, facts: dict, flagged: list[str], requests: int) -> str:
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
    result["body"], bad_links = fix_links(result["body"], facts)
    path = write_draft(folder, today, result)
    flagged = unverified_numbers(result["title"] + "\n" + result["body"], facts) + bad_links
    if args.pr_body:
        args.pr_body.write_text(pr_body(path.relative_to(config.root), facts, flagged, ai.requests_used()))
    print(f"Wrote {path}" + (f" (check numbers: {', '.join(flagged)})" if flagged else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
