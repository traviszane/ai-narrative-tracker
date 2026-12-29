"""The whole pipeline, offline: stub sources -> files on disk."""

import json
from datetime import date, datetime, timedelta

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
    return daily.run(TODAY, sources=stubs, find_launches=False, **kw)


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
    assert daily.main(["--date", "2026-11-28", "--no-launches"]) == 0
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


def test_the_better_file_for_a_day_wins():
    def day(sources, labeled):
        return {"module": "bubble", "sources": sources, "classified": labeled, "collected": 400}
    ok, sky_down = {"hn": "ok", "bluesky": "ok"}, {"hn": "ok", "bluesky": "down"}
    assert daily.worse(day(sky_down, 60), day(ok, 390))
    assert not daily.worse(day({**ok, "gdelt": "down"}, 390), day({**sky_down, "gdelt": "ok"}, 60))   # GDELT can't hold a repair back
    assert daily.worse(day(ok, 0), day(ok, 390))                       # same sources, but the labeler was rate limited
    assert not daily.worse(day(ok, 390), day(ok, 0))
    assert not daily.worse({**day({}, 10), "sources": {"raw": "from_raw"}}, day(ok, 390))
    assert not daily.worse(day(ok, 390), None)


def day_file(project, module, day, *, labeled=100, sent=100, **sources):
    """One day's totals file: 100 of 100 posts labeled and both main sources up, unless told otherwise."""
    folder = project / "data" / "daily" / module
    folder.mkdir(parents=True, exist_ok=True)
    counts = {"total_items": labeled, "off_topic": 0, "unique_items": sent} if module == "mood" else \
        {"classified": labeled, "collected": sent}
    (folder / f"{day}.json").write_text(json.dumps(
        {"module": module, "date": day, "sources": {"hn": "ok", "bluesky": "ok", "gdelt": "down", **sources}, **counts}))


def test_missing_and_broken_days_are_collected_again(project):
    """GitHub skipped a day, Bluesky was down, or the labeler was rate limited: worst first, oldest first."""
    data = project / "data"
    for m in ("bubble", "slop", "mood"):
        for d in (18, 19, 21, 22, 23, 24, 25, 26):               # Nov 20 is missing
            day_file(project, m, f"2026-11-{d}")
    day_file(project, "bubble", "2026-11-19", labeled=70)         # thin: worth another try, but last
    day_file(project, "slop", "2026-11-22", bluesky="down", labeled=20, sent=20)
    day_file(project, "mood", "2026-11-24", labeled=30)
    everything = {"bubble", "slop", "mood"}
    assert daily.repairs(data, TODAY, 45) == [(date(2026, 11, 20), everything), (date(2026, 11, 22), {"slop"}),
                                              (date(2026, 11, 24), {"mood"}), (date(2026, 11, 19), {"bubble"})]
    assert daily.repairs(data, TODAY, 5) == [(date(2026, 11, 24), {"mood"})]      # only so far back
    assert daily.repairs(project / "nothing", TODAY, 45) == []
    (data / "runs").mkdir()
    for n in range(daily.TRIES):                                  # four runs tried the 20th: leave it
        (data / "runs" / f"2026-11-2{n}-1.json").write_text(json.dumps({"days": ["2026-11-20"]}))
    assert [d.day for d, _ in daily.repairs(data, TODAY, 45)] == [22, 24, 19]


def test_a_broken_day_is_left_out_until_a_later_run_repairs_it(project, stubs, echo_provider, monkeypatch):
    from conftest import write_config
    config = write_config(project, provider="echo")
    config.write_text(config.read_text() + "\n[collect]\nrepair_look_back_days = 45\n")
    data = project / "data"
    stubs["bluesky"].fail = True
    run(stubs)                                                    # Nov 27 without Bluesky
    series = json.loads((data / "series" / "bubble.json").read_text())
    assert series["days"] == [] and series["left_out"] == [{"date": "2026-11-27", "why": "no answer from Bluesky"}]
    stubs["bluesky"].fail = False
    summary = daily.run(TODAY + timedelta(days=1), sources=stubs, find_launches=False)   # the next night
    assert summary["repaired"] == {"2026-11-27": ["bubble", "mood", "slop"]}
    series = json.loads((data / "series" / "bubble.json").read_text())
    assert [d["date"] for d in series["days"]] == ["2026-11-27", "2026-11-28"] and series["left_out"] == []
