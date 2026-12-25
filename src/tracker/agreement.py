"""How often a second reader gives a post the same label as the pipeline.

data/audit/second-rater.json holds a random sample of posts labeled again, blind, by another model
(ids and labels only, never text). It measures consistency, not truth: neither reader is the
authority. `summary()` feeds the Method page and the caution shown with claims that lean on a
label the two readers disagree about.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path


def summary(data: Path) -> dict:
    """{"rater", "days", "posts", "fields": {field: {n, agree, kappa, first, second}}}"""
    path = data / "audit" / "second-rater.json"
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text())
    return {"rater": raw["rater"], "days": raw["days"], "posts": len(raw["posts"]), "fields": compare(raw["posts"])}


def compare(posts: list[dict]) -> dict:
    """{field: {n, agree, kappa, first, second}} for posts that carry both readers' labels."""
    pairs: dict[str, list[tuple[str, str]]] = {}
    for r in posts:
        for fld, second in r["second"].items():
            pairs.setdefault(fld, []).append((r["first"][fld], second))
    fields = {}
    for fld, ps in pairs.items():
        n = len(ps)
        first, second = Counter(a for a, _ in ps), Counter(b for _, b in ps)
        agree = sum(a == b for a, b in ps) / n
        chance = sum(first[k] * second[k] for k in first) / n ** 2
        fields[fld] = {"n": n, "agree": agree, "kappa": (agree - chance) / (1 - chance) if chance < 1 else 1.0,
                       "first": {k: v / n for k, v in first.items()}, "second": {k: v / n for k, v in second.items()}}
    return fields


def shift(audit: dict, fld: str, label: str) -> float:
    """How much higher the pipeline's share of a label ran than the second reader's."""
    f = (audit.get("fields") or {}).get(fld)
    return f["first"].get(label, 0.0) - f["second"].get(label, 0.0) if f else 0.0
