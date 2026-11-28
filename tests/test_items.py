"""Duplicate removal, English filter and keyword matching."""

import json

from tracker.config import load_config
from tracker.items import clean, dedupe, is_english, looks_english, normalize_url
from tracker.modules import load_modules

from conftest import FIXTURES


def item(id, url, text="AI bubble talk", lang="en", source="hn"):
    return {"id": id, "url": url, "text": text, "lang": lang, "source": source}


def test_dedupe_by_id():
    out = dedupe([item("hn:1", "https://a"), item("hn:1", "https://b"), item("hn:2", "https://c")])
    assert [i["id"] for i in out] == ["hn:1", "hn:2"]


def test_dedupe_by_normalized_url():
    out = dedupe([
        item("gdelt:1", "https://news.example.com/story?utm_source=x&id=5#top"),
        item("gdelt:2", "https://WWW.news.example.com/story/?id=5"),
        item("gdelt:3", "https://news.example.com/story?id=6"),
    ])
    assert [i["id"] for i in out] == ["gdelt:1", "gdelt:3"]


def test_normalize_url_keeps_meaningful_query():
    assert normalize_url("https://news.ycombinator.com/item?id=1") == "https://news.ycombinator.com/item?id=1"
    assert normalize_url("https://x.com/a/?utm_medium=s&fbclid=9") == "https://x.com/a"


def test_dedupe_recorded_gdelt_duplicates():
    articles = json.loads((FIXTURES / "gdelt_artlist.json").read_text())["articles"]
    items = [item(f"gdelt:{a['url']}", a["url"], a["title"]) for a in articles]
    assert len(dedupe(items)) == 2  # same story with and without www/utm


def test_english_uses_language_tag_first():
    assert is_english({"lang": "en", "text": "x"})
    assert is_english({"lang": "en-US", "text": "x"})
    assert not is_english({"lang": "es", "text": "The AI bubble"})


def test_english_heuristic_without_tag():
    assert looks_english("I think the AI bubble is about to pop and it will be a mess for all of us")
    assert not looks_english("Je pense que la bulle IA va bientôt éclater, c'est évident pour tout le monde")
    assert not looks_english("人工知能バブルは崩壊するのか")
    assert looks_english("AI winter?")


def test_module_keyword_matching(project):
    modules = load_modules(load_config())
    bubble, slop = modules["bubble"], modules["slop"]
    assert bubble.matches("Is the AI bubble about to pop?")
    assert bubble.matches("AGI by 2030, they say")
    assert not bubble.matches("Bubble tea is overvalued")  # context word without an AI term
    assert bubble.matches("Nvidia looks overvalued")  # context word + AI term
    assert not bubble.matches("MAGIC show")  # whole words only
    assert slop.matches("So much AI-generated junk")
    assert slop.matches("ChatGPT slop everywhere")
    assert not slop.matches("Pig slop recipes")
    assert "overvalued AI" in bubble.queries


def test_clean_filters_matches_language_and_duplicates(project):
    modules = load_modules(load_config())
    items = [
        item("hn:1", "https://a", "The AI bubble is real"),
        item("hn:1", "https://a", "The AI bubble is real"),
        item("bs:2", "https://b", "La burbuja de la IA", lang="es"),
        item("hn:3", "https://c", "Bubble tea shops"),
        item("hn:4", "https://d", ""),
    ]
    out = clean(items, modules["bubble"].matches)
    assert [i["id"] for i in out] == ["hn:1"]


def test_source_matched_items_skip_the_text_check(project):
    modules = load_modules(load_config())
    gdelt = {**item("gdelt:1", "https://n", "Markets slide on chip worries"), "source_matched": True}
    assert clean([gdelt], modules["bubble"].matches) == [gdelt]
