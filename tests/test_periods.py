"""Time frames on the module pages: which ranges are offered, what they compare with, weekly
points for long ranges, and the "What changed" rows."""

import json
from datetime import date, timedelta

import pytest

from tracker.web import build as site_build
from tracker.web import periods as P

from conftest import REPO


def by_slug(items):
    return {p.slug: p for p in items}


def test_ranges_need_half_their_length_in_data():
    ranges, weeks = P.all_periods(date(2026, 11, 21), date(2026, 12, 12))   # 22 days of data
    r = by_slug(ranges)
    assert [p.slug for p in ranges if p.available] == ["", "previous-7-days", "30-days", "all"]
    assert (r[""].start, r[""].end, r[""].prev) == ("2026-12-06", "2026-12-12", ("2026-11-29", "2026-12-05"))
    assert (r["previous-7-days"].start, r["previous-7-days"].end) == ("2026-11-29", "2026-12-05")
    assert r["30-days"].start == "2026-11-21"           # starts where tracking began
    assert r["all"].prev is None and r["all"].phrase == "since tracking began"
    ranges, _ = P.all_periods(date(2026, 1, 1), date(2026, 12, 12))
    assert all(p.available for p in ranges)


def test_weeks_are_complete_calendar_weeks_newest_first():
    _, weeks = P.all_periods(date(2026, 11, 21), date(2026, 12, 12))
    assert [w.slug for w in weeks] == ["week/2026-11-30", "week/2026-11-23", "week/2026-11-16"]
    w = weeks[0]
    assert (w.start, w.end, w.prev) == ("2026-11-30", "2026-12-06", ("2026-11-23", "2026-11-29"))
    assert weeks[-1].start == "2026-11-21" and w.phrase == "in the week of Nov 30"
    assert w.path("/mood/") == "/mood/week/2026-11-30/"


def test_compare_only_with_a_mostly_covered_period():
    days = [{"date": (date(2026, 11, 21) + timedelta(days=i)).isoformat()} for i in range(22)]
    r = by_slug(P.all_periods(date(2026, 11, 21), date(2026, 12, 12))[0])
    assert len(r[""].prev_rows(days)) == 7
    assert r["30-days"].prev_rows(days) == []            # nothing before tracking began


def test_weekly_points_sum_counts_and_recompute_shares():
    rows = [{"date": f"2026-11-{d}", "on_topic": 10, "collected": 12, "classified": 10,
             "labels": {"stance": {"skeptic": s, "booster": 10 - s}}} for d, s in ((23, 2), (24, 8), (30, 5))]
    wk = P.weekly(rows, "bubble")
    assert [w["date"] for w in wk] == ["2026-11-23", "2026-11-30"]
    assert wk[0]["shares"]["stance"]["skeptic"] == 0.5 and wk[0]["on_topic"] == 10   # per-day average
    mood = [{"date": "2026-11-23", "total_items": 100, "counts": {"sentiment": {"negative": 40}, "framing": {"doom": 10, "utopia": 5}},
             "topics": {"agi": {"name": "AGI", "labeled": 20, "counts": {"sentiment": {"negative": 5}, "framing": {}}}}},
            {"date": "2026-11-24", "total_items": 100, "counts": {"sentiment": {"negative": 60}, "framing": {"doom": 30, "utopia": 5}},
             "topics": {"agi": {"name": "AGI", "labeled": 20, "counts": {"sentiment": {"negative": 15}, "framing": {}}}}}]
    [m] = P.weekly(mood, "mood")
    assert m["total_items"] == 200 and m["doom_share"] == 0.2 and m["doom_utopia_balance"] == 0.15
    assert m["topics"]["agi"]["labeled"] == 40 and m["topics"]["agi"]["counts"]["sentiment"]["negative"] == 20


@pytest.mark.parametrize("args,kind,change,direction", [
    ((0.62, 0.50), "share", "+12.0 pts", "up"), ((0.40, 0.45), "share", "−5.0 pts", "down"),
    ((0.30, 0.30), "share", "no change", ""), ((150, 100), "count", "+50%", "up"),
    ((0.30, None), "share", "", ""),
])
def test_change_row(args, kind, change, direction):
    row = P.change_row("x", *args, kind=kind)
    assert row["change"] == change and row["direction"] == direction


def test_site_builds_every_time_frame(project, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for d in ("site", "docs"):
        (repo / d).symlink_to(REPO / d)
    (repo / "briefings").mkdir()
    out = tmp_path / "out"
    site_build.build(out=out, data=REPO / "data", repo=repo)
    series = json.loads((REPO / "data" / "series" / "mood.json").read_text())["days"]
    first, latest = date.fromisoformat(series[0]["date"]), date.fromisoformat(series[-1]["date"])
    ranges, weeks = P.all_periods(first, latest)
    for module in ("mood", "bubble", "slop"):
        for p in [r for r in ranges if r.available] + weeks:
            page = out / p.path(f"/{module}/").strip("/") / "index.html"
            assert page.exists(), page
            html = page.read_text()
            assert 'aria-label="Time frame"' in html and 'aria-current="page"' in html
    assert (out / "launches" / "index.html").exists() and (out / "launches" / "past-7-days" / "index.html").exists()
    week = (out / "mood" / weeks[0].slug / "index.html").read_text()
    assert "What changed since" in week and "pts" in week and "margin of error" in week
    assert "in the week of" in week
    unavailable = [r for r in ranges if not r.available]
    for r in unavailable:
        assert not (out / "mood" / r.slug).exists()


def test_weekly_points_page_for_a_long_range(project, tmp_path):
    """A year of synthetic data: the year page draws weekly points and compares with the year before."""
    data = tmp_path / "data"
    (data / "series").mkdir(parents=True)
    start = date(2025, 1, 1)
    days = [{"date": (start + timedelta(days=i)).isoformat(), "collected": 30, "on_topic": 30, "off_topic": 0,
             "classified": 30, "labels": {"stance": {"skeptic": 15 + i % 5, "booster": 5, "analysis": 10 - i % 5, "joke": 0},
                                          "subject": {"valuations": 10, "capex": 5, "jobs": 5, "capabilities": 5, "other": 5}},
             "shares": {}, "estimated": False} for i in range(740)]
    for r in days:
        r["shares"] = {f: {k: v / 30 for k, v in c.items()} for f, c in r["labels"].items()}
    (data / "series" / "bubble.json").write_text(json.dumps({"days": days}))
    repo = tmp_path / "repo"
    repo.mkdir()
    for d in ("site", "docs"):
        (repo / d).symlink_to(REPO / d)
    (repo / "briefings").mkdir()
    out = tmp_path / "out"
    site_build.build(out=out, data=data, repo=repo)
    html = (out / "bubble" / "year" / "index.html").read_text()
    assert "Weekly points" in html and "in the past year" in html and "What changed" in html
    assert html.count("<tr>") < 140   # ~53 weekly points per table, not 365 days
