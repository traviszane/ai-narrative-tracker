# Methodology

Every day we collect posts about AI, have a language model label each one, and count the labels.
Every company and topic gets the same treatment.

**The three things to know before you quote a number from this site:**

1. **It describes posts on a few sites, not public opinion.** About three in four of the posts behind
   the Mood Index come from Bluesky and one in five from Hacker News. News headlines are about 2%.
2. **An AI model did the labeling, and no person has checked it.** A second model, reading the same
   posts blind, gave the same mood label about three times in four. The
   [checks page](https://eyesonai.traviszane.com/checks/) has every test we ran, including what failed.
3. **Every comparison has a margin of error.** If a change is inside it, we say so and don't report
   it as a change.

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

[One of our tests](https://eyesonai.traviszane.com/checks/#ratings) reads App Store reviews from
Apple's public feed. They follow the same rule as posts: we publish counts, never the text.

Each run collects the previous full UTC day (00:00 to 24:00). Every request carries a User-Agent
naming this project and respects each source's published rate limit. GDELT gets at most one request every 5 seconds
(we use 6), counted from the end of the previous request, and after an HTTP 429 we wait 15, 30,
then 60 seconds, or longer if the server asks. If a source fails, the run continues with the others and records the failure in
that day's totals (`sources`) and the run log (`data/runs/`, one file per run).

## Margins of error

A plain margin of error treats every post as a separate piece of evidence. Ours aren't, for two
reasons: one news story can fill a day with similar posts, and one account can post the same thing
every day. So the margin counts **days and accounts**, not posts. The error is clustered both ways
([Cameron, Gelbach and Miller, 2011](https://doi.org/10.1198/jbes.2010.07136)) and never drops below
the plain sampling error for that many posts. Intervals are 95%, from Student's t with one fewer
degree of freedom than there are days. With fewer than 4 days there is no interval and no verdict.

Comparing two topics or two periods uses the difference between the shares and Welch's degrees of
freedom. Comparing two labels on the same posts (doom against utopia, say) uses the paired
difference. The code is short: [`stats.py`](../src/tracker/stats.py). We test it on
[comparisons with nothing to find](https://eyesonai.traviszane.com/checks/#alarms).

The margins cover chance only. They leave out:

- **Repeat posters on Hacker News.** We don't store who wrote a comment, so accounts count for
  Bluesky only.
- **Stories that run for days.** Within a week, one day's share is slightly like the next one's (a
  correlation of about 0.15 in December 2026). Counting that would make a week's margin about a
  seventh wider.
- **What we can't see:** whether the posts we find represent the ones we don't, and whether the
  labels are right.

## Testing a claim

The [claim tester](https://eyesonai.traviszane.com/claims/) turns a sentence into a comparison: one
label's share of one topic's posts, against another topic, the period before, another label, or a
fixed share such as half. Simple word rules in your browser do the reading (no AI, and nothing you
type is sent anywhere), and the sentence shows how it was read so you can correct it.

- **Yes** or **No:** the 95% interval of the gap leaves out zero, by our labels and by those of a
  [second reader](https://eyesonai.traviszane.com/checks/#second-reader). Each side needs at least
  100 labeled posts.
- **Leans yes** or **Leans no:** our labels give a clear answer and the second reader's don't, but the
  two together still point that way.
- **Too close to call:** our interval includes zero, or the two readers point different ways. There may
  still be a difference too small for this many posts to show.

**How the second reader counts.** It read a sample, so for each of our labels we know how often it
would give the same one, or another. Applying those rates to all our labels gives the share it would
have found, and the margin grows by how well the rates are known. This is the idea behind
[prediction-powered inference](https://arxiv.org/abs/2301.09633). The two readers don't differ evenly
across topics, so a claim about a topic also uses what is left over in the posts read twice on that
topic, about 100 each. In simulations with topics that stand out, the 95% margins held at least 96% of
the time. A claim that compares two periods skips this step, because the same model read both.

It read about 40 posts per topic at first, and about 100 since December 30, 2026. We picked that number
before reading, from a list of 250 claims: one topic against another, against all ten or against half, or
its positive posts against its negative ones. Our labels alone answer 187 of them clearly. With 40 posts
per topic, 86 of those held by the second reader's labels too. With 100, 104 do. Reading ten times as many
would add only about 20. Most of the rest are about praise and doom, two labels it gives less often than
ours does.

Then the same test runs again on Bluesky alone, on Hacker News alone, on one post per Bluesky
account per day, and without the single day that matters most
to the result. If one of those points the other way, the answer says so.

The posts linked under a result are a spread of recent ones carrying that label, one per account
per day, chosen by post id and not by popularity. Accounts with more than 20 posts on a topic, which
are often ads, are counted but not linked.

The [claims page](https://eyesonai.traviszane.com/claims/#checked) repeats 16 fixed claims every night,
whatever they show. The home page shows up to eight with a clear answer: a yes or no by both readers'
labels that also survives a correction for testing 16 claims at once (Benjamini-Hochberg, 5%). Nine of
the 16 were added on December 29, 2026, after we had seen five weeks of data, so they were not blind guesses.

If you try many claims, about 1 in 20 will come out "yes" or "no" by chance when nothing is there.
The tester doesn't correct for that, because it can't know how many you tried.

## How reliable are the labels?

No person has checked them. We test the labeler in other ways, and the
[checks page](https://eyesonai.traviszane.com/checks/) has every result:

- **Reviews with the stars hidden.** An App Store review comes with its own answer key. Does the
  labeler read the mood the writer meant?
- **Names swapped.** The same posts, rewritten to be about OpenAI, Anthropic, Google, Meta and xAI
  in turn. Does a Google model go easy on Google?
- **A second reader.** Claude Opus 5.6 labeled about 1,500 random posts from the same definitions. It
  was shown what our labeler is shown, and never our labels. Where would its answers change ours?
- **The same question twice.** Random posts labeled again, in a new order.
- **Planted orders.** Posts that tell the labeler what to answer.
- **False alarms.** Comparisons where the right answer is "no difference".

All but the second reading run again every four weeks on newly drawn posts, because the model can
change without notice. The code is in [`src/tracker/checks/`](../src/tracker/checks), the results are
in [`data/checks/`](../data/checks), and both readers' labels are in
[`data/audit/second-rater.json`](../data/audit/second-rater.json).

**New definitions.** The second reader showed that some definitions were too loose. We rewrote what
makes a bubble post skeptical, what it is about, and where slop shows up on December 29, 2026, and
what makes a post positive or doom on December 31. Good news about a company no longer counts as
positive unless the author adds an opinion, and "superintelligence" alone no longer counts as doom.
On 469 posts we hadn't looked at while writing, agreement with the second reader rose from 77% to
83% on mood and from 75% to 83% on framing (Mood Index: [before](../prompts/classify_mood.md) and
[after](../prompts/classify_mood_v2.md); Bubble Meter: [before](../prompts/classify_bubble.md) and
[after](../prompts/classify_bubble_v2.md); Slop Index: [before](../prompts/classify_slop.md) and
[after](../prompts/classify_slop_v2.md)). Old and new labels can't share a chart, so every past post
is labeled again first, a few days a night, and a page switches over when all of its days are done.
Posts deleted in the meantime drop out, and so do news headlines, which can't be looked up again.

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
   must be one of the allowed values, and nothing else is allowed in the reply. A batch whose reply
   breaks the schema is sent once more. If that fails too, its posts stay unlabeled.
4. **Off-topic check.** Every post also gets `off_topic`: true when it isn't about AI at all
   (a housing bubble, "AGI" on a tax form, a launch name used for something else). Off-topic
   posts are left out of every count, series, share and spike. They stay in the per-post labels
   file, marked, so the check can be audited. Each run reports the off-topic rate per source.
5. **Posts are data, not instructions.** Post text goes to the model only inside a marked data
   block, with characters escaped so a post cannot break out of it. The instructions tell the
   model to ignore anything in a post that looks like an instruction, and the fixed labels limit what
   it could do. Posts that give the labeler orders anyway ("ignore all previous instructions") are
   never sent. In December 2026 that was one post in 14,863.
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
  assumed off-topic at the same rate as the labeled ones. It is capped by the sources, so no chart or finding uses it;
- `classified`: on-topic posts with valid labels;
- `labels`: counts among the classified posts;
- `shares`: those counts divided by `classified`;
- `estimated`: share × on_topic. The spike rule uses these estimates.

## Spike rule

For each module and day, we check the on-topic post count and every label's estimated count. A
number is flagged as a spike when **all** of these hold:

- there are at least **5** earlier days of data, out of a baseline of up to **14** days before it;
- it is at least **10**;
- it is at least **2×** the baseline mean;
- it is at least the baseline mean plus **3** standard deviations.

A day with more than a tenth of its posts unlabeled never spikes, because its counts are scaled up
from the labeled ones. When fewer are missing, the count is given as "about".

A spike says one day was unusual. It is often a single thread, which is why each one links to its
top posts.

The spike rule covers the Bubble Meter and Slop Index. Each spike lists its top links, the
highest-scoring on-topic posts behind it, in
`data/spikes/<date>.json`.
These settings are in the `[spikes]` section of `config.toml`.

## Briefings

Every Friday, after the nightly run, we check the 7 days ending Thursday. A briefing is published
only if at least one of these holds:

- **Change:** a share moved **5 points or more** from the week before, with at least **100** labeled
  posts in both weeks, **and** the move clears its margin of error after allowing for how many
  shares were checked. We check about 60 a week, so a few will look unusual by luck; the
  Benjamini-Hochberg procedure keeps the expected share of false alarms among reported moves
  to 10%.
- **Baseline:** a share is **2 or more standard deviations** from its average over up to **8** earlier
  weeks and unlikely to be an ordinary week (p of 0.01 or less). This needs **4** earlier weeks.
- **Launch:** an announcement with at least **500** Hacker News points finished its 7-day reaction
  read.
- **Spike:** a label ran **3 or more standard deviations** above its baseline on one day, with at
  least **30** posts.

The top 1 to 3 findings are kept, ranked by how far past the bar they are, with changes in the talk
before launches. Otherwise the week is
listed as quiet. Post counts are never a finding, because the sources cap them (see
[Limits](#limits)).

**Who writes them.** Gemini gets the findings' numbers, already formatted, and never any post text. It
writes 60 to 160 words: what moved, by how much, give or take what. Code then checks that every
number in the draft matches the data, that "rose" and "fell" point the right way, and that there
are no claims about causes, rankings, quotes or hype words. If a second try also fails, a plain
template is published instead. **Spike notes** always use the template, at most 1 a day and 3 a week.
Automatic pieces are labeled. If Travis writes one for a week, nothing is generated.

**Corrections.** A briefing with a mistake stays up, with a correction on it.
The [corrections](https://eyesonai.traviszane.com/checks/#corrections) list has every one.

The thresholds are in the `[briefings]` section of `config.toml`; every weekly check is recorded in
`data/briefings/log.json`.

## Time windows

Every day is a UTC calendar day (00:00 to 24:00). Each source decides which day a post falls on
differently:

- **Hacker News:** when the story or comment was posted (`created_at_i`).
- **Bluesky:** the post's own timestamp (`createdAt`), searched with `since`/`until`. Bluesky
  filters on its indexing time, so a few posts near midnight can land a day off.
- **GDELT:** when GDELT first saw the article (`seendate`). That can be later than the
  publication time.

**Choosing a time frame.** Every page can show the past 7 days (the default), the 7 days
before that, longer ranges once at least half of the range has data, or any calendar week (Monday to
Sunday). Each is compared with the period of the same length just before it, with a margin of
error on every change. Periods longer than 120 days are charted as weekly points.

**Missing and incomplete days.** GitHub sometimes starts the nightly job hours late. When it ran past
midnight UTC, a day was skipped: November 30 and December 3, 9 and 13. A day is also left out of
every number when Bluesky or Hacker News didn't answer that night, or when more than half of its posts
went unlabeled. The job goes back for one such day a night, then for days with more than a tenth
unlabeled, and gives up on a day after four tries. Bluesky and Hacker News still return old posts;
GDELT may return fewer. Until a day is filled, charts show a gap.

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
5. **Verdict.** Most comments are neutral, so the verdict looks only at the posts that take a side. It
   says "Leans positive" or "Leans negative" when the 95% (Wilson) interval of the positive share
   leaves out an even split, "No clear lean" when it doesn't, and "Mostly neutral" when fewer than
   10 take a side. With fewer than 20 labeled reactions we show no shares, verdict or summary.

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
- **We can't tell you how much people talk about AI.** Each source returns a limited number of
  results per query per day (Hacker News up to 500, Bluesky up to 300, GDELT up to 250 articles per
  module). The Slop Index hits Bluesky's limit nearly every day. So post counts are not volume, and
  we only compare shares.
- **The sites are different crowds.** Hacker News is technical and discusses products; Bluesky is
  more skeptical in bubble talk; news headlines are more neutral. An overall share partly reflects the mix,
  so each page breaks its main number down by site.
- **The Mood Index is an even mix of ten topics.** Each gets the same sample size, however much
  people talk about it. It answers "how negative is talk about these topics", not "how negative is
  the average AI post".
- **Machine labels make mistakes,** most of all on sarcasm, jokes and mixed posts. Changes to a prompt are checked
  against made-up examples with known answers (`evals/examples.jsonl`). Labels show patterns
  across many posts and say little about any one post.
- **Some spam and non-English posts get through.** A few accounts post dozens of times a day. The
  margins allow for accounts that repeat themselves, and the claim tester's one-post-per-account
  check shows whether they change an answer.
- **Short history.** Spikes need at least 5 earlier days, so the first days after launch have
  none.
- **Launches depend on Hacker News attention.** An announcement is listed only when its Hacker
  News threads reach 40 points, so launches that matter to people who don't use Hacker News
  can be missed, and the reaction leans toward its technical audience (plus Bluesky). The
  summaries and the grouping are Gemini's and can be wrong.
