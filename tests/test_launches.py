"""Launches: discovery, triage, reaction analysis and the public file. Offline: recorded HTTP
answers and a scripted provider."""

import json
import re
from datetime import date

import pytest

from tracker import launches as L
from tracker.config import load_config
from tracker.providers import PROVIDERS

from conftest import REPO, RecordedClient

TODAY = date(2026, 12, 1)
SECRET = "SECRET-COMMENT-TEXT-must-never-be-published"
SETTINGS = {
    "discovery": {"hn_queries": ["Example"], "min_points": 60, "official_min_points": 15,
                  "min_attention_points": 40, "lookback_days": 3},
    "reaction": {"days": 7, "first_after_days": 1, "final_after_days": 7, "max_posts": 120,
                 "max_comments_per_thread": 300, "bluesky_pages": 1, "page_chars": 6000},
    "no_fetch_domains": ["x.com", "twitter.com", "reddit.com"],
    "companies": [{"name": "ExampleAI", "domains": ["example-ai.test", "github.com/example-ai"], "feeds": []}],
}


def hit(sid, title, url, points, day="2026-11-28", comments=10):
    ts = int(__import__("datetime").datetime.fromisoformat(f"{day}T12:00:00+00:00").timestamp())
    return {"objectID": str(sid), "title": title, "url": url, "points": points, "num_comments": comments,
            "created_at_i": ts}


STORIES = [
    hit(1, "Introducing Example-9", "https://example-ai.test/blog/example-9", 30),       # official, low points
    hit(2, "Example-9 is a big deal", "https://news.example/example-9", 200),             # coverage
    hit(3, "My weekend with a chatbot", "https://blog.example/weekend", 300),             # not an announcement
    hit(4, "Tiny thing", "https://blog.example/tiny", 20),                                 # under the bar
    hit(5, "Example staff: new limits", "https://twitter.com/someone/status/1", 90),      # never fetched
]


def thread(url):
    sid = url.rsplit("/", 1)[-1]
    kids = [{"id": int(sid) * 100 + n, "type": "comment", "created_at_i": 1796040000 + n,
             "text": f"{SECRET} comment {n} about Example-9 &amp; more", "children": []} for n in range(25)]
    return json.dumps({"id": int(sid), "points": 250 if sid == "2" else 40, "children": kids})


def page(url):
    return "<html><script>var junk=1</script><nav>menu</nav><article><h1>Example-9</h1>" + \
           "<p>Example-9 is a new model. " + "It is fast and cheap. " * 40 + "</p></article></html>"


def client():
    return RecordedClient([("api/v1/search", lambda u: json.dumps({"hits": STORIES})),
                           ("api/v1/items/", thread), ("example-ai.test", page), ("news.example", page)])


@pytest.fixture
def scripted(monkeypatch):
    state = {"calls": [], "triage": None, "summary": "Example-9 is a new model that is fast.",
             "reaction": "People liked the speed."}

    def complete(prompt, *, config, prompt_name, schema):
        state["calls"].append(prompt_name)
        if prompt_name == "triage_launches":
            ids = re.findall(r'"id": "([^"]+)"', prompt.rsplit("<candidates>", 1)[1])
            reply = state["triage"](ids) if state["triage"] else {"announcements": [], "not_announcements": []}
            return json.dumps(reply)
        posts = json.loads(re.search(r"<posts>\n(.*)\n</posts>", prompt, re.S).group(1))
        sent = ["positive"] * 15 + ["negative"] * 5
        labels = [{"i": p["i"], "off_topic": p["i"] == 0,
                   "sentiment": sent[p["i"] % len(sent)]} for p in posts]
        return json.dumps({"summary": state["summary"], "reaction_summary": state["reaction"], "labels": labels})

    monkeypatch.setitem(PROVIDERS, "script", complete)
    monkeypatch.setenv("TRACKER_PROVIDER", "script")
    monkeypatch.setattr(L, "load_settings", lambda config: SETTINGS)
    return state


def group_example(ids):
    return {"announcements": [{"ref": "new", "company": "ExampleAI", "name": "Example-9 model",
                               "kind": "model", "member_ids": ["hn:1", "hn:2", "hn:999"],
                               "official_id": "hn:1", "keywords": ["Example-9", "ExampleAI", "AI"]},
                              {"ref": "new", "company": "ExampleAI", "name": "New usage limits",
                               "kind": "pricing_policy", "member_ids": ["hn:5"], "official_id": "hn:5",
                               "keywords": ["usage limits"]}],
            "not_announcements": [{"id": i, "reason": "personal_use"} for i in ids if i == "hn:3"]}


def test_company_for_domains_and_paths():
    companies = SETTINGS["companies"]
    assert L.company_for("https://blog.example-ai.test/x", companies) == "ExampleAI"
    assert L.company_for("https://github.com/example-ai/repo", companies) == "ExampleAI"
    assert L.company_for("https://github.com/example-aid/repo", companies) is None
    assert L.company_for("https://example-ai.test.evil.example/", companies) is None


def test_candidates_apply_the_points_bar():
    stories = [L.parse_story(h) for h in STORIES]
    ids = {c["id"] for c in L.candidates(stories, [], SETTINGS)}
    assert ids == {"hn:1", "hn:2", "hn:3", "hn:5"}  # hn:4 is under the bar; hn:1 is official


def test_run_lists_summarizes_and_reads_reaction(project, scripted):
    scripted["triage"] = group_example
    info = L.run(load_config(), client(), {}, TODAY)
    assert info["triage"]["requests"] == 1 and info["candidates"] == 4
    state = json.loads((project / "data" / "launches" / "launches.json").read_text())["launches"]
    ex = state["exampleai-example-9-model"]
    assert ex["listed"] and ex["attention"] == 290          # refreshed points: 40 + 250
    assert ex["keywords"] == ["Example-9"]                  # company name and generic words dropped
    assert [m["id"] for m in ex["members"]] == ["hn:1", "hn:2"]  # unknown id ignored
    assert ex["official"]["url"] == "https://example-ai.test/blog/example-9"
    assert ex["summary"] == "Example-9 is a new model that is fast."
    a = ex["analysis"]
    assert a["status"] == "early" and a["labeled"] == 49 and a["off_topic"] == 1
    assert a["counts"] == {"positive": 39, "negative": 10, "mixed": 0}
    assert a["verdict"] == "Leans positive" and a["reaction_summary"] == "People liked the speed."
    assert ex["conversations"][0] == {"source": "hn", "url": "https://news.ycombinator.com/item?id=2",
                                      "points": 250, "comments": 25}
    # Twitter link: listed (90 points), but its page is never fetched.
    assert state["exampleai-new-usage-limits"]["listed"]
    # Public files never hold post text or story titles.
    public = "".join(p.read_text() for p in (project / "data").rglob("*.json") if "raw" not in p.parts)
    assert SECRET not in public and "My weekend with a chatbot" not in public and "Example-9 is a big deal" not in public
    raw = (project / "data" / "raw" / "launches" / "exampleai-example-9-model-early.jsonl").read_text()
    assert SECRET in raw
    seen = json.loads((project / "data" / "launches" / "seen.json").read_text())["seen"]
    assert set(seen) == {"hn:1", "hn:2", "hn:3", "hn:5"}


def test_second_run_skips_seen_and_waits_for_the_final_read(project, scripted):
    scripted["triage"] = group_example
    L.run(load_config(), client(), {}, TODAY)
    calls = len(scripted["calls"])
    info = L.run(load_config(), client(), {}, TODAY)
    assert info["candidates"] == 0 and info["analyzed"] == [] and len(scripted["calls"]) == calls
    info = L.run(load_config(), client(), {}, date(2026, 12, 6))
    assert "exampleai-example-9-model (final)" in info["analyzed"]


def test_skipped_candidates_are_asked_again(project, scripted):
    asked = []

    def triage(ids):
        asked.append(ids)
        return {"announcements": [], "not_announcements": [{"id": i, "reason": "other"} for i in ids if len(asked) > 1]}
    scripted["triage"] = triage
    L.run(load_config(), client(), {}, TODAY)
    assert len(asked) == 2 and asked[1] == asked[0]


def test_summary_that_quotes_a_post_is_dropped(project, scripted):
    scripted["triage"] = group_example
    scripted["reaction"] = f"Someone said {SECRET} comment 3 about Example-9 more and more and more."
    L.run(load_config(), client(), {}, TODAY)
    state = json.loads((project / "data" / "launches" / "launches.json").read_text())["launches"]
    assert state["exampleai-example-9-model"]["analysis"]["reaction_summary"] is None


def test_no_quotes_allows_page_text():
    post = "the new model costs one dollar per million tokens and is very fast indeed today"
    assert L._no_quotes("It " + post, [post]) is None
    assert L._no_quotes("It " + post, [post], allowed=post) == "It " + post
    assert L._no_quotes("A short and different sentence.", [post]) == "A short and different sentence."


@pytest.mark.parametrize("counts,expected", [
    ({"positive": 30, "negative": 5, "mixed": 50}, "Leans positive"),
    ({"positive": 5, "negative": 30, "mixed": 50}, "Leans negative"),
    ({"positive": 20, "negative": 21, "mixed": 50}, "No clear lean"),
    ({"positive": 24, "negative": 16, "mixed": 50}, "No clear lean"),
    ({"positive": 3, "negative": 4, "mixed": 90}, "Mostly neutral"),
])
def test_verdict(counts, expected):
    assert L.verdict(counts) == expected


def test_due():
    rec = {"date": "2026-11-28", "analysis": None}
    assert L.due({**rec, "date": "2026-12-01"}, SETTINGS, TODAY) is None   # same day: wait
    assert L.due(rec, SETTINGS, TODAY) == "early"
    assert L.due({**rec, "analysis": {"status": "early"}}, SETTINGS, TODAY) is None
    assert L.due({**rec, "analysis": {"status": "early"}}, SETTINGS, date(2026, 12, 5)) == "final"
    assert L.due({**rec, "analysis": {"status": "final"}}, SETTINGS, date(2026, 12, 9)) is None


def test_page_text_drops_scripts_and_menus():
    text = L.page_text(page("x"), 100)
    assert text.startswith("Example-9 Example-9 is a new model") and "junk" not in text and "menu" not in text


def test_shipped_sources_file_is_valid(project):
    settings = L.load_settings(load_config(REPO / "config.toml"))
    names = [c["name"] for c in settings["companies"]]
    assert {"OpenAI", "Anthropic", "Google", "Meta", "xAI", "DeepSeek", "Mistral", "Qwen"} <= set(names)
    assert all(c.get("domains") for c in settings["companies"])
    assert "x.com" in settings["no_fetch_domains"] and "reddit.com" in settings["no_fetch_domains"]


def test_official_posts_never_join_another_company(project, scripted):
    def triage(ids):
        return {"announcements": [{"ref": "new", "company": "OtherCo", "name": "Other thing", "kind": "research",
                                   "member_ids": ["hn:1", "hn:2"], "official_id": "hn:1", "keywords": ["Other"]}],
                "not_announcements": []}
    scripted["triage"] = triage
    L.run(load_config(), client(), {}, TODAY)
    state = json.loads((project / "data" / "launches" / "launches.json").read_text())["launches"]
    rec = state["otherco-other-thing"]
    assert [m["id"] for m in rec["members"]] == ["hn:2"] and rec["official"] is None  # hn:1 is ExampleAI's site
    seen = json.loads((project / "data" / "launches" / "seen.json").read_text())["seen"]
    assert "hn:1" not in seen  # asked about again next run


def test_hidden_ids_are_not_listed(project, scripted, monkeypatch):
    scripted["triage"] = group_example
    monkeypatch.setattr(L, "load_settings", lambda config: {**SETTINGS, "hide": ["exampleai-example-9-model"]})
    L.run(load_config(), client(), {}, TODAY)
    state = json.loads((project / "data" / "launches" / "launches.json").read_text())["launches"]
    assert not state["exampleai-example-9-model"]["listed"] and state["exampleai-new-usage-limits"]["listed"]
