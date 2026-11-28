"""Label items in batches through ask(), inside the run's request cap.

Post text is untrusted. It is sent only inside a JSON data block (with < and > escaped so a post
cannot close the block), the prompt says to treat it as data, and the reply must match a strict
schema whose label values are enums. A reply that fails validation labels nothing.
"""

from __future__ import annotations

import json
import logging
import math
import random
from dataclasses import dataclass, field

import jsonschema

from . import ai
from .config import Config
from .modules import Module
from .providers import QuotaExhaustedError, RateLimitError

log = logging.getLogger(__name__)


@dataclass
class Group:
    """Items that are classified and counted together, e.g. one module on one day."""
    module: Module
    key: str  # e.g. "bubble/2026-11-27" or "launches/gpt-6/2026-11-27"
    items: list[dict]
    context: dict = field(default_factory=dict)  # extra prompt inputs, e.g. {"launch": "GPT-6"}
    sampled: int = 0  # how many items were sent to the classifier


@dataclass
class ClassifyStats:
    batches_ok: int = 0
    batches_failed: int = 0
    stopped: str | None = None  # why classification stopped early, if it did
    errors: list[str] = field(default_factory=list)


def excerpt(text: str, offset: int | None, max_chars: int) -> str:
    """Up to max_chars of text, starting a little before `offset` (the first keyword hit), so a
    long comment that mentions the keyword late is still classified on the relevant part."""
    text = " ".join(text.split())
    if len(text) <= max_chars:
        return text
    if offset is None:
        return text[: max_chars - 1] + "…"
    # `offset` is measured on whitespace-collapsed text (see daily.gather).
    start = max(0, min(offset - max_chars // 4, len(text) - max_chars))
    cut = text[start : start + max_chars - 2]
    return ("…" if start else "") + cut + "…"


def encode_posts(items: list[dict], max_chars: int) -> str:
    """JSON list of {"i", "text"}; < and > become \\u003c / \\u003e so text can't close the tag.
    Uses item["focus"] (the keyword offset set by the pipeline) to pick the excerpt."""
    posts = []
    for n, item in enumerate(items):
        post = {"i": n}
        if item.get("topic_names"):  # mood items: the topics the post was collected for
            post["topics"] = item["topic_names"]
        post["text"] = excerpt(item.get("text", ""), item.get("focus"), max_chars)
        posts.append(post)
    return json.dumps(posts, ensure_ascii=False).replace("<", "\\u003c").replace(">", "\\u003e")


def batches(items: list, size: int) -> list[list]:
    return [items[n : n + size] for n in range(0, len(items), size)]


def plan(groups: list[Group], budget: int, batch_size: int) -> dict[str, int]:
    """How many batches each group gets. Everything fits -> all; else split by group size."""
    need = {g.key: math.ceil(len(g.items) / batch_size) for g in groups}
    if sum(need.values()) <= budget:
        return need
    total = sum(len(g.items) for g in groups) or 1
    alloc = {g.key: min(need[g.key], max(1 if g.items else 0, math.floor(budget * len(g.items) / total)))
             for g in groups}
    # Trim from the largest groups until it fits, then hand out any leftover.
    while sum(alloc.values()) > budget:
        key = max(alloc, key=lambda k: alloc[k])
        alloc[key] -= 1
    spare = budget - sum(alloc.values())
    for g in sorted(groups, key=lambda g: len(g.items), reverse=True):
        while spare and alloc[g.key] < need[g.key]:
            alloc[g.key] += 1
            spare -= 1
    return alloc


def sample(items: list[dict], limit: int, seed: str) -> list[dict]:
    if len(items) <= limit:
        return list(items)
    picked = random.Random(seed).sample(range(len(items)), limit)
    return [items[n] for n in sorted(picked)]


def classify_groups(groups: list[Group], config: Config) -> ClassifyStats:
    """Set item["labels"] and item["off_topic"] on every item.

    on topic:     labels = {field: value}, off_topic = False
    off topic:    labels = None,           off_topic = True
    not labeled:  labels = None,           off_topic = None  (unsent, failed, or over the cap)
    """
    stats = ClassifyStats()
    for g in groups:
        for item in g.items:
            item["labels"] = None
            item["off_topic"] = None
    left = ai.remaining(config)
    remaining = 10**9 if left is None else left
    reserve = 0 if left is None else min(max(1, remaining // 10), remaining)  # head-room for retries
    alloc = plan(groups, max(remaining - reserve, 0), config.batch_size)

    work = []
    for g in groups:
        chosen = sample(g.items, alloc.get(g.key, 0) * config.batch_size, seed=g.key)
        g.sampled = len(chosen)
        work.extend((g, b) for b in batches(chosen, config.batch_size))
    # Round-robin across groups, so an early stop doesn't starve whole days or modules.
    work = _interleave(work)

    for g, batch in work:
        if stats.stopped:
            break
        try:
            labels = classify_batch(g.module, batch, config, g.context)
        except (ai.RequestCapReached, QuotaExhaustedError) as exc:
            stats.stopped = f"{type(exc).__name__}: {exc}"
            log.warning("Stopping classification: %s", exc)
            break
        except (jsonschema.ValidationError, json.JSONDecodeError, ValueError) as exc:
            stats.batches_failed += 1
            stats.errors.append(f"{g.key}: invalid reply ({type(exc).__name__})")
            log.warning("%s: batch rejected: %s", g.key, str(exc).splitlines()[0])
            continue
        except RateLimitError as exc:
            stats.batches_failed += 1
            stats.errors.append(f"{g.key}: rate limited after retries")
            log.warning("%s: rate limited after retries: %s", g.key, str(exc)[:200])
            continue
        except Exception as exc:  # e.g. missing API key: no point trying the rest
            stats.stopped = f"{type(exc).__name__}: {exc}"
            log.error("Stopping classification: %s", exc)
            break
        for item, value in zip(batch, labels):
            if value is None:
                continue
            item["off_topic"] = value["off_topic"]
            item["labels"] = None if value["off_topic"] else value["labels"]
        stats.batches_ok += 1
    return stats


def classify_batch(module: Module, batch: list[dict], config: Config, context: dict) -> list[dict | None]:
    inputs = {"posts": encode_posts(batch, config.max_chars), **context}
    reply = ai.ask(module.prompt, inputs, module.schema)
    return parse_labels(reply, module, len(batch))


def parse_labels(reply: dict, module: Module, count: int) -> list[dict | None]:
    """Map the reply back to batch positions: [{"off_topic": bool, "labels": {...}} | None].
    Unknown positions and duplicates are ignored."""
    out: list[dict | None] = [None] * count
    for row in reply.get("labels", []):
        n = row.get("i")
        if not isinstance(n, int) or not 0 <= n < count or out[n] is not None:
            continue
        if not isinstance(row.get("off_topic"), bool):
            continue
        value = {f: row.get(f) for f in module.labels}
        if all(value[f] in allowed for f, allowed in module.labels.items()):
            for f, allowed in module.optional_labels.items():  # safe default if missing
                value[f] = row[f] if row.get(f) in allowed else module.label_defaults[f]
            out[n] = {"off_topic": row["off_topic"], "labels": value}
    return out


def _interleave(work: list[tuple[Group, list]]) -> list[tuple[Group, list]]:
    queues: dict[str, list] = {}
    for g, b in work:
        queues.setdefault(g.key, []).append((g, b))
    out = []
    while any(queues.values()):
        for key in list(queues):
            if queues[key]:
                out.append(queues[key].pop(0))
    return out
