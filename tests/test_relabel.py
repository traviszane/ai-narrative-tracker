"""A new definition for a module's whole history: staged beside the old labels, swapped in at once."""

import json
import re
from datetime import date

import pytest

from tracker import daily, mood, relabel, usage
from tracker.aggregate import build_series, day_totals, public_item, write_json
from tracker.config import load_config
from tracker.http import SourceError
from tracker.modules import load_modules

from conftest import REPO, echo_provider_prompt, write_config

DAYS = ["2026-11-24", "2026-11-25", "2026-11-26"]
OLD = {"bubble": {"stance": "booster", "subject": "jobs"}, "slop": {"where": "code"}}


@pytest.fixture
def history(project, echo_provider, monkeypatch):
    """Three labeled days for two modules that both have a new prompt waiting. The echo provider's
    answers (skeptic, search) stand in for the new definitions. Texts come from the "network"."""
    folder = project / "modules"
    folder.mkdir()
    for m in ("bubble", "slop"):
        text = re.sub(r"(?m)^next_prompt = .*\n", "", (REPO / "modules" / f"{m}.toml").read_text())
        text = re.sub(r'(?m)^prompt = .*$', f'prompt = "classify_{m}"\nnext_prompt = "classify_{m}_v2"', text, count=1)
        (folder / f"{m}.toml").write_text(text)
    config = write_config(project, provider="echo")
    config.write_text(config.read_text().replace(str(REPO / "modules"), str(folder)))
    data, modules = project / "data", load_modules(load_config())
    texts = {}
    for m, module in modules.items():
        for day in DAYS:
            rows = [{"id": f"hn:{m[0]}{day[-2:]}{n}", "source": "hn", "url": f"https://n/{n}", "created": day, "score": n,
                     "off_topic": False, "labels": {**OLD[m], "sentiment": "neutral", "framing": "everyday"}} for n in range(4)]
            write_json(data / "labels" / m / f"{day}.json", [public_item(r) for r in rows])
            write_json(data / "daily" / m / f"{day}.json",
                       day_totals(module, rows, day=day, sampled=4, sources={"hn": "ok", "bluesky": "ok"}))
            texts |= {r["id"]: f"AI bubble slop {r['id']}" for r in rows}
        write_json(data / "series" / f"{m}.json", build_series(data / "daily" / m, m))
    state = {"texts": texts, "asked": [], "down": set()}

    def fetch(ids, config, client):
        state["asked"] += ids
        if any(i[3:6] in state["down"] for i in ids):
            raise SourceError("HTTP 503")
        return {i: state["texts"][i] for i in ids if i in state["texts"]}
    monkeypatch.setattr(relabel, "fetch_texts", fetch)
    return project, state, echo_provider


def series(project, m="bubble"):
    return json.loads((project / "data" / "series" / f"{m}.json").read_text())["days"]


def test_every_day_is_relabeled_and_swapped_in_at_once(history):
    project, state, _ = history
    data = project / "data"
    del state["texts"]["hn:b240"]                       # deleted by its author since
    out = relabel.run(load_config())
    assert out == {m: {"days": 3, "todo": 0, "swapped": True} for m in ("bubble", "slop")}
    assert load_modules(load_config())["bubble"].prompt == "classify_bubble_v2"      # the nightly run follows
    assert relabel.waiting(load_config()) == []
    assert all(d["labels"]["stance"]["skeptic"] == d["classified"] for d in series(project))
    first = json.loads((data / "labels" / "bubble" / "2026-11-24.json").read_text())
    assert [r["id"] for r in first] == ["hn:b241", "hn:b242", "hn:b243"] and first[0]["score"] == 1
    assert json.loads((data / "daily" / "bubble" / "2026-11-24.json").read_text())["sources"] == {"hn": "ok", "bluesky": "ok"}
    kept = relabel.record(data, "bubble")
    assert (kept["from"], kept["prompt"], kept["days"], kept["posts"], kept["dropped"]) == \
        ("classify_bubble", "classify_bubble_v2", 3, 11, 1)
    assert kept["before"]["stance"]["booster"] == 1 and kept["after"]["stance"]["skeptic"] == 1
    assert not (data / "relabel" / "bubble").exists()
    assert "AI bubble slop" not in "".join(p.read_text() for p in data.rglob("*.json"))   # never any text
    assert relabel.run(load_config()) == {}                                            # nothing left to do
    assert usage.used_on(load_config(), usage.utc_today()) == 12                       # 2 requests a day and module


def test_a_short_budget_leaves_the_old_labels_alone_until_the_last_day(history):
    project, state, provider = history
    config = project / "config.toml"
    config.write_text(config.read_text().replace("max_requests_per_run = 0", "max_requests_per_run = 8"))
    out = relabel.run(load_config())
    assert provider["calls"] <= 8 and 0 < out["bubble"]["todo"] < 3 and not out["bubble"]["swapped"]
    assert all(d["labels"]["stance"]["booster"] == 4 for d in series(project))          # charts never mix two wordings
    assert load_modules(load_config())["bubble"].prompt == "classify_bubble"
    asked = len(state["asked"])
    for _ in range(6):                                                                 # the next nights
        out = relabel.run(load_config()) or out
    assert relabel.waiting(load_config()) == [] and len(state["asked"]) - asked <= 24 - asked + 4


def test_saved_text_is_used_before_the_network(history):
    project, state, _ = history
    raw = project / "data" / "raw" / "bubble"
    raw.mkdir(parents=True)
    (raw / "2026-11-26.jsonl").write_text("".join(
        json.dumps({"id": f"hn:b26{n}", "text": "AI bubble"}) + "\n" for n in range(4)))
    relabel.run(load_config())
    assert not [i for i in state["asked"] if i.startswith("hn:b26")] and "hn:b250" in state["asked"]


def test_a_day_collected_again_is_relabeled_again(history):
    project, *_ = history
    config, data = load_config(), project / "data"
    bubble, new = next(p for p in relabel.waiting(config) if p[0].id == "bubble")
    relabel.label_day(config, new, DAYS[0], None)
    assert relabel.progress(data, bubble)["todo"] == DAYS[1:]
    path = data / "labels" / "bubble" / f"{DAYS[0]}.json"
    rows = json.loads(path.read_text())
    path.write_text(json.dumps(rows + [{**rows[0], "id": "hn:b999"}]))                   # a repair found one more post
    assert relabel.progress(data, bubble)["todo"] == DAYS


def test_a_thin_day_is_tried_three_times_then_taken(history):
    project, state, provider = history
    config, data = load_config(), project / "data"
    bubble, new = next(p for p in relabel.waiting(config) if p[0].id == "bubble")
    provider["rules"] = [("b240", {"stance": "nonsense"}), ("b241", {"stance": "nonsense"})]     # two posts never get a valid label
    for tries in (1, 2, 3):
        assert DAYS[0] in relabel.progress(data, bubble)["todo"]
        relabel.label_day(config, new, DAYS[0], None)
    assert DAYS[0] not in relabel.progress(data, bubble)["todo"]


def test_an_outage_is_not_read_as_deleted_posts(history):
    project, state, provider = history
    state["down"] = {"b24", "s24"}
    out = relabel.run(load_config())                                                   # one bad day: go on with the others
    assert out == {m: {"days": 3, "todo": 1, "swapped": False} for m in ("bubble", "slop")}
    state["down"] = {"b24", "b25", "b26", "s24"}
    before = provider["calls"]
    relabel.run(load_config())
    assert provider["calls"] == before
    state["down"] = set()
    assert all(s["swapped"] for s in relabel.run(load_config()).values())
    assert len(series(project)) == 3 and sum(d["classified"] for d in series(project)) == 12


def test_the_shortest_job_goes_first_and_broken_days_wait_for_the_nightly_run(history):
    project, *_ = history
    data = project / "data"
    config = load_config()
    assert [m.id for m, _ in relabel.waiting(config)] == ["bubble", "slop"]
    relabel.label_day(config, next(new for m, new in relabel.waiting(config) if m.id == "slop"), DAYS[0], None)
    assert [m.id for m, _ in relabel.waiting(config)] == ["slop", "bubble"]              # one day less to do
    path = data / "daily" / "slop" / f"{DAYS[1]}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "sources": {"hn": "ok", "bluesky": "down"}}))
    slop = load_modules(load_config())["slop"]
    assert relabel.progress(data, slop)["days"] == [DAYS[0], DAYS[2]]


def test_the_nightly_run_uses_the_new_prompt_after_the_swap(history, monkeypatch):
    project, _, _ = history
    relabel.run(load_config())
    seen = []
    monkeypatch.setattr("tracker.classify.ai.ask", lambda name, *a: seen.append(name) or {"labels": []})
    from test_daily import StubSource, TODAY
    daily.run(TODAY, sources={"hn": StubSource("hn")}, find_launches=False)
    assert set(seen) == {"classify_bubble_v2", "classify_slop_v2"}


def test_mood_posts_keep_their_topics_and_totals(history, monkeypatch):
    """Mood posts are sent with their topics, like every night, and each topic's counts are rebuilt."""
    project, state, _ = history
    (project / "modules" / "mood.toml").write_text((REPO / "modules" / "mood.toml").read_text())
    config, data = load_config(), project / "data"
    module = load_modules(config)["mood"]
    topics = mood.load_topics(module)
    for day in DAYS:
        rows = [{"id": f"hn:m{day[-2:]}{n}", "source": "hn", "url": f"https://m/{n}", "created": day, "score": n, "off_topic": False,
                 "labels": {"sentiment": "negative", "framing": "doom"}, "topics": ["agi"] if n % 2 else ["openai", "agi"]} for n in range(30)]
        write_json(data / "labels" / "mood" / f"{day}.json", [{**public_item(r), "topics": r["topics"]} for r in rows])
        write_json(data / "daily" / "mood" / f"{day}.json", mood.day_totals(topics, rows, {"agi": 99}, {}, day=date.fromisoformat(day),
                   sample_size=40, sources={"hn": "ok", "bluesky": "ok"}, min_labeled=config.min_labeled))
        state["texts"] |= {r["id"]: "x " * 500 + "OpenAI and AGI" + " y" * 500 for r in rows}
    write_json(data / "series" / "mood.json", mood.build_series(data / "daily" / "mood", config.min_labeled))
    del state["texts"]["hn:m240"]
    sent = []
    echo_provider_prompt(monkeypatch, sent)
    assert relabel.run(config)["mood"] == {"days": 3, "todo": 0, "swapped": True}
    posts = [p for p in sent if "topics" in p]
    assert len(posts) == 89 and all("OpenAI and AGI" in p["text"] for p in posts)
    assert {tuple(p["topics"]) for p in posts} == {("AGI",), ("OpenAI", "AGI")}
    assert load_modules(config)["mood"].prompt == "classify_mood_v2"
    first = series(project, "mood")[0]
    assert first["total_items"] == 29 and first["counts"]["sentiment"] == {"positive": 29, "negative": 0, "neutral": 0}
    assert (first["topics"]["agi"]["labeled"], first["topics"]["agi"]["pool"], first["topics"]["openai"]["labeled"]) == (29, 99, 14)
    kept = relabel.record(data, "mood")
    assert kept["before"]["framing"]["doom"] == 1 and kept["after"]["sentiment"]["positive"] == 1 and kept["dropped"] == 1
    assert json.loads((data / "labels" / "mood" / f"{DAYS[0]}.json").read_text())[0]["topics"] == ["agi"]


def test_command_line(history, capsys):
    assert relabel.main([]) == 0
    assert "bubble" in capsys.readouterr().out
    assert relabel.main([]) == 0 and "nothing" in capsys.readouterr().out
