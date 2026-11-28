"""Score ask() outputs against labeled examples.

Each line of examples.jsonl:
  {"prompt": "...", "schema": "..." | null, "inputs": {...}, "expected": {"field": value, ...}}
An example passes when every expected field equals the output's field
(for string outputs, use {"expected": {"text": "..."}}).

Run: make eval   or   python evals/run_eval.py [examples.jsonl] [--min-score 0.8]
With the fake provider the score only checks plumbing; use TRACKER_PROVIDER=gemini for a real eval.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from tracker import ai, usage
from tracker.ai import ask
from tracker.config import load_config


def score_one(output: dict | str, expected: dict) -> bool:
    """Every expected field must match. For "labels" lists, each expected row is compared on the
    fields it lists, so adding a new label (e.g. sentiment) doesn't break older examples."""
    if isinstance(output, str):
        output = {"text": output}
    for key, want in expected.items():
        got = output.get(key)
        if key == "labels" and isinstance(want, list) and isinstance(got, list):
            if len(got) != len(want) or any(
                    any(g.get(f) != v for f, v in w.items()) for g, w in zip(got, want)):
                return False
        elif got != want:
            return False
    return True


def run(path: Path) -> dict:
    results = []
    for n, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        ex = json.loads(line)
        try:
            output = ask(ex["prompt"], ex.get("inputs", {}), ex.get("schema"))
            passed = score_one(output, ex["expected"])
        except Exception as exc:  # a failed call or invalid JSON counts as a miss
            output, passed = f"ERROR: {exc}", False
        results.append({"line": n, "passed": passed, "expected": ex["expected"], "output": output})
    passed = sum(r["passed"] for r in results)
    return {"passed": passed, "total": len(results), "score": passed / len(results) if results else 0.0, "results": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("examples", nargs="?", type=Path)
    parser.add_argument("--min-score", type=float, default=0.0)
    args = parser.parse_args(argv)
    config = load_config()
    path = args.examples or config.path("evals")
    limit = usage.run_limit(config)
    ai.reset_requests()
    ai.set_limit(limit)
    report = run(path)
    if config.provider not in usage.OFFLINE_PROVIDERS and ai.requests_used():
        usage.record(config, "eval", ai.requests_used(), {"score": report["score"]})
    for r in report["results"]:
        mark = "PASS" if r["passed"] else "FAIL"
        print(f"{mark} line {r['line']}: expected {r['expected']}")
    print(f"\nScore: {report['passed']}/{report['total']} = {report['score']:.0%}")
    return 0 if report["score"] >= args.min_score else 1


if __name__ == "__main__":
    sys.exit(main())
