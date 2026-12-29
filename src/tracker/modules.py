"""Modules are settings files in modules/*.toml. A new tracker = a new settings file plus its
prompt (prompts/<prompt>.md), schema (schemas/<schema>.json) and canned fake response.
"""

from __future__ import annotations

import dataclasses
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Config

_ID = re.compile(r"^[a-z0-9][a-z0-9-]*$")
CONTEXT_SUFFIX = " AI"  # context keywords are searched as "<word> AI"


@dataclass(frozen=True)
class Module:
    id: str
    name: str
    kind: str  # "topic" or "mood"
    prompt: str
    schema: str
    sources: list[str]
    keywords: list[str]
    context_keywords: list[str]
    context_terms: list[str]
    labels: dict[str, list[str]]
    gdelt_keywords: list[str] = field(default_factory=list)
    optional_labels: dict[str, list[str]] = field(default_factory=dict)
    label_defaults: dict[str, str] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)

    @property
    def all_labels(self) -> dict[str, list[str]]:
        """Required labels, then optional ones (counted the same way in the outputs)."""
        return {**self.labels, **self.optional_labels}

    @property
    def queries(self) -> list[str]:
        """Search strings sent to the sources."""
        return [*self.keywords, *(f"{term}{CONTEXT_SUFFIX}" for term in self.context_keywords)]

    def queries_by_source(self) -> dict[str, list[str]]:
        """GDELT gets its AI-specific phrase list; the other sources get `queries`."""
        return {name: (self.gdelt_keywords if name == "gdelt" else self.queries) for name in self.sources}

    def matches(self, text: str) -> bool:
        return matches(text, self.keywords, self.context_keywords, self.context_terms)

    def first_match(self, text: str) -> int | None:
        return first_match(text, [*self.keywords, *self.context_keywords])


def _pattern(term: str) -> re.Pattern:
    # Whole-word, case-insensitive; works for terms that start or end with punctuation.
    return re.compile(r"(?<![\w])" + re.escape(term) + r"(?![\w])", re.IGNORECASE)


def matches(text: str, keywords: list[str], context_keywords: list[str], context_terms: list[str]) -> bool:
    if any(_pattern(k).search(text) for k in keywords):
        return True
    if context_keywords and any(_pattern(k).search(text) for k in context_keywords):
        return any(_pattern(t).search(text) for t in context_terms)
    return False


def first_match(text: str, terms: list[str]) -> int | None:
    """Character offset of the earliest keyword hit, or None."""
    hits = [m.start() for t in terms if (m := _pattern(t).search(text))]
    return min(hits) if hits else None


AI_PHRASE = re.compile(r"(?<![\w])(AI|LLMs?|artificial (general )?intelligence)(?![\w])", re.IGNORECASE)


def load_module(path: Path) -> Module:
    with path.open("rb") as f:
        raw = tomllib.load(f)
    labels = {k: list(v) for k, v in raw.get("labels", {}).items()}
    if not labels:
        raise ValueError(f"{path.name}: [labels] is empty")
    if "off_topic" in labels:
        raise ValueError(f"{path.name}: 'off_topic' is built in; don't list it under [labels]")
    optional = {k: list(v) for k, v in raw.get("optional_labels", {}).items()}
    defaults = dict(raw.get("label_defaults", {}))
    for name, values in optional.items():
        if defaults.get(name) not in values:
            raise ValueError(f"{path.name}: optional label {name!r} needs a default from {values}")
    gdelt = list(raw.get("gdelt_keywords", []))
    generic = [k for k in gdelt if not AI_PHRASE.search(k)]
    if generic:
        raise ValueError(f"{path.name}: gdelt_keywords must be AI-specific phrases: {generic}")
    return Module(
        id=raw["id"],
        name=raw.get("name", raw["id"]),
        kind=raw.get("kind", "topic"),
        prompt=raw["prompt"],
        schema=raw["schema"],
        sources=list(raw.get("sources", [])),
        keywords=list(raw.get("keywords", [])),
        context_keywords=list(raw.get("context_keywords", [])),
        context_terms=list(raw.get("context_terms", [])),
        labels=labels,
        gdelt_keywords=gdelt,
        optional_labels=optional,
        label_defaults=defaults,
        settings=raw,
    )


def load_modules(config: Config) -> dict[str, Module]:
    folder = config.path("modules")
    modules = {}
    for path in sorted(folder.glob("*.toml")):
        module = load_module(path)
        if module.id in modules:
            raise ValueError(f"Duplicate module id {module.id!r}")
        # A new prompt takes over only once every past day has been labeled with it (relabel.py).
        switched = config.path("data") / "relabel" / f"{module.id}.json"
        upcoming = module.settings.get("next_prompt")
        if upcoming and switched.is_file() and json.loads(switched.read_text()).get("prompt") == upcoming:
            module = dataclasses.replace(module, prompt=upcoming)
        modules[module.id] = module
    return modules
