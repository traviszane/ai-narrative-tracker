"""Give a module's whole history a new definition. Run: python -m tracker.relabel

When a prompt gets a clearer definition, old and new labels can't share a chart: the new wording would
look like a change in what people said. So `next_prompt` in modules/<id>.toml names the new prompt, and
this step, run after the nightly job, labels every past day again beside the old labels
(data/relabel/<id>/<date>.json: ids and labels, no text), a few days a night with whatever is left of
the request budget. When every day is done they are all swapped in at once, and from then on the nightly
run uses the new prompt too (`modules.load_modules`). data/relabel/<id>.json keeps the record. With several
modules waiting, the one with the fewest posts left goes first, so each page switches as early as it can.

Texts come from data/raw/ when they are still there, otherwise from the official APIs, so posts deleted
since then drop out. So do news headlines, which can't be looked up.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import json
import logging
import math
import shutil
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path

from . import ai, mood, usage
from .aggregate import GOOD_ENOUGH, UNLABELED, build_series, day_totals, read_json, split_days, write_json
from .classify import Group, classify_groups
from .config import Config, load_config
from .http import HttpClient, SourceError
from .modules import Module, load_modules
from .sources.lookup import fetch_texts

log = logging.getLogger("tracker.relabel")
TRIES = 3         # nights spent on a day before it is taken with fewer than GOOD_ENOUGH of its posts labeled
SPARE = 3         # requests kept back for retries
GIVE_UP = 2       # days in a row whose posts can't be read: a source is down, so try tomorrow


def record(data: Path, module_id: str) -> dict:
    return read_json(data / "relabel" / f"{module_id}.json", {}) or {}


def _fingerprint(rows: list[dict]) -> str:
    """Changes when a day was collected again, so labels made from the earlier posts are redone."""
    return hashlib.sha256("\n".join(sorted(r["id"] for r in rows)).encode()).hexdigest()[:16]


def _done(staged: dict | None, rows: list[dict]) -> bool:
    return bool(staged and staged["of"] == _fingerprint(rows)
                and (staged["labeled"] >= GOOD_ENOUGH * staged["sent"] or staged["tries"] >= TRIES))


def waiting(config: Config) -> list[tuple[Module, Module]]:
    """(module as it is, module with its new prompt) for every module not switched yet."""
    found = [(m, dataclasses.replace(m, prompt=m.settings["next_prompt"])) for m in load_modules(config).values()
             if m.settings.get("next_prompt") not in (None, m.prompt)]
    data = config.path("data")
    left = {m.id: sum(len(read_json(data / "labels" / m.id / f"{day}.json", [])) for day in progress(data, m)["todo"]) for m, _ in found}
    return sorted(found, key=lambda pair: left[pair[0].id])


def progress(data: Path, module: Module) -> dict:
    """{"days": every day to do, "todo": those still missing}. Days a main source failed are not
    history to fix: the nightly run collects them again."""
    broken = {d["date"] for d in split_days(data / "daily" / module.id)[1] if d["why"] != UNLABELED}
    days, todo = [], []
    for path in sorted((data / "labels" / module.id).glob("*.json")):
        if path.stem in broken:
            continue
        days.append(path.stem)
        if not _done(read_json(data / "relabel" / module.id / path.name), read_json(path, [])):
            todo.append(path.stem)
    return {"days": days, "todo": todo}


def texts(config: Config, module: Module, day: str, ids: list[str], client: HttpClient) -> dict[str, str]:
    path = config.path("raw") / module.id / f"{day}.jsonl"
    saved = {r["id"]: r["text"] for line in path.read_text().splitlines() if line.strip()
             for r in [json.loads(line)]} if path.is_file() else {}
    return {i: saved[i] for i in ids if i in saved} | fetch_texts([i for i in ids if i not in saved], config, client)


def _items(module: Module, rows: list[dict], got: dict[str, str]) -> list[dict]:
    """The rows as the nightly run sends them: cut around the same keyword, and for mood with their topics."""
    topics = {t.id: t for t in mood.load_topics(module)} if module.kind == "mood" else {}
    out = []
    for r in rows:
        first = topics[r["topics"][0]].first_match if topics else module.first_match
        out.append({"id": r["id"], "text": got[r["id"]], "focus": first(" ".join(got[r["id"]].split())),
                    **({"topic_names": [topics[t].name for t in r["topics"]]} if topics else {})})
    return out


def _totals(config: Config, module: Module, rows: list[dict], old: dict) -> dict:
    """The day's totals from its new labels. How much was collected, and from where, stays as it was."""
    if module.kind != "mood":
        return day_totals(module, rows, day=old["date"], sampled=len(rows), sources=old["sources"])
    pools = {t: v.get("pool", 0) for t, v in old["topics"].items()}
    return mood.day_totals(mood.load_topics(module), rows, pools, {}, day=date.fromisoformat(old["date"]),
                           sample_size=old["sample_size"], sources=old["sources"], min_labeled=config.min_labeled)


def label_day(config: Config, module: Module, day: str, client: HttpClient) -> dict:
    """Label one day with the new prompt and keep the result beside the old one."""
    data = config.path("data")
    path = data / "relabel" / module.id / f"{day}.json"
    rows = read_json(data / "labels" / module.id / f"{day}.json", [])
    of = _fingerprint(rows)
    before = read_json(path) or {}
    tries = (before["tries"] if before.get("of") == of else 0) + 1
    got = texts(config, module, day, [r["id"] for r in rows], client)
    items = _items(module, [r for r in rows if r["id"] in got], got)
    group = Group(module=module, key=f"relabel/{module.id}/{day}/{tries}", items=items)
    classify_groups([group], config)
    done = [i for i in items if i["off_topic"] is not None]
    if before.get("of") == of and before["labeled"] > len(done):
        staged = {**before, "tries": tries}
    else:
        staged = {"date": day, "prompt": module.prompt, "of": of, "posts": len(rows), "sent": len(items),
                  "labeled": len(done), "tries": tries,
                  "rows": [{"id": i["id"], "off_topic": i["off_topic"], "labels": i["labels"]} for i in done]}
    write_json(path, staged)
    return staged


def swap(config: Config, modules: dict[str, Module], module: Module, new: Module) -> dict:
    """Put every staged day in place at once, rebuild the totals and spikes, and keep a record."""
    from .daily import rebuild_spikes      # daily imports the modules this file uses too

    data = config.path("data")
    before = _shares(data, module.id)
    posts = dropped = 0
    days = progress(data, module)["days"]
    for day in days:
        path = data / "labels" / module.id / f"{day}.json"
        rows = read_json(path, [])
        labels = {r["id"]: r for r in read_json(data / "relabel" / module.id / f"{day}.json")["rows"]}
        kept = [{**r, "off_topic": labels[r["id"]]["off_topic"], "labels": labels[r["id"]]["labels"]}
                for r in rows if r["id"] in labels]
        posts, dropped = posts + len(kept), dropped + len(rows) - len(kept)
        old = read_json(data / "daily" / module.id / f"{day}.json")
        write_json(path, kept)
        write_json(data / "daily" / module.id / f"{day}.json", _totals(config, new, kept, old))
    folder = data / "daily" / module.id
    series = mood.build_series(folder, config.min_labeled) if module.kind == "mood" else build_series(folder, module.id)
    write_json(data / "series" / f"{module.id}.json", series)
    every = {m.id: read_json(data / "series" / f"{m.id}.json", {}) for m in modules.values() if m.kind == "topic"}
    rebuild_spikes(config, modules, every, data)
    out = {"from": module.prompt, "prompt": new.prompt, "swapped_on": datetime.now(timezone.utc).date().isoformat(),
           "first": days[0], "last": days[-1], "days": len(days), "posts": posts, "dropped": dropped,
           "before": before, "after": _shares(data, module.id)}
    write_json(data / "relabel" / f"{module.id}.json", out)
    shutil.rmtree(data / "relabel" / module.id)
    return out


def _shares(data: Path, module_id: str) -> dict[str, dict[str, float]]:
    """Each label's share over all days that count."""
    totals: dict[str, Counter] = {}
    for d in (read_json(data / "series" / f"{module_id}.json", {}) or {}).get("days", []):
        for fld, counts in (d.get("labels") or d.get("counts") or {}).items():
            totals.setdefault(fld, Counter()).update(counts)
    return {fld: {k: round(v / c.total(), 4) for k, v in c.items()} for fld, c in totals.items() if c.total()}


def run(config: Config, client: HttpClient | None = None) -> dict[str, dict]:
    """Go on with every module that has a new prompt waiting. {module id: {"days", "todo", "swapped"}}"""
    if config.provider in usage.OFFLINE_PROVIDERS:      # canned answers must never replace real labels
        return {}
    data = config.path("data")
    ai.reset_requests()
    ai.set_limit(usage.run_limit(config))
    modules = load_modules(config)
    client = client or HttpClient(config)
    out = {}
    try:
        for module, new in waiting(config):
            unread = 0
            for day in progress(data, module)["todo"]:
                need = math.ceil(len(read_json(data / "labels" / module.id / f"{day}.json", [])) / config.batch_size)
                left = ai.remaining(config)
                if left is not None and left < need + SPARE + left // 10:     # classify_groups keeps a tenth back
                    break
                try:
                    staged = label_day(config, new, day, client)
                except SourceError as exc:
                    log.warning("%s %s: can't read the posts tonight: %s", module.id, day, exc)
                    unread += 1
                    if unread == GIVE_UP:
                        break
                    continue
                unread = 0
                log.info("%s %s: %d of %d posts labeled", module.id, day, staged["labeled"], staged["posts"])
            state = progress(data, module)
            out[module.id] = {"days": len(state["days"]), "todo": len(state["todo"]), "swapped": False}
            if state["days"] and not state["todo"]:
                swap(config, modules, module, new)
                out[module.id]["swapped"] = True
    finally:
        if ai.requests_used():
            usage.record(config, "relabel", ai.requests_used(), {"modules": out})
    return out


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for module_id, state in run(load_config()).items():
        print(f"{module_id}: {state['days'] - state['todo']} of {state['days']} days labeled with the new definition"
              + (", now in use" if state["swapped"] else ""))
    if not waiting(load_config()):
        print("nothing left to relabel")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
