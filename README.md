# AI Narrative Tracker

A daily pipeline that measures how people talk about AI, using free, official sources and the
Gemini free tier. This repo is the data engine; the public website comes later.

- **Bubble Meter:** talk of an AI bubble, AI winter, AGI and hype, labeled by stance (skeptic,
  booster, analysis, joke) and subject (valuations, capex, jobs, capabilities).
- **Slop Index:** where people run into AI slop: search, feeds, marketing, books and art, code,
  customer support.
- **Launch Tracker:** 7 days of reaction to approved launches from Anthropic, OpenAI, Google,
  Apple, Meta, xAI, DeepSeek, Mistral and Qwen, by theme (price, speed, coding, refusals,
  benchmarks, availability) and sentiment.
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
| `data/launches/candidates.json` | Launches suggested for approval |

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

## Approve a launch

Pick one from `data/launches/candidates.json` and add it to
[`launches/approved.toml`](launches/approved.toml) with 3-5 key claims. The next run tracks its
reaction.

## For coding agents

All agent instructions live in [AGENTS.md](AGENTS.md). `CLAUDE.md` imports it, and
`.claude/skills` points to `.agents/skills`.

## License

MIT. See [LICENSE](LICENSE).
