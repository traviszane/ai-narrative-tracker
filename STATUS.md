# Status: site and research upgrade (started 2026-12-24)

Goal (Travis): best UX and menu, the most robust research and descriptions, no AI-slop prose,
and an interactive way to test ideas against the data. Impressive to a top AI startup founder.

## Audit findings
- Briefing headline moves (e.g. Meta AI 31.9% -> 45.4%) are about 1.8-2.1 standard errors with ~60
  measures checked weekly: inside the noise. No margins of error anywhere.
- "In the news" is overstated: GDELT is ~3% of the mood sample. Bluesky is ~77%.
- Slop (and partly Bubble) post counts hit the per-query cap, so they are not a volume measure.
- Missing days (Nov 30, Dec 3, 9, 13: cron ran late, past midnight UTC); charts hide the gaps.
- "Slop complaints": ~10% of those posts are positive. About page says Travis writes every week.
- No published label accuracy. Launch verdicts can rest on 10 posts.

## Plan
1. [x] `stats.py`: day-clustered margins, difference tests, false-discovery control
2. [x] Collector heals missed days; gaps shown in charts
3. [x] Second-rater label check, published in Method
4. [x] Briefings: only moves that clear the noise; clean names; corrections on old ones
5. [x] "Test a claim" page (free text + builder, permalinks, robustness checks, sample posts)
6. [x] Menu, home, module pages, launches list
7. [x] Copy pass, Method, About, README, AGENTS
8. [x] Shipped and verified live 2026-12-25. The nightly run filled Nov 30 and published the first briefing under the new rule on 2026-12-25; Dec 3, 9, 13 follow one per night.
9. [x] Private labeling page: 100 posts (40 Mood, 40 Bubble, 20 Slop) from Nov 28 to Dec 24, drawn 2026-12-25
10. [ ] Travis labels them (double-click `Label posts.command`), then says "publish my labels":
    run `.venv/bin/python -m tracker.human_check --publish`, read the Method text, commit, push.
    Then check whether the skeptic caution on the Bubble page should use his labels. Don't reveal the
    model's labels to him before he finishes, and don't delete `data/raw/human-check/`.
