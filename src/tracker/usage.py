"""Daily Gemini budget across the whole tracker.

Every run that calls a real model writes a log to data/runs/ (the daily pipeline writes
`<date>-<HHMMSS>.json`, evals write `<date>-<HHMMSS>-eval.json`) with `gemini_requests`,
`provider` and `generated_at`. Today's usage is the sum over logs generated on today's UTC date,
so the cap holds across local runs, CI runs and evals. The logs are committed, so CI sees them.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

from .config import Config

OFFLINE_PROVIDERS = {"fake"}


def utc_today() -> date:
    return datetime.now(timezone.utc).date()


def used_on(config: Config, day: date) -> int:
    """Model requests logged on `day` (UTC) by real providers."""
    folder = config.path("data") / "runs"
    total = 0
    for path in folder.glob("*.json") if folder.is_dir() else []:
        try:
            log = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if log.get("provider") in OFFLINE_PROVIDERS:
            continue
        stamp = log.get("generated_at") or ""
        if stamp[:10] == day.isoformat():
            total += int(log.get("gemini_requests") or 0)
    return total


def run_limit(config: Config, day: date | None = None) -> int | None:
    """Requests this run may make: the lower of the per-run cap and what is left of the daily
    cap. None = no limit (both caps off, or an offline provider)."""
    if config.provider in OFFLINE_PROVIDERS:
        return config.max_requests or None
    limits = []
    if config.max_requests:
        limits.append(config.max_requests)
    if config.max_requests_per_day:
        limits.append(max(config.max_requests_per_day - used_on(config, day or utc_today()), 0))
    return min(limits) if limits else None


def record(config: Config, kind: str, requests: int, extra: dict | None = None) -> Path:
    """Write a usage log for something other than the daily pipeline (e.g. an eval)."""
    now = datetime.now(timezone.utc)
    path = config.path("data") / "runs" / f"{now.date().isoformat()}-{now.strftime('%H%M%S')}-{kind}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"kind": kind, "provider": config.provider, "gemini_requests": requests,
               "generated_at": now.isoformat(timespec="seconds"), **(extra or {})}
    path.write_text(json.dumps(payload, indent=2) + "\n")
    return path
