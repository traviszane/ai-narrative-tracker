# Methodology

Eyes on AI (built on the AI Narrative Tracker engine) measures how people talk about AI in public, every day, with one
method applied the same way to every company and every topic. This page explains what we
collect, how it is labeled, what counts as a spike, and what the numbers can and cannot tell you.

## What we publish

We publish **counts and links, never quotes from individual posts.** The public data has the
source, the link, the date, a public score (points or likes), and the labels for each post,
plus daily totals and time series. The text of posts is used only to label them. It is never
committed to the public repository. It is kept privately for 90 days so posts can be
re-labeled if the method changes, then deleted.

## Sources

We use free, official APIs only. We do not collect from X, Reddit or LinkedIn by any method.

| Source | What it covers | How we query it |
|---|---|---|
| Hacker News | Stories and comments | [Algolia HN Search API](https://hn.algolia.com/api), `search_by_date`, typo tolerance off |
| Bluesky | Public posts | `app.bsky.feed.searchPosts`, signed in with an app password, newest first, `lang=en` |
| GDELT | News articles worldwide | [DOC 2.0 API](https://blog.gdeltproject.org/gdelt-doc-2-0-api-debuts/), `artlist` mode, English-language sources |

For launch candidates only, we also read the companies' official blogs and RSS feeds and the
[Hugging Face Hub](https://huggingface.co/docs/hub/api) API. Candidates are suggestions; a person
approves every tracked launch.

Each run collects the previous full UTC day (00:00 to 24:00). Every request carries a User-Agent
naming this project and respects each source's published rate limit. GDELT gets at most one request every 5 seconds
(we use 6), counted from the end of the previous request, and after an HTTP 429 we wait 15, 30,
then 60 seconds, or longer if the server asks. If a source fails, the run continues with the others and records the failure in
that day's totals (`sources`) and the run log (`data/runs/`, one file per run).

## Modules and keywords

Each module is a settings file in [`modules/`](../modules). A post counts for a module if it
contains one of the module's keywords as whole words (case-insensitive). Some words are too
broad alone. These "context keywords" count only when the post also mentions an AI term (AI,
LLM, ChatGPT, Nvidia, and so on; the full list is in each settings file).

GDELT is the exception. It matches keywords anywhere in an article but returns only the
headline, so we can't check its matches ourselves. To keep that safe, GDELT gets only
AI-specific phrases ("AI bubble", "artificial intelligence bubble", "AI winter", "AI slop",
"AI-generated content" and similar; the `gdelt_keywords` list in each settings file), never a
generic word like "overvalued" on its own. "AGI" is not sent to GDELT, because in news it often
means adjusted gross income.

**Bubble Meter** ([`bubble.toml`](../modules/bubble.toml))
- Keywords: "AI bubble", "AI winter", "AGI", "AI hype", "AI valuations", "AI capex", "AI stocks"
- Context keywords: "overvalued", "bubble", "hype", "dot-com"
- GDELT phrases: "AI bubble", "artificial intelligence bubble", "AI winter", "AI hype",
  "AI valuations", "AI capex", "AI stocks"
- Labels: **stance** (skeptic, booster, analysis, joke, other) and **subject** (valuations,
  capex, jobs, capabilities, other)

**Slop Index** ([`slop.toml`](../modules/slop.toml))
- Keywords: "AI slop", "AI-generated", "AI generated", "slopified", "LLM slop"
- Context keyword: "slop"
- GDELT phrases: "AI slop", "AI-generated content", "AI generated content", "LLM slop"
- Label: **where** the slop shows up (search, feeds, marketing, books_and_art, code,
  customer_support, other)

The Bubble Meter and Slop Index posts also get the two **mood labels** used by the AI Mood Index
(sentiment and framing, defined below), in the same request, at no extra cost. These two are
optional in the reply. If the model leaves one out, we use a neutral default (sentiment
"neutral", framing "everyday") instead of discarding the batch.

**Launch Tracker** ([`launches.toml`](../modules/launches.toml))
- Covers Anthropic, OpenAI, Google, Apple, Meta, xAI, DeepSeek, Mistral and Qwen.
- A person approves each launch in [`launches/approved.toml`](../launches/approved.toml) and
  records 3-5 key claims from the announcement. The keywords are the launch's own names (for
  example "GPT-6"), chosen to be distinctive.
- Reaction is tracked for 7 days: launch day plus 6.
- Labels: **theme** (price, speed, coding, refusals, benchmarks, availability, other) and
  **sentiment** (positive, negative, mixed).
- The same keywords rules, sources, prompt, labels and 7-day window apply to every company.

**AI Mood Index** ([`mood.toml`](../modules/mood.toml))
- Measures the mood and framing of AI talk across ten topics: AI in general, AGI, AI startups,
  data centers, AI and jobs, OpenAI, Anthropic, Google / Gemini, Meta AI, and xAI / Grok.
- Each topic has its own keywords. Ambiguous names only count with a disambiguating term:
  "Claude" needs an AI word nearby (not Claude Monet), "Gemini" needs Google or an AI word (not
  the zodiac sign), "Llama" needs an AI word (not the animal), "Grok" needs xAI, Musk or an AI word
  (not the verb), and "AGI" needs an AI word (not adjusted gross income).
- Labels per item:
  - **sentiment**: positive, negative or neutral
  - **framing**: doom (existential risk, collapse), utopia (abundance, breakthroughs), economic
    (jobs, money, a bubble), everyday (tools, products), or regulation_ethics
- **Company topics measure tracked conversation, nothing else.** For OpenAI, Anthropic,
  Google / Gemini, Meta AI and xAI / Grok, the numbers describe how the company is talked about
  in what we collect. They are not rankings, and not scores of market position or product
  quality.

### Deterministic sampling

Topics differ hugely in volume ("AI" alone is everywhere), so the Mood Index does not count
everything. For each topic and day, it:

1. collects from all three sources and keeps English keyword matches (the topic's pool);
2. sorts the pool by item id and takes a random sample of a fixed size (40 by default), seeded by
   the date and the topic. The same pool, date and topic always give the same sample;
3. removes duplicates across topics by canonical id. An item sampled for two topics (say,
   OpenAI and AI in general) is labeled once and counted in both.

Every topic gets the same sample size on a given day, so topics are comparable within a day. If
the daily request budget is short, the sample shrinks (down to 20 per topic). If that still
doesn't fit, the newest days wait in a queue (`data/mood/queue.json`) and are processed first on
the next run. Each day's file records the sample size it used. The sample is drawn from the
first page of results for each query and source, so it leans toward the most recent posts of the
day on Bluesky, and toward each API's own ordering elsewhere.

### Daily doom and utopia metrics

For each day, `total_items` is the number of unique, on-topic, labeled items across all topics.

- **doom share** = doom-framed items / total_items
- **utopia share** = utopia-framed items / total_items
- **doom-vs-utopia balance** = (doom − utopia) / total_items: +1 if everything is doom, −1 if
  everything is utopia, 0 when they are even.

The same three numbers are reported per topic, over that topic's labeled items.

### Minimum sample

A topic's shares (sentiment, framing, doom and utopia) are shown only when it has at least **20**
labeled on-topic items in the period being shown (`[reports] min_labeled_items` in
`config.toml`). Otherwise it shows "not enough data", so three posts never become a headline like
"100% negative about Anthropic". Raw counts are still published so anyone can check.

## How labeling works

1. **Clean-up.** We keep posts that match the keywords and are in English. We remove duplicates
   by post id and by URL; for URLs we ignore tracking parameters and `www.`.
2. **Batches.** Posts go to a language model (Google Gemini, free tier) in batches of 50. Each
   post is cut to 600 characters.
3. **Fixed labels.** The model must reply with JSON that matches a strict schema. Every label
   must be one of the allowed values, and nothing else is allowed in the reply. If a reply
   breaks the schema, that whole batch stays unlabeled.
4. **Off-topic check.** Every post also gets `off_topic`: true when it isn't about AI at all
   (a housing bubble, "AGI" on a tax form, a launch name used for something else). Off-topic
   posts are left out of every count, series, share and spike. They stay in the per-post labels
   file, marked, so the check can be audited. Each run reports the off-topic rate per source.
5. **Posts are data, not instructions.** Post text goes to the model only inside a marked data
   block, with characters escaped so a post cannot break out of it. The instructions tell the
   model to ignore anything in a post that looks like an instruction. The fixed labels limit
   what a post that tries this could do anyway.
6. **Request cap.** The whole tracker makes at most **200** model requests per UTC day, counted
   across every run (scheduled, manual and evals) from the run logs in `data/runs/`. Each run
   also has its own cap. If a busy day has more posts than the budget allows, the Bubble Meter
   and Slop Index label a random sample, spread across days in proportion to their size. The
   Mood Index shrinks its sample or queues days instead. Each run log reports the exact number
   of requests used.

Each daily file reports:
- `collected`: posts that matched the keywords;
- `off_topic`: posts the model marked as not about AI;
- `on_topic`: collected minus off-topic. Posts not labeled because of the request cap are
  assumed off-topic at the same rate as the labeled ones. This is the count the charts use;
- `classified`: on-topic posts with valid labels;
- `labels`: counts among the classified posts;
- `shares`: those counts divided by `classified`;
- `estimated`: share × on_topic. The charts and the spike rule use these estimates.

## Spike rule

For each module and day, we check the on-topic post count and every label's estimated count. A
number is flagged as a spike when **all** of these hold:

- there are at least **5** earlier days of data, out of a baseline of up to **14** days before it;
- it is at least **10**;
- it is at least **2×** the baseline mean;
- it is at least the baseline mean plus **3** standard deviations.

The spike rule covers the Bubble Meter and Slop Index. Each spike lists its top links, the
highest-scoring on-topic posts behind it, in
`data/spikes/<date>.json`.
These settings are in the `[spikes]` section of `config.toml`.

## Time windows

Every day is a UTC calendar day (00:00 to 24:00). Each source decides which day a post falls on
differently:

- **Hacker News:** when the story or comment was posted (`created_at_i`).
- **Bluesky:** the post's own timestamp (`createdAt`), searched with `since`/`until`. Bluesky
  filters on its indexing time, so a few posts near midnight can land a day off.
- **GDELT:** when GDELT first saw the article (`seendate`). That can be later than the
  publication time.

## Limits

- **English only.** Non-English posts are dropped. Bluesky and GDELT tag the language; for Hacker
  News we use a simple text check.
- **Keyword-based sampling.** We only see posts that use our keywords. A post that says "this
  will end like 2000" without saying "bubble" is invisible. Keywords also catch some
  off-topic posts; the "other" label absorbs most of them.
- **Not a census.** Each source returns a limited number of results per query per day (Hacker
  News up to 500, Bluesky up to 300, GDELT up to 250 articles per module). On very busy days the
  counts are capped, so read them as trends within a source, not as totals.
- **Sources differ.** Hacker News leans technical, Bluesky leans toward some communities, and
  GDELT measures news coverage rather than public opinion. We report counts per source so they
  can be read separately.
- **Machine labels make mistakes.** Sarcasm, jokes and mixed posts are hard to label. We check the
  prompts against a set of hand-labeled examples (`evals/examples.jsonl`). Labels show patterns
  across many posts, not judgments about any one post.
- **Short history.** Spikes need at least 5 earlier days, so the first days after launch have
  none.
- **Launch approval is a human choice.** Which launches are tracked, and their key claims, are
  chosen by a person. The measurement after that is identical for every company.
