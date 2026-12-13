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

For the Launches page we also read the companies' official blogs and RSS feeds, Hacker News
story listings (Algolia `search`, by points), and the announcement pages themselves, so that
summaries rest on what the company said. We never fetch pages on X, Reddit, LinkedIn or other
social networks; a staff post there can still be linked.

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

**Launches** (see [Launches](#launches) below)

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

## Briefings

Briefings are published **only when the data shows something important**, and they are written
from aggregated numbers alone. Every Friday, after the nightly run, we check the 7 days ending
Thursday. A week qualifies when **any** of these holds:

- **Change:** a share on any page (Bubble Meter stance and subject, Slop Index "where", Mood
  Index sentiment and framing, overall and per topic) moved **5 percentage points or more**
  from the week before, with at least **100** labeled posts in both weeks.
- **Baseline:** a share or a weekly post count is **2 or more standard deviations** from its
  average over up to **8** earlier weeks. This rule waits until **4** earlier weeks exist, and
  shares need **100** labeled posts in the week.
- **Launch:** an announcement with at least **500** Hacker News points finished its 7-day
  reaction read that week.
- **Spike:** a spike that week (see the spike rule) was **3 or more standard deviations** above
  its baseline, with at least **30** posts.

Findings are ranked by how many times over its threshold each one is (a 10-point move counts as
2×, a 3-standard-deviation baseline move as 1.5×) and the top **1 to 3** are kept. In a quiet
week nothing is published; the Briefings page lists the week as "Quiet week: no measure moved
beyond its usual range". The minimum-sample rule applies throughout, and every company topic
is measured the same way.

**Drafting.** Gemini gets only the findings' numbers, pre-formatted (never post text), and
writes a headline with the main number and 2-3 short paragraphs (150-250 words) in a neutral
style: what moved and by how much, no guesses at causes, no company rankings or winners and
losers, no hype words. A **spike note** covers one unusual day the same way in 60-100 words, at
most 1 a day and 3 a week.

**The number check.** Before anything is published, every number in the draft is extracted and
compared with the computed findings: each paragraph may use only its own finding's numbers, and
its direction words (rose, fell) must agree with the data. The wording is checked for causal
claims, rankings, hype words, quotes and links, and the length is checked. If anything fails,
the draft is thrown away and a plain template built only from the numbers is published instead.

Every automatic briefing and note is labeled "Auto-generated from Eyes on AI data" and links
here. If the site's owner writes a briefing for a week, his is published and nothing is
generated. The thresholds are in the `[briefings]` section of `config.toml`; every weekly check
is recorded in `data/briefings/log.json`.

## Time windows

Every day is a UTC calendar day (00:00 to 24:00). Each source decides which day a post falls on
differently:

- **Hacker News:** when the story or comment was posted (`created_at_i`).
- **Bluesky:** the post's own timestamp (`createdAt`), searched with `since`/`until`. Bluesky
  filters on its indexing time, so a few posts near midnight can land a day off.
- **GDELT:** when GDELT first saw the article (`seendate`). That can be later than the
  publication time.

**Choosing a time frame.** Every page can show the past 7 days (the default), the 7 days
before that, the past 30 or 90 days, the past year, all time, or any calendar week (Monday to
Sunday). Each period is compared with the period of the same length just before it, in a
"What changed" table: shares change in percentage points, post counts as a per-day average in
percent. A comparison is shown only when at least half of the earlier period has data, and a
range is offered only once at least half of it has data. Mood Index topics appear in the table
only when both periods have at least 20 labeled posts. Periods longer than 120 days are charted
as weekly points (counts summed, shares recomputed from the sums).

## Launches

The Launches page lists recent announcements from AI companies, major and emerging: new models,
products and features, open-source releases, changes to pricing, limits or terms, and research
the company published. No person picks them. Settings: [`launches/sources.toml`](../launches/sources.toml).

1. **Find.** Each day we look at Hacker News stories from the last three days that match AI
   terms and company names and have at least 60 points (15 when they link to a company's own
   site), plus new posts on the companies' official feeds.
2. **Sort.** Gemini reads the titles and groups them: the company's post, coverage of it and
   discussion threads become one announcement, and everything else (opinion, personal
   experiments, rumors, business news) is left out. Each candidate is asked about once.
3. **List.** An announcement appears once its Hacker News threads have 40 points in total. Its
   date is the date of the company's own post, or of the first story about it.
4. **Summarize and read the reaction.** One day after the announcement, Gemini gets the text of
   the announcement page and a sample of up to 120 reactions: comments in its Hacker News
   threads and Bluesky posts that use its distinctive names, from the announcement day on. It
   writes a 2-3 sentence summary of what was announced and what it means, labels each reaction
   **positive**, **negative** or **mixed** (both, neutral, or a plain question), and writes one or
   two sentences on what people focused on. After 7 days it does this once more for the whole
   window ("final").
5. **Verdict.** Most comments are neutral discussion, so the verdict compares only the posts that
   take a side: "Mostly positive" when at least 65% of them are positive, "Mostly negative" at
   35% or less, "Split" between 45% and 55%, "Leaning" otherwise, and "Mostly neutral" when
   fewer than 10 take a side. With fewer than 20 labeled reactions we show no shares, verdict or
   reaction summary.

We never quote posts: a summary that repeats twelve or more words of any post in a row (other
than words from the announcement itself) is thrown away. The "main conversations" are links to
the biggest Hacker News threads and the most-liked Bluesky posts, with their points and comment
counts.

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
- **Launches depend on Hacker News attention.** An announcement is listed only when its Hacker
  News threads reach 40 points, so launches that matter to people who don't use Hacker News
  can be missed, and the reaction leans toward its technical audience (plus Bluesky). The
  summaries and the grouping are Gemini's and can be wrong.
