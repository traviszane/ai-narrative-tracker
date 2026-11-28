"""The single entry point for every AI call in this project: ask().

    ask("classify_bubble", {"posts": [...]}, "classify_bubble")  -> dict validated against the schema
    ask("hello", {"name": "world"})                               -> str

Every provider call (including retries) counts toward the run's limit: [ai].max_requests_per_run,
or a lower limit set with set_limit() (the pipeline sets what is left of the daily cap). When the
limit is reached, ask() raises RequestCapReached instead of calling the provider.

Run from the command line:  python -m tracker.ai <prompt_name> '<json inputs>' [schema_name]
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import jsonschema

from .config import Config, load_config
from .providers import QuotaExhaustedError, RateLimitError, get_provider

_PLACEHOLDER = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")
_sleep = time.sleep  # replaced in tests
_clock = time.monotonic  # replaced in tests


class RequestCapReached(Exception):
    """The run has used [ai].max_requests_per_run model requests."""


class _Counter:
    def __init__(self) -> None:
        self.used = 0
        self.last_call: float | None = None
        self.limit: int | None = None  # set_limit(); None = use [ai].max_requests_per_run


_counter = _Counter()


def requests_used() -> int:
    """Model requests made since the last reset_requests()."""
    return _counter.used


def reset_requests() -> None:
    """Start a new run's request count (the daily pipeline calls this once per run)."""
    _counter.used = 0
    _counter.last_call = None
    _counter.limit = None


def set_limit(limit: int | None) -> None:
    """Most requests this run may make (0 = none at all; None = [ai].max_requests_per_run)."""
    _counter.limit = limit


def remaining(config: Config) -> int | None:
    """Requests left in this run, or None if unlimited."""
    cap = _cap(config)
    return None if cap is None else max(cap - _counter.used, 0)


def _cap(config: Config) -> int | None:
    if _counter.limit is not None:
        return _counter.limit
    return config.max_requests or None


def ask(prompt_name: str, inputs: dict, schema_name: str | None = None) -> dict | str:
    config = load_config()
    prompt = _fill(_read(config.path("prompts") / f"{prompt_name}.md"), inputs)
    schema = (
        json.loads(_read(config.path("schemas") / f"{schema_name}.json")) if schema_name else None
    )
    adapter = get_provider(config.provider)
    text = _with_retries(
        lambda: adapter(prompt, config=config, prompt_name=prompt_name, schema=schema), config
    )
    if schema is None:
        return text
    data = json.loads(_strip_fences(text))
    jsonschema.validate(data, schema)
    return data


def _read(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(path)
    return path.read_text()


def _fill(template: str, inputs: dict) -> str:
    """Replace {name} with inputs[name]. Unknown placeholders are an error; JSON braces are left alone."""
    missing = sorted({m for m in _PLACEHOLDER.findall(template) if m not in inputs})
    if missing:
        raise KeyError(f"Missing inputs for placeholders: {missing}")

    def value(match: re.Match) -> str:
        v = inputs[match.group(1)]
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)

    return _PLACEHOLDER.sub(value, template)


def _counted_call(call, config: Config) -> str:
    cap = _cap(config)
    if cap is not None and _counter.used >= cap:
        raise RequestCapReached(f"Request limit reached ({cap} for this run: per-run or daily cap)")
    gap = config.min_request_gap
    if gap and _counter.last_call is not None:
        wait = gap - (_clock() - _counter.last_call)
        if wait > 0:
            _sleep(wait)
    _counter.used += 1
    _counter.last_call = _clock()
    return call()


def _with_retries(call, config: Config) -> str:
    retry = config.retry
    attempt = 0
    while True:
        try:
            return _counted_call(call, config)
        except QuotaExhaustedError:
            raise  # daily quota: retrying today cannot help
        except RateLimitError:
            if attempt >= retry["max_retries"]:
                raise
            _sleep(min(retry["base_delay"] * 2**attempt, retry["max_delay"]))
            attempt += 1


def _strip_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("usage: python -m tracker.ai <prompt_name> '<json inputs>' [schema_name]")
    result = ask(sys.argv[1], json.loads(sys.argv[2]), sys.argv[3] if len(sys.argv) > 3 else None)
    print(json.dumps(result, indent=2) if isinstance(result, dict) else result)
