"""Margins of error: known t values, clustering by day, and the false-discovery rule."""

import random

import pytest

from tracker import agreement, stats

from conftest import REPO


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


def test_published_agreement_matches_the_method_page():
    audit = agreement.summary(REPO / "data")
    text = (REPO / "docs" / "methodology.md").read_text()
    for name, fld in (("Mood:", "sentiment"), ("Framing:", "framing"), ("Bubble:", "stance"), ("Slop:", "where")):
        f = audit["fields"][fld]
        row = next(line for line in text.splitlines() if line.startswith(f"| {name}"))
        assert f"| {f['n']} | {f['agree'] * 100:.0f}% | {f['kappa']:.2f} |" in row, row
