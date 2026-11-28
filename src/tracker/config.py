"""Load config.toml and .env. Standard library only."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parents[2]


def find_config_file() -> Path:
    """TRACKER_CONFIG env var, else config.toml in cwd or a parent, else the repo root."""
    if env := os.environ.get("TRACKER_CONFIG"):
        return Path(env).resolve()
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        candidate = folder / "config.toml"
        if candidate.is_file():
            return candidate
    return PACKAGE_ROOT / "config.toml"


@dataclass(frozen=True)
class Config:
    root: Path
    raw: dict[str, Any]

    @property
    def ai(self) -> dict[str, Any]:
        return self.raw.get("ai", {})

    @property
    def provider(self) -> str:
        return os.environ.get("TRACKER_PROVIDER") or self.ai.get("provider", "fake")

    @property
    def model(self) -> str:
        return self.ai["model"]

    @property
    def temperature(self) -> float:
        return float(self.ai.get("temperature", 0.0))

    @property
    def batch_size(self) -> int:
        return max(int(self.ai.get("batch_size", 50)), 1)

    @property
    def max_requests(self) -> int:
        """Most model requests allowed in one run (0 = no cap)."""
        return int(self.ai.get("max_requests_per_run", 0))

    @property
    def max_requests_per_day(self) -> int:
        """Most model requests the whole tracker may make in one UTC day (0 = no cap)."""
        return int(self.ai.get("max_requests_per_day", 0))

    @property
    def min_labeled(self) -> int:
        """Fewest labeled items a topic needs before its shares are shown."""
        return int(self.section("reports").get("min_labeled_items", 20))

    @property
    def min_request_gap(self) -> float:
        return float(self.ai.get("min_seconds_between_requests", 0.0))

    @property
    def max_chars(self) -> int:
        return int(self.ai.get("max_chars_per_item", 600))

    @property
    def retry(self) -> dict[str, float]:
        return {"max_retries": 5, "base_delay": 2.0, "max_delay": 60.0, **self.ai.get("retry", {})}

    def section(self, *keys: str) -> dict[str, Any]:
        """Nested table, e.g. section("sources", "hn"); {} if missing."""
        node: Any = self.raw
        for key in keys:
            node = node.get(key, {}) if isinstance(node, dict) else {}
        return node if isinstance(node, dict) else {}

    def path(self, key: str) -> Path:
        """Resolve a [paths] entry relative to the config file's folder."""
        return (self.root / self.raw["paths"][key]).resolve()


def load_env(path: Path) -> None:
    """Minimal .env reader: KEY=VALUE lines. Real environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def load_config(path: Path | str | None = None) -> Config:
    file = Path(path).resolve() if path else find_config_file()
    with file.open("rb") as f:
        raw = tomllib.load(f)
    load_env(file.parent / ".env")
    return Config(root=file.parent, raw=raw)
