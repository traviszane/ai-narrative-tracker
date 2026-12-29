"""How often does the claim test find a difference where there is none?

Real posts, fake differences. Three ways to build a comparison whose true answer is "no difference":

    crowds   split the accounts into two random groups and compare the groups on the same days
    weeks    deal the days into two fake weeks and compare them
    labels   for each account, flip a coin to swap two labels (say doom and utopia), so neither can lead

A 95% margin allows a false alarm 5% of the time. More than that and the margins are too small.
Every test runs twice: with the margins the site uses, and with the simpler ones that ignore how
much some accounts post.
"""

from __future__ import annotations

import os
import random
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor

from .. import claims, stats
from ..config import Config
from ..http import HttpClient
from . import need, seed

DAYS, WEEK = 30, 7
ROUNDS = 60
LEAST = 2000      # fake comparisons


def _p(e: stats.Estimate | None) -> float | None:
    return e.p if e and e.se else None


def _share(cells: list[tuple[str, str, int, int]], clustered: bool) -> stats.Estimate | None:
    """cells: (day, account, hits, posts)."""
    days = defaultdict(lambda: [0, 0])
    for d, _, x, n in cells:
        days[d][0] += x
        days[d][1] += n
    total = sum(n for _, n in days.values())
    if not total:
        return None
    p = sum(x for x, _ in days.values()) / total
    return stats.share([tuple(v) for v in days.values()], stats.account_se(((a, x, n) for _, a, x, n in cells), p) if clustered else 0.0)


def _paired(cells: list[tuple[str, str, int, int, int]], clustered: bool) -> stats.Estimate | None:
    """cells: (day, account, x hits, y hits, posts)."""
    days = defaultdict(lambda: [0, 0, 0])
    for d, _, x, y, n in cells:
        for k, v in enumerate((x, y, n)):
            days[d][k] += v
    total = sum(v[2] for v in days.values())
    if not total:
        return None
    gap = sum(v[0] - v[1] for v in days.values()) / total
    return stats.paired([tuple(v) for v in days.values()],
                        stats.account_se(((a, x - y, n) for _, a, x, y, n in cells), gap) if clustered else 0.0)


def _cells(rows_by_day: dict[str, list[dict]], fld: str) -> dict[tuple[str, str], dict[str, int]]:
    """(day, account) -> {label: posts} for posts that carry the field."""
    out: dict[tuple[str, str], dict[str, int]] = {}
    for d, rows in rows_by_day.items():
        for r in rows:
            lab = r["labels"].get(fld)
            if lab is not None:
                c = out.setdefault((d, r["account"]), {})
                c[lab] = c.get(lab, 0) + 1
    return out


def simulate(s: str, by_day: dict[str, list[dict]], rounds: int, key: str) -> list[dict]:
    """Fake comparisons about one subject, one row each: {kind, subject, measure, p, p_simple}."""
    out = []
    ms = claims.MEASURES_FOR[s]
    cells = {f: _cells(by_day, f) for f in sorted({claims.MEASURES[m][0] for m in ms})}
    rng = random.Random(f"{key}:{s}")
    accounts = sorted({a for c in cells.values() for _, a in c})
    for _ in range(rounds):
        side = {a: rng.randrange(2) for a in accounts}
        week = {d: k // WEEK for k, d in enumerate(rng.sample(sorted(by_day), len(by_day))[:2 * WEEK])}
        for i, m in enumerate(ms):
            fld, one, _ = claims.MEASURES[m]
            rows = [(d, a, c.get(one, 0), sum(c.values())) for (d, a), c in cells[fld].items()]
            for kind, group in (("crowds", lambda r: side[r[1]]), ("weeks", lambda r: week.get(r[0]))):
                halves = [[r for r in rows if group(r) == g] for g in (0, 1)]
                if min(sum(r[3] for r in h) for h in halves) >= claims.MIN_POSTS:
                    ps = [_p(stats.difference(_share(halves[0], c), _share(halves[1], c))) for c in (True, False)]
                    out.append({"kind": kind, "subject": s, "measure": m, "p": ps[0], "p_simple": ps[1]})
            others = [claims.MEASURES[o][1] for o in ms[i + 1:] if claims.MEASURES[o][0] == fld]
            if others and sum(r[3] for r in rows) >= claims.MIN_POSTS:
                two = rng.choice(others)
                pair = [(d, a, *((c.get(two, 0), c.get(one, 0)) if side[a] else (c.get(one, 0), c.get(two, 0))), sum(c.values()))
                        for (d, a), c in cells[fld].items()]
                ps = [_p(_paired(pair, c)) for c in (True, False)]
                out.append({"kind": "labels", "subject": s, "measure": m, "p": ps[0], "p_simple": ps[1]})
    return [r for r in out if None not in (r["p"], r["p_simple"])]


def rates(rows: list[dict], level: float = 0.05) -> dict:
    n = len(rows)
    return {"tests": n, "ours": round(sum(r["p"] < level for r in rows) / n, 4) if n else None,
            "simple": round(sum(r["p_simple"] < level for r in rows) / n, 4) if n else None}


def run(config: Config, client: HttpClient | None = None, rounds: int = ROUNDS) -> dict:
    posts = claims.posts(config.path("data"))
    days = sorted({d for s in posts.values() for d in s})[-DAYS:]
    need(len(days), 2 * WEEK, "days of data")
    with ProcessPoolExecutor(min(4, os.cpu_count() or 1)) as pool:      # one subject at a time, four at once
        jobs = [pool.submit(simulate, s, {d: by_day[d] for d in days if by_day.get(d)}, rounds, seed("alarms"))
                for s, by_day in posts.items()]
        rows = [r for job in jobs for r in job.result()]
    need(len(rows), LEAST, "comparisons")
    return {"days": [days[0], days[-1]], "all": rates(rows),
            "kinds": {k: rates([r for r in rows if r["kind"] == k]) for k in ("crowds", "weeks", "labels")},
            "subjects": {s: rates([r for r in rows if r["subject"] == s and r["kind"] == "crowds"]) for s in posts}}
