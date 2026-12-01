"""Official company feeds for the Launches page, from recorded responses."""

from datetime import date

from tracker.feeds import official_posts, parse_feed, parse_html_links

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



COMPANIES = [
    {"name": "ExampleAI", "feeds": [{"type": "rss", "url": "https://openai.example/rss.xml"},
                                    {"type": "rss", "url": "https://down.example/rss"}]},
    {"name": "ExampleLab", "feeds": [{"type": "html", "url": "https://anthropic.example/news", "link_pattern": "/news/"},
                                     {"type": "rss", "url": "https://qwen.example/index.xml"}]},
]


def test_official_posts(project):
    client = RecordedClient([("openai.example", "openai_rss.xml"), ("down.example", 500),
                             ("anthropic.example", "anthropic_news.html"), ("qwen.example", "qwen_atom.xml")])
    html_seen = {}
    posts, errors = official_posts(client, COMPANIES, date(2026, 11, 22), TODAY, html_seen)
    by_title = {p["title"]: p for p in posts}
    assert by_title["Introducing Example-7"]["company"] == "ExampleAI"
    assert "Example-5 is now available in the API" not in by_title  # too old
    assert by_title["Introducing Example Claude"]["date"] == TODAY  # undated link: first seen today
    assert by_title["Qwen9: open-weight release"]["company"] == "ExampleLab"
    assert "https://down.example/rss" in errors  # one bad feed doesn't stop the rest

    # Second run: links already seen on the HTML page are not offered again.
    again, _ = official_posts(client, COMPANIES, date(2026, 11, 22), TODAY, html_seen)
    assert "Introducing Example Claude" not in {p["title"] for p in again}
