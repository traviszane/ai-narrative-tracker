"""Sources parse recorded responses; failures are contained. No network."""

from datetime import date, datetime, timezone

import pytest

from tracker.collect import SourceHealth, collect_day, day_window
from tracker.http import SourceError
from tracker.sources import build_sources
from tracker.sources.bluesky import Bluesky
from tracker.sources.gdelt import Gdelt
from tracker.sources.hn import HackerNews

from conftest import RecordedClient

DAY = date(2026, 11, 27)
START, END = day_window(DAY)


def test_hn_parses_stories_and_comments(project):
    client = RecordedClient([("hn.algolia.com", "hn_search.json")])
    items = HackerNews(client, {"max_pages": 3}).search(["AI bubble"], START, END)
    assert len(items) == 4
    story, comment = items[0], items[1]
    assert story["id"] == "hn:46000001"
    assert story["url"] == "https://news.ycombinator.com/item?id=46000001"
    assert story["text"] == "Is the AI bubble about to pop?"
    assert story["score"] == 120
    assert story["created"] == "2026-11-27T09:00:00Z"
    assert comment["text"] == "I don't buy the AI bubble story. Capex is real demand."  # HTML cleaned
    assert len(client.calls) == 1  # nbPages = 1: no second page
    assert "typoTolerance=false" in client.calls[0]
    assert "created_at_i%3E%3D" in client.calls[0]


def test_bluesky_logs_in_then_searches(project, monkeypatch):
    monkeypatch.setenv("BLUESKY_HANDLE", "me.bsky.social")
    monkeypatch.setenv("BLUESKY_APP_PASSWORD", "test-app-password")
    client = RecordedClient([("createSession", "bluesky_session.json"),
                             ("searchPosts", "bluesky_search.json")])
    items = Bluesky(client, {"max_pages": 1}).search(["AI slop"], START, END)
    assert [i["lang"] for i in items] == ["en", "es", "en"]
    first = items[0]
    assert first["url"] == "https://bsky.app/profile/user1.bsky.social/post/3kpost1"
    assert first["score"] == 11  # likes + reposts
    assert "q=%22AI+slop%22" in client.calls[1]  # multi-word keyword searched as a phrase
    assert "lang=en" in client.calls[1]


def test_bluesky_without_credentials_is_a_source_error(project):
    client = RecordedClient([])
    with pytest.raises(SourceError, match="BLUESKY_APP_PASSWORD"):
        Bluesky(client, {}).search(["AI slop"], START, END)
    assert client.calls == []


def test_gdelt_parses_articles_in_one_or_query(project):
    client = RecordedClient([("api.gdeltproject.org", "gdelt_artlist.json")])
    items = Gdelt(client, {}).search(["AI bubble", "AGI"], START, END)
    assert len(items) == 3
    assert items[0]["created"] == "2026-11-27T14:30:00Z"
    assert items[0]["lang"] == "en"
    assert len(client.calls) == 1
    assert "%28%22AI+bubble%22+OR+AGI%29+sourcelang%3Aenglish" in client.calls[0]


def test_gdelt_quotes_dashed_terms(project):
    client = RecordedClient([("api.gdeltproject.org", "gdelt_artlist.json")])
    Gdelt(client, {}).search(["AI-generated", "slop"], START, END)
    assert "%22AI-generated%22+OR+slop" in client.calls[0]


def test_gdelt_plain_text_error_is_a_source_error(project):
    client = RecordedClient([("api.gdeltproject.org", "gdelt_rate_limited.txt")])
    with pytest.raises(SourceError, match="limit requests"):
        Gdelt(client, {}).search(["AI bubble"], START, END)


def test_http_retries_then_gives_up(project):
    client = RecordedClient([("hn.algolia.com", 503)])
    with pytest.raises(SourceError, match="HTTP 503"):
        HackerNews(client, {}).search(["AI bubble"], START, END)
    assert len(client.calls) == 2  # first try + max_retries (1 in the test config)


def test_http_does_not_retry_client_errors(project):
    client = RecordedClient([("hn.algolia.com", 404)])
    with pytest.raises(SourceError):
        HackerNews(client, {}).search(["AI bubble"], START, END)
    assert len(client.calls) == 1


def test_user_agent_is_set(project):
    client = RecordedClient([])
    assert client.user_agent == "tracker-tests"


def test_one_source_down_the_others_continue(project):
    client = RecordedClient([("hn.algolia.com", "hn_search.json"), ("api.gdeltproject.org", 503)])
    sources = build_sources(__import__("tracker.config").config.load_config(), client)
    health = SourceHealth()
    items, status = collect_day(sources, ["hn", "gdelt", "bluesky"], ["AI bubble"], DAY, health)
    assert status == {"hn": "ok", "gdelt": "error", "bluesky": "error"}  # no Bluesky login in tests
    assert {i["source"] for i in items} == {"hn"}
    assert len(items) == 3  # the 2026-11-28 hit is outside the day window
    assert health.summary()["gdelt"]["status"] == "error"


def test_source_is_skipped_after_repeated_failures(project):
    client = RecordedClient([("hn.algolia.com", 500)])
    sources = {"hn": HackerNews(client, {})}
    health = SourceHealth(trip_after=2)
    _, status = collect_day(sources, ["hn"], ["a", "b", "c", "d"], DAY, health)
    assert "hn" in health.down
    assert status["hn"] == "down"
    assert len(client.calls) == 4  # 2 queries x 2 attempts, then skipped


def test_day_window_is_utc():
    assert day_window(DAY) == (datetime(2026, 11, 27, tzinfo=timezone.utc),
                               datetime(2026, 11, 28, tzinfo=timezone.utc))
