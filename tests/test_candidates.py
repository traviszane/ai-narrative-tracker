"""Launch candidate suggester, from recorded feeds."""

import json
from datetime import date

from tracker.candidates import (parse_feed, parse_hf, parse_html_links, title_matches,
                                update_candidates)
from tracker.config import load_config
from tracker.modules import Launch, Module

from conftest import RecordedClient, fixture_text

TODAY = date(2026, 11, 28)


def test_parse_rss():
    posts = parse_feed(fixture_text("openai_rss.xml"))
    assert posts[0] == {"title": "Introducing Example-7",
                        "url": "https://openai.example/index/introducing-example-7",
                        "date": date(2026, 11, 24)}


def test_parse_atom():
    posts = parse_feed(fixture_text("qwen_atom.xml"))
    assert posts == [{"title": "Qwen9: open-weight release", "url": "https://qwen.example/blog/qwen9/",
                      "date": date(2026, 11, 26)}]


def test_parse_html_links():
    posts = parse_html_links(fixture_text("anthropic_news.html"), "https://anthropic.example/news", "/news/")
    assert [p["url"] for p in posts] == ["https://anthropic.example/news/introducing-example-claude",
                                         "https://anthropic.example/news/office-update"]
    assert posts[0]["title"] == "Introducing Example Claude"


def test_parse_hf():
    models = parse_hf(json.loads(fixture_text("hf_models.json")))
    assert models[0]["url"] == "https://huggingface.co/example-org/Example-Model-9B"
    assert models[0]["likes"] == 250 and models[0]["date"] == date(2026, 11, 25)


def test_title_terms():
    terms = ["introducing", "api", "gpt"]
    assert title_matches("Introducing Example-7", terms)
    assert not title_matches("Our holiday office hours", terms)
    assert not title_matches("Rapid growth", terms)  # "api" must be a whole word


def module():
    return Module(
        id="launches", name="L", kind="launches", prompt="p", schema="s", sources=[], keywords=[],
        context_keywords=[], context_terms=[], labels={"theme": ["other"]},
        settings={"candidates": {"title_terms": ["introducing", "release", "available"], "hf_min_likes": 20},
                  "companies": [
                      {"name": "ExampleAI", "feeds": [{"type": "rss", "url": "https://openai.example/rss.xml"},
                                                      {"type": "hf", "org": "example-org"},
                                                      {"type": "rss", "url": "https://down.example/rss"}]},
                      {"name": "ExampleLab", "feeds": [{"type": "html", "url": "https://anthropic.example/news",
                                                        "link_pattern": "/news/"},
                                                       {"type": "rss", "url": "https://qwen.example/index.xml"}]},
                  ]},
    )


def test_update_candidates(project):
    client = RecordedClient([("openai.example", "openai_rss.xml"), ("huggingface.co", "hf_models.json"),
                             ("down.example", 500), ("anthropic.example", "anthropic_news.html"),
                             ("qwen.example", "qwen_atom.xml")])
    approved = {"ex": Launch("ex", "ExampleAI", "Example-7", date(2026, 11, 24),
                             "https://openai.example/index/introducing-example-7", ["Example-7"], ["a", "b", "c"])}
    payload = update_candidates(load_config(), client, module(), approved, TODAY)
    titles = {c["title"]: c for c in payload["candidates"]}
    assert "Introducing Example-7" in titles and titles["Introducing Example-7"]["approved"] is True
    assert "Our holiday office hours" not in titles  # no launch term
    assert "Example-5 is now available in the API" not in titles  # too old
    assert "example-org/Example-Model-9B" in titles and "example-org/tiny-test" not in titles  # likes
    assert "Introducing Example Claude" in titles  # first sight of an HTML page: top links
    assert titles["Introducing Example Claude"]["date"] == TODAY.isoformat()
    assert "Qwen9: open-weight release" in titles
    assert "https://down.example/rss" in payload["errors"]  # one bad feed doesn't stop the rest
    written = json.loads((project / "data" / "launches" / "candidates.json").read_text())
    assert written["candidates"] == payload["candidates"]

    # Second run: HTML links already seen are not re-dated; known candidates keep first_seen.
    again = update_candidates(load_config(), client, module(), {}, date(2026, 11, 30))
    claude = next(c for c in again["candidates"] if c["title"] == "Introducing Example Claude")
    assert claude["first_seen"] == TODAY.isoformat() and claude["approved"] is False
