"""python -m tracker.checks ratings names repeat tricks alarms    (or --due: the ones that need a new run)"""

from __future__ import annotations

import argparse
import importlib
import json
import logging
from datetime import date

from .. import ai, relabel, usage
from ..config import Config, load_config
from ..http import HttpClient, SourceError
from ..providers import QuotaExhaustedError
from . import TooFew, results, save

CHECKS = {"ratings": 15, "names": 24, "repeat": 9, "tricks": 20, "alarms": 0}     # requests one run takes
ON_OUR_LABELS = ("repeat", "alarms")      # these start from the site's own labels, so a new definition ends their result.
                                          # The others label with the mood prompt, so only a new mood definition ends theirs
EVERY = 28                                # days between two runs of the same check


def due(config: Config, today: date | None = None) -> list[str]:
    """Checks to run again: the model behind the labels can change without notice, so a result is good
    for about a month. Nothing while posts are being relabeled, which has first call on the requests."""
    if config.provider in usage.OFFLINE_PROVIDERS or relabel.waiting(config):
        return []
    data = config.path("data")
    today, last = today or usage.utc_today(), results(data)
    swapped = {m: relabel.record(data, m).get("swapped_on", "") for m in ("mood", "bubble", "slop")}
    out = []
    for name in CHECKS:
        ran = last.get(name, {}).get("ran_on", "2000-01-01")
        if (today - date.fromisoformat(ran)).days >= EVERY or ran < (max(swapped.values()) if name in ON_OUR_LABELS else swapped["mood"]):
            out.append(name)
    return out


def run(names: list[str], config: Config, client: HttpClient | None = None) -> list[str]:
    """Run the checks the day's request budget still allows. Returns the ones that finished. One that
    can't get its posts leaves its last result in place and is due again the next night."""
    client = client or HttpClient(config)
    done = []
    for name in names:
        ai.reset_requests()
        limit = usage.run_limit(config)
        if limit is not None and limit < CHECKS[name] * 1.3:      # room for retries
            print(f"{name}: skipped, only {limit} requests left today")
            continue
        ai.set_limit(limit)
        try:
            result = importlib.import_module(f"tracker.checks.{name}").run(config, client)
        except (TooFew, SourceError, ai.RequestCapReached, QuotaExhaustedError) as exc:
            print(f"{name}: no new result, {exc}")
            continue
        finally:
            if ai.requests_used():
                usage.record(config, f"check-{name}", ai.requests_used())
        print(save(config, name, result))
        done.append(name)
    return done


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stress tests for the tracker's own numbers")
    parser.add_argument("checks", nargs="*", choices=[*CHECKS, []], help="which checks to run")
    parser.add_argument("--due", action="store_true", help="run the ones whose last result is a month old")
    args = parser.parse_args(argv)
    if bool(args.checks) == args.due:
        parser.error("name one or more checks, or use --due")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_config()
    names = due(config) if args.due else args.checks
    for name in run(names, config):
        print(json.dumps(results(config.path("data"))[name], indent=1)[:3000])
    if not names:
        print("no check is due")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
