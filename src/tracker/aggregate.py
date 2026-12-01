"""Turn labeled items into the public files: per-item labels (no text), daily totals, series.

Public files never contain post text. Labels files keep only id, source, url, created, score
and labels.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from .modules import Module

PUBLIC_ITEM_FIELDS = ("id", "source", "url", "created", "score", "off_topic", "labels")


def public_item(item: dict) -> dict:
    return {k: item.get(k) for k in PUBLIC_ITEM_FIELDS}


def day_totals(module: Module, items: list[dict], *, day: str, sampled: int,
               sources: dict[str, str], extra: dict | None = None) -> dict:
    """Counts for one module on one day. Off-topic posts are left out.

    collected  = items that matched the keywords after clean-up (before the off-topic check)
    off_topic  = items Gemini marked as not about AI
    on_topic   = collected minus the estimated off-topic share: what charts and spikes use.
                 Unlabeled items (over the cap) are assumed off-topic at the labeled rate.
    classified = on-topic items with valid labels
    labels     = counts among classified items
    shares     = labels / classified
    estimated  = round(shares x on_topic)
    """
    checked = [i for i in items if i.get("off_topic") is not None]
    off = [i for i in checked if i["off_topic"]]
    labeled = [i["labels"] for i in checked if not i["off_topic"] and i.get("labels")]
    off_rate = len(off) / len(checked) if checked else 0.0
    unchecked = len(items) - len(checked)
    on_topic = len(checked) - len(off) + round(unchecked * (1 - off_rate))

    fields = module.all_labels
    labels = {f: {v: 0 for v in values} for f, values in fields.items()}
    for row in labeled:
        for f in fields:
            if row.get(f) in labels[f]:  # older items may lack optional labels
                labels[f][row[f]] += 1
    n = len(labeled)
    shares = {f: {v: (c / n if n else 0.0) for v, c in counts.items()} for f, counts in labels.items()}
    estimated = {f: {v: round(s * on_topic) for v, s in vals.items()} for f, vals in shares.items()}
    kept = [i for i in items if not i.get("off_topic")]
    totals = {
        "module": module.id,
        "date": day,
        "collected": len(items),
        "off_topic": len(off),
        "on_topic": on_topic,
        "sampled": sampled,
        "classified": n,
        "by_source": dict(sorted(Counter(i["source"] for i in kept).items())),
        "off_topic_by_source": dict(sorted(Counter(i["source"] for i in off).items())),
        "labels": labels,
        "shares": {f: {v: round(s, 4) for v, s in vals.items()} for f, vals in shares.items()},
        "estimated": estimated,
        "sources": sources,
    }
    if len(module.labels) >= 2:
        first, second = list(module.labels)[:2]
        matrix = {a: {b: 0 for b in module.labels[second]} for a in module.labels[first]}
        for row in labeled:
            matrix[row[first]][row[second]] += 1
        totals["matrix"] = {"rows": first, "columns": second, "counts": matrix}
    if extra:
        totals.update(extra)
    return totals


def write_json(path: Path, payload) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return path


def read_json(path: Path, default=None):
    if not path.is_file():
        return default
    return json.loads(path.read_text())


SERIES_FIELDS = ("date", "collected", "off_topic", "on_topic", "classified", "by_source", "labels",
                 "shares", "estimated")


def build_series(daily_dir: Path, module_id: str) -> dict:
    """All daily files of one topic module, oldest first."""
    days = [read_json(p) for p in sorted(daily_dir.glob("*.json"))]
    return {
        "module": module_id,
        "updated": _now(),
        "days": [{k: d.get(k) for k in SERIES_FIELDS} for d in days],
    }


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")
