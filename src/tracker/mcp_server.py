"""Local MCP server (stdio) with read-only tools over the committed data files.

Run: python -m tracker.mcp_server  (or: make mcp)

Add a tool: write a function, decorate it with @mcp.tool(), give it type hints and a
docstring (the docstring is what the agent sees). Mark it read-only if it changes nothing.
"""

from __future__ import annotations

from datetime import datetime, timezone

from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from .aggregate import read_json
from .config import load_config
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
def get_launch_scorecard(launch_id: str) -> dict:
    """Scorecard for one approved launch: its key claims, then 7 days of reaction by theme
    (price, speed, coding, refusals, benchmarks, availability, other) and sentiment
    (positive, negative, mixed). Lists known launch ids if `launch_id` is unknown."""
    data = load_config().path("data")
    series = read_json(data / "series" / "launches.json", {"launches": {}}) or {"launches": {}}
    launches = series.get("launches", {})
    if launch_id not in launches:
        return {"error": f"unknown launch_id {launch_id!r}", "known": sorted(launches)}
    entry = launches[launch_id]
    totals = entry.get("totals", {})
    matrix = (totals.get("matrix") or {}).get("counts", {})
    themes = {}
    for theme, row in matrix.items():
        n = sum(row.values())
        themes[theme] = {"posts": n, **row,
                         "net": round((row.get("positive", 0) - row.get("negative", 0)) / n, 3) if n else None}
    return {
        "launch_id": launch_id,
        "name": entry.get("name"),
        "company": entry.get("company"),
        "date": entry.get("date"),
        "url": entry.get("url"),
        "claims": entry.get("claims", []),
        "days_tracked": len(entry.get("days", [])),
        "collected": totals.get("collected", 0),
        "off_topic": totals.get("off_topic", 0),
        "posts": _first(totals.get("on_topic"), totals.get("collected", 0)),
        "classified": totals.get("classified", 0),
        "themes": themes,
        "daily": [{"date": d["date"], "posts": _first(d.get("on_topic"), d.get("collected")),
                   "off_topic": d.get("off_topic", 0), "classified": d.get("classified")}
                  for d in entry.get("days", [])],
    }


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
