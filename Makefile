PYTHON ?= python3
VENV   := .venv
PY     := $(VENV)/bin/python

.PHONY: setup test daily backfill mcp eval clean

setup: ## Create .venv, install the project and dev tools, enable the pre-commit test hook
	@$(PYTHON) -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else "Python 3.11+ required")'
	$(PYTHON) -m venv $(VENV)
	$(PY) -m pip install --quiet --upgrade pip
	$(PY) -m pip install --quiet -e ".[dev]"
	@if [ -d .git ]; then git config core.hooksPath .githooks && echo "Pre-commit hook enabled (runs make test)."; fi
	@[ -f .env ] || echo "Tip: cp .env.example .env and add GEMINI_API_KEY and the Bluesky app password."

test: ## Run all tests (offline)
	$(PY) -m pytest

daily: ## Run the daily pipeline for yesterday (provider from config.toml or TRACKER_PROVIDER)
	$(PY) -m tracker.daily

backfill: ## One-time: collect and classify the last 7 full days
	$(PY) -m tracker.daily --backfill 7

mcp: ## Start the MCP server on stdio
	$(PY) -m tracker.mcp_server

eval: ## Score outputs against evals/examples.jsonl
	$(PY) evals/run_eval.py

clean:
	rm -rf $(VENV) .pytest_cache src/*.egg-info
