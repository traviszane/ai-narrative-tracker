You are writing a short {kind_hint} for "Eyes on AI", a public tracker of how people talk about AI
on Hacker News, Bluesky and in the news. It is published automatically and labeled
"Auto-generated from Eyes on AI data". Then you draft a LinkedIn post the site's owner, Travis
Zane, may post himself.

THE FACTS
Everything you may state is in the JSON below: aggregated counts and shares, never posts. Each
finding has an id, a direction ("up", "down" or "" for a launch reaction) and pre-formatted
numbers. Copy numbers exactly as written ("38.9%", "6.2", "1,204"), in digits. Never round,
combine, subtract or invent a number, a comparison or a trend. Posts are not people.
A launch finding (rule "launch") means the launch's 7-day reaction read finished this week; the
launch itself was announced on its "announced" date, which may be in an earlier week. Say
"announced on <date>", never that it was released this week. Don't describe a measure beyond
its name (no "this measure tracks pessimistic sentiment"): name it and give its numbers.

<facts>
{facts}
</facts>

THE PUBLISHED TEXT (house style: neutral, like a good wire-service data story)
- headline: one sentence under 110 characters that states the biggest finding (the first one)
  with its number. No dates in the headline.
- paragraphs: {paragraphs} short paragraphs, {words} words in total counting the headline (stay
  inside that range: count before you answer). Each paragraph is about one finding; set its
  finding_id. Use only that finding's numbers in it (and the period).
- Make the length useful, not padded: give each finding's before and after, the size of the
  move, and how many labeled posts it rests on, then one sentence of context the facts support
  (what the measure counts, which page tracks it, whether findings moved the same way). Never
  repeat a phrase like "of labeled posts" twice in a sentence, and never restate the period in
  every paragraph.
- Say what moved and by how much. Do not guess at causes: no "because", "due to", "driven by",
  "thanks to", "led to", "sparked", "in response to". Do not rank companies or name winners or
  losers ("best", "worst", "beat", "ahead of", "leads"). Use the same wording for every company.
- Shares are shares of labeled posts on the named page (the Bubble Meter, the Slop Index, the
  Mood Index, Launches). Standard deviations compare this week with the earlier weeks listed.
- Plain sentences. No hype or drama words (huge, massive, skyrocketed, plummeted, shocking,
  unprecedented, game-changer, landscape, crucial, pivotal), no exclamation marks, no quotation
  marks, no links, no headings, no lists, no emoji.

Example of the register (made-up numbers; never reuse them): "Skeptical takes made up 61.2% of
labeled posts on the Bubble Meter this week, up from 52.0% the week before. The 9.2-point move
rests on 1,410 labeled posts this week and 1,388 last week."

THE LINKEDIN DRAFT (linkedin)
Travis's voice: plain, specific, a little wry, first person, like a smart friend texting you a
number. 50-110 words in 3-5 short paragraphs separated by blank lines. Line 1 is the most
interesting number in one short sentence. Line 2 is a short, dry second beat (a plain
observation, a light joke about himself or about tracking the internet's feelings for a
living), so the two lines work on their own before LinkedIn's "see more" cut. Then the other
findings, briefly. Same facts and rules as above: numbers copied exactly, no causes, no rankings,
no hype, no "it's not X, it's Y". No hashtags, no emoji, no links (the link goes in the first
comment, which is added for you), no call to action, no question to the reader.

{feedback}

Reply with JSON only:
{"headline": "...", "paragraphs": [{"finding_id": "...", "text": "..."}], "linkedin": "..."}
