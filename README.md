# AI Narrative Tracker · Eyes on AI

A daily pipeline that measures how people talk about AI, using free, official sources and the
Gemini free tier, and the website that publishes it: **[Eyes on AI](https://eyesonai.traviszane.com)**
by Travis Zane.

- **Bubble Meter:** talk of an AI bubble, AI winter, AGI and hype, labeled by stance (skeptic,
  booster, analysis, joke) and subject (valuations, capex, jobs, capabilities).
- **Slop Index:** where people run into AI slop: search, feeds, marketing, books and art, code,
  customer support.
- **Launches:** recent announcements from AI companies, big and small, found automatically on
  Hacker News and the companies' own feeds. Each gets a short Gemini summary, a sentiment read of
  the Hacker News comments and Bluesky posts about it (early after one day, final after seven),
  and links to the main conversations.
- **AI Mood Index:** sentiment and framing (doom, utopia, economic, everyday,
  regulation/ethics) for ten topics, from AGI and data centers to individual AI companies, using
  a fixed daily sample per topic. Company topics describe conversation, not rankings or quality.

Sources: Hacker News (Algolia API), Bluesky (post search), GDELT (news). No X, Reddit or LinkedIn.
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
| `briefings/YYYY-MM-DD.md` | Weekly briefings (written by hand) |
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

## Write this week's briefing

**Every Monday at 10:00 UTC an AI draft arrives as a pull request** assigned to you, so GitHub
notifies you by email and in the GitHub mobile app. (Make sure notifications are on: GitHub →
Settings → Notifications → "Participating, @mentions and custom" → Email and/or GitHub Mobile.)

1. Open the pull request ("Briefing draft: YYYY-MM-DD"). Its description lists any numbers
   that don't match the week's data, plus the facts the draft was written from.
2. Edit the draft: **Files changed** → **⋯** → **Edit file** (or check out the branch locally).
   Make it yours, and delete the `<!-- AI draft ... -->` line. Read it for meaning as well as
   numbers: the automatic check can't tell whether a number is attached to the right thing.
3. **Merge** to publish. The site rebuilds in about two minutes: the newest briefing shows at
   `/briefing/`, it gets its own page (`/briefing/YYYY-MM-DD/`) and share image, and older
   ones move to the archive.
4. Not this week? Close the pull request. Nothing is published.

The draft is written by Gemini (1 request, inside the daily cap) from the public numbers only,
following `prompts/draft_briefing.md` (your voice, banned AI phrasing, exact numbers, no quotes
from posts, companies never ranked). To get a draft now: **Actions → briefing → Run workflow**.
Monthly instead of weekly: in `.github/workflows/briefing.yml` set the cron to `0 10 1 * *` and
`days` to 30.

**Writing one yourself:** create `briefings/YYYY-MM-DD.md` (today's date), start it with a
`#` title line (it becomes the page title and the share-image headline), write in Markdown,
preview with `make serve`, then commit and push:

```bash
git add briefings/2026-11-30.md && git commit -m "Briefing: 2026-11-30" && git push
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

## For coding agents

All agent instructions live in [AGENTS.md](AGENTS.md). `CLAUDE.md` imports it, and
`.claude/skills` points to `.agents/skills`.

## License

MIT. See [LICENSE](LICENSE).
