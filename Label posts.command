#!/bin/zsh
# Double-click to open the private labeling page. Close this window when you're done.
cd "${0:A:h}" && exec .venv/bin/python -m tracker.human_check
