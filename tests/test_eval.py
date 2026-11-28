import importlib.util
import json

from conftest import REPO

spec = importlib.util.spec_from_file_location("run_eval", REPO / "evals" / "run_eval.py")
run_eval = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run_eval)


def test_score_one():
    assert run_eval.score_one({"sentiment": "neutral", "x": 1}, {"sentiment": "neutral"})
    assert not run_eval.score_one({"sentiment": "positive"}, {"sentiment": "neutral"})
    assert run_eval.score_one({"labels": [{"i": 0, "where": "code"}]}, {"labels": [{"i": 0, "where": "code"}]})
    full = {"labels": [{"i": 0, "where": "code", "sentiment": "negative", "framing": "everyday"}]}
    assert run_eval.score_one(full, {"labels": [{"i": 0, "where": "code"}]})  # extra fields ok
    assert not run_eval.score_one(full, {"labels": [{"i": 0, "sentiment": "positive"}]})
    assert not run_eval.score_one(full, {"labels": []})  # row count must match
    assert run_eval.score_one("hi", {"text": "hi"})


def test_eval_runner_scores_examples(project, tmp_path):
    examples = tmp_path / "ex.jsonl"
    fake = json.loads((REPO / "prompts" / "fake" / "classify_bubble.json").read_text())
    rows = [
        {"prompt": "classify_bubble", "schema": "classify_bubble", "inputs": {"posts": "[]"}, "expected": fake},
        {"prompt": "classify_bubble", "schema": "classify_bubble", "inputs": {"posts": "[]"},
         "expected": {"labels": [{"i": 0, "stance": "joke", "subject": "other"}]}},
        {"prompt": "missing_prompt", "inputs": {}, "expected": {"text": "x"}},
    ]
    examples.write_text("\n".join(json.dumps(r) for r in rows))
    report = run_eval.run(examples)
    assert (report["passed"], report["total"]) == (1, 3)
    assert run_eval.main([str(examples), "--min-score", "0.5"]) == 1
    assert run_eval.main([str(examples)]) == 0


def test_repo_examples_cover_every_module():
    rows = [json.loads(line) for line in (REPO / "evals" / "examples.jsonl").read_text().splitlines()]
    assert {r["prompt"] for r in rows} == {"classify_bubble", "classify_slop", "classify_launch", "classify_mood"}
