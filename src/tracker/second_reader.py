"""Another model reads posts we have labeled, blind. This draws the posts and files its answers.

    python -m tracker.second_reader draw [--per-topic 100] [--per-module 300]
    python -m tracker.second_reader add answers.json --rater "Claude Opus 5.6"

`draw` writes data/raw/second-reader/to-read.json: random posts nobody has read twice yet, enough to bring
every mood topic, Bubble and Slop up to the number asked for. Each post is shown exactly as the labeler
gets it (the same excerpt and topic names), and our label is not in the file. Our first readings used
shorter excerpts made by hand, and long posts lost their point: that is why this is code now.

The reader labels by the definitions in the prompt named with each module, and answers with the same list
plus `labels`: {"sentiment": "negative", "framing": "doom"}, or null for a post that is off topic.
`add` puts those next to ours in data/audit/second-rater.json. agreement.py does the math.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from . import relabel, usage
from .checks import shuffled
from .checks.repeat import SINCE, items_for
from .checks.samples import labeled, with_text
from .classify import encode_posts
from .config import Config, load_config
from .http import HttpClient
from .modules import load_modules
from .mood import load_topics

MODULES = ("mood", "bubble", "slop")


def read_so_far(config: Config) -> dict:
    return json.loads((config.path("data") / "audit" / "second-rater.json").read_text())


def to_read(config: Config, client: HttpClient, per_topic: int = 100, per_module: int = 300) -> list[dict]:
    """[{"module", "prompt", "id", "topics", "text"}], in random order. A module whose posts are being labeled
    again waits until that is done: its labels of today are about to go."""
    mods, done = load_modules(config), read_so_far(config)["posts"]
    topics = {t.id: t for t in load_topics(mods["mood"])}
    waiting = {m.id for m, _ in relabel.waiting(config)}
    out = []
    for m in (m for m in MODULES if m not in waiting):
        read, new = [p for p in done if p["module"] == m], []
        fresh = shuffled(labeled(config.path("data"), m, SINCE), f"second-reader:{m}")
        for topic in topics if m == "mood" else [None]:
            on = lambda r: topic is None or topic in r["topics"]
            short = (per_topic if topic else per_module) - sum(map(on, read + new))
            taken = {r["id"] for r in read + new}
            pool = [r for r in fresh if on(r) and r["id"] not in taken]
            if short > 0:      # a few extra, since some posts have been deleted
                new += with_text(pool[:short + short // 5 + 5], config, client)[:short]
        shown = json.loads(encode_posts(items_for(mods[m], new, topics), config.max_chars))
        out += [{"module": m, "prompt": f"prompts/{mods[m].prompt}.md", "id": r["id"], "topics": s.get("topics", []), "text": s["text"]}
                for r, s in zip(new, shown)]
    return shuffled(out, "second-reader:order")


def add(config: Config, answers: list[dict], rater: str) -> Counter:
    """File the answers beside our labels. Everything is checked before anything is written."""
    raw, mods, data = read_so_far(config), load_modules(config), config.path("data")
    if rater != raw["rater"]:
        raise ValueError(f"the file holds the labels of {raw['rater']}. Two readers can't share it")
    ours = {(m, r["id"]): r for m in MODULES for r in labeled(data, m)}
    have, new, count = {(p["module"], p["id"]) for p in raw["posts"]}, [], Counter()
    for a in answers:
        key = (a["module"], a["id"])
        if key in have or key not in ours:
            raise ValueError(f"{key} has been read already" if key in have else f"{key} is no post of ours")
        have.add(key)
        allowed = mods[a["module"]].all_labels
        if a["labels"] is None:
            count["off topic"] += 1
            continue
        if a["labels"].keys() != allowed.keys() or any(v not in allowed[f] for f, v in a["labels"].items()):
            raise ValueError(f"{key}: {a['labels']} doesn't fit the definitions")
        r = ours[key]
        new.append({"module": a["module"], "date": r["date"], "id": r["id"], "sample": usage.utc_today().isoformat(),
                    **({"topics": sorted(r["topics"])} if r.get("topics") else {}),
                    "first": {f: r["labels"][f] for f in allowed if r["labels"].get(f)}, "second": a["labels"]})
        count[a["module"]] += 1
    raw["labeled_on"] = usage.utc_today().isoformat()
    raw["posts"] = sorted(raw["posts"] + new, key=lambda p: MODULES.index(p["module"]))      # one block per module, oldest reading first
    write(data / "audit" / "second-rater.json", raw)
    return count


def write(path: Path, raw: dict) -> None:
    """One post per line, so a change shows which posts it touched."""
    dump = lambda v, **kw: json.dumps(v, ensure_ascii=False, **kw)
    head = "".join(f" {dump(k)}: {dump(v)},\n" for k, v in raw.items() if k != "posts")
    rows = ",\n".join("  " + dump(p, separators=(",", ":")) for p in raw["posts"])
    path.write_text(f'{{\n{head} "posts": [\n{rows}\n ]\n}}\n')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Have posts labeled a second time by another model")
    does = parser.add_subparsers(dest="do", required=True)
    draw = does.add_parser("draw", help="write a reading list without our labels")
    draw.add_argument("--per-topic", type=int, default=100)
    draw.add_argument("--per-module", type=int, default=300)
    filing = does.add_parser("add", help="file the answers")
    filing.add_argument("answers", type=Path)
    filing.add_argument("--rater", required=True)
    args, config = parser.parse_args(argv), load_config()
    if args.do == "add":
        print(dict(add(config, json.loads(args.answers.read_text()), args.rater)))
        return 0
    rows, path = to_read(config, HttpClient(config), args.per_topic, args.per_module), config.path("raw") / "second-reader" / "to-read.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    print(f"{len(rows)} posts to read in {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
