"""Module settings files are complete and agree with their prompts and schemas."""

import json
from datetime import date

import pytest

from tracker.config import load_config
from tracker.modules import load_modules

from conftest import REPO


def test_three_modules_load(project):
    modules = load_modules(load_config())
    assert set(modules) == {"bubble", "slop", "mood"}
    assert modules["bubble"].labels == {
        "stance": ["skeptic", "booster", "analysis", "joke", "other"],
        "subject": ["valuations", "capex", "jobs", "capabilities", "other"],
    }
    assert modules["slop"].labels["where"] == [
        "search", "feeds", "marketing", "books_and_art", "code", "customer_support", "other"]


@pytest.mark.parametrize("module_id", ["bubble", "slop", "mood"])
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





