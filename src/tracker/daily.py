"""The daily pipeline. Run: python -m tracker.daily [--backfill 7]   (or: make daily)

1. Collect yesterday (UTC) for each topic module, or the last N full days with --backfill N.
2. Keep keyword matches in English, remove duplicates (by id or URL).
3. Classify in batches through ask(), inside [ai].max_requests_per_run.
4. Write public files (no post text): data/labels/, data/daily/, data/series/.
5. Write raw text (for re-classification) to data/raw/ — gitignored, uploaded as a CI artifact.
6. Write data/spikes/<date>.json.
7. Launches: find new AI announcements, summarize them and read the reaction (launches.py).

Re-classify saved raw text without collecting again: --from-raw <folder with the raw files>.
"""

from __future__ import annotations

import argparse
import json
import logging
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import ai, launches, mood, usage
from .aggregate import (GOOD_ENOUGH, MAIN_SOURCES, build_series, day_totals, labeled_posts, problem, public_item,
                        read_json, write_json)
from .classify import Group, classify_groups
from .collect import SourceHealth, collect_day, merge_status
from .config import Config, load_config
from .http import HttpClient
from .items import clean
from .modules import Module, load_modules
from .sources import build_sources
from .spikes import detect, top_links

log = logging.getLogger("tracker.daily")


def target_days(today: date, backfill: int = 0) -> list[date]:
    """Full UTC days to collect: yesterday, or the last `backfill` days (oldest first)."""
    count = max(backfill, 1)
    return [today - timedelta(days=n) for n in range(count, 0, -1)]


MODULES = ("bubble", "slop", "mood")
TRIES = 4             # runs that may collect a day before it is left as it is


def repairs(data: Path, today: date, look_back: int) -> list[tuple[date, set[str]]]:
    """Past days to collect again and which modules need it: first the days that are missing or left
    out (GitHub started late, a source was down), then those with many posts unlabeled. Oldest first."""
    folders = {m: data / "daily" / m for m in MODULES}
    first = {m: min((p.stem for p in f.glob("*.json")), default=None) for m, f in folders.items()}
    if not all(first.values()):
        return []
    start = max(date.fromisoformat(max(first.values())), today - timedelta(days=look_back))
    tried = Counter(d for path in (data / "runs").glob("*.json") for d in set((read_json(path, {}) or {}).get("days") or []))
    broken, weak = [], []
    for n in range(max((today - start).days - 1, 0)):      # yesterday is the normal run
        day = start + timedelta(days=n)
        if tried[day.isoformat()] >= TRIES:
            continue
        files = {m: read_json(f / f"{day.isoformat()}.json") for m, f in folders.items()}
        bad = {m for m, f in files.items() if f is None or problem(f)}
        thin = {m for m, f in files.items() if m not in bad and labeled_posts(f)[0] < GOOD_ENOUGH * labeled_posts(f)[1]}
        if bad:
            broken.append((day, bad | thin))
        elif thin:
            weak.append((day, thin))
    return broken + weak


def run(today: date | None = None, *, backfill: int = 0, from_raw: Path | None = None,
        find_launches: bool = True, sources: dict | None = None, client: HttpClient | None = None,
        only: set[str] | None = None) -> dict:
    """Run the pipeline. `only` limits it to some module ids (e.g. {"mood"} for a mood backfill)."""
    config = load_config()
    today = today or datetime.now(timezone.utc).date()
    days = target_days(today, backfill)
    look_back = int(config.section("collect").get("repair_look_back_days", 0))
    repairing: dict[date, set[str]] = {}
    if look_back and not backfill and from_raw is None and only is None:
        # One day per run, so the normal day keeps most of the request budget.
        repairing = dict(repairs(config.path("data"), today, look_back)[:1])
        days = sorted(set(repairing) | set(days))
    modules = load_modules(config)
    english_only = bool(config.section("collect").get("english_only", True))
    ai.reset_requests()
    used_before = usage.used_on(config, usage.utc_today())
    ai.set_limit(usage.run_limit(config))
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

    def wanted(module_id: str, day: date | None = None) -> bool:
        return (only is None or module_id in only) and (day not in repairing or module_id in repairing[day])

    for module in modules.values():
        if module.kind != "topic" or not wanted(module.id):
            continue
        for day in [d for d in days if wanted(module.id, d)]:
            rel = f"{module.id}/{day.isoformat()}.jsonl"
            items = gather(module, module.matches, module.first_match, module.queries_by_source(), day, rel)
            key = f"{module.id}/{day.isoformat()}"
            groups.append(Group(module=module, key=key, items=items))
            meta[key] = {"module": module, "day": day, "rel": rel}

    stats = classify_groups(groups, config)

    written, kept_previous = [], []
    for group in groups:
        m = meta[group.key]
        module, day = m["module"], m["day"]
        status = meta_status.get(m["rel"], {"raw": "from_raw"})
        sub = module.id
        totals = day_totals(module, group.items, day=day.isoformat(), sampled=group.sampled,
                            sources=status)
        if worse(totals, read_json(data / "daily" / sub / f"{day.isoformat()}.json")):
            log.warning("%s: keeping the earlier file; this run had fewer sources or labels %s",
                        group.key, status)
            kept_previous.append(group.key)
            continue
        public = [public_item(i) for i in group.items]
        write_json(data / "labels" / sub / f"{day.isoformat()}.json", public)
        written.append(write_json(data / "daily" / sub / f"{day.isoformat()}.json", totals))

    series = {}
    for module in modules.values():
        if module.kind == "topic":
            series[module.id] = build_series(data / "daily" / module.id, module.id)
            write_json(data / "series" / f"{module.id}.json", series[module.id])

    spike_files = []
    for day in days:   # a repaired day also gets its spike check
        spike_files.append(write_spikes(config, modules, series, day, data))

    mood_info = None
    mood_module = next((m for m in modules.values() if m.kind == "mood"), None)
    if mood_module and wanted(mood_module.id):
        mood_info = run_mood(config, mood_module, [d for d in days if wanted(mood_module.id, d)], data, raw_root, from_raw, sources, health,
                             english_only)

    launch_info = None
    if find_launches and from_raw is None and wanted("launches"):
        before = ai.requests_used()
        try:
            launch_info = launches.run(config, client, sources, today, lookback=backfill or None,
                                       raw_root=raw_root, english_only=english_only)
        except Exception as exc:  # a side job; never fail the run for it
            log.exception("launches failed")
            launch_info = {"error": str(exc)}
        launch_info["requests"] = ai.requests_used() - before

    summary = {
        "run_date": today.isoformat(),
        "days": [d.isoformat() for d in days],
        "provider": config.provider,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "gemini_requests": ai.requests_used(),
        "request_cap": config.max_requests,
        "daily_cap": config.max_requests_per_day,
        "used_today_before_run": used_before,
        "repaired": {d.isoformat(): sorted(m) for d, m in repairing.items()},
        "classification": {"batches_ok": stats.batches_ok, "batches_failed": stats.batches_failed,
                           "set_aside": stats.set_aside, "stopped": stats.stopped, "errors": stats.errors[:20]},
        "sources": health.summary(),
        "groups": [{"key": g.key, "collected": len(g.items), "sampled": g.sampled,
                    "classified": sum(1 for i in g.items if i.get("off_topic") is not None),
                    "off_topic": sum(1 for i in g.items if i.get("off_topic")),
                    "by_source": _by_source(g.items)} for g in groups],
        "off_topic_rate": off_topic_rates(groups),
        "kept_previous": kept_previous + (mood_info or {}).get("kept_previous", []),
        "spikes": [str(p.relative_to(data)) for p in spike_files],
        "mood": mood_info,
        "launches": launch_info,
    }
    stamp = datetime.now(timezone.utc).strftime("%H%M%S")
    write_json(data / "runs" / f"{today.isoformat()}-{stamp}.json", summary)  # one file per run
    return summary


def run_mood(config: Config, module: Module, days: list[date], data: Path, raw_root: Path,
             from_raw: Path | None, sources: dict | None, health: SourceHealth,
             english_only: bool) -> dict:
    """AI Mood Index for `days` plus any queued days, inside what is left of the budget."""
    topics = mood.load_topics(module)
    names = {t.id: t.name for t in topics}
    settings = mood.sampling(module)
    min_labeled = config.min_labeled
    queue = mood.read_queue(data)
    todo = sorted(set(days) | (set() if from_raw else set(queue)))
    left = ai.remaining(config)
    budget = None if left is None else max(left - max(1, left // 10), 0)  # head-room for retries
    p = mood.plan(todo, budget, len(topics), config.batch_size, settings["per_topic"],
                  settings["min_per_topic"])
    if p.queued:
        log.warning("mood: budget allows %d of %d days (sample %d per topic); queued %s",
                    len(p.days), len(todo), p.sample_size, [d.isoformat() for d in p.queued])
    before = ai.requests_used()

    groups, info = [], {}
    for day in p.days:
        rel = Path("mood") / f"{day.isoformat()}.jsonl"
        if from_raw is not None:
            unique = _read_jsonl(raw_root / rel)
            side = read_json((raw_root / rel).with_suffix(".meta.json"), {}) or {}
            pools, counts, status = side.get("pools", {}), side.get("sampled", {}), {"raw": "from_raw"}
            size = side.get("sample_size", p.sample_size)
        else:
            samples, pools, statuses = {}, {}, []
            for topic in topics:
                found, st = collect_day(sources, module.sources, topic.queries_by_source(module.sources),
                                        day, health, max_pages=settings["max_pages"])
                items = clean(found, topic.matches, english_only=english_only)
                for item in items:
                    item["focus"] = topic.first_match(" ".join(item["text"].split()))
                pools[topic.id] = len(items)
                samples[topic.id] = mood.sample_topic(items, p.sample_size, day, topic.id)
                statuses.append(st)
            unique = mood.merge_topics(samples)
            counts = {t: len(v) for t, v in samples.items()}
            status, size = merge_status(statuses), p.sample_size
            _write_jsonl(raw_root / rel, unique)
            write_json((raw_root / rel).with_suffix(".meta.json"),
                       {"pools": pools, "sampled": counts, "sample_size": size})
        for item in unique:
            item["topic_names"] = [names.get(t, t) for t in item.get("topics", [])]
        groups.append(Group(module=module, key=f"mood/{day.isoformat()}", items=unique))
        info[day] = (unique, pools, counts, status, size)

    stats = classify_groups(groups, config)
    kept, rows = [], []
    for day, (unique, pools, counts, status, size) in info.items():
        totals = mood.day_totals(topics, unique, pools, counts, day=day, sample_size=size,
                                 sources=status, min_labeled=min_labeled)
        path = data / "daily" / "mood" / f"{day.isoformat()}.json"
        if worse(totals, read_json(path)):
            log.warning("mood/%s: keeping the earlier file; fewer sources or labels %s", day, status)
            kept.append(f"mood/{day.isoformat()}")
            continue
        public = [{**public_item(i), "topics": i.get("topics", [])} for i in unique]
        write_json(data / "labels" / "mood" / f"{day.isoformat()}.json", public)
        write_json(path, totals)
        rows.append({k: totals[k] for k in ("date", "sample_size", "total_items", "doom_share",
                                             "utopia_share", "doom_utopia_balance")})

    write_json(data / "series" / "mood.json", mood.build_series(data / "daily" / "mood", min_labeled))
    done = set(p.days)
    pending = [d for d in queue if d not in done] + p.queued
    mood.write_queue(data, pending)
    return {"sample_size": p.sample_size, "days": rows, "queued": sorted({d.isoformat() for d in pending}),
            "requests": ai.requests_used() - before, "batches_failed": stats.batches_failed,
            "stopped": stats.stopped, "kept_previous": kept}


def worse(new: dict, old: dict | None) -> bool:
    """True if a day's earlier file is the better one: more of the main sources answered or, with those
    equal, more posts labeled. A re-classification from raw files always replaces it."""
    if not old or "raw" in new["sources"]:
        return False

    def rank(day: dict) -> tuple[int, int]:
        return sum((day.get("sources") or {}).get(s) == "ok" for s in MAIN_SOURCES), labeled_posts(day)[0]
    return rank(new) < rank(old)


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


def rebuild_spikes(config: Config, modules: dict[str, Module], series: dict[str, dict], data: Path) -> None:
    """Every spike file again, after a change to the rule or to past labels."""
    for path in sorted((data / "spikes").glob("*.json")):
        write_spikes(config, modules, series, date.fromisoformat(path.stem), data)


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
    parser.add_argument("--no-launches", action="store_true", help="skip the Launches step")
    parser.add_argument("--only", metavar="IDS", help="comma-separated module ids to run (e.g. mood)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    only = {m.strip() for m in args.only.split(",")} if args.only else None
    summary = run(args.date, backfill=args.backfill, from_raw=args.from_raw,
                  find_launches=not args.no_launches, only=only)
    print(format_summary(summary))
    return 0


def format_summary(s: dict) -> str:
    lines = [f"Run {s['run_date']} ({s['provider']}): days {s['days'][0]}..{s['days'][-1]}",
             f"Model requests: {s['gemini_requests']} this run (run cap {s['request_cap']}; "
             f"{s.get('used_today_before_run', 0)} already used today of the daily cap {s.get('daily_cap')})"]
    if s.get("kept_previous"):
        lines.append(f"Kept earlier files (fewer sources or labels this run): {', '.join(s['kept_previous'])}")
    if s["classification"]["stopped"]:
        lines.append(f"Classification stopped early: {s['classification']['stopped']}")
    for name, info in s["sources"].items():
        lines.append(f"Source {name}: {info['status']} ({info['ok_queries']} ok, {info['error_count']} errors)")
    if m := s.get("mood"):
        lines.append(f"Mood: {m['requests']} requests, sample {m['sample_size']} per topic per day"
                     + (f", queued {', '.join(m['queued'])}" if m["queued"] else ""))
        for d in m["days"]:
            fmt = lambda v: "n/a" if v is None else f"{v:.1%}"  # noqa: E731
            lines.append(f"  mood/{d['date']}: {d['total_items']} items, doom {fmt(d['doom_share'])}, "
                         f"utopia {fmt(d['utopia_share'])}, balance {d['doom_utopia_balance']}")
    if (lc := s.get("launches")) and "error" not in lc:
        lines.append(f"Launches: {lc['candidates']} new candidates, {len(lc['changed'])} announcements new or updated, "
                     f"{lc['listed']} listed, analyzed {', '.join(lc['analyzed']) or 'none'}, {lc['requests']} requests"
                     + (f"; stopped: {lc['stopped']}" if lc.get("stopped") else ""))
    elif lc:
        lines.append(f"Launches failed: {lc['error']}")
    for name, row in s.get("off_topic_rate", {}).items():
        lines.append(f"Off-topic {name}: {row['off_topic']}/{row['labeled']} = {row['rate']:.1%}")
    for g in s["groups"]:
        lines.append(f"  {g['key']}: {g['collected']} collected, {g['classified']} labeled, "
                     f"{g['off_topic']} off-topic {g['by_source']}")
    return "\n".join(lines)


if __name__ == "__main__":
    raise SystemExit(main())
