"""A second reader for the labels, and what its answers do to the numbers.

data/audit/second-rater.json holds random samples of posts labeled again, blind, by another model (ids
and labels only, never text). It can't say which reader is right. It says two useful things: how often
the two agree, and how far a share would move if the second reader had labeled every post. `lean()`
turns that second part into a number with its own error, so a claim such as "most posts are negative"
has to survive both chance and the choice of labeler (claims.py). The idea is prediction-powered
inference (Angelopoulos et al., 2023): many machine labels, a few careful ones, and an error for the gap.

A post drawn while a new prompt was being written carries that prompt's label as `next`. It replaces
`first` once the prompt is in use (relabel.py). Posts the new wording was written on are marked `tuned`
with the labels it was written for: they count for the lean, but not for how well the readers agree.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path


def summary(data: Path) -> dict:
    """{"rater", "labeled_on", "posts", "modules": {module: {field: {n, agree, kappa, first, second, table}}}}
    `n`, `agree` and `kappa` leave out posts the prompt was tuned on; the rest is over all posts."""
    path = data / "audit" / "second-rater.json"
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text())
    modules = {}
    for module in dict.fromkeys(p["module"] for p in raw["posts"]):
        rows = in_use(data, module, [p for p in raw["posts"] if p["module"] == module])
        every, fresh = compare(rows), compare(rows, tuned=False)
        modules[module] = {fld: {**v, **{k: (fresh.get(fld) or v)[k] for k in ("n", "agree", "kappa")}, "all": v["n"]}
                           for fld, v in every.items()}
    return {"rater": raw["rater"], "labeled_on": raw["labeled_on"], "posts": len(raw["posts"]), "modules": modules}


def in_use(data: Path, module: str, posts: list[dict]) -> list[dict]:
    """The posts with the labels the site shows today as `first`."""
    switched = data / "relabel" / f"{module}.json"
    if not switched.is_file():
        return [{**p, "tuned": []} for p in posts]
    return [{**p, "first": p["next"]} if p.get("next") else p for p in posts if "next" not in p or p["next"]]


def rewordings(data: Path) -> dict[str, dict[str, dict]]:
    """How often the old and the new prompt match the second reader, on posts the new wording was not
    tuned on: {module: {field: {n, old, new}}}, for the fields whose definition changed."""
    path = data / "audit" / "second-rater.json"
    posts = json.loads(path.read_text())["posts"] if path.is_file() else []
    out: dict[str, dict[str, dict]] = {}
    for module in dict.fromkeys(p["module"] for p in posts):
        both = [p for p in posts if p["module"] == module and p.get("next")]
        for fld in sorted({f for p in both for f in p.get("tuned", [])}):
            fresh = [p for p in both if fld in p["second"] and fld not in p.get("tuned", [])]
            if fresh:
                out.setdefault(module, {})[fld] = {
                    "n": len(fresh), **{name: sum(p[key][fld] == p["second"][fld] for p in fresh) / len(fresh)
                                        for name, key in (("old", "first"), ("new", "next"))}}
    return out


def compare(posts: list[dict], tuned: bool = True) -> dict:
    """{field: {n, agree, kappa, first, second, table}} for the fields both readers labeled.
    table: {first label: {second label: posts}}."""
    pairs: dict[str, list[tuple[str, str]]] = {}
    for r in posts:
        for fld, second in r["second"].items():
            if r["first"].get(fld) is not None and (tuned or fld not in r.get("tuned", [])):
                pairs.setdefault(fld, []).append((r["first"][fld], second))
    fields = {}
    for fld, ps in pairs.items():
        n = len(ps)
        first, second = Counter(a for a, _ in ps), Counter(b for _, b in ps)
        agree = sum(a == b for a, b in ps) / n
        chance = sum(first[k] * second[k] for k in first) / n ** 2
        table: dict[str, dict[str, int]] = {}
        for (a, b), k in sorted(Counter(ps).items()):
            table.setdefault(a, {})[b] = k
        fields[fld] = {"n": n, "agree": agree, "kappa": (agree - chance) / (1 - chance) if chance < 1 else 1.0,
                       "first": {k: v / n for k, v in first.items()}, "second": {k: v / n for k, v in second.items()},
                       "table": table}
    return fields


def lean(table: dict[str, dict[str, int]] | None, label: str, minus: str | None = None) -> tuple[float, float]:
    """How much higher the pipeline puts a label's share than the second reader does, and the standard
    error of that. With `minus`, the same for the gap between two labels. The error counts one more
    disagreement than was seen, so a small sample without any never claims to be exact."""
    cells = [(a, b, n) for a, row in (table or {}).items() for b, n in row.items()]
    total = sum(n for *_, n in cells)
    if not total:
        return 0.0, 0.0
    w = lambda x: (x == label) - (x == minus)
    shift = sum((w(a) - w(b)) * n for a, b, n in cells) / total
    square = (sum((w(a) - w(b)) ** 2 * n for a, b, n in cells) + 1) / total
    return shift, math.sqrt(max(square - shift ** 2, 0) / total)
