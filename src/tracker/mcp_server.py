"""Local MCP server (stdio) with read-only tools over the committed data files.

Run: python -m tracker.mcp_server  (or: make mcp)

Add a tool: write a function, decorate it with @mcp.tool(), give it type hints and a
docstring (the docstring is what the agent sees). Mark it read-only if it changes nothing.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from . import claims
from .aggregate import read_json
from .config import load_config
from .launches import listed, read_state
from .mood import period as mood_period

mcp = MCPServer("tracker")
READ_ONLY = ToolAnnotations(readOnlyHint=True)
MAX_DAYS = 365


def _days(days: int) -> int:
    return max(1, min(int(days), MAX_DAYS))


def _series(module_id: str, days: int) -> dict:
    data = load_config().path("data")
    series = read_json(data / "series" / f"{module_id}.json", {"days": []}) or {"days": []}
    rows = series.get("days", [])[-_days(days):]
    return {"module": module_id, "updated": series.get("updated"), "days": rows}


@mcp.tool(annotations=READ_ONLY)
def get_status() -> dict:
    """Report what is in the project's data/ folder: file count, total size and each file."""
    data_dir = load_config().path("data")
    files = []
    if data_dir.is_dir():
        for path in sorted(p for p in data_dir.rglob("*") if p.is_file()):
            rel = path.relative_to(data_dir)
            if path.name.startswith(".") or rel.parts[0] == "raw":
                continue
            stat = path.stat()
            files.append({
                "path": rel.as_posix(),
                "bytes": stat.st_size,
                "modified": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds"),
            })
    return {"data_dir": str(data_dir), "file_count": len(files),
            "total_bytes": sum(f["bytes"] for f in files), "files": files}


@mcp.tool(annotations=READ_ONLY)
def get_trend_spikes(days: int = 7) -> dict:
    """Spikes from the last `days` days (newest first): labels or volumes well above their
    14-day baseline, with the top links behind each. Counts and links only, never post text."""
    folder = load_config().path("data") / "spikes"
    files = sorted(folder.glob("*.json"))[-_days(days):] if folder.is_dir() else []
    out = []
    for path in reversed(files):
        payload = read_json(path, {}) or {}
        out.append({"date": payload.get("date"), "spikes": payload.get("spikes", []),
                    "checked": payload.get("checked", {})})
    return {"days": out, "spike_count": sum(len(d["spikes"]) for d in out)}


@mcp.tool(annotations=READ_ONLY)
def get_slop_index(days: int = 30) -> dict:
    """Slop Index for the last `days` days: daily post counts and where people report AI slop
    (search, feeds, marketing, books_and_art, code, customer_support, other), as counts and shares."""
    series = _series("slop", days)
    series["days"] = [_compact(d, "where") for d in series["days"]]
    return series


@mcp.tool(annotations=READ_ONLY)
def get_bubble_meter(days: int = 30) -> dict:
    """Bubble Meter for the last `days` days: daily post counts, stance (skeptic, booster,
    analysis, joke, other) and subject (valuations, capex, jobs, capabilities, other) shares, plus
    a skeptic-minus-booster score per day (-1 = all boosters, +1 = all skeptics)."""
    series = _series("bubble", days)
    rows = []
    for d in series["days"]:
        row = _compact(d, "stance", "subject")
        stance = (d.get("shares") or {}).get("stance", {})
        row["skeptic_minus_booster"] = round(stance.get("skeptic", 0) - stance.get("booster", 0), 4)
        rows.append(row)
    series["days"] = rows
    return series


@mcp.tool(annotations=READ_ONLY)
def get_launches(days: int = 30, company: str | None = None) -> dict:
    """Recent AI announcements and launches (newest first): date, company, name, kind, link,
    Gemini's short summary, and the public reaction: sentiment counts (positive, negative,
    mixed), shares and a verdict when at least the minimum sample was labeled, a one-line read of
    the reaction, and links to the main conversations. Optional `company` filter (e.g. "OpenAI")."""
    config = load_config()
    since = (datetime.now(timezone.utc).date() - timedelta(days=max(days, 1))).isoformat()
    rows = [r for r in listed(read_state(config), since)
            if company is None or r["company"].lower() == company.lower()]
    out = []
    for r in rows:
        a = r.get("analysis") or {}
        out.append({
            "date": r["date"], "company": r["company"], "name": r["name"], "kind": r["kind"],
            "url": (r.get("official") or {}).get("url") or (r["members"][0]["url"] if r["members"] else None),
            "official": bool(r.get("official")), "summary": r.get("summary"),
            "reaction": {"status": a.get("status"), "analyzed": a.get("analyzed"), "labeled": a.get("labeled", 0),
                         "counts": a.get("counts"), "shares": a.get("shares"), "verdict": a.get("verdict"),
                         "summary": a.get("reaction_summary"),
                         "note": None if a.get("shares") else f"not enough data (under {config.min_labeled} labeled posts)"},
            "conversations": r.get("conversations", []),
            "hn_points": r.get("attention", 0),
        })
    return {"days": days, "company": company, "launches": out}


@mcp.tool(annotations=READ_ONLY)
def get_ai_mood(days: int = 7, topic: str | None = None) -> dict:
    """AI Mood Index for the last `days` days: sentiment (positive, negative, neutral) and framing
    (doom, utopia, economic, everyday, regulation_ethics) per topic, plus daily doom share,
    utopia share and doom-vs-utopia balance ((doom - utopia) / total items). Optionally one
    `topic` (e.g. "openai", "agi"). Shares are given only for topics with enough labeled items in
    the period (otherwise "not enough data"). Company topics measure tracked conversation volume
    and framing, never rankings or product quality."""
    config = load_config()
    series = read_json(config.path("data") / "series" / "mood.json", {"days": []}) or {"days": []}
    rows = series.get("days", [])[-_days(days):]
    min_labeled = config.min_labeled
    known = sorted({t for d in rows for t in d.get("topics", {})})
    if topic is not None and topic not in known:
        return {"error": f"unknown topic {topic!r}", "known": known}
    ids = [topic] if topic else known
    daily = []
    for d in rows:
        row = {k: d.get(k) for k in ("date", "sample_size", "total_items", "doom_share",
                                     "utopia_share", "doom_utopia_balance")}
        if topic:
            t = d.get("topics", {}).get(topic, {})
            row.update({k: t.get(k) for k in ("labeled", "shares", "doom_share", "utopia_share",
                                              "doom_utopia_balance", "enough_data")})
            row["total_items"] = t.get("labeled")
        daily.append(row)
    return {
        "days": len(rows),
        "min_labeled": min_labeled,
        "definitions": series.get("definitions", {}),
        "note": "Company topics measure tracked conversation volume and framing, not rankings or quality.",
        "topics": mood_period(rows, ids, min_labeled),
        "daily": daily,
    }


@mcp.tool(annotations=READ_ONLY)
def test_claim(measure: str, subject: str = "all", more: bool = True, against: str = "share:50", days: int = 30) -> dict:
    """Test a claim about how people talk about AI, with a margin of error. It reads: `measure` makes up
    more (or less, more=False) of the talk about `subject` than `against`. `against` is
    "topic:<subject>", "measure:<measure>", "before" (the period just before) or "share:<percent>".
    `days` is 7, 30 or 0 (all). Subjects: all, ai_general, agi, ai_startups, data_centers, ai_jobs,
    openai, anthropic, google_gemini, meta_ai, xai_grok, bubble, slop. Measures: negative, positive,
    neutral, doom, utopia, economic, everyday, regulation; for bubble also skeptic, booster, analysis,
    joke, valuations, capex, jobs, capabilities; for slop also art, feeds, marketing, code, search,
    support. Verdicts: yes, no (both hold by two AI readers' labels), leans-yes, leans-no (clear by our
    labels, not by the second reader's), unclear (too close to call), none (too few posts). It describes posts on a few sites, not public opinion or product quality."""
    tab, _ = claims.table(load_config().path("data"))
    c = claims.Claim("", measure, subject, more, against, days)
    problem = claims.problem(tab, c)
    if problem:
        return {"error": problem}
    r = claims.test(tab, c)
    if r["verdict"] == "none":
        return {"verdict": "none", "why": f"needs {tab['min_posts']} labeled posts on each side"}
    gap = lambda d: d and {"gap_points": round(d.value * 100, 1), "margin_points": round(d.margin() * 100, 1)}
    return {"verdict": claims.shown(r), "answer": claims.sentence(tab, c, r), **gap(r["d"]),
            "posts": [r["a"].n, r["b"].n],
            "checks": [{"on": k["name"], "verdict": k["verdict"], **(gap(k["d"]) or {})} for k in r["checks"]],
            "link": f"https://eyesonai.traviszane.com/claims/#{c.slug}"}


def _compact(day: dict, *fields: str) -> dict:
    shares = day.get("shares") or {}
    estimated = day.get("estimated") or {}
    return {
        "date": day.get("date"),
        "posts": _first(day.get("on_topic"), day.get("collected")),  # off-topic posts excluded
        "collected": day.get("collected"),
        "off_topic": day.get("off_topic", 0),
        "classified": day.get("classified"),
        "by_source": day.get("by_source"),
        **{f: {"shares": shares.get(f, {}), "estimated": estimated.get(f, {})} for f in fields},
    }


def _first(*values):
    return next((v for v in values if v is not None), None)


def main() -> None:
    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
