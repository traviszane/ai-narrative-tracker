# AI Narrative Tracker · Eyes on AI

A daily pipeline that measures how people talk about AI, using free, official sources and the
Gemini free tier, and the website that publishes it: **[Eyes on AI](https://eyesonai.traviszane.com)**
by Travis Zane. Type a claim about how people talk about AI and it answers yes, no or too close to
call, with a margin of error and links to the posts. An AI model labels every post, so the site also
publishes [the tests we ran on it](https://eyesonai.traviszane.com/checks/), with every result.

- **Test a claim:** free text or a sentence builder, run in the browser against daily counts, with
  checks by source, by account and by day (`claims.py`, ported to `site/static/claims.js`). A plain yes or
  no has to hold by our labels and by a second AI model's; when only ours are clear, the answer is a lean.
- **Checks:** does the labeler read a mood as its author meant it, does it go easy on Google, would another model
  agree, does it repeat itself, can a post trick it, and do the margins raise false alarms? They run
  again by themselves every four weeks (`src/tracker/checks/`, results in `data/checks/`).
- **Bubble Meter:** talk of an AI bubble, AI winter, AGI and hype, labeled by stance (skeptic,
  booster, analysis, joke) and subject (valuations, capex, jobs, capabilities).
- **Slop Index:** where people run into AI slop: search, feeds, marketing, books and art, code,
  customer support.
- **Launches:** recent announcements from AI companies, big and small, found automatically on
  Hacker News and the companies' own feeds. Each gets a short Gemini summary, a sentiment read of
  the Hacker News comments and Bluesky posts about it (early after one day, final after seven),
  and links to the main conversations.
- **Mood Index:** sentiment and framing (doom, utopia, economic, everyday,
  regulation/ethics) for ten topics, from AGI and data centers to individual AI companies, using
  a fixed daily sample per topic. Company topics describe conversation, not rankings or quality.

Sources: Bluesky (post search) and Hacker News (Algolia API) supply almost all posts, GDELT a few news headlines. No X, Reddit or LinkedIn.
We publish counts and links, never quotes from posts. See the
[methodology](docs/methodology.md).

## Data

| File | What it is |
|---|---|
| `data/series/<module>.json` | Time series for the charts |
| `data/daily/<module>/<date>.json` | Daily totals |
| `data/labels/<module>/<date>.json` | Per-post source, link, date and labels (no text) |
| `data/spikes/<date>.json` | Labels well above their 14-day baseline, with top links |
| `data/series/mood.json` | Mood Index per topic, plus daily doom share, utopia share and balance |
| `briefings/YYYY-MM-DD.md` | Briefings: automatic ones (weeks when something moved), spike notes (`-spike.md`) and your own |
| `data/checks/<name>.json` | Results of the tests on the [checks page](https://eyesonai.traviszane.com/checks/) (counts only) |
| `data/audit/second-rater.json` | 1,540 random posts labeled again, blind, by a second model (labels only) |
| `data/relabel/` | Past days labeled again under a clearer definition, until all of them are done; then a record of the switch |
| `data/briefings/log.json` | Every weekly check (published, quiet, yours, taken down) and spike note |
| `data/launches/launches.json` | Launches: announcements, summaries, reaction counts and conversation links (no post text) |

Updated daily at about 07:23 UTC by GitHub Actions.

## Run it

```bash
make setup
make test
cp .env.example .env   # add GEMINI_API_KEY, BLUESKY_HANDLE, BLUESKY_APP_PASSWORD
TRACKER_PROVIDER=gemini make daily
```

- Gemini key (free): https://aistudio.google.com/apikey
- Bluesky app password: in Bluesky, Settings → Privacy and security → App passwords → Add App
  Password.

Without a Gemini key, `make daily` uses the offline fake provider.

## The website

`make site` builds the static site into `_site/` from the data files, `docs/methodology.md`,
`briefings/` and `site/` (templates, styles, fonts and `site/design-tokens.json`, the shared design
tokens). `make serve` builds it and serves it at http://localhost:8766. GitHub Actions
(`.github/workflows/pages.yml`) rebuilds and deploys it after every nightly data run and on every
push to `main`.

Every module page has a time-frame picker: the past 7 days (`/mood/`), the previous 7 days, 30
days, 90 days, a year, all time (`/mood/previous-7-days/`, `/mood/30-days/`, `/mood/90-days/`,
`/mood/year/`, `/mood/all/`) and every calendar week (`/mood/week/2026-11-30/`). Each page ends with
what changed against the period just before, with margins of error. They're plain static pages (no script),
so every view has a link you can share. Launches default to the past 30 days (`/launches/`).
Ranges appear once at least half of them has data (`src/tracker/web/periods.py`).

## How auto briefings work, and how to override or take one down

**You never have to write a briefing.** Every Friday, after the nightly run, the tracker checks
the 7 days to Thursday against the rules in `[briefings]` in `config.toml` (the full method is
on the [methodology page](https://eyesonai.traviszane.com/methodology/#briefings)):

- a share moved **5+ points** week over week, with **100+** labeled posts both weeks, and clears its
  margin of error after a false-discovery check across every share that week;
- a share is **2+ standard deviations** (and p ≤ 0.01) from its baseline of up to 8 earlier weeks (needs 4);
- a launch with **500+** Hacker News points finished its 7-day reaction read;
- a spike this week was **3+ standard deviations** above its baseline, with **30+** posts.

If nothing qualifies, it's a quiet week: no briefing, just a "Quiet week" line on the Briefings
page. If something does, the top 1-3 findings (ranked by how far past their threshold they
are) go to Gemini as numbers only, never post text. Gemini drafts 60-160 words in a neutral
house style. Every number in the draft is checked against the data, its direction words against
the finding, and its wording against the style rules (no causes, no rankings, no hype). Any
miss and a plain template built from the numbers is published instead. On any day, a spike of
3+ standard deviations and 30+ posts gets a short **spike note** from a fixed template (at most 1 a
day and 3 a week). Everything automatic is labeled "Written automatically from Eyes on AI data". About
1 Gemini request per publish, at most about 5 a week, inside the daily cap and logged in
`data/runs/`.

**After each publish you get a GitHub issue** (assigned to you, so GitHub emails you) with the
text and its link, a LinkedIn draft in your voice with the link for the first comment, and the
takedown button. Nothing ever posts to social media; you post it yourself if you want to. The
issue closes itself after 7 days.

**Take one down:** add the `takedown` label to its issue. The `takedown` workflow moves the
file to `briefings/unpublished/` and rebuilds the site in a few minutes. (Or **Actions →
takedown → Run workflow** with the file name, e.g. `2026-12-11.md`.) To put it back, move the
file back into `briefings/` and push.

**Override with your own:** commit `briefings/YYYY-MM-DD.md` dated in that week (Friday through
the next Thursday, before the Friday run) and nothing is generated for it. Start it with a `#`
title line, write in Markdown, preview with `make serve`:

```bash
git add briefings/2026-12-11.md && git commit -m "Briefing: 2026-12-11" && git push
```

Want an AI draft in your voice to start from? **Actions → briefing → Run workflow** opens a
pull request with a strategist draft (`prompts/draft_briefing.md`); edit and merge it.

**Turn it off or tune it:** `[briefings]` in `config.toml`: `enabled = false` stops it,
`auto_publish = false` makes it a dry run, and the thresholds are all there. See what it would
have done on past data (writes nothing):

```bash
TRACKER_PROVIDER=gemini .venv/bin/python -m tracker.autobrief --history
```

Counts and links only: don't quote individual posts in a briefing, the same rule as the rest of
the site.

## Launches

No approval step: the daily run finds, groups and summarizes announcements on its own. To change
what it looks at, edit [`launches/sources.toml`](launches/sources.toml): the Hacker News search
terms and points bars, the companies' official domains and feeds, and the reaction window.
Summaries are written by Gemini and can be wrong; the page says so.
If the triage gets one wrong (say, two unrelated stories grouped together), add its id from
`data/launches/launches.json` to `hide` in that file and it drops off the page.

## Open this in any coding agent

This repo works the same in Google Antigravity, Gemini CLI, Claude Code or any agent that reads
`AGENTS.md`. Nothing here needs a Claude account.

- **Instructions:** [AGENTS.md](AGENTS.md) holds everything an agent needs. `CLAUDE.md` is a
  one-line pointer to it. Skills live in `.agents/skills/<name>/SKILL.md`, which Antigravity
  reads directly (`.claude/skills` is a link to the same folder).
- **Test command:** `make setup && make test`. It runs offline and needs no keys.
- **AI calls:** every model call goes through `ask()` in `src/tracker/ai.py`, on the Gemini free
  tier. Put `GEMINI_API_KEY` in `.env` locally (copy `.env.example`); GitHub Actions read the
  repo secret of the same name.
- **MCP server:** `make mcp` starts it on stdio. To add it in Antigravity, see "MCP server" in
  AGENTS.md.
- **Schedules:** the daily pipeline (`.github/workflows/daily.yml`) and the work after it (`upkeep.yml`)
  run in GitHub Actions, not in any agent.

## License

MIT. See [LICENSE](LICENSE).
