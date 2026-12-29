"""Margins of error: known t values, clustering by day and by account, and the false-discovery rule."""

import random

import pytest

from tracker import stats


@pytest.mark.parametrize("df,crit", [(3, 3.182), (6, 2.447), (12, 2.179), (29, 2.045), (1000, 1.962)])
def test_t_critical_values(df, crit):
    assert stats.t_crit(df) == pytest.approx(crit, abs=0.001)
    assert stats.t_two_sided(crit, df) == pytest.approx(0.05, abs=0.0005)


def test_share_needs_days_and_widens_when_days_disagree():
    assert stats.share([(5, 10)] * 3) is None
    calm, jumpy = stats.share([(50, 100)] * 10), stats.share([(20, 100), (80, 100)] * 5)
    assert calm.value == jumpy.value == 0.5 and jumpy.se > 3 * calm.se
    assert stats.share([(0, 50)] * 5).margin() > 0          # 0% is never claimed as exact


def test_intervals_cover_the_truth_about_95_percent_of_the_time():
    rng = random.Random(7)
    hits = 0
    for _ in range(600):
        rows = []
        for _ in range(14):
            p = min(max(rng.gauss(0.4, 0.08), 0), 1)        # days differ, as real ones do
            rows.append((sum(rng.random() < p for _ in range(40)), 40))
        e = stats.share(rows)
        hits += abs(e.value - 0.4) <= e.margin()
    assert 0.92 <= hits / 600 <= 0.98


def test_paired_and_independent_differences():
    d = stats.paired([(10, 5, 50)] * 8)
    assert d.value == pytest.approx(0.1) and d.p < 0.01
    a, b = stats.share([(30, 50)] * 8), stats.share([(20, 50)] * 8)
    assert stats.difference(a, b).value == pytest.approx(0.2)
    assert stats.difference(a, None) is None


def test_false_discovery_rule():
    ps = {"a": 0.001, "b": 0.02, "c": 0.04, **{f"n{i}": 0.5 for i in range(57)}}
    assert stats.discoveries(ps, 0.10) == {"a"}              # 0.02 is unremarkable among 60 checks
    assert stats.discoveries({"b": 0.02}, 0.10) == {"b"}
    assert stats.discoveries({}, 0.10) == set()


def brute(cells, value):
    """What accounts add, straight from the definition: products of one account's deviations on different days."""
    by = {}
    for account, x, n in cells:
        by.setdefault(account, []).append(x - value * n)
    shared = sum(e[i] * e[j] for e in by.values() for i in range(len(e)) for j in range(len(e)) if i != j)
    return max(shared, 0) ** 0.5 / sum(n for *_, n in cells)


def test_one_account_saying_the_same_thing_every_day_is_one_voice():
    crowd = [(f"p{d}-{k}", k % 2, 1) for d in range(10) for k in range(40)]          # everybody posts once, half and half
    assert stats.account_se(crowd, 0.5) == 0.0
    loud = crowd + [("loud", 5, 5) for _ in range(10)]
    value = sum(x for _, x, _ in loud) / sum(n for *_, n in loud)
    assert stats.account_se(loud, value) == pytest.approx(brute(loud, value)) and stats.account_se(loud, value) > 0.03
    fair = crowd + [("both sides", d % 2 * 5, 5) for d in range(10)]                 # posts a lot, leans no way
    assert stats.account_se(fair, 0.5) < 0.01
    # Accounts seen on one day add nothing, so leaving them out changes nothing when the total is given.
    assert stats.account_se([c for c in loud if c[0] == "loud"], value, posts=450) == pytest.approx(stats.account_se(loud, value))
    rows = [(25, 45)] * 10
    assert stats.share(rows, stats.account_se(loud, value)).margin() > 1.5 * stats.share(rows).margin()


def test_margins_hold_when_a_few_accounts_post_every_day():
    """Accounts are drawn from a crowd in which 40% lean one way; a tenth of them post five times a day."""
    rng = random.Random(11)
    simple = ours = 0
    for _ in range(300):
        people = [(f"a{k}", rng.random() < 0.4, 5 if k < 8 else 1) for k in range(80)]
        cells = [(name, n * leans, n) for _ in range(12) for name, leans, n in people if n == 5 or rng.random() < 0.3]
        days, i = [], 0
        for size in _day_sizes(cells):
            day = cells[i:i + size]
            days.append((sum(x for _, x, _ in day), sum(n for *_, n in day)))
            i += size
        value = sum(x for x, _ in days) / sum(n for _, n in days)
        for se, plain in ((0.0, True), (stats.account_se(cells, value), False)):
            e = stats.share(days, se)
            hit = abs(e.value - 0.4) <= e.margin()
            simple, ours = simple + (plain and hit), ours + (not plain and hit)
    assert simple / 300 < 0.6 < 0.88 < ours / 300                    # far too narrow without the accounts


def _day_sizes(cells):
    """Rows per day, for cells listed day by day: a day starts again at the first account."""
    starts = [i for i, c in enumerate(cells) if c[0] == "a0"] + [len(cells)]
    return [b - a for a, b in zip(starts, starts[1:])]
