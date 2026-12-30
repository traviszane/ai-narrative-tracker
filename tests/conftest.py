"""Every test runs against a temporary config: real prompts/schemas/modules, temp data folder,
fake provider, and no network (HTTP is served from tests/fixtures/)."""

from __future__ import annotations

import json
import re
import urllib.error
from pathlib import Path

import pytest

from tracker.config import load_config
from tracker.http import HttpClient
from tracker.providers import PROVIDERS

REPO = Path(__file__).resolve().parents[1]
FIXTURES = REPO / "tests" / "fixtures"


def write_config(folder: Path, provider: str = "fake", *, max_requests: int = 0,
                 batch_size: int = 2, **retry: float) -> Path:
    retry_lines = "\n".join(f"{k} = {v}" for k, v in retry.items())
    config = folder / "config.toml"
    config.write_text(
        f"""
[ai]
provider = "{provider}"
model = "test-model"
temperature = 0.0
batch_size = {batch_size}
max_requests_per_run = {max_requests}
min_seconds_between_requests = 0
max_chars_per_item = 600

[ai.retry]
{retry_lines}

[http]
user_agent = "tracker-tests"
max_retries = 1
retry_delay = 0

[sources.hn]
max_pages = 2
[sources.bluesky]
max_pages = 2
[sources.gdelt]
min_interval = 0

[spikes]
baseline_days = 14
min_baseline_days = 5
min_count = 10
ratio = 2.0
z = 3.0
top_links = 3

[paths]
prompts = "{REPO / 'prompts'}"
schemas = "{REPO / 'schemas'}"
fake_responses = "{REPO / 'prompts' / 'fake'}"
modules = "{REPO / 'modules'}"
launch_sources = "{REPO / 'launches' / 'sources.toml'}"
data = "data"
raw = "data/raw"
evals = "{REPO / 'evals' / 'examples.jsonl'}"
"""
    )
    return config


@pytest.fixture
def project(tmp_path, monkeypatch):
    for var in ("TRACKER_PROVIDER", "GEMINI_API_KEY", "BLUESKY_HANDLE", "BLUESKY_APP_PASSWORD"):
        monkeypatch.delenv(var, raising=False)
    config = write_config(tmp_path)
    monkeypatch.setenv("TRACKER_CONFIG", str(config))
    (tmp_path / "data").mkdir()
    return tmp_path


def fixture_text(name: str) -> str:
    return (FIXTURES / name).read_text()


class RecordedClient(HttpClient):
    """HttpClient whose network calls are answered from `routes`: [(url substring, answer)].
    An answer is a fixture file name, a callable(url) -> str, or an int HTTP error code."""

    def __init__(self, routes: list[tuple[str, object]]):
        super().__init__(load_config(), sleep=lambda s: None)
        self.routes = routes
        self.calls: list[str] = []

    def fetch(self, url, *, data, headers):
        self.calls.append(url)
        for needle, answer in self.routes:
            if needle in url:
                if isinstance(answer, int):
                    raise urllib.error.HTTPError(url, answer, "error", {}, None)
                if callable(answer):
                    return answer(url)
                return fixture_text(answer)
        raise urllib.error.URLError(f"no recorded response for {url}")


@pytest.fixture
def echo_provider(monkeypatch):
    """A provider that labels every post it is sent with the first allowed value of each field,
    or with `rules` [(substring, {field: value})] when a post's text matches."""
    state = {"rules": [], "calls": 0}

    def complete(prompt, *, config, prompt_name, schema):
        state["calls"] += 1
        posts = json.loads(re.search(r"<posts>\n(.*)\n</posts>", prompt, re.S).group(1))
        item_props = schema["properties"]["labels"]["items"]["properties"]
        fields = {k: v["enum"] for k, v in item_props.items() if "enum" in v}
        rows = []
        for post in posts:
            row = {"i": post["i"], "off_topic": False, **{f: values[0] for f, values in fields.items()}}
            for needle, labels in state["rules"]:
                if needle in post["text"]:
                    row.update({k: v for k, v in labels.items() if k in fields or k == "off_topic"})
            rows.append(row)
        return json.dumps({"labels": rows})

    monkeypatch.setitem(PROVIDERS, "echo", complete)
    monkeypatch.setenv("TRACKER_PROVIDER", "echo")
    return state


def echo_provider_prompt(monkeypatch, sent: list):
    """Like echo_provider, and every post it is sent lands in `sent` as the labeler reads it."""
    echo = PROVIDERS["echo"]

    def complete(prompt, **kw):
        sent.extend(json.loads(re.search(r"<posts>\n(.*)\n</posts>", prompt, re.S).group(1)))
        return echo(prompt, **kw)
    monkeypatch.setitem(PROVIDERS, "echo", complete)


@pytest.fixture(autouse=True)
def _fresh_request_counter():
    """Each test starts with a clean request count and no run limit."""
    from tracker import ai
    ai.reset_requests()
    yield
    ai.reset_requests()
