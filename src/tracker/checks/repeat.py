"""Does the labeler give the same post the same label twice?

A random sample of posts from each module is labeled again, in new company, and compared with the
labels the nightly run gave them. Two numbers matter: how often one post's label changes, and how far
that moves a total, since flips in both directions cancel out.
"""

from __future__ import annotations

from ..agreement import compare
from ..config import Config
from ..http import HttpClient
from ..mood import load_topics
from . import label, modules, need
from .samples import cached, draw, with_text

PER_MODULE, LEAST = 150, 100
SINCE = "2026-11-28"     # the first day labeled with today's prompts


def items_for(module, rows: list[dict], topics: dict) -> list[dict]:
    """The rows as the nightly run would send them: same excerpt, same topic names."""
    out = []
    for r in rows:
        first = topics[r["topics"][0]].first_match if r.get("topics") else module.first_match
        out.append({"text": r["text"], "focus": first(" ".join(r["text"].split())),
                    **({"topic_names": [topics[t].name for t in r["topics"]]} if r.get("topics") else {})})
    return out


def run(config: Config, client: HttpClient) -> dict:
    mods = modules(config)
    topics = {t.id: t for t in load_topics(mods["mood"])}
    out = {}
    for m in ("mood", "bubble", "slop"):
        pool = cached(config, f"repeat-{m}", lambda: with_text(
            draw(config.path("data"), m, PER_MODULE + 10, "repeat", since=SINCE), config, client))
        rows = pool[:PER_MODULE]
        need(len(rows), LEAST, f"{m} posts that can still be read")
        got = label(mods[m], items_for(mods[m], rows, topics), config, f"repeat-{m}")
        pairs = [{"first": r["labels"], "second": g["labels"]} for r, g in zip(rows, got) if g and not g["off_topic"]]
        need(len(pairs), LEAST // 2, f"{m} posts labeled twice")
        out[m] = {"prompt": mods[m].prompt, "posts": len(rows), "labeled": sum(1 for g in got if g), "off_topic_now": sum(1 for g in got if g and g["off_topic"]),
                  "fields": {f: {"n": v["n"], "agree": round(v["agree"], 4), "kappa": round(v["kappa"], 3), "table": v["table"]}
                             for f, v in compare(pairs).items()}}
    return {"modules": out, "since": SINCE}
