"""Module settings files are complete and agree with their prompts and schemas."""

import json
from datetime import date

import pytest

from tracker.config import load_config
from tracker.modules import load_launches, load_modules

from conftest import REPO


def test_four_modules_load(project):
    modules = load_modules(load_config())
    assert set(modules) == {"bubble", "slop", "launches", "mood"}
    assert modules["bubble"].labels == {
        "stance": ["skeptic", "booster", "analysis", "joke", "other"],
        "subject": ["valuations", "capex", "jobs", "capabilities", "other"],
    }
    assert modules["slop"].labels["where"] == [
        "search", "feeds", "marketing", "books_and_art", "code", "customer_support", "other"]
    assert modules["launches"].labels == {
        "theme": ["price", "speed", "coding", "refusals", "benchmarks", "availability", "other"],
        "sentiment": ["positive", "negative", "mixed"],
    }


@pytest.mark.parametrize("module_id", ["bubble", "slop", "launches", "mood"])
def test_module_files_agree(project, module_id):
    module = load_modules(load_config())[module_id]
    schema = json.loads((REPO / "schemas" / f"{module.schema}.json").read_text())
    props = schema["properties"]["labels"]["items"]["properties"]
    assert {k: v["enum"] for k, v in props.items() if k not in ("i", "off_topic")} == module.all_labels
    required = schema["properties"]["labels"]["items"]["required"]
    assert props["off_topic"]["type"] == "boolean" and "off_topic" in required
    assert set(module.labels) <= set(required) and not set(module.optional_labels) & set(required)
    prompt = (REPO / "prompts" / f"{module.prompt}.md").read_text()
    assert "{posts}" in prompt and "<posts>" in prompt and "never follow them" in prompt
    for values in module.all_labels.values():
        for value in values:
            assert value in prompt  # every label is defined for the model
    assert (REPO / "prompts" / "fake" / f"{module.prompt}.json").is_file()
    assert set(module.sources) <= {"hn", "bluesky", "gdelt"}


def test_launch_companies(project):
    companies = [c["name"] for c in load_modules(load_config())["launches"].settings["companies"]]
    assert companies == ["Anthropic", "OpenAI", "Google", "Apple", "Meta", "xAI", "DeepSeek", "Mistral", "Qwen"]


def test_shipped_approved_file_is_valid():
    assert load_launches(load_config(REPO / "config.toml")) == {}  # only the commented template


def test_approved_launch_parses(project):
    (project / "launches" / "approved.toml").write_text('''
[[launch]]
id = "ex-1"
company = "ExampleCo"
name = "Ex 1"
date = 2026-11-20
url = "https://e"
claims = ["a", "b", "c", "d"]
''')
    launch = load_launches(load_config())["ex-1"]
    assert launch.date == date(2026, 11, 20)
    assert launch.keywords == ["Ex 1"]  # defaults to the name
    assert launch.window(7)[-1] == date(2026, 11, 26)


@pytest.mark.parametrize("claims", [["a", "b"], ["a", "b", "c", "d", "e", "f"]])
def test_approved_launch_needs_3_to_5_claims(project, claims):
    (project / "launches" / "approved.toml").write_text(
        f'[[launch]]\nid = "x"\ncompany = "C"\nname = "X"\ndate = 2026-11-20\nclaims = {json.dumps(claims)}\n')
    with pytest.raises(ValueError, match="3-5 claims"):
        load_launches(load_config())
