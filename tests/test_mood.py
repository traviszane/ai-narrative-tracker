"""AI Mood Index: sampling, topics, labels, daily cap and queue, outputs, MCP tool. No network."""

import json
from datetime import date

import pytest

from tracker import ai, daily, mcp_server, mood, usage
from tracker.config import load_config
from tracker.modules import load_modules

from conftest import write_config
from test_daily import StubSource

TODAY = date(2026, 11, 28)
DAY = date(2026, 11, 27)


@pytest.fixture
def mood_module(project):
    return load_modules(load_config())["mood"]


@pytest.fixture
def stubs():
    return {"hn": StubSource("hn"), "bluesky": StubSource("bluesky"), "gdelt": StubSource("gdelt")}


def items(n, prefix="hn"):
    return [{"id": f"{prefix}:{k:03d}", "source": prefix, "url": f"https://{prefix}.example/{k}",
             "text": f"post {k}", "created": "2026-11-27T12:00:00Z", "score": k} for k in range(n)]


# --- topics -------------------------------------------------------------------

def test_ten_topics_load(mood_module):
    topics = mood.load_topics(mood_module)
    assert [t.id for t in topics] == ["ai_general", "agi", "ai_startups", "data_centers", "ai_jobs",
                                      "openai", "anthropic", "google_gemini", "meta_ai", "xai_grok"]
    assert mood_module.labels == {"sentiment": ["positive", "negative", "neutral"],
                                  "framing": ["doom", "utopia", "economic", "everyday", "regulation_ethics"]}


def test_ambiguous_names_need_context(mood_module):
    t = {x.id: x for x in mood.load_topics(mood_module)}
    assert not t["anthropic"].matches("Claude Monet painted water lilies")
    assert t["anthropic"].matches("Claude wrote the whole migration, the model is good")
    assert t["anthropic"].matches("Anthropic raised a new round")
    assert not t["google_gemini"].matches("Gemini season: a horoscope")
    assert t["google_gemini"].matches("Google shipped a new Gemini model")
    assert not t["agi"].matches("Your AGI sets your tax bracket")
    assert t["agi"].matches("OpenAI says AGI is close")
    assert not t["meta_ai"].matches("A llama at the petting zoo")
    assert not t["xai_grok"].matches("I finally grok monads")
    assert t["xai_grok"].matches("Musk says Grok is getting smarter")


def test_topic_gdelt_keywords_must_be_ai_specific(mood_module):
    bad = {**mood_module.settings, "topics": [{"id": "x", "keywords": ["x"], "gdelt_keywords": ["layoffs"]}]}
    module = type(mood_module)(**{**mood_module.__dict__, "settings": bad})
    with pytest.raises(ValueError, match="layoffs"):
        mood.load_topics(module)
    for topic in mood.load_topics(mood_module):
        assert topic.queries_by_source(["gdelt"])["gdelt"], topic.id  # every topic reaches GDELT


# --- sampling -----------------------------------------------------------------

def test_sampling_is_deterministic_and_order_free():
    pool = items(100)
    a = mood.sample_topic(pool, 40, DAY, "openai")
    b = mood.sample_topic(list(reversed(pool)), 40, DAY, "openai")
    assert a == b and len(a) == 40
    assert mood.sample_topic(pool, 40, DAY, "anthropic") != a  # seeded by topic
    assert mood.sample_topic(pool, 40, date(2026, 11, 26), "openai") != a  # and by date
    assert mood.sample_topic(items(7), 40, DAY, "openai") == items(7)  # small pool: all of it


def test_dedupe_by_canonical_id_across_topics():
    shared = items(1)[0]
    copy = {**shared, "id": "hn:other-id", "url": "https://WWW.hn.example/0/?utm_source=x"}
    merged = mood.merge_topics({"openai": [shared], "ai_general": [copy, *items(2, "bluesky")]})
    assert len(merged) == 3
    first = next(i for i in merged if i["id"] == "hn:000")
    assert first["topics"] == ["openai", "ai_general"]


# --- planning under the daily cap ---------------------------------------------

def test_plan_full_sample_when_it_fits():
    p = mood.plan([DAY], budget=100, topics=10, batch_size=50, per_topic=40, min_per_topic=20)
    assert (p.sample_size, p.queued, p.requests_per_day) == (40, [], 8)


def test_plan_lowers_sample_before_queueing():
    days = [date(2026, 11, d) for d in range(21, 28)]
    p = mood.plan(days, budget=40, topics=10, batch_size=50, per_topic=40, min_per_topic=20)
    assert p.sample_size == 25 and p.queued == [] and p.requests_per_day * 7 <= 40


def test_plan_queues_days_that_do_not_fit():
    days = [date(2026, 11, d) for d in range(21, 28)]
    p = mood.plan(days, budget=9, topics=10, batch_size=50, per_topic=40, min_per_topic=20)
    assert p.sample_size == 20 and p.days == days[:2] and p.queued == days[2:]
    assert mood.plan(days, budget=0, topics=10, batch_size=50, per_topic=40, min_per_topic=20).days == []


# --- daily totals ---------------------------------------------------------------

def labeled(n, framing, sentiment="neutral", topics=("openai",), prefix="x"):
    return [{"id": f"{prefix}{framing}{k}", "source": "hn", "url": f"https://e/{prefix}{framing}{k}",
             "topics": list(topics), "off_topic": False, "labels": {"sentiment": sentiment, "framing": framing}}
            for k in range(n)]


def test_day_totals_doom_utopia_and_min_sample(mood_module):
    topics = mood.load_topics(mood_module)
    unique = (labeled(10, "doom", "negative") + labeled(5, "utopia", "positive") + labeled(10, "everyday")
              + labeled(3, "doom", "negative", topics=("anthropic",), prefix="a"))
    unique.append({"id": "off", "source": "gdelt", "url": "https://e/off", "topics": ["openai"],
                   "off_topic": True, "labels": None})
    t = mood.day_totals(topics, unique, {"openai": 99}, {"openai": 26, "anthropic": 3}, day=DAY,
                        sample_size=40, sources={"hn": "ok"}, min_labeled=20)
    assert t["total_items"] == 28 and t["off_topic"] == 1
    assert t["doom_share"] == round(13 / 28, 4) and t["utopia_share"] == round(5 / 28, 4)
    assert t["doom_utopia_balance"] == round((13 - 5) / 28, 4)
    openai = t["topics"]["openai"]
    assert openai["labeled"] == 25 and openai["off_topic"] == 1 and openai["enough_data"]
    assert openai["shares"]["sentiment"]["negative"] == 0.4 and openai["pool"] == 99
    anthropic = t["topics"]["anthropic"]  # 3 posts: never "100% negative about Anthropic"
    assert anthropic["labeled"] == 3 and anthropic["shares"] is None
    assert anthropic["note"] == "not enough data" and anthropic["doom_share"] is None
    assert anthropic["counts"]["sentiment"]["negative"] == 3  # raw counts stay available


def test_period_adds_days_before_applying_the_minimum():
    day = {"topics": {"anthropic": {"name": "Anthropic", "labeled": 12,
                                    "counts": {"sentiment": {"positive": 6, "negative": 6, "neutral": 0},
                                               "framing": {"doom": 2, "utopia": 0, "economic": 0,
                                                           "everyday": 10, "regulation_ethics": 0}}}}}
    assert mood.period([day], ["anthropic"], 20)["anthropic"]["shares"] is None
    two = mood.period([day, day], ["anthropic"], 20)["anthropic"]
    assert two["labeled"] == 24 and two["shares"]["sentiment"]["positive"] == 0.5
    assert two["doom_share"] == round(4 / 24, 4)


# --- pipeline -------------------------------------------------------------------

def test_mood_run_writes_files(project, stubs, echo_provider):
    echo_provider["rules"] = [("ChatGPT", {"sentiment": "negative", "framing": "doom"})]
    summary = daily.run(TODAY, sources=stubs, find_launches=False, only={"mood"})
    data = project / "data"
    totals = json.loads((data / "daily" / "mood" / "2026-11-27.json").read_text())
    assert totals["sample_size"] == 40 and totals["total_items"] > 0
    assert totals["topics"]["openai"]["counts"]["framing"]["doom"] > 0
    series = json.loads((data / "series" / "mood.json").read_text())
    assert series["days"][0]["date"] == "2026-11-27" and "doom_utopia_balance" in series["definitions"]
    labels = json.loads((data / "labels" / "mood" / "2026-11-27.json").read_text())
    assert all("text" not in i and i["topics"] for i in labels)
    assert (data / "raw" / "mood" / "2026-11-27.jsonl").is_file()
    assert summary["mood"]["requests"] == echo_provider["calls"] and summary["mood"]["queued"] == []
    assert not (data / "daily" / "bubble").exists()  # --only mood
    assert "mood/2026-11-27:" in daily.format_summary(summary)


def test_prompt_lists_topic_names(project, stubs, monkeypatch, echo_provider):
    seen = []
    original = __import__("tracker.providers", fromlist=["PROVIDERS"]).PROVIDERS["echo"]

    def spy(prompt, **kw):
        seen.append(prompt)
        return original(prompt, **kw)

    monkeypatch.setitem(__import__("tracker.providers", fromlist=["PROVIDERS"]).PROVIDERS, "echo", spy)
    daily.run(TODAY, sources=stubs, find_launches=False, only={"mood"})
    assert any('"topics": ["OpenAI"]' in p for p in seen)


def test_daily_cap_counts_earlier_runs(project, monkeypatch):
    write_config(project, provider="echo")
    cfg = project / "config.toml"
    cfg.write_text(cfg.read_text().replace("max_requests_per_run = 0", "max_requests_per_run = 200\nmax_requests_per_day = 10"))
    monkeypatch.setattr(usage, "utc_today", lambda: TODAY)
    runs = project / "data" / "runs"
    runs.mkdir(parents=True)
    (runs / "a.json").write_text(json.dumps({"provider": "gemini", "gemini_requests": 6,
                                             "generated_at": "2026-11-28T01:00:00+00:00"}))
    (runs / "b.json").write_text(json.dumps({"provider": "gemini", "gemini_requests": 50,
                                             "generated_at": "2026-11-27T23:59:00+00:00"}))  # yesterday
    (runs / "c.json").write_text(json.dumps({"provider": "fake", "gemini_requests": 99,
                                             "generated_at": "2026-11-28T02:00:00+00:00"}))  # offline
    config = load_config()
    assert usage.used_on(config, TODAY) == 6
    assert usage.run_limit(config, TODAY) == 4


def test_cap_queues_mood_days_and_next_run_catches_up(project, stubs, monkeypatch, echo_provider):
    write_config(project, provider="echo", batch_size=50)
    cfg = project / "config.toml"
    cfg.write_text(cfg.read_text().replace("max_requests_per_run = 0", "max_requests_per_run = 200\nmax_requests_per_day = 9"))
    monkeypatch.setattr(usage, "utc_today", lambda: TODAY)
    summary = daily.run(TODAY, backfill=7, sources=stubs, find_launches=False, only={"mood"})
    m = summary["mood"]
    assert summary["gemini_requests"] <= 9 and m["sample_size"] == 20
    assert len(m["days"]) == 2 and len(m["queued"]) == 5
    queue = json.loads((project / "data" / "mood" / "queue.json").read_text())["pending"]
    assert queue == m["queued"] and queue[0] == "2026-11-23"

    # The next UTC day has a fresh budget: queued days go first, then yesterday.
    tomorrow = date(2026, 11, 29)
    monkeypatch.setattr(usage, "utc_today", lambda: tomorrow)
    cfg.write_text(cfg.read_text().replace("max_requests_per_day = 9", "max_requests_per_day = 200"))
    nxt = daily.run(tomorrow, sources=stubs, find_launches=False, only={"mood"})["mood"]
    assert nxt["queued"] == [] and nxt["sample_size"] == 40
    assert [d["date"] for d in nxt["days"]] == [f"2026-11-{d}" for d in (23, 24, 25, 26, 27, 28)]
    files = sorted(p.stem for p in (project / "data" / "daily" / "mood").glob("*.json"))
    assert files == [f"2026-11-{d}" for d in range(21, 29)]


def test_zero_budget_queues_everything_without_calls(project, stubs, monkeypatch, echo_provider):
    cfg = project / "config.toml"
    write_config(project, provider="echo")
    cfg.write_text(cfg.read_text().replace("max_requests_per_run = 0", "max_requests_per_run = 200\nmax_requests_per_day = 5"))
    monkeypatch.setattr(usage, "utc_today", lambda: TODAY)
    (project / "data" / "runs").mkdir(parents=True)
    (project / "data" / "runs" / "x.json").write_text(json.dumps(
        {"provider": "gemini", "gemini_requests": 5, "generated_at": "2026-11-28T00:10:00+00:00"}))
    summary = daily.run(TODAY, sources=stubs, find_launches=False, only={"mood"})
    assert echo_provider["calls"] == 0 and summary["mood"]["queued"] == ["2026-11-27"]
    assert stubs["hn"].calls == 0  # nothing collected for a queued day


def test_eval_logs_its_usage(project, monkeypatch, echo_provider, tmp_path):
    import importlib.util
    from conftest import REPO
    spec = importlib.util.spec_from_file_location("run_eval", REPO / "evals" / "run_eval.py")
    run_eval = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(run_eval)
    ex = tmp_path / "ex.jsonl"
    ex.write_text(json.dumps({"prompt": "classify_mood", "schema": "classify_mood",
                              "inputs": {"posts": json.dumps([{"i": 0, "text": "AI"}])},
                              "expected": {"labels": [{"i": 0, "off_topic": False}]}}) + "\n")
    assert run_eval.main([str(ex)]) == 0
    logs = list((project / "data" / "runs").glob("*-eval.json"))
    assert len(logs) == 1 and json.loads(logs[0].read_text())["gemini_requests"] == 1


# --- MCP ------------------------------------------------------------------------

@pytest.fixture
def mood_data(project, stubs, echo_provider):
    daily.run(TODAY, backfill=2, sources=stubs, find_launches=False, only={"mood"})
    return project


def test_get_ai_mood_all_topics(mood_data):
    out = mcp_server.get_ai_mood(days=7)
    assert out["days"] == 2 and out["min_labeled"] == 20
    assert set(out["topics"]) == {"ai_general", "agi", "ai_startups", "data_centers", "ai_jobs",
                                  "openai", "anthropic", "google_gemini", "meta_ai", "xai_grok"}
    assert [d["date"] for d in out["daily"]] == ["2026-11-26", "2026-11-27"]
    assert "not rankings" in out["note"]
    small = [t for t in out["topics"].values() if t["labeled"] < 20]
    assert all(t["shares"] is None and t["note"] == "not enough data" for t in small)


def test_get_ai_mood_one_topic_and_unknown(mood_data):
    one = mcp_server.get_ai_mood(days=1, topic="openai")
    assert list(one["topics"]) == ["openai"] and len(one["daily"]) == 1
    assert one["daily"][0]["total_items"] == one["topics"]["openai"]["labeled"]
    assert mcp_server.get_ai_mood(topic="nope")["error"] == "unknown topic 'nope'"


def test_get_ai_mood_without_data(project):
    assert mcp_server.get_ai_mood()["daily"] == []
