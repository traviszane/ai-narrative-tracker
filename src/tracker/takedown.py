"""Take an automatic briefing or spike note down: move it to briefings/unpublished/ and mark it in
data/briefings/log.json. The site skips that folder. Run by .github/workflows/takedown.yml.

  python -m tracker.takedown 2026-12-11.md
"""

from __future__ import annotations

import re
import sys

from .autobrief import BRIEFING_NAME, read_log, write_log
from .config import Config, load_config


def takedown(config: Config, name: str) -> str:
    name = name.strip()
    if not BRIEFING_NAME.match(name):
        raise ValueError(f"not a briefing file name: {name!r}")
    src = config.root / "briefings" / name
    if not src.is_file():
        raise FileNotFoundError(f"briefings/{name} isn't published")
    dest = config.root / "briefings" / "unpublished" / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dest)
    data = config.path("data")
    logd = read_log(data)
    for entry in logd["weeks"] + logd["notes"]:
        if entry.get("file") == name:
            entry["status"] = "taken_down"
    write_log(data, logd)
    return f"briefings/unpublished/{name}"


def from_issue(body: str) -> str | None:
    m = re.search(r"<!-- takedown-path: (\S+) -->", body or "")
    return m.group(1) if m else None


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    print(takedown(load_config(), argv[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
