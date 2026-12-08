"""GitHub issues for automatic publishes: tell the owner, never ask.

Run (in the daily workflow, after the briefing is committed and pushed):
  python -m tracker.notify send NOTIFY_FILE   # one issue per published item
  python -m tracker.notify close-old          # close auto-briefing issues older than issue_days_open

Each issue holds the published text and its link, a LinkedIn draft for the owner to post himself if
he wants to (nothing here ever posts to social media), and a one-click takedown: adding the
`takedown` label runs .github/workflows/takedown.yml, which moves the file to briefings/unpublished/
and rebuilds the site. Needs GITHUB_TOKEN and GITHUB_REPOSITORY (set in Actions).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from .autobrief import settings
from .config import load_config

API = "https://api.github.com"
LABEL = "auto-briefing"
TAKEDOWN_LABEL = "takedown"
MARK = "<!-- takedown-path: {} -->"

Transport = Callable[[str, str, dict | None], object]


def github_transport(token: str) -> Transport:
    def call(method: str, url: str, body: dict | None):
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                                              "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "eyes-on-ai-notify"})
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    return call


def _strip_meta(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.startswith("<!-- eyesonai:")).replace("\n\n\n", "\n\n").strip()


def issue(item: dict, repo: str) -> dict:
    kind = "Spike note" if item.get("kind") == "spike" else "Weekly briefing"
    title_line = item["text"].splitlines()[0].lstrip("# ").strip()
    draft = "Gemini's draft (passed the number and style checks)" if item.get("draft") == "ai" else \
        "the plain template (Gemini's draft failed a check or wasn't available)"
    problems = "".join(f"\n- {p}" for p in item.get("problems") or [])
    body = f"""**{kind} published automatically:** {item['url']}

Written from {draft}.{(' Problems found in the AI draft:' + problems) if problems else ''}

### Published text

{_strip_meta(item['text'])}

### LinkedIn draft (post it yourself if you want to; nothing posts automatically)

{item.get('linkedin', '').strip()}

**First comment:** {item.get('first_comment') or item['url']}

{('<details><summary>The AI draft that failed the check (not published)</summary>' + chr(10) + chr(10) + item['rejected'] + chr(10) + chr(10) + '</details>' + chr(10) + chr(10)) if item.get('rejected') and item.get('draft') != 'ai' else ''}### Take it down

One click: add the **`{TAKEDOWN_LABEL}`** label to this issue. The `takedown` workflow moves
`briefings/{item['file']}` to `briefings/unpublished/` and rebuilds the site. (Or: Actions →
takedown → Run workflow, with `{item['file']}`.)

This issue closes itself after 7 days. Nothing needs doing.

{MARK.format(item['file'])}
"""
    return {"title": f"{kind}: {title_line}", "body": body, "labels": [LABEL],
            "assignees": [repo.split("/")[0]]}


def send(items: list[dict], repo: str, call: Transport) -> list[object]:
    return [call("POST", f"{API}/repos/{repo}/issues", issue(it, repo)) for it in items]


def close_old(repo: str, call: Transport, days: int, now: datetime | None = None) -> list[int]:
    now = now or datetime.now(timezone.utc)
    closed = []
    for it in call("GET", f"{API}/repos/{repo}/issues?state=open&labels={LABEL}&per_page=100", None) or []:
        made = datetime.fromisoformat(it["created_at"].replace("Z", "+00:00"))
        if now - made >= timedelta(days=days):
            call("PATCH", f"{API}/repos/{repo}/issues/{it['number']}", {"state": "closed", "state_reason": "completed"})
            closed.append(it["number"])
    return closed


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    repo, token = os.environ.get("GITHUB_REPOSITORY"), os.environ.get("GITHUB_TOKEN")
    if not repo or not token:
        print("notify: GITHUB_REPOSITORY and GITHUB_TOKEN are needed; nothing sent")
        return 0
    call = github_transport(token)
    if argv[:1] == ["send"]:
        path = Path(argv[1])
        items = json.loads(path.read_text()) if path.is_file() else []
        send(items, repo, call)
        print(f"notify: {len(items)} issue(s) opened")
    elif argv[:1] == ["close-old"]:
        closed = close_old(repo, call, int(settings(load_config())["issue_days_open"]))
        print(f"notify: closed {closed}")
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
