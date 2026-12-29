"""Stress tests for this tracker's own numbers. Run: python -m tracker.checks ratings names ...

Each check tries to break one thing a reader has to take on trust:

    ratings   does the labeler read a mood the way its author meant it? (App Store stars, hidden)
    names     does it judge the same post differently when the company's name changes?
    repeat    does it give the same post the same label again, weeks later?
    tricks    can a post talk it into a label, or change its neighbors' labels?
    alarms    how often does the claim test find a difference where there is none?

Results go to data/checks/<name>.json: counts, never text. Reviews and posts are read from official,
free feeds, kept in data/raw/checks/ (gitignored) while a check runs, and labeled by the same code,
prompt and model as the nightly run. Each check draws a new random sample every month and publishes
what it finds, whatever that is.
"""

from __future__ import annotations

import json
import logging
import random
from datetime import datetime, timezone
from pathlib import Path

import jsonschema

from ..aggregate import read_json, write_json
from ..classify import classify_batch
from ..config import Config
from ..modules import Module, load_modules
from ..mood import load_topics
from ..providers import RateLimitError

log = logging.getLogger("tracker.checks")


class TooFew(RuntimeError):
    """Not enough posts or reviews to say anything. The last result stays up."""


def need(have: int, least: int, what: str) -> None:
    if have < least:
        raise TooFew(f"only {have} {what}, {least} needed")


def seed(name: str) -> str:
    """A new sample every month, the same one all month."""
    return f"{name}:{datetime.now(timezone.utc):%Y-%m}"


def shuffled(items: list, key: str) -> list:
    items = list(items)
    random.Random(key).shuffle(items)
    return items


def modules(config: Config) -> dict[str, Module]:
    return load_modules(config)


def topic_names(config: Config) -> dict[str, str]:
    return {t.id: t.name for t in load_topics(load_modules(config)["mood"])}


def label(module: Module, items: list[dict], config: Config, name: str, tries: int = 3) -> list[dict | None]:
    """[{"off_topic", "labels"} | None] for the items in exactly this order, through the pipeline's own
    batching, prompt and validation. A batch that fails is tried again after the others. Labels are
    kept next to the raw text (gitignored), so a check that stops halfway goes on where it stopped."""
    size = config.batch_size
    path = config.path("raw") / "checks" / f"{seed(name).replace(':', '-')}-labels.json"
    done = read_json(path, {}) or {}
    todo = [n for n in range(0, len(items), size) if str(n) not in done]
    for _ in range(tries):
        failed = []
        for n in todo:
            try:
                done[str(n)] = classify_batch(module, items[n:n + size], config, {})
            except (jsonschema.ValidationError, json.JSONDecodeError, ValueError, RateLimitError) as exc:
                log.warning("%s: batch at %d failed: %s", name, n, (str(exc).splitlines() or ["?"])[0][:160])
                failed.append(n)
                continue
            write_json(path, done)
        todo = failed
        if not todo:
            break
    return [got for n in range(0, len(items), size)
            for got in done.get(str(n), [None] * len(items[n:n + size]))]


def results(data: Path) -> dict[str, dict]:
    """Every published check by name."""
    return {p.stem: read_json(p, {}) for p in sorted((data / "checks").glob("*.json"))}


def save(config: Config, name: str, result: dict) -> Path:
    payload = {"check": name, "ran_on": datetime.now(timezone.utc).date().isoformat(), "model": config.model, **result}
    return write_json(config.path("data") / "checks" / f"{name}.json", payload)
