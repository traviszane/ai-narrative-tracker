"""The whole pipeline, offline: stub sources -> files on disk."""

import json
from datetime import date, datetime

import pytest

from tracker import daily
from tracker.http import SourceError

TODAY = date(2026, 11, 28)


class StubSource:
    """Returns one matching item per query per day, plus one off-topic and one duplicate."""
    batch_queries = False

    def __init__(self, name, fail=False):
        self.name, self.fail, self.calls = name, fail, 0

    def search(self, queries, start, end, max_pages=None):
        self.calls += 1
        if self.fail:
            raise SourceError(f"{self.name}: HTTP 503")
        day = start.date().isoformat()
        q = queries[0]
        text = q if q.endswith(" AI") else f"Thinking about {q} today"
        base = {"source": self.name, "created": f"{day}T12:00:00Z", "lang": "en", "score": 3}
        return [
            {**base, "id": f"{self.name}:{day}:{q}", "url": f"https://{self.name}.example/{day}/{q}", "text": text},
            {**base, "id": f"{self.name}:{day}:{q}", "url": f"https://{self.name}.example/{day}/{q}", "text": text},
            {**base, "id": f"{self.name}:{day}:{q}:x", "url": f"https://{self.name}.example/{day}/{q}/x",
             "text": "Nothing relevant here"},
        ]


@pytest.fixture
def stubs():
    return {"hn": StubSource("hn"), "bluesky": StubSource("bluesky"), "gdelt": StubSource("gdelt", fail=True)}


def run(stubs, **kw):
    return daily.run(TODAY, sources=stubs, candidates=False, **kw)


def test_target_days():
    assert daily.target_days(TODAY) == [date(2026, 11, 27)]
    assert daily.target_days(TODAY, 3) == [date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27)]


def test_daily_run_writes_public_files_without_text(project, stubs, echo_provider):
    summary = run(stubs)
    data = project / "data"
    day = "2026-11-27"

    totals = json.loads((data / "daily" / "bubble" / f"{day}.json").read_text())
    n_queries = 11  # 7 keywords + 4 context keywords in modules/bubble.toml
    assert totals["collected"] == 2 * n_queries  # hn + bluesky, deduped, off-topic dropped
    assert totals["classified"] == totals["collected"]
    assert totals["by_source"] == {"bluesky": n_queries, "hn": n_queries}
    assert totals["sources"] == {"hn": "ok", "bluesky": "ok", "gdelt": "down"}

    labels = json.loads((data / "labels" / "bubble" / f"{day}.json").read_text())
    assert labels[0]["labels"] == {"stance": "skeptic", "subject": "valuations", "sentiment": "positive",
                                  "framing": "doom"}
    for path in (data / "labels").rglob("*.json"):
        assert "Thinking about" not in path.read_text()  # no post text in public files
    for folder in ("daily", "series", "spikes", "runs"):
        for path in (data / folder).rglob("*.json"):
            assert "Thinking about" not in path.read_text()

    raw = (data / "raw" / "bubble" / f"{day}.jsonl").read_text().splitlines()
    assert len(raw) == totals["collected"] and "Thinking about" in raw[0]  # raw keeps text

    series = json.loads((data / "series" / "slop.json").read_text())
    assert [d["date"] for d in series["days"]] == [day]
    assert json.loads((data / "spikes" / f"{day}.json").read_text())["spikes"] == []
    assert summary["gemini_requests"] == echo_provider["calls"] > 0
    assert summary["sources"]["gdelt"]["status"] == "down"
    assert len(list((data / "runs").glob("2026-11-28-*.json"))) == 1


def test_backfill_collects_each_day(project, stubs, echo_provider):
    summary = run(stubs, backfill=7)
    days = sorted(p.stem for p in (project / "data" / "daily" / "bubble").glob("*.json"))
    assert days == [f"2026-11-{d}" for d in range(21, 28)]
    assert summary["days"][0] == "2026-11-21"
    assert len(json.loads((project / "data" / "series" / "bubble.json").read_text())["days"]) == 7


def test_run_continues_when_classification_is_capped(project, stubs, echo_provider):
    from conftest import write_config
    write_config(project, provider="echo", max_requests=4)
    summary = run(stubs)
    assert summary["gemini_requests"] <= 4
    groups = {g["key"]: g for g in summary["groups"]}
    assert groups["bubble/2026-11-27"]["collected"] == 22
    assert all(0 < g["classified"] < g["collected"] for g in groups.values())  # both modules sampled


def test_spikes_file_lists_top_links(project, stubs, echo_provider):
    data = project / "data"
    # Ten quiet days of history, then today's run.
    for n in range(10):
        day = f"2026-11-{17 + n}"
        (data / "daily" / "bubble").mkdir(parents=True, exist_ok=True)
        (data / "daily" / "bubble" / f"{day}.json").write_text(json.dumps({
            "date": day, "collected": 2, "estimated": {"stance": {"skeptic": 1, "booster": 1}}}))
    run(stubs)
    spikes = json.loads((data / "spikes" / "2026-11-27.json").read_text())
    assert spikes["checked"]["bubble"] == {"baseline_days": 10, "enough_history": True}
    found = {(s["module"], s["field"], s["label"]) for s in spikes["spikes"]}
    assert ("bubble", "total", "all") in found and ("bubble", "stance", "skeptic") in found
    top = next(s for s in spikes["spikes"] if s["label"] == "skeptic")
    assert 0 < len(top["links"]) <= 3 and top["links"][0]["url"].startswith("https://")


def test_approved_launch_gets_seven_days_with_catch_up(project, stubs, echo_provider):
    (project / "launches" / "approved.toml").write_text('''
[[launch]]
id = "ex-7"
company = "ExampleCo"
name = "Example-7"
date = 2026-11-24
url = "https://example.com/ex-7"
keywords = ["Example-7"]
claims = ["Cheaper", "Faster", "Better at code"]
''')
    run(stubs)
    folder = project / "data" / "daily" / "launches" / "ex-7"
    assert sorted(p.stem for p in folder.glob("*.json")) == ["2026-11-24", "2026-11-25", "2026-11-26", "2026-11-27"]
    day0 = json.loads((folder / "2026-11-24.json").read_text())
    assert day0["launch_day"] == 0 and day0["collected"] == 2
    assert day0["matrix"]["counts"]["price"]["positive"] == 2
    series = json.loads((project / "data" / "series" / "launches.json").read_text())
    assert series["launches"]["ex-7"]["totals"]["collected"] == 8

    # Next day: only the new day is collected; already-done days are not repeated.
    stubs["hn"].calls = 0
    daily.run(date(2026, 11, 29), sources=stubs, candidates=False)
    assert (folder / "2026-11-28.json").is_file()
    assert len(list(folder.glob("*.json"))) == 5


def test_launch_window_ends_after_seven_days(project, stubs, echo_provider):
    (project / "launches" / "approved.toml").write_text('''
[[launch]]
id = "old"
company = "ExampleCo"
name = "Old Model"
date = 2026-11-01
keywords = ["Old Model"]
claims = ["a", "b", "c"]
''')
    run(stubs)
    assert not (project / "data" / "daily" / "launches" / "old").exists()


def test_reclassify_from_raw(project, stubs, echo_provider):
    run(stubs)
    raw = project / "data" / "raw"
    echo_provider["rules"] = [("Thinking", {"stance": "joke"})]
    summary = daily.run(TODAY, from_raw=raw)
    totals = json.loads((project / "data" / "daily" / "bubble" / "2026-11-27.json").read_text())
    # 7 keyword queries x 2 sources say "Thinking about ..."; the 4 context queries x 2 don't.
    assert totals["labels"]["stance"]["joke"] == 14 and totals["collected"] == 22
    assert summary["sources"] == {}


def test_main_prints_summary(project, monkeypatch, capsys, echo_provider):
    monkeypatch.setattr(daily, "build_sources", lambda config, client: {"hn": StubSource("hn")})
    assert daily.main(["--date", "2026-11-28", "--no-candidates"]) == 0
    out = capsys.readouterr().out
    assert "Model requests:" in out and "bubble/2026-11-27" in out


def test_off_topic_rate_per_source_and_exclusion(project, stubs, echo_provider):
    echo_provider["rules"] = [("Thinking about AGI", {"off_topic": True})]  # e.g. adjusted gross income
    summary = run(stubs)
    rates = summary["off_topic_rate"]
    assert rates["hn"]["off_topic"] == 1 and rates["bluesky"]["off_topic"] == 1
    assert rates["hn"]["rate"] == round(1 / rates["hn"]["labeled"], 4)
    totals = json.loads((project / "data" / "daily" / "bubble" / "2026-11-27.json").read_text())
    assert (totals["collected"], totals["off_topic"], totals["on_topic"]) == (22, 2, 20)
    assert totals["by_source"] == {"bluesky": 10, "hn": 10}
    assert sum(totals["labels"]["stance"].values()) == 20
    series = json.loads((project / "data" / "series" / "bubble.json").read_text())["days"][-1]
    assert series["on_topic"] == 20 and series["off_topic"] == 2
    labels = json.loads((project / "data" / "labels" / "bubble" / "2026-11-27.json").read_text())
    assert sum(1 for i in labels if i["off_topic"]) == 2  # kept for audit, flagged
    assert "Off-topic hn: 1/" in daily.format_summary(summary)


def test_degraded_rerun_keeps_the_earlier_day(project, stubs, echo_provider):
    stubs["gdelt"].fail = False
    run(stubs)  # all three sources work
    path = project / "data" / "daily" / "bubble" / "2026-11-27.json"
    before = json.loads(path.read_text())
    assert before["sources"] == {"hn": "ok", "bluesky": "ok", "gdelt": "ok"}
    stubs["bluesky"].fail = True
    summary = run(stubs)  # same day again, Bluesky down
    assert json.loads(path.read_text()) == before
    assert "bubble/2026-11-27" in summary["kept_previous"]
    assert "Kept earlier files" in daily.format_summary(summary)


def test_degraded_rule():
    assert daily.degraded({"hn": "ok", "bluesky": "down"}, {"hn": "ok", "bluesky": "ok"})
    assert not daily.degraded({"hn": "ok", "bluesky": "ok"}, {"hn": "ok", "bluesky": "down"})
    assert not daily.degraded({"raw": "from_raw"}, {"hn": "ok"})
