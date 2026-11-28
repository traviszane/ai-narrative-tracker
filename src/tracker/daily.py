"""The daily pipeline. Run: python -m tracker.daily [--backfill 7]   (or: make daily)

1. Collect yesterday (UTC) for each topic module, or the last N full days with --backfill N.
   Approved launches get launch day + 6 days of reaction, catching up on missed days.
2. Keep keyword matches in English, remove duplicates (by id or URL).
3. Classify in batches through ask(), inside [ai].max_requests_per_run.
4. Write public files (no post text): data/labels/, data/daily/, data/series/.
5. Write raw text (for re-classification) to data/raw/ — gitignored, uploaded as a CI artifact.
6. Write data/spikes/<date>.json and refresh data/launches/candidates.json.

Re-classify saved raw text without collecting again: --from-raw <folder with the raw files>.
"""

from __future__ import annotations

import argparse
import json
import logging
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import ai
from .aggregate import (build_launch_series, build_series, day_totals, public_item, read_json,
                        write_json)
from .candidates import update_candidates
from .classify import Group, classify_groups
from .collect import SourceHealth, collect_day
from .config import Config, load_config
from .http import HttpClient
from .items import clean
from .modules import Launch, Module, load_launches, load_modules
from .sources import build_sources
from .spikes import detect, top_links

log = logging.getLogger("tracker.daily")


def target_days(today: date, backfill: int = 0) -> list[date]:
    """Full UTC days to collect: yesterday, or the last `backfill` days (oldest first)."""
    count = max(backfill, 1)
    return [today - timedelta(days=n) for n in range(count, 0, -1)]


def run(today: date | None = None, *, backfill: int = 0, from_raw: Path | None = None,
        candidates: bool = True, sources: dict | None = None, client: HttpClient | None = None) -> dict:
    config = load_config()
    today = today or datetime.now(timezone.utc).date()
    days = target_days(today, backfill)
    modules = load_modules(config)
    launches = load_launches(config)
    english_only = bool(config.section("collect").get("english_only", True))
    ai.reset_requests()
    health = SourceHealth()
    if from_raw is None:
        client = client or HttpClient(config)
        sources = sources if sources is not None else build_sources(config, client)

    data = config.path("data")
    raw_root = Path(from_raw) if from_raw else config.path("raw")
    groups: list[Group] = []
    meta: dict[str, dict] = {}  # group key -> where to write and per-source status

    def gather(module: Module, matcher, first, queries, day: date, raw_rel: str) -> list[dict]:
        if from_raw is not None:
            return _read_jsonl(raw_root / raw_rel)
        found, status = collect_day(sources, module.sources, queries, day, health)
        items = clean(found, matcher, english_only=english_only)
        for item in items:
            item["focus"] = first(" ".join(item["text"].split()))  # offset in collapsed text
        _write_jsonl(raw_root / raw_rel, items)
        meta_status[raw_rel] = status
        return items

    meta_status: dict[str, dict] = {}

    for module in modules.values():
        if module.kind != "topic":
            continue
        for day in days:
            rel = f"{module.id}/{day.isoformat()}.jsonl"
            items = gather(module, module.matches, module.first_match, module.queries_by_source(), day, rel)
            key = f"{module.id}/{day.isoformat()}"
            groups.append(Group(module=module, key=key, items=items))
            meta[key] = {"module": module, "day": day, "rel": rel, "launch": None}

    launch_module = next((m for m in modules.values() if m.kind == "launches"), None)
    if launch_module and launches:
        for launch, day in launch_days(config, launches, today, days, data):
            rel = f"launches/{launch.id}/{day.isoformat()}.jsonl"
            items = gather(launch_module, launch.matches, launch.first_match, launch.keywords, day, rel)
            key = f"launches/{launch.id}/{day.isoformat()}"
            groups.append(Group(module=launch_module, key=key, items=items,
                                context={"launch": f"{launch.name} ({launch.company})"}))
            meta[key] = {"module": launch_module, "day": day, "rel": rel, "launch": launch}

    stats = classify_groups(groups, config)

    written, kept_previous = [], []
    for group in groups:
        m = meta[group.key]
        module, day, launch = m["module"], m["day"], m["launch"]
        status = meta_status.get(m["rel"], {"raw": "from_raw"})
        sub = f"{module.id}/{launch.id}" if launch else module.id
        previous = read_json(data / "daily" / sub / f"{day.isoformat()}.json")
        if previous and degraded(status, previous.get("sources") or {}):
            log.warning("%s: keeping the earlier file; this run had fewer working sources %s",
                        group.key, status)
            kept_previous.append(group.key)
            continue
        public = [public_item(i) for i in group.items]
        write_json(data / "labels" / sub / f"{day.isoformat()}.json", public)
        extra = {"launch": launch.id, "launch_day": (day - launch.date).days} if launch else None
        totals = day_totals(module, group.items, day=day.isoformat(), sampled=group.sampled,
                            sources=status, extra=extra)
        written.append(write_json(data / "daily" / sub / f"{day.isoformat()}.json", totals))

    series = {}
    for module in modules.values():
        if module.kind == "topic":
            series[module.id] = build_series(data / "daily" / module.id, module.id)
            write_json(data / "series" / f"{module.id}.json", series[module.id])
    if launch_module:
        write_json(data / "series" / "launches.json",
                   build_launch_series(data / "daily" / "launches", launches))

    spike_files = []
    for day in days:
        spike_files.append(write_spikes(config, modules, series, day, data))

    candidate_info = None
    if candidates and from_raw is None and launch_module:
        try:
            payload = update_candidates(config, client, launch_module, launches, today)
            candidate_info = {"count": len(payload["candidates"]), "errors": payload["errors"]}
        except Exception as exc:  # candidates are a side job; never fail the run for them
            log.exception("candidates failed")
            candidate_info = {"error": str(exc)}

    summary = {
        "run_date": today.isoformat(),
        "days": [d.isoformat() for d in days],
        "provider": config.provider,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "gemini_requests": ai.requests_used(),
        "request_cap": config.max_requests,
        "classification": {"batches_ok": stats.batches_ok, "batches_failed": stats.batches_failed,
                           "stopped": stats.stopped, "errors": stats.errors[:20]},
        "sources": health.summary(),
        "groups": [{"key": g.key, "collected": len(g.items), "sampled": g.sampled,
                    "classified": sum(1 for i in g.items if i.get("off_topic") is not None),
                    "off_topic": sum(1 for i in g.items if i.get("off_topic")),
                    "by_source": _by_source(g.items)} for g in groups],
        "off_topic_rate": off_topic_rates(groups),
        "kept_previous": kept_previous,
        "spikes": [str(p.relative_to(data)) for p in spike_files],
        "candidates": candidate_info,
    }
    stamp = datetime.now(timezone.utc).strftime("%H%M%S")
    write_json(data / "runs" / f"{today.isoformat()}-{stamp}.json", summary)  # one file per run
    return summary


def degraded(new: dict[str, str], old: dict[str, str]) -> bool:
    """True if a source that worked for this day before failed now (a re-classification from
    raw files, status {"raw": "from_raw"}, is never degraded)."""
    if "raw" in new:
        return False
    return any(state == "ok" and new.get(name) != "ok" for name, state in old.items())


def launch_days(config: Config, launches: dict[str, Launch], today: date, days: list[date],
                data: Path) -> list[tuple[Launch, date]]:
    """Reaction days to collect: inside each launch's window, already over, at most 7 days back,
    and either part of this run or never collected yet (catch-up after a late approval)."""
    window_days = int(config.section("launches").get("reaction_days", 7))
    oldest = today - timedelta(days=7)
    wanted = set(days)
    out = []
    for launch in launches.values():
        for day in launch.window(window_days):
            if not oldest <= day < today:
                continue
            done = (data / "daily" / "launches" / launch.id / f"{day.isoformat()}.json").is_file()
            if day in wanted or not done:
                out.append((launch, day))
    return out


def write_spikes(config: Config, modules: dict[str, Module], series: dict[str, dict], day: date,
                 data: Path) -> Path:
    settings = config.section("spikes")
    limit = int(settings.get("top_links", 5))
    found, checked = [], {}
    for module_id, s in series.items():
        spikes, baseline = detect(s["days"], day, settings)
        checked[module_id] = {"baseline_days": baseline,
                              "enough_history": baseline >= int(settings.get("min_baseline_days", 5))}
        if not spikes:
            continue
        items = read_json(data / "labels" / module_id / f"{day.isoformat()}.json", []) or []
        for spike in spikes:
            spike["module"] = module_id
            spike["links"] = top_links(items, spike["field"], spike["label"], limit)
            found.append(spike)
    found.sort(key=lambda s: (s["ratio"] or 0, s["count"]), reverse=True)
    return write_json(data / "spikes" / f"{day.isoformat()}.json", {
        "date": day.isoformat(),
        "rule": {k: settings.get(k) for k in ("baseline_days", "min_baseline_days", "min_count", "ratio", "z")},
        "checked": checked,
        "spikes": found,
    })


def off_topic_rates(groups: list[Group]) -> dict[str, dict]:
    """Per source: labeled items, how many were off topic, and the rate."""
    out: dict[str, dict] = {}
    for g in groups:
        for i in g.items:
            if i.get("off_topic") is None:
                continue
            row = out.setdefault(i["source"], {"labeled": 0, "off_topic": 0})
            row["labeled"] += 1
            row["off_topic"] += int(i["off_topic"])
    for row in out.values():
        row["rate"] = round(row["off_topic"] / row["labeled"], 4) if row["labeled"] else 0.0
    return dict(sorted(out.items()))


def _by_source(items: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in items:
        out[i["source"]] = out.get(i["source"], 0) + 1
    return dict(sorted(out.items()))


def _write_jsonl(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items))


def _read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        log.warning("no raw file %s", path)
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--backfill", type=int, default=0, metavar="N",
                        help="collect the last N full days instead of just yesterday")
    parser.add_argument("--date", type=date.fromisoformat, help="pretend today is this UTC date")
    parser.add_argument("--from-raw", type=Path, metavar="DIR",
                        help="re-classify raw files from DIR (e.g. a downloaded artifact) instead of collecting")
    parser.add_argument("--no-candidates", action="store_true", help="skip the launch candidate suggester")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    summary = run(args.date, backfill=args.backfill, from_raw=args.from_raw,
                  candidates=not args.no_candidates)
    print(format_summary(summary))
    return 0


def format_summary(s: dict) -> str:
    lines = [f"Run {s['run_date']} ({s['provider']}): days {s['days'][0]}..{s['days'][-1]}",
             f"Model requests: {s['gemini_requests']} / cap {s['request_cap']}"]
    if s.get("kept_previous"):
        lines.append(f"Kept earlier files (fewer working sources this run): {', '.join(s['kept_previous'])}")
    if s["classification"]["stopped"]:
        lines.append(f"Classification stopped early: {s['classification']['stopped']}")
    for name, info in s["sources"].items():
        lines.append(f"Source {name}: {info['status']} ({info['ok_queries']} ok, {info['error_count']} errors)")
    for name, row in s.get("off_topic_rate", {}).items():
        lines.append(f"Off-topic {name}: {row['off_topic']}/{row['labeled']} = {row['rate']:.1%}")
    for g in s["groups"]:
        lines.append(f"  {g['key']}: {g['collected']} collected, {g['classified']} labeled, "
                     f"{g['off_topic']} off-topic {g['by_source']}")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
