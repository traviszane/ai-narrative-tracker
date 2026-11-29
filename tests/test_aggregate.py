"""Daily totals, series and spike detection."""

from datetime import date, timedelta

from tracker.aggregate import build_launch_series, build_series, day_totals, public_item, write_json
from tracker.config import load_config
from tracker.modules import Launch, load_modules
from tracker.spikes import detect, top_links

SETTINGS = {"baseline_days": 14, "min_baseline_days": 5, "min_count": 10, "ratio": 2.0, "z": 3.0}


def labeled(stance, subject, source="hn", score=0, n=0, off_topic=False):
    """stance=None -> not labeled; off_topic=True -> labeled off topic."""
    if off_topic:
        flag, labels = True, None
    elif stance:
        flag, labels = False, {"stance": stance, "subject": subject}
    else:
        flag, labels = None, None
    return {"id": f"{source}:{stance}{subject}{n}{off_topic}", "source": source, "url": f"https://x/{n}",
            "created": "2026-11-27T00:00:00Z", "score": score, "text": "secret post text",
            "off_topic": flag, "labels": labels}


def test_public_item_has_no_text():
    assert "text" not in public_item(labeled("joke", "other"))
    assert set(public_item(labeled("joke", "other"))) == {"id", "source", "url", "created", "score", "off_topic", "labels"}


def test_day_totals_counts_shares_and_estimates(project):
    bubble = load_modules(load_config())["bubble"]
    items = ([labeled("skeptic", "valuations", n=k) for k in range(3)]
             + [labeled("booster", "capex", source="bluesky", n=10)]
             + [labeled(None, None, n=k + 20) for k in range(4)])  # 4 unclassified
    t = day_totals(bubble, items, day="2026-11-27", sampled=6, sources={"hn": "ok"})
    assert (t["collected"], t["on_topic"], t["off_topic"], t["classified"]) == (8, 8, 0, 4)
    assert t["by_source"] == {"bluesky": 1, "hn": 7}
    assert t["labels"]["stance"] == {"skeptic": 3, "booster": 1, "analysis": 0, "joke": 0, "other": 0}
    assert t["shares"]["stance"]["skeptic"] == 0.75
    assert t["estimated"]["stance"]["skeptic"] == 6  # 0.75 x 8 on topic
    assert t["matrix"]["counts"]["skeptic"]["valuations"] == 3
    assert "secret post text" not in str(t)


def test_off_topic_left_out_of_totals(project):
    bubble = load_modules(load_config())["bubble"]
    items = ([labeled("skeptic", "jobs", n=k) for k in range(3)]
             + [labeled(None, None, source="gdelt", n=k, off_topic=True) for k in range(1)]
             + [labeled(None, None, n=k + 50) for k in range(4)])  # unlabeled
    t = day_totals(bubble, items, day="2026-11-27", sampled=4, sources={})
    assert (t["collected"], t["off_topic"], t["classified"]) == (8, 1, 3)
    assert t["on_topic"] == 3 + 3  # 3 labeled on topic + 4 unlabeled x 75% on-topic rate
    assert t["labels"]["stance"]["skeptic"] == 3 and t["shares"]["stance"]["skeptic"] == 1.0
    assert t["estimated"]["stance"]["skeptic"] == 6
    assert t["off_topic_by_source"] == {"gdelt": 1} and "gdelt" not in t["by_source"]


def test_day_totals_with_nothing_classified(project):
    slop = load_modules(load_config())["slop"]
    t = day_totals(slop, [], day="2026-11-27", sampled=0, sources={})
    assert t["collected"] == 0 and t["shares"]["where"]["code"] == 0.0
    assert "matrix" not in t  # one label field only


def test_build_series_orders_days(project):
    folder = project / "data" / "daily" / "slop"
    for day in ("2026-11-27", "2026-11-25", "2026-11-26"):
        write_json(folder / f"{day}.json", {"date": day, "collected": 1, "extra": "dropped"})
    series = build_series(folder, "slop")
    assert [d["date"] for d in series["days"]] == ["2026-11-25", "2026-11-26", "2026-11-27"]
    assert "extra" not in series["days"][0]


def test_launch_series_sums_the_matrix(project):
    launches_mod = load_modules(load_config())["launches"]
    launch = Launch("ex-1", "ExampleCo", "Ex 1", date(2026, 11, 20), "https://e", ["Ex 1"], ["a", "b", "c"])
    folder = project / "data" / "daily" / "launches"
    for n, rows in enumerate([[("price", "negative"), ("coding", "positive")], [("price", "negative")]]):
        items = [{"id": f"{n}{k}", "source": "hn", "off_topic": False, "labels": {"theme": t, "sentiment": s}}
                 for k, (t, s) in enumerate(rows)]
        day = f"2026-11-2{n}"
        write_json(folder / "ex-1" / f"{day}.json",
                   day_totals(launches_mod, items, day=day, sampled=len(items), sources={}))
    series = build_launch_series(folder, {"ex-1": launch})
    totals = series["launches"]["ex-1"]["totals"]
    assert totals["collected"] == 3
    assert totals["matrix"]["counts"]["price"]["negative"] == 2
    assert series["launches"]["ex-1"]["claims"] == ["a", "b", "c"]


# --- spikes -----------------------------------------------------------------

def series_rows(counts: list[int], skeptic: list[int] | None = None, start=date(2026, 11, 1)):
    rows = []
    for n, c in enumerate(counts):
        est = {"stance": {"skeptic": (skeptic or counts)[n], "booster": 0}}
        rows.append({"date": (start + timedelta(days=n)).isoformat(), "collected": c, "estimated": est})
    return rows


def test_spike_flags_a_label_well_above_baseline():
    rows = series_rows([20] * 10 + [22], skeptic=[5, 6, 5, 4, 6, 5, 5, 6, 4, 5, 30])
    spikes, used = detect(rows, date(2026, 11, 11), SETTINGS)
    assert used == 10
    assert [(s["field"], s["label"]) for s in spikes] == [("stance", "skeptic")]
    assert spikes[0]["count"] == 30 and spikes[0]["ratio"] == 5.88


def test_no_spike_for_normal_variation():
    rows = series_rows([20, 25, 18, 22, 30, 19, 24, 21])
    assert detect(rows, date(2026, 11, 8), SETTINGS)[0] == []


def test_no_spike_without_enough_history():
    rows = series_rows([1, 1, 1, 100])
    spikes, used = detect(rows, date(2026, 11, 4), SETTINGS)
    assert spikes == [] and used == 3


def test_no_spike_below_min_count():
    rows = series_rows([0] * 7 + [9])
    assert detect(rows, date(2026, 11, 8), SETTINGS)[0] == []


def test_spike_total_uses_on_topic_count():
    rows = series_rows([10] * 7 + [10])
    for r in rows[:-1]:
        r["on_topic"] = 10
    rows[-1]["collected"], rows[-1]["on_topic"] = 100, 10  # 90 off-topic posts don't spike
    assert ("total", "all") not in [(s["field"], s["label"]) for s in detect(rows, date(2026, 11, 8), SETTINGS)[0]]


def test_baseline_uses_only_the_last_14_days():
    # A huge day 20 days earlier must not hide today's spike.
    rows = series_rows([500] + [10] * 19 + [60])
    spikes, used = detect(rows, date(2026, 11, 21), SETTINGS)
    assert used == 14
    assert ("total", "all") in [(s["field"], s["label"]) for s in spikes]


def test_top_links_by_score_for_the_spiking_label():
    items = [public_item(labeled("skeptic", "jobs", score=s, n=s)) for s in (5, 50, 1)]
    items.append(public_item(labeled("booster", "jobs", score=999, n=999)))
    items.append(public_item(labeled(None, None, score=5000, n=7, off_topic=True)))  # never a link
    links = top_links(items, "stance", "skeptic", 2)
    assert [link["score"] for link in links] == [50, 5]
    assert set(links[0]) == {"url", "source", "score"}
    assert len(top_links(items, "total", "all", 10)) == 4


def test_new_label_without_history_is_not_a_spike():
    rows = series_rows([20] * 7 + [20])
    rows[-1]["estimated"]["framing"] = {"everyday": 500, "doom": 30}  # first day with framing
    for r in rows[:-1]:
        r["estimated"]["framing"] = {"everyday": 0, "doom": 0}  # older days: not measured
    spikes, _ = detect(rows, date(2026, 11, 8), SETTINGS)
    assert not [s for s in spikes if s["field"] == "framing"]
