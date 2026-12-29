"""Does the labeler read a mood the way its author meant it?

App Store reviews come with an answer key: the writer's own star rating. The stars are removed, the
text is labeled as if it were a post about that company, and the label is compared with the stars.
Three-star reviews are left out, because three stars don't say which way the writer leaned.
"""

from __future__ import annotations

from collections import Counter

from ..config import Config
from ..http import HttpClient
from . import label, modules, need, seed, shuffled, topic_names
from .samples import APPS, cached, reviews

PER_CELL = 75        # reviews per app and side (unhappy: 1-2 stars, happy: 4-5 stars)
LEAST = 25           # with fewer than this for some app and side, there is no result
SIDES = {"unhappy": (1, 2), "happy": (4, 5)}
OUTCOMES = ("positive", "neutral", "negative")


def draw(pool: list[dict], per_cell: int = PER_CELL) -> list[dict]:
    """The same number of happy and unhappy reviews per app, where the store has enough."""
    out = []
    for company in APPS:
        for side, stars in SIDES.items():
            rows = [r for r in pool if r["company"] == company and r["stars"] in stars]
            out += [{**r, "side": side} for r in shuffled(rows, f"{seed('ratings')}:{company}:{side}")[:per_cell]]
    return shuffled(out, seed("ratings"))


def tally(rows: list[dict]) -> dict:
    """{side: {n, positive, neutral, negative, off_topic}} for labeled reviews."""
    out = {}
    for side in SIDES:
        mine = [r for r in rows if r["side"] == side and r["label"]]
        c = Counter("off_topic" if r["label"]["off_topic"] else r["label"]["labels"]["sentiment"] for r in mine)
        out[side] = {"n": len(mine), **{k: c[k] for k in (*OUTCOMES, "off_topic")}}
    return out


def run(config: Config, client: HttpClient) -> dict:
    names = topic_names(config)
    rows = draw(cached(config, "ratings", lambda: reviews(client)))
    for c in APPS:
        for side in SIDES:
            need(sum(r["company"] == c and r["side"] == side for r in rows), LEAST, f"{side} reviews of {APPS[c][0]}")
    items = [{"text": r["text"], "topic_names": [names[r["company"]]]} for r in rows]
    for r, got in zip(rows, label(modules(config)["mood"], items, config, "ratings")):
        r["label"] = got
    done = sum(1 for r in rows if r["label"])
    need(done, len(rows) * 4 // 5, "reviews labeled")
    return {"sent": len(rows), "labeled": done, "all": tally(rows),
            "apps": {c: {"name": APPS[c][0], **tally([r for r in rows if r["company"] == c])} for c in APPS}}
