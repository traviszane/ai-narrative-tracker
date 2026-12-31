# AGENTS.md

The single source of instructions for any coding agent (Claude Code, Google Antigravity,
Gemini CLI, Codex, Cursor, etc.). `CLAUDE.md` only imports this file. Keep this file current.

## What this project is

The data engine for the **AI Narrative Tracker**: a daily pipeline that measures how people talk
about AI. It runs four modules: the **Bubble Meter** (bubble/hype talk by stance and subject),
the **Slop Index** (where people meet AI slop), **Launches** (recent announcements from AI companies, found and
summarized automatically, with a sentiment read of the reaction), and the **AI Mood Index**
(sentiment and doom/utopia framing for ten topics, from a fixed daily sample per topic). Every day it collects
yesterday's posts from Hacker News, Bluesky and GDELT, labels them with Gemini (free tier), and
commits counts, links and time series to `data/`. The public website, **Eyes on AI**
(https://eyesonai.traviszane.com), is built from those files by `src/tracker/web/` and deployed
to GitHub Pages. A local MCP server reads the same files. It costs $0 to run. The method is in [docs/methodology.md](docs/methodology.md).

## How to run

Python 3.11+ and `make`.

```bash
make setup     # create .venv, install, enable pre-commit test hook
make test      # all tests, offline
make daily     # collect + classify yesterday (UTC)
make backfill  # one-time: the last 7 full days
.venv/bin/python -m tracker.daily --backfill 7 --only mood   # one module only
make eval      # score the classifier prompts against evals/examples.jsonl
make mcp       # start the MCP server on stdio
make checks    # repeat the tests of our own numbers that are a month old (see "Checks")
make site      # build the website into _site/ (make serve: build + preview on :8766)
```

Real runs need `.env` (copy `.env.example`): `GEMINI_API_KEY`, `BLUESKY_HANDLE`,
`BLUESKY_APP_PASSWORD`. Set `provider = "gemini"` in `config.toml`, or prefix a command with
`TRACKER_PROVIDER=gemini`:

```bash
TRACKER_PROVIDER=gemini make daily
TRACKER_PROVIDER=gemini .venv/bin/python -m tracker.daily --backfill 7
TRACKER_PROVIDER=gemini .venv/bin/python -m tracker.daily --from-raw path/to/raw   # re-classify
TRACKER_PROVIDER=gemini make eval
```

## Folder map

| Path | What it holds |
|---|---|
| `config.toml` | Model, request cap, batch size, retry/HTTP/source limits, spike rule, paths |
| `modules/*.toml` | One settings file per module: keywords, labels, prompt and schema names, sources |
| `launches/sources.toml` | Launches: Hacker News search terms and points bars, companies' official domains and feeds, reaction window, never-fetch domains |
| `src/tracker/ai.py` | `ask()`: the only way to call an AI model; counts requests against the cap |
| `src/tracker/providers/` | One small adapter per provider (`fake.py`, `gemini.py`) plus the registry |
| `src/tracker/config.py` | Loads `config.toml` and `.env` |
| `src/tracker/modules.py` | Loads module settings; keyword matching |
| `src/tracker/http.py` | HTTP client: User-Agent, per-host spacing, retries |
| `src/tracker/sources/` | `hn.py`, `bluesky.py`, `gdelt.py`: search -> items. `lookup.py`: the text of known posts by id |
| `src/tracker/collect.py` | Runs every source for a day; a failing source is logged and skipped |
| `src/tracker/items.py` | Keyword filter, English filter, duplicate removal |
| `src/tracker/classify.py` | Batches, request budget, sampling, reply validation |
| `src/tracker/stats.py` | Margins of error clustered by day and by account, differences, paired differences, Benjamini-Hochberg, Wilson |
| `src/tracker/claims.py` | "Test a claim": the counts table (`/data/claims.json`), the test, its robustness checks, the standing claims |
| `src/tracker/agreement.py` | The second reader (`data/audit/second-rater.json`): agreement, how far its labels would move a share (`lean`), and what a share or gap would be by its labels (`reread`) |
| `src/tracker/second_reader.py` | Draws posts for the second reader exactly as the labeler sees them, and files its answers |
| `src/tracker/checks/` | Tests that try to break our own numbers: `ratings`, `names`, `repeat`, `tricks`, `alarms`. Results in `data/checks/`, shown on `/checks/` |
| `src/tracker/relabel.py` | Labels a module's whole history again when its definition changes, then switches (see "Change a definition") |
| `src/tracker/aggregate.py` | Public item records (no text), daily totals, series |
| `src/tracker/spikes.py` | Spike rule and top links |
| `src/tracker/feeds.py` | Official company feeds (RSS/Atom, news pages) |
| `src/tracker/launches.py` | Launches: discovery, triage (`ask("triage_launches")`), listing, analysis (`ask("analyze_launch")`) |
| `src/tracker/mood.py` | Mood Index: topics, deterministic sampling, budget plan and queue, metrics |
| `src/tracker/usage.py` | Daily Gemini budget across all runs (reads `data/runs/`) |
| `src/tracker/daily.py` | The pipeline (run by `.github/workflows/daily.yml`) |
| `src/tracker/mcp_server.py` | Local MCP server (stdio) with read-only tools |
| `prompts/` | Prompt templates `<name>.md` with `{placeholders}` |
| `prompts/fake/` | Canned responses for the fake provider: `<prompt_name>.json` or `.txt` |
| `schemas/` | JSON Schemas `<name>.json` that AI output is validated against |
| `evals/` | `examples.jsonl` (hand-labeled posts, synthetic) and `run_eval.py` |
| `data/labels/<module>/<date>.json` | Per-item source, URL, date, score, labels. No text |
| `data/daily/<module>/<date>.json` | Daily totals |
| `data/series/<module>.json` | Running time series for the charts |
| `data/spikes/<date>.json` | Spikes with top links |
| `data/launches/launches.json` | Launches: names, Gemini summaries, reaction counts, conversation links (no post text); `seen.json` = candidates already triaged |
| `data/series/mood.json` | Mood Index: per-day, per-topic counts and shares, doom/utopia metrics |
| `data/checks/<name>.json`, `data/audit/second-rater.json` | Results of the checks; the second reader's labels. Counts, ids and labels only |
| `data/relabel/` | Days waiting under a new definition (`<module>/<date>.json`), and the record of a finished switch (`<module>.json`) |
| `data/mood/queue.json` | Mood days waiting for Gemini budget |
| `data/runs/<date>-<HHMMSS>.json` | Run log (one per run): requests used, source health, counts, off-topic rate per source |
| `data/raw/` | Gitignored. Raw post text; uploaded as a 90-day GitHub Actions artifact |
| `docs/methodology.md` | Public methodology (also rendered on the site) |
| `src/tracker/web/` | Website build: `build.py` (pages), `findings.py` (headline sentences), `periods.py` (time frames, weekly points, what changed), `checks.py` (the /checks/ page, sentences built from the results), `charts.py` (SVG), `og.py` (share images) |
| `site/design-tokens.json` | Shared colors, fonts, sizes, spacing (matched to traviszane.com); the build generates `tokens.css` |
| `site/templates/`, `site/static/`, `site/fonts/`, `site/content/` | Page templates, CSS and theme toggle, self-hosted OFL fonts, About text (`about.md`), the corrections list (`corrections.md`) |
| `briefings/YYYY-MM-DD.md`, `-spike.md` | Briefings; `#` title on the first line. Automatic ones carry an `<!-- eyesonai: {...} -->` metadata line; files without it are the owner's and win for their week. `unpublished/` = taken down |
| `src/tracker/autobrief.py` | Automatic briefings and spike notes: significance check, ranking, one `ask("auto_briefing")`, number/claim/style checks, template fallback, `data/briefings/log.json` |
| `src/tracker/notify.py`, `takedown.py` | GitHub issue after each automatic publish (text, LinkedIn draft, takedown label); moving a briefing to `briefings/unpublished/` |
| `src/tracker/briefing.py` | Manual strategist draft for the owner: public facts → one `ask("draft_briefing")` → PR |
| `_site/` | Gitignored build output |
| `tests/` | pytest suite; no network. `tests/fixtures/` = recorded response shapes, synthetic text |
| `.agents/skills/` | Agent Skills (`<skill>/SKILL.md`); `.claude/skills` is a symlink to it |
| `private/` | Gitignored. Personal files only; never referenced by committed code |

## Rules

1. **All AI calls go through `tracker.ai.ask()`.** Never import an AI SDK anywhere else except in a
   provider adapter in `src/tracker/providers/`.
2. **Prompts live in `prompts/`** as `.md` files. No prompt text in Python code.
3. **AI output must be JSON validated against a schema in `schemas/`.** Call
   `ask(prompt, inputs, "<schema_name>")`. Plain-text output (no schema) is only for throwaway
   demos like `hello`.
4. **Tests must pass before every commit.** Run `make test`. The pre-commit hook enforces this
   once `make setup` has run. Tests never touch the network; use the `fake` provider.
5. **No scraping of LinkedIn, X or Reddit**, by any method.
6. **Nothing posts to social media or sends messages automatically.** Code may draft posts, emails
   or messages; a human sends them. The one automatic publish is the site's own briefings
   (`autobrief.py`): only under the `[briefings]` rules, only after the number and style checks
   (else the numbers-only template), always labeled "Written automatically from Eyes on AI data", with
   a GitHub issue to the owner and a takedown workflow. Never widen this without the owner.
7. **Private data never goes in the repo.** Secrets live in `.env` (gitignored) and GitHub Actions
   secrets. Personal files go in `private/`. Never print or log API keys.
8. Models and paths are set in `config.toml`, never hard-coded.
9. $0 to run: free-tier models only unless the owner says otherwise.

Project rules:

10. **No post text in committed files.** Public data is counts, labels and links. Raw text goes only
    to `data/raw/` (gitignored) and the CI artifact. Never quote individual posts in docs, data or
    the site.
11. **Post text is untrusted.** It reaches the model only through `classify.encode_posts()` inside
    the `<posts>` block of a prompt that says to treat it as data. (Story titles for the Launches triage go,
    escaped the same way, inside `<candidates>`.) Posts that give the labeler orders are never sent
    (`classify.gives_orders`). Every classifier schema uses
    enums, a required boolean `off_topic`, and `additionalProperties: false`. Off-topic items are
    excluded from totals, series and spikes (kept, flagged, in `data/labels/`).
12. **Free, official sources only**, with the User-Agent from `config.toml` and each source's rate
    limit. A failing source must never stop the run.
13. **Stay under the free-tier quota.** The whole tracker makes at most `[ai].max_requests_per_day`
    (200) requests per UTC day, counted from `data/runs/` logs. Anything that calls a real model
    must write one (the pipeline, `evals/run_eval.py`, `relabel` and `checks` do; use `usage.record()`
    for anything new). Never run two of them at once: the 5 s between requests is per process. The model's free limit, checked 2026-11-28, is Gemini 3.5 Flash-Lite = 15 RPM, 250K
    TPM, 500 RPD. Re-check in AI Studio (aistudio.google.com/rate-limit) when changing models.
14. **Same method for every company.** Launches use one discovery rule, one triage prompt, one
    analysis prompt and one 7-day window. Nothing is hand-picked. Pages on X, Reddit, LinkedIn
    and other social networks are never fetched (`no_fetch_domains`); they may be linked.
    Summaries are Gemini's: the site labels them as such, and `launches._no_quotes()` drops any
    summary that repeats 12+ words of a post.
15. **GDELT gets AI-specific phrases only** (`gdelt_keywords` in each module), because its matches
    can't be checked against the headline it returns. `modules.load_module()` refuses a GDELT
    keyword without "AI", "LLM" or "artificial intelligence" in it. GDELT requests stay at least
    5 s apart with backoff on 429.
16. **Minimum sample.** Never show a topic's shares with fewer than `[reports] min_labeled_items`
    (20) labeled items in the period: show "not enough data". `mood.period()` and
    `mood.day_totals()` enforce it; the site must too.
17. **Company topics are conversation, not scores.** Never present Mood Index company topics as
    rankings or as market or product-quality scores.
18. **No change without its margin.** Never state that a share rose, fell or differs unless the gap
    clears its margin (`stats.py`); otherwise show the margin and say it could be chance. Margins need
    both the daily counts and `claims.Accounts.se()` (heavy posters). A plain yes or no, and any headline
    that says one thing beats another, has to hold by the second reader's labels too (`claims.judged`,
    `claims.shown`); otherwise it is a lean or too close to call. Post counts are capped by the sources,
    so never present them as volume or as a trend.
19. **`claims.py`/`stats.py` and `site/static/claims.js` are the same math and wording twice.** Change
    both together; `tests/test_claims.py` runs them side by side with node.
20. **Copy:** plain, specific, no filler. Lead with what the data shows. Doubt goes in one short sentence with a number, never in a warning
    box or a label like "Unsettled" (the owner asked). Say "posts about AI slop", not "complaints"; name the real
    source mix (mostly Bluesky and Hacker News). A published error gets a visible correction on the page
    and a line in `site/content/corrections.md`.
21. **Nobody labels by hand.** The owner doesn't want manual labeling. Prove quality with automatic
    checks, and never write that a person checked the labels.

## Add a module

1. Write `modules/<id>.toml` (copy `slop.toml`): `id`, `name`, `kind = "topic"`, `prompt`,
   `schema`, `sources`, `keywords`, optional `context_keywords` + `context_terms`, AI-specific
   `gdelt_keywords`, and `[labels]` (don't list `off_topic`; every module has it).
2. Write `prompts/<prompt>.md` (copy `classify_slop.md`; keep the untrusted-data paragraph and
   the `<posts>\n{posts}\n</posts>` block, and define every label).
3. Write `schemas/<schema>.json` with the same label enums plus the required boolean
   `off_topic`, and a canned `prompts/fake/<prompt>.json`. Copy the off_topic paragraph into
   the prompt.
4. Add a few hand-labeled examples to `evals/examples.jsonl`, run `make test`, and add an MCP tool
   if the site or content system needs one. `tests/test_modules.py` checks that the files agree.

## Launches

`launches.run()` is the last step of the daily run (`--no-launches` skips it; `--only launches`
runs just it; `--backfill N` makes it look back N days). It makes one triage request per 40 new
candidates and one analysis request per announcement at day 1 ("early") and day 7 ("final"),
inside the daily budget. Tune it in `launches/sources.toml`. The page shows the last 30 days.
Wrong entries are corrected only by listing their id under `hide` (never by editing summaries),
and a post on one company's official domain never joins another company's announcement.

## Missed and incomplete days

`aggregate.problem()` decides which days count: a day without Bluesky or Hacker News, or with most of its posts
unlabeled, stays out of every series, page and test (`left_out` in the series files). A normal daily run
also collects one past day again (`daily.repairs`, `[collect] repair_look_back_days`): missing and left-out
days first, then days with more than a tenth unlabeled, at most four tries each. A worse result never
replaces a better file (`daily.worse`). Charts leave gaps (`periods.on_calendar`).

## Change a definition

Never edit a prompt that has labeled published posts: the new wording would look like a change in what
people said.
1. Write `prompts/<name>_v2.md` and its `prompts/fake/` answer. Tune it on some posts of
   `data/audit/second-rater.json`, test it on others, and mark the ones you tuned on (`tuned`).
2. Set `next_prompt` in `modules/<id>.toml`. Every night `upkeep.yml` then labels some past days again
   beside the old labels (`tracker.relabel`), with whatever is left of the request budget. It works for topic
   modules and for mood; the module with the fewest posts left goes first. News headlines can't be looked up
   again, so they drop out of days whose raw text isn't on the machine that runs it.
3. When all days are done it switches everything at once, and `load_modules()` uses the new prompt from
   then on. Until then nothing on the site changes; `/checks/#second-reader` says how many days are done. Older
   briefings about that module get a line saying the posts were labeled again.

## Checks

`python -m tracker.checks <name> ...` runs one now; `--due` runs those older than 28 days (`upkeep.yml`
does this nightly; nothing runs while posts are being relabeled). `web/checks.py` writes the /checks/ page from the results, with
wording for good and bad outcomes, so never hand-edit its numbers. The second reading doesn't repeat by itself.
`python -m tracker.second_reader draw` writes a list of posts as the labeler sees them, without our labels. Another
model labels them by the prompts named in the list, and `add` files its answers. Never show it posts cut or
prepared any other way: a first reading did, and long posts lost their point. When a check fails, fix the cause if you can, and add
a line to `site/content/corrections.md` if something published was wrong.

## How `ask()` works

`ask(prompt_name, inputs, schema_name=None)`:
1. loads `prompts/<prompt_name>.md` and replaces each `{name}` with `inputs["name"]`
   (non-strings are JSON-encoded; a missing input is an error);
2. calls the provider named in `config.toml` (or `TRACKER_PROVIDER`), waiting
   `min_seconds_between_requests` between calls and raising `RequestCapReached` once the run has
   made `max_requests_per_run` calls (retries count);
3. retries with exponential backoff on rate limits (`[ai.retry]` in config), but not when the
   daily quota is exhausted (`QuotaExhaustedError`);
4. if `schema_name` is given, parses the reply as JSON, validates it against
   `schemas/<schema_name>.json` and returns a dict; otherwise returns the text.

To add a prompt: write `prompts/<name>.md`, `schemas/<name>.json`, and a canned
`prompts/fake/<name>.json` so tests and offline runs work.

### Switching providers

Write `src/tracker/providers/<name>.py` with
`complete(prompt, *, config, prompt_name, schema) -> str`, raise `RateLimitError` for retryable
errors (and `QuotaExhaustedError` for a used-up daily quota), register it in `PROVIDERS` in
`src/tracker/providers/__init__.py`, and set `provider`/`model` in `config.toml`. Nothing else
changes.

## MCP server

`src/tracker/mcp_server.py` uses the official MCP Python SDK v2 (`MCPServer`, formerly `FastMCP`)
over stdio, so it only runs locally. All tools are read-only and read the committed data files:

- `get_status()`: files in `data/` (raw text excluded)
- `get_trend_spikes(days=7)`: spikes and top links, newest first
- `get_slop_index(days=30)`: daily counts and "where" shares
- `get_bubble_meter(days=30)`: daily counts, stance/subject shares, skeptic-minus-booster score
- `get_launches(days=30, company=None)`: listed announcements with summary, reaction counts,
  verdict and conversation links
- `test_claim(measure, subject, more, against, days=30)`: verdict, margins and checks for a claim
- `get_ai_mood(days=7, topic=None)`: Mood Index per topic over the period (with the
  minimum-sample rule) plus daily doom share, utopia share and balance

**Add a tool:** write a typed function with a clear docstring and decorate it with
`@mcp.tool()`. Pass `annotations=ToolAnnotations(readOnlyHint=True)` when it changes nothing.
Add a test in `tests/test_mcp_server.py`. Tools that write or post anything follow rule 6.

**Connect it.** Use absolute paths; replace `/ABS/PATH` with this folder's path.

- Claude Code:
  `claude mcp add tracker -- /ABS/PATH/.venv/bin/python -m tracker.mcp_server`
  (or add the JSON below to `.mcp.json` in the project root).
- Gemini CLI: add to `.gemini/settings.json` (project) or `~/.gemini/settings.json`.
- Antigravity: Agent panel → `...` → MCP Servers → Manage MCP Servers → View raw config, and add
  the same entry to `mcp_config.json`.
- Claude Desktop: Settings → Developer → Edit Config (`claude_desktop_config.json`).

```json
{
  "mcpServers": {
    "tracker": {
      "command": "/ABS/PATH/.venv/bin/python",
      "args": ["-m", "tracker.mcp_server"],
      "cwd": "/ABS/PATH"
    }
  }
}
```

Test it by hand: `npx @modelcontextprotocol/inspector .venv/bin/python -m tracker.mcp_server`.

## Skills

Skills live in `.agents/skills/<name>/SKILL.md` (open Agent Skills format: YAML frontmatter with
`name` and `description`, then instructions). `.claude/skills` is a symlink to `../.agents/skills`
so Claude Code and Antigravity read the same files. On Windows, enable symlinks in git
(`git config core.symlinks true`) or copy the folder.

- `start-new-project`: from the template this repo started from; kept for reference.

## Website rules

- Every chart title states its finding as a sentence with its number (`findings.py`).
- Time frames (`periods.py`): each module page is built once per range (past 7 days, previous
  7, 30, 90, year, all) and per complete calendar week, as static pages with a picker (links,
  no script) and, at the end, what changed against the period just before, with margins. Headlines take the
  period's phrase ("in the past 30 days"); periods over 120 days chart weekly points.
- One accent color per chart, everything else grey; charts are drawn twice (wide/narrow) so labels
  stay readable on phones, and each has a "Show the data" table.
- Never show post text: pages use series, spikes (whitelisted fields) and `launches.json` only.
  `tests/test_site.py` plants text in the inputs and checks it never reaches the output.
- Mood topics under the minimum sample show "not enough data"; company topics are never ranked
  (fixed order, conversation-not-quality note).
- Page order: the question as h1, the answer with its margin as the lede, one small line with the second
  reader's numbers when they differ (`Site.second_line`), charts, by-source breakdown, what changed, links
  into the claim tester. A home card uses the same days as the page it opens (`Site.this_week`).
- The 16 standing claims (`claims.STANDING`) are fixed and all on `/claims/`. The home page shows the ones
  with a clear answer (`clear` in `claims.standing`), and says so.
- No tracking scripts. `site/static/theme.js` (light/dark toggle) is on every page;
  `site/static/claims.js` only on the home page and `/claims/`. Pages must read without them.
- Visitor safety: every page has a Content-Security-Policy meta tag (`base.html`): only the site's
  own scripts, styles, fonts and images; no inline scripts or `style=` attributes, no form
  submission (`form-action 'none'`; the claim box is handled in the page and sends nothing), no
  frames or third-party embeds. Markdown is rendered with raw HTML off (`render_markdown`), and
  every link and source passes `safe_urls` (http(s), mailto or on-site only). Don't add
  third-party scripts, inline code or raw HTML; `tests/test_site.py` plants hostile content.
- Share images are always light (`og.py`).
- Fonts: the site serves Latin-subset WOFF2 copies (all preloaded, so pages never paint in a
  fallback font first); the TTFs in `site/fonts/` are only for share images. After changing a
  font, regenerate its WOFF2 with `pyftsubset` (fonttools + brotli), keeping `--layout-features='*'`
  and the Latin + punctuation unicode range, e.g.
  `.venv/bin/pyftsubset site/fonts/Inter.ttf --unicodes="U+0000-00FF,U+2000-206F,U+2190-21FF,U+20AC,U+2122,U+2212" --layout-features='*' --flavor=woff2 --output-file=site/fonts/Inter.woff2`.
- The theme switch matches traviszane.com's control (moon/sun, glowing accent on the selected
  one), without its "Slot" labels.
- Automatic briefings use only the findings' pre-formatted numbers; the page is labeled
  "Written automatically from Eyes on AI data" with a link to `/methodology/#briefings`, shows the chart
  behind each finding, and quiet weeks are listed on `/briefing/`. The home page
  leads with the claim box and the standing claims, then the latest briefing that has no correction.
- House style for anything automatic: what moved and by how much; no causes, no rankings or
  winners/losers, no hype (`autobrief.check_style`). Same method for every company.

## GitHub Actions

**Scheduled jobs must not fail for the wrong reason** (a failed run emails the owner):
- Bot data commits use `git commit --no-verify` and push with a `pull --rebase` retry loop. Code
  is tested on every push; a nightly commit never runs, or waits on, the test suite.
- Tests never depend on today's date or on the live files in `data/`: build fixtures in
  `tmp_path`, or pick the newest file instead of a hard-coded date.
- Anything that can get stuck heals itself (retry now, then skip or give up after a set number
  of days) instead of failing the run. Fail a run only for something the owner must fix.

- `test.yml`: `make setup && make test` on every push and pull request.
- `briefing.yml`: by hand only: a strategist draft as a pull request for the owner to edit.
- `takedown.yml`: the owner adds the `takedown` label to a notification issue (or runs it with a
  file name): moves the briefing to `briefings/unpublished/`, commits, closes the issue.
- `pages.yml`: builds and deploys the website after each `daily`, `upkeep` or `takedown` run, on
  push to `main`, and by hand.
- `daily.yml`: daily at 07:23 UTC (off-peak) and on manual trigger (optional `backfill` input).
  Runs the pipeline with the `GEMINI_API_KEY`, `BLUESKY_HANDLE` and `BLUESKY_APP_PASSWORD`
  secrets (falls back to the fake provider if the Gemini secret is missing), uploads `data/raw/`
  as a 90-day artifact, runs `tracker.autobrief` (weekly check on Fridays, spike notes any day),
  commits `data/` and `briefings/` (`.github/commit-data.sh`), then opens notification issues
  (`tracker.notify`) and closes week-old ones. The site updates only when this run ends, so keep slow
  work out of it.
- `upkeep.yml`: starts when `daily` has finished. Spends the requests that are left that day on
  `tracker.relabel`, then `tracker.checks --due`, and commits. It never fails, so it never emails the
  owner; it shares the `daily` concurrency group, so the two never call Gemini at once.
