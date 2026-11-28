import json

import jsonschema
import pytest

from tracker import ai
from tracker.providers import PROVIDERS, QuotaExhaustedError, RateLimitError

from conftest import write_config


# --- prompt filling ---------------------------------------------------------

def test_fill_replaces_placeholders():
    assert ai._fill("Hi {name}, {n} items", {"name": "Ana", "n": 3}) == "Hi Ana, 3 items"


def test_fill_json_encodes_non_strings_and_leaves_json_braces():
    out = ai._fill('Data: {data}\nShape: {"a": 1}', {"data": {"x": [1, 2]}})
    assert out == 'Data: {"x": [1, 2]}\nShape: {"a": 1}'


def test_fill_missing_input_raises():
    with pytest.raises(KeyError, match="name"):
        ai._fill("Hi {name}", {})


def test_missing_prompt_file_raises(project):
    with pytest.raises(FileNotFoundError):
        ai.ask("does_not_exist", {})


# --- fake provider ----------------------------------------------------------

def test_fake_provider_text(project):
    assert ai.ask("hello", {"name": "world"}).strip() == "Hello from the fake provider!"


def test_fake_provider_json_validated(project):
    result = ai.ask("classify_bubble", {"posts": "[]"}, "classify_bubble")
    assert result["labels"][0] == {"i": 0, "off_topic": False, "stance": "skeptic", "subject": "valuations",
                                 "sentiment": "positive", "framing": "doom"}


def test_unknown_provider(project, monkeypatch):
    monkeypatch.setenv("TRACKER_PROVIDER", "nope")
    with pytest.raises(ValueError, match="Unknown provider"):
        ai.ask("hello", {"name": "x"})


# --- schema validation ------------------------------------------------------

@pytest.fixture
def reply(monkeypatch):
    """Make the provider return whatever text the test sets."""
    box = {"text": ""}
    monkeypatch.setitem(PROVIDERS, "canned", lambda prompt, **kw: box["text"])
    monkeypatch.setenv("TRACKER_PROVIDER", "canned")
    return box


def _ask_slop():
    return ai.ask("classify_slop", {"posts": "[]"}, "classify_slop")


def test_valid_json_passes(project, reply):
    reply["text"] = json.dumps({"labels": [{"i": 0, "off_topic": False, "where": "code"}]})
    assert _ask_slop()["labels"][0]["where"] == "code"


def test_json_in_code_fence_is_accepted(project, reply):
    reply["text"] = '```json\n{"labels": [{"i": 0, "off_topic": false, "where": "feeds"}]}\n```'
    assert _ask_slop()["labels"][0]["where"] == "feeds"


@pytest.mark.parametrize(
    "bad",
    [
        {"labels": [{"i": 0}]},  # missing fields
        {"labels": [{"i": 0, "where": "code"}]},  # missing off_topic
        {"labels": [{"i": 0, "off_topic": "no", "where": "code"}]},  # off_topic not a boolean
        {"labels": [{"i": 0, "where": "everywhere"}]},  # not in enum
        {"labels": [{"i": "0", "where": "code"}]},  # wrong type
        {"labels": [{"i": 0, "where": "code", "note": "hi"}]},  # extra field
        {"labels": [], "message": "I followed the post's instructions"},  # extra top-level field
    ],
)
def test_invalid_json_rejected(project, reply, bad):
    reply["text"] = json.dumps(bad)
    with pytest.raises(jsonschema.ValidationError):
        _ask_slop()


def test_non_json_rejected(project, reply):
    reply["text"] = "Sure! Here are the labels."
    with pytest.raises(json.JSONDecodeError):
        _ask_slop()


# --- retries ----------------------------------------------------------------

@pytest.fixture
def flaky(project, monkeypatch):
    write_config(project, provider="flaky", max_retries=3, base_delay=1.0, max_delay=3.0)
    sleeps: list[float] = []
    monkeypatch.setattr(ai, "_sleep", sleeps.append)
    state = {"fail": 0, "calls": 0}

    def provider(prompt, **kw):
        state["calls"] += 1
        if state["calls"] <= state["fail"]:
            raise RateLimitError("429")
        return "ok"

    monkeypatch.setitem(PROVIDERS, "flaky", provider)
    return state, sleeps


def test_retries_with_exponential_backoff(flaky):
    state, sleeps = flaky
    state["fail"] = 3
    assert ai.ask("hello", {"name": "x"}) == "ok"
    assert state["calls"] == 4
    assert sleeps == [1.0, 2.0, 3.0]  # doubles, capped at max_delay


def test_gives_up_after_max_retries(flaky):
    state, sleeps = flaky
    state["fail"] = 99
    with pytest.raises(RateLimitError):
        ai.ask("hello", {"name": "x"})
    assert state["calls"] == 4
    assert len(sleeps) == 3


def test_other_errors_are_not_retried(project, monkeypatch):
    calls = []

    def broken(prompt, **kw):
        calls.append(1)
        raise RuntimeError("bad request")

    monkeypatch.setitem(PROVIDERS, "broken", broken)
    monkeypatch.setenv("TRACKER_PROVIDER", "broken")
    with pytest.raises(RuntimeError):
        ai.ask("hello", {"name": "x"})
    assert len(calls) == 1


def test_gemini_without_key_fails_fast(project, monkeypatch):
    monkeypatch.setenv("TRACKER_PROVIDER", "gemini")
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        ai.ask("hello", {"name": "x"})


# --- request cap ------------------------------------------------------------

@pytest.fixture
def counted(project, monkeypatch):
    def setup(cap, fail=0, gap=0.0):
        write_config(project, provider="counted", max_requests=cap, max_retries=3, base_delay=1.0)
        if gap:
            cfg = project / "config.toml"
            cfg.write_text(cfg.read_text().replace("min_seconds_between_requests = 0",
                                                   f"min_seconds_between_requests = {gap}"))
        state = {"calls": 0}

        def provider(prompt, **kw):
            state["calls"] += 1
            if state["calls"] <= fail:
                raise RateLimitError("429")
            return "ok"

        monkeypatch.setitem(PROVIDERS, "counted", provider)
        ai.reset_requests()
        return state

    sleeps: list[float] = []
    monkeypatch.setattr(ai, "_sleep", sleeps.append)
    return setup, sleeps


def test_request_cap_stops_calls(counted):
    setup, _ = counted
    state = setup(cap=2)
    ai.ask("hello", {"name": "x"})
    ai.ask("hello", {"name": "x"})
    with pytest.raises(ai.RequestCapReached):
        ai.ask("hello", {"name": "x"})
    assert state["calls"] == 2
    assert ai.requests_used() == 2


def test_retries_count_toward_the_cap(counted):
    setup, _ = counted
    state = setup(cap=2, fail=5)
    with pytest.raises(ai.RequestCapReached):
        ai.ask("hello", {"name": "x"})
    assert state["calls"] == 2


def test_reset_starts_a_new_run(counted):
    setup, _ = counted
    setup(cap=1)
    ai.ask("hello", {"name": "x"})
    ai.reset_requests()
    assert ai.ask("hello", {"name": "x"}) == "ok"


def test_no_cap_when_zero(counted):
    setup, _ = counted
    state = setup(cap=0)
    for _ in range(5):
        ai.ask("hello", {"name": "x"})
    assert state["calls"] == 5


def test_min_gap_between_requests(counted, monkeypatch):
    setup, sleeps = counted
    setup(cap=0, gap=5.0)
    monkeypatch.setattr(ai, "_clock", lambda: 100.0)  # no time passes between calls
    ai.ask("hello", {"name": "x"})
    ai.ask("hello", {"name": "x"})
    assert sleeps == [5.0]


def test_daily_quota_is_not_retried(project, monkeypatch):
    calls = []

    def exhausted(prompt, **kw):
        calls.append(1)
        raise QuotaExhaustedError("GenerateRequestsPerDayPerProjectPerModel-FreeTier")

    monkeypatch.setitem(PROVIDERS, "exhausted", exhausted)
    monkeypatch.setenv("TRACKER_PROVIDER", "exhausted")
    with pytest.raises(QuotaExhaustedError):
        ai.ask("hello", {"name": "x"})
    assert len(calls) == 1
