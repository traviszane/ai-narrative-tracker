"""Margins of error and difference tests for shares of labeled posts.

Posts are not independent evidence in two ways. One news story can move a whole day, and one account
can post the same kind of thing day after day. So errors are clustered both ways (Cameron, Gelbach
and Miller, 2011): the day-clustered variance of a ratio, never smaller than the plain sampling
variance of that many posts, plus what accounts add by leaning the same way on different days
(`account_se`). Intervals use Student's t with (days - 1) degrees of freedom. How often these margins
raise a false alarm is measured in checks/alarms.py. `site/static/claims.js` ports this file for the
browser; tests/test_claims.py checks that both give the same answers.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

MIN_DAYS = 4      # fewer days than this: no interval, so no verdict


@dataclass
class Estimate:
    value: float   # a share, or a difference between two shares
    se: float
    df: float
    n: int = 0
    days: int = 0

    def margin(self, conf: float = 0.95) -> float:
        return t_crit(self.df, conf) * self.se

    @property
    def p(self) -> float:
        """Two-sided p-value for "the true value is zero"."""
        return t_two_sided(self.value / self.se, self.df) if self.se else 1.0


def account_se(cells: Iterable[tuple[object, float, int]], value: float, posts: int | None = None) -> float:
    """The part of a share's standard error that comes from accounts posting on several days.
    cells: (account, hits, posts), one per account and day. Accounts seen on one day add nothing, so
    they may be left out if `posts` gives the number of posts from everyone. An account whose posts lean one way every
    day is one voice, not many; the products of its deviations on different days say how much of
    that there is. Zero when nobody posts twice, or when repeat posters don't lean."""
    by: dict[object, list[float]] = {}
    total = 0
    for account, x, n in cells:
        by.setdefault(account, []).append(x - value * n)
        total += n
    shared = sum(sum(e) ** 2 - sum(v * v for v in e) for e in by.values() if len(e) > 1)
    return math.sqrt(shared) / (posts or total) if shared > 0 else 0.0


def share(rows: list[tuple[int, int]], accounts: float = 0.0) -> Estimate | None:
    """rows: (hits, labeled posts) per day. accounts: account_se() for the same posts."""
    rows = [(x, n) for x, n in rows if n]
    k, total = len(rows), sum(n for _, n in rows)
    if k < MIN_DAYS:
        return None
    hits = sum(x for x, _ in rows)
    p = hits / total
    cluster = k / (k - 1) * sum((x - p * n) ** 2 for x, n in rows) / total ** 2
    q = (hits + 2) / (total + 4)          # keeps a 0% or 100% share from claiming no error at all
    return Estimate(p, math.sqrt(max(cluster, q * (1 - q) / total) + accounts ** 2), k - 1, total, k)


def difference(a: Estimate | None, b: Estimate | None) -> Estimate | None:
    """a - b for two separate groups of posts (Welch's degrees of freedom)."""
    if not a or not b:
        return None
    va, vb = a.se ** 2, b.se ** 2
    df = (va + vb) ** 2 / (va ** 2 / a.df + vb ** 2 / b.df)
    return Estimate(a.value - b.value, math.sqrt(va + vb), df, a.n + b.n, min(a.days, b.days))


def paired(rows: list[tuple[int, int, int]], accounts: float = 0.0) -> Estimate | None:
    """Share x minus share y among the same posts. rows: (x hits, y hits, labeled posts) per day.
    accounts: account_se() with x - y as the hits."""
    rows = [r for r in rows if r[2]]
    k, total = len(rows), sum(r[2] for r in rows)
    if k < MIN_DAYS:
        return None
    x, y = sum(r[0] for r in rows), sum(r[1] for r in rows)
    d = (x - y) / total
    cluster = k / (k - 1) * sum((a - b - d * n) ** 2 for a, b, n in rows) / total ** 2
    px, py = (x + 1) / (total + 2), (y + 1) / (total + 2)
    return Estimate(d, math.sqrt(max(cluster, (px + py - (px - py) ** 2) / total) + accounts ** 2), k - 1, total, k)


def discoveries(pvalues: dict[str, float], q: float) -> set[str]:
    """Benjamini-Hochberg: the ids that stay when at most a share `q` of them should be false alarms.
    Checking dozens of measures a week makes some look unusual by luck; this accounts for that."""
    ranked = sorted(pvalues.items(), key=lambda kv: kv[1])
    keep = 0
    for i, (_, p) in enumerate(ranked, 1):
        if p <= q * i / len(ranked):
            keep = i
    return {k for k, _ in ranked[:keep]}


def wilson(hits: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a plain share (one group of posts, no days to cluster by)."""
    if not n:
        return 0.0, 1.0
    p, z2 = hits / n, z * z
    mid = (p + z2 / (2 * n)) / (1 + z2 / n)
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / (1 + z2 / n)
    return mid - half, mid + half


# ------------------------------------------------------------------ Student's t
def _betacf(a: float, b: float, x: float) -> float:
    tiny = 1e-300
    c, d = 1.0, 1 - (a + b) * x / (a + 1)
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        for aa in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                   -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1 + aa * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + aa / c
            c = c if abs(c) > tiny else tiny
            h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return h


def _betainc(a: float, b: float, x: float) -> float:
    if x <= 0 or x >= 1:
        return 0.0 if x <= 0 else 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1 - front * _betacf(b, a, 1 - x) / b


def t_two_sided(t: float, df: float) -> float:
    return _betainc(df / 2, 0.5, df / (df + t * t))


def t_crit(df: float, conf: float = 0.95) -> float:
    lo, hi = 0.0, 1000.0
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if t_two_sided(mid, df) > 1 - conf else (lo, mid)
    return (lo + hi) / 2
