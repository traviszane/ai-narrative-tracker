"""Briefing drafter: facts, number and link checks, files, cap. No network."""

import json
import shutil
from datetime import date

import pytest

from tracker import briefing
from tracker.config import load_config

from conftest import REPO, write_config


@pytest.fixture
def data(project):
    shutil.rmtree(project / "data")
    shutil.copytree(REPO / "data", project / "data", ignore=shutil.ignore_patterns("raw", "runs"))
    (project / "briefings").mkdir()
    return project


def test_facts_are_numbers_only(data):
    facts = briefing.collect_facts(load_config(), date(2026, 11, 28))
    assert facts["period"] == {"start": "2026-11-22", "end": "2026-11-28", "days": 7, "label": "Nov 22–28"}
    assert facts["mood"]["doom_share"].endswith("%") and facts["mood"]["days_doom_outweighed_utopia"].endswith("of 7")
    assert "never a ranking" in facts["mood"]["note"]
    assert facts["bubble"]["skeptics_per_booster"].endswith("to 1")
    text = json.dumps(facts)
    assert '"text"' not in text and "bsky.app" not in text and "news.ycombinator" not in text


def test_monthly_period(data):
    facts = briefing.collect_facts(load_config(), date(2026, 11, 28), days=30)
    assert facts["period"]["start"] == "2026-10-30" and facts["period"]["days"] == 30


def test_unverified_numbers():
    facts = {"a": "7.9%", "b": "2,729", "c": "10 to 1"}
    text = "Doom was 7.9% of 2,729 posts, skeptics led 10 to 1, on 7 of 7 days in 2026, but 12.5% is made up."
    assert briefing.unverified_numbers(text, facts) == ["12.5%"]
    assert briefing.unverified_numbers("We saw 3,363 posts.", facts) == ["3,363"]


def test_fix_links():
    facts = {"links": {"home": "https://eyesonai.traviszane.com", "mood": "https://eyesonai.traviszane.com/mood/"}}
    text = ("See [the Mood Index](https://eyes-on-ai.traviszane.com/mood/) and "
            "[this](https://example.com/x) and [home](https://eyesonai.traviszane.com).")
    fixed, flagged = briefing.fix_links(text, facts)
    assert "(https://eyesonai.traviszane.com/mood/)" in fixed  # misspelled host corrected
    assert flagged == ["https://example.com/x"]


def test_main_writes_draft_and_pr_body(data, tmp_path):
    pr = tmp_path / "pr.md"
    assert briefing.main(["--date", "2026-11-29", "--pr-body", str(pr)]) == 0
    text = (data / "briefings" / "2026-11-29.md").read_text()
    assert text.startswith("# Skeptics and slop complaints point at the same trust gap\n\n" + briefing.DRAFT_MARK)
    assert "## What this means for AI teams" in text and "## Signal of the week" in text
    assert text.rstrip().endswith(briefing.TASTEMAKER_PLACEHOLDER)  # no pick -> placeholder
    body = pr.read_text()
    assert "Nothing is published until you merge" in body and "Every number in the draft matches" in body
    assert not list((data / "data" / "runs").glob("*")) if (data / "data" / "runs").exists() else True  # fake: no usage
    assert briefing.main(["--date", "2026-11-29"]) == 1  # never overwrites


def test_main_respects_the_daily_cap(data, monkeypatch, capsys):
    from tracker import usage
    from tracker.providers import PROVIDERS
    monkeypatch.setitem(PROVIDERS, "never", lambda *a, **k: pytest.fail("called over the cap"))
    write_config(data, provider="never")
    cfg = data / "config.toml"
    cfg.write_text(cfg.read_text().replace("max_requests_per_run = 0", "max_requests_per_run = 200\nmax_requests_per_day = 3"))
    runs = data / "data" / "runs"
    runs.mkdir(parents=True, exist_ok=True)
    (runs / "x.json").write_text(json.dumps({"provider": "gemini", "gemini_requests": 3,
                                             "generated_at": "2026-11-29T01:00:00+00:00"}))
    monkeypatch.setattr(usage, "utc_today", lambda: date(2026, 11, 29))
    assert briefing.main(["--date", "2026-11-29"]) == 2
    assert "Not drafted" in capsys.readouterr().err
    assert not (data / "briefings" / "2026-11-29.md").exists()


def test_prompt_rules():
    prompt = (REPO / "prompts" / "draft_briefing.md").read_text()
    assert "{facts}" in prompt and "{period}" in prompt
    for rule in ("Never quote", "never rank", "eyesonai.traviszane.com", "delve", "At most two links",
                 "market intelligence", "signal_candidates", "fast-paced", "game-changer", "it's not just X"):
        assert rule in prompt


LAUNCHES = {"launches": {
    "ex-good": {"id": "ex-good", "company": "ExampleAI", "name": "Ex Shield", "kind": "open_source",
                "date": "2026-11-26", "listed": True, "attention": 300, "summary": "An open-source shield.",
                "official": {"url": "https://example-ai.test/shield", "date": "2026-11-26"}, "members": [],
                "analysis": {"verdict": "Mostly positive", "labeled": 40,
                             "counts": {"positive": 20, "negative": 5, "mixed": 15},
                             "shares": {"positive": 0.5, "negative": 0.125, "mixed": 0.375},
                             "reaction_summary": "People liked the design."}},
    "ex-bad": {"id": "ex-bad", "company": "ExampleAI", "name": "Ex Limits", "kind": "pricing_policy",
               "date": "2026-11-27", "listed": True, "attention": 500, "summary": "Lower limits.", "members": [],
               "analysis": {"verdict": "Mostly negative", "labeled": 40,
                            "counts": {"positive": 2, "negative": 20, "mixed": 18},
                            "shares": {"positive": 0.05, "negative": 0.5, "mixed": 0.45}}}}}


def test_launches_and_signal_candidates_in_facts(data):
    from tracker.aggregate import write_json
    write_json(data / "data" / "launches" / "launches.json", LAUNCHES)
    facts = briefing.collect_facts(load_config(), date(2026, 11, 28))
    assert {l["name"] for l in facts["launches"]} == {"Ex Shield", "Ex Limits"}
    assert [c["id"] for c in facts["signal_candidates"]] == ["ex-good"]  # only well-received ones


def test_assemble_uses_a_valid_pick_or_the_placeholder(data):
    from tracker.aggregate import write_json
    write_json(data / "data" / "launches" / "launches.json", LAUNCHES)
    config = load_config()
    facts = briefing.collect_facts(config, date(2026, 11, 28))
    reply = {"headline": "H", "synthesis": "## Heading\nS", "takeaway": "T", "signal_id": "ex-good",
             "signal_text": "Well made."}
    title, body = briefing.assemble(reply, facts, config)
    assert body.endswith("**ExampleAI: [Ex Shield](https://example-ai.test/shield).** Well made.")
    assert "## Heading" not in body  # the model's own headings are dropped
    for bad in ("ex-bad", "made-up", None):
        _, body = briefing.assemble({**reply, "signal_id": bad}, facts, config)
        assert body.endswith(briefing.TASTEMAKER_PLACEHOLDER)


def test_style_issues_and_number_tidying():
    text = "It's not hype, it's math. Skeptics led nine to one, proving that we must delve deeper."
    issues = briefing.style_issues(text)
    assert '"delve"' in issues and '"proving that"' in issues
    assert any(i.startswith('"nine"') for i in issues) and any("It's not hype" in i for i in issues)
    assert briefing.style_issues("Skeptics led 9 to 1 on 6 of 7 days.") == []
    assert briefing.tidy_numbers("38.9 percent and 2,321 percent") == "38.9% and 2,321%"
    assert briefing.tidy_numbers("by nine to one") == "by 9 to 1"
