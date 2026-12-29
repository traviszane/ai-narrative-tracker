"""AI Mood Index: sentiment and framing of AI talk, by topic (modules/mood.toml).

Per UTC day:
1. For each topic, collect from every source and keep keyword matches in English.
2. Sample a fixed number of items per topic: sort the pool by id, then a random sample seeded
   by "<date>:<topic>". Same pool + same day + same topic -> same sample.
3. Deduplicate across topics by canonical id (an item sampled for two topics is labeled once
   and counted in both).
4. Label every unique item once (sentiment, framing, off_topic) in batches through ask().
5. Write counts and shares per topic plus daily doom/utopia metrics.

Budget: before collecting, the planner checks what is left of the daily cap. It lowers the sample
size (down to `min_per_topic_per_day`), and if that is still too much, it processes the oldest
days that fit and queues the rest in data/mood/queue.json for the next run.
"""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from .aggregate import read_json, split_days, write_json
from .items import normalize_url
from .modules import AI_PHRASE, CONTEXT_SUFFIX, Module, first_match, matches

_ENDS_IN_AI = re.compile(r"[A-Za-z]+AI$")  # OpenAI, xAI (case-sensitive on purpose)
SENTIMENTS = ("positive", "negative", "neutral")
FRAMINGS = ("doom", "utopia", "economic", "everyday", "regulation_ethics")


@dataclass(frozen=True)
class Topic:
    id: str
    name: str
    keywords: list[str]
    context_keywords: list[str] = field(default_factory=list)
    context_terms: list[str] = field(default_factory=list)
    gdelt_keywords: list[str] = field(default_factory=list)
    gdelt_names: list[str] = field(default_factory=list)

    @property
    def queries(self) -> list[str]:
        return [*self.keywords, *(f"{t}{CONTEXT_SUFFIX}" for t in self.context_keywords)]

    def queries_by_source(self, sources: list[str]) -> dict[str, list[str]]:
        gdelt = [*self.gdelt_keywords, *self.gdelt_names]
        return {s: (gdelt if s == "gdelt" else self.queries) for s in sources}

    def matches(self, text: str) -> bool:
        return matches(text, self.keywords, self.context_keywords, self.context_terms)

    def first_match(self, text: str) -> int | None:
        return first_match(text, [*self.keywords, *self.context_keywords])


def load_topics(module: Module) -> list[Topic]:
    topics, seen = [], set()
    for raw in module.settings.get("topics", []):
        topic = Topic(
            id=raw["id"], name=raw.get("name", raw["id"]), keywords=list(raw.get("keywords", [])),
            context_keywords=list(raw.get("context_keywords", [])),
            context_terms=list(raw.get("context_terms", [])),
            gdelt_keywords=list(raw.get("gdelt_keywords", [])),
            gdelt_names=list(raw.get("gdelt_names", [])),
        )
        if topic.id in seen:
            raise ValueError(f"mood.toml: duplicate topic {topic.id!r}")
        if topic.context_keywords and not topic.context_terms:
            raise ValueError(f"mood.toml: {topic.id} has context_keywords but no context_terms")
        generic = [k for k in topic.gdelt_keywords if not (AI_PHRASE.search(k) or _ENDS_IN_AI.search(k))]
        if generic:
            raise ValueError(f"mood.toml: {topic.id} gdelt_keywords must be AI-specific: {generic}")
        seen.add(topic.id)
        topics.append(topic)
    if not topics:
        raise ValueError("mood.toml: no [[topics]]")
    return topics


def sampling(module: Module) -> dict:
    s = module.settings.get("sampling", {})
    return {"per_topic": int(s.get("per_topic_per_day", 40)),
            "min_per_topic": int(s.get("min_per_topic_per_day", 20)),
            "max_pages": int(s.get("max_pages", 1))}


def sample_topic(items: list[dict], n: int, day: date, topic_id: str) -> list[dict]:
    """Deterministic: the same pool, day and topic always give the same sample."""
    pool = sorted(items, key=lambda i: i["id"])
    if len(pool) <= n:
        return pool
    rng = random.Random(f"{day.isoformat()}:{topic_id}")
    return sorted(rng.sample(pool, n), key=lambda i: i["id"])


def canonical_id(item: dict) -> str:
    return normalize_url(item["url"]) if item.get("url") else item["id"]


def merge_topics(samples: dict[str, list[dict]]) -> list[dict]:
    """One item per canonical id, with `topics` listing every topic it was sampled for."""
    unique: dict[str, dict] = {}
    for topic_id, items in samples.items():
        for item in items:
            key = canonical_id(item)
            if key not in unique:
                unique[key] = {**item, "topics": []}
            if topic_id not in unique[key]["topics"]:
                unique[key]["topics"].append(topic_id)
    return list(unique.values())


@dataclass
class Plan:
    sample_size: int
    days: list[date]
    queued: list[date]
    requests_per_day: int


def requests_needed(topics: int, n: int, batch_size: int) -> int:
    """Upper bound (cross-topic duplicates only lower it)."""
    return math.ceil(topics * n / batch_size)


def plan(days: list[date], budget: int | None, topics: int, batch_size: int, per_topic: int,
         min_per_topic: int) -> Plan:
    """Full sample for every day if it fits; else a smaller sample; else queue the newest days."""
    days = sorted(days)
    if budget is None:
        return Plan(per_topic, days, [], requests_needed(topics, per_topic, batch_size))
    for n in range(per_topic, min_per_topic - 1, -5):
        need = requests_needed(topics, n, batch_size)
        if need * len(days) <= budget:
            return Plan(n, days, [], need)
    n = min_per_topic
    need = requests_needed(topics, n, batch_size)
    fit = budget // need if need else len(days)
    return Plan(n, days[:fit], days[fit:], need)


def read_queue(data: Path) -> list[date]:
    payload = read_json(data / "mood" / "queue.json", {}) or {}
    return sorted(date.fromisoformat(d) for d in payload.get("pending", []))


def write_queue(data: Path, pending: list[date]) -> None:
    write_json(data / "mood" / "queue.json", {
        "pending": [d.isoformat() for d in sorted(set(pending))],
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "note": "Days waiting for Gemini budget; the next run processes them first.",
    })


def _empty_counts() -> dict:
    return {"sentiment": dict.fromkeys(SENTIMENTS, 0), "framing": dict.fromkeys(FRAMINGS, 0)}


def _summarize(rows: list[dict], min_labeled: int) -> dict:
    """Counts, shares and doom/utopia metrics for a list of label rows."""
    counts = _empty_counts()
    for row in rows:
        counts["sentiment"][row["sentiment"]] += 1
        counts["framing"][row["framing"]] += 1
    return _from_counts(counts, len(rows), min_labeled)


def _from_counts(counts: dict, n: int, min_labeled: int) -> dict:
    """Shares and metrics only when n >= min_labeled; otherwise "not enough data"."""
    out = {"labeled": n, "counts": counts, "enough_data": n >= min_labeled}
    if out["enough_data"] and n:
        out["shares"] = {f: {k: round(v / n, 4) for k, v in c.items()} for f, c in counts.items()}
        doom, utopia = counts["framing"]["doom"], counts["framing"]["utopia"]
        out["doom_share"] = round(doom / n, 4)
        out["utopia_share"] = round(utopia / n, 4)
        out["doom_utopia_balance"] = round((doom - utopia) / n, 4)
    else:
        out["enough_data"] = False
        out["shares"] = None
        out["doom_share"] = out["utopia_share"] = out["doom_utopia_balance"] = None
        out["note"] = "not enough data"
    return out


def day_totals(topics: list[Topic], unique: list[dict], pools: dict[str, int], samples: dict[str, int],
               *, day: date, sample_size: int, sources: dict[str, str], min_labeled: int) -> dict:
    """data/daily/mood/<date>.json. Off-topic items count in `off_topic` only."""
    on_topic = [i for i in unique if i.get("off_topic") is False and i.get("labels")]
    per_topic = {}
    for topic in topics:
        mine = [i for i in unique if topic.id in i.get("topics", [])]
        good = [i for i in mine if i.get("off_topic") is False and i.get("labels")]
        by_source: dict[str, int] = {}
        for i in good:
            by_source[i["source"]] = by_source.get(i["source"], 0) + 1
        per_topic[topic.id] = {
            "name": topic.name,
            "pool": pools.get(topic.id, 0),
            "sampled": samples.get(topic.id, len(mine)),
            "off_topic": sum(1 for i in mine if i.get("off_topic")),
            "unlabeled": sum(1 for i in mine if i.get("off_topic") is None),
            "by_source": dict(sorted(by_source.items())),
            **_summarize([i["labels"] for i in good], min_labeled),
        }
    overall = _summarize([i["labels"] for i in on_topic], min_labeled)
    return {
        "module": "mood",
        "date": day.isoformat(),
        "sample_size": sample_size,
        "unique_items": len(unique),
        "total_items": overall["labeled"],  # unique on-topic labeled items, all topics
        "off_topic": sum(1 for i in unique if i.get("off_topic")),
        "doom_share": overall["doom_share"],
        "utopia_share": overall["utopia_share"],
        "doom_utopia_balance": overall["doom_utopia_balance"],
        "counts": overall["counts"],
        "shares": overall["shares"],
        "min_labeled": min_labeled,
        "topics": per_topic,
        "sources": sources,
    }


def build_series(daily_dir: Path, min_labeled: int) -> dict:
    days, bad = split_days(daily_dir)
    return {
        "module": "mood",
        "updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "min_labeled": min_labeled,
        "left_out": bad,
        "definitions": {
            "total_items": "unique on-topic labeled items that day, all topics",
            "doom_share": "doom-framed items / total_items",
            "utopia_share": "utopia-framed items / total_items",
            "doom_utopia_balance": "(doom - utopia) / total_items; +1 all doom, -1 all utopia",
        },
        "days": days,
    }


def period(series_days: list[dict], topic_ids: list[str], min_labeled: int) -> dict:
    """Sum several days per topic; shares only with at least `min_labeled` labeled items."""
    out = {}
    for topic_id in topic_ids:
        rows = [d["topics"][topic_id] for d in series_days if topic_id in d.get("topics", {})]
        counts = _empty_counts()
        for r in rows:
            for f in counts:
                for k, v in r["counts"][f].items():
                    counts[f][k] += v
        summary = _from_counts(counts, sum(r["labeled"] for r in rows), min_labeled)
        summary["days"] = len(rows)
        summary["name"] = rows[-1]["name"] if rows else topic_id
        out[topic_id] = summary
    return out
