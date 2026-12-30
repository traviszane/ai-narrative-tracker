# Status: the second reader has read 100 posts per topic (2026-12-30)

Goal (Travis): make sure everything is quality, with no work from him, and impressive to a top AI
startup. The site must not look weak or pointless: no "Unsettled". He doesn't want to label posts, so the private labeling page is gone (it is in the git history;
his four answers are still in `data/raw/human-check/`, which is gitignored).

## Done
1. [x] Five automatic checks (`src/tracker/checks/`), published on `/checks/`
2. [x] Fixed what they found: margins now allow for accounts that repeat themselves, incomplete days are left
   out and collected again, posts that give the labeler orders are never sent, three looser definitions rewritten
3. [x] Corrections on the site (`site/content/corrections.md`) and in four briefings
4. [x] "Unsettled" is gone. A plain yes or no holds by both readers' labels; otherwise it is a lean or too close to call
5. [x] The second reader has labeled 1,540 posts, about 100 for each of the ten topics (it was 40). Of 187 topic claims that are
   clear by our labels, 104 now hold by both readers (it was 86). `python -m tracker.second_reader` repeats this
6. [x] It had been shown 133 long posts cut short. It has read them in full since; no nightly claim changed
7. [x] 16 standing claims, 10 of them with a clear answer. The home page shows the first 8 of those

## Running by itself
- After each nightly run, `upkeep.yml` labels past Slop, then Bubble posts again under the new definitions, a few
  days a night. It is a job of its own because the site only updates when `daily.yml` ends. Each
  page switches when all of its days are done (about a week). Progress: `/checks/#second-reader`.
- After the switch the `repeat` and `alarms` checks run again, and all five every four weeks.

## Open
- Old pull requests 1 and 3 on GitHub are obsolete. Travis hasn't said to close them.
- What keeps the other 83 topic claims a lean is how "positive" (38) and "doom" (29) are defined. Our labeler gives both more
  often than the second reader. Ten times as many posts would settle about 20 more; a tighter definition in
  `prompts/classify_mood.md` (AGENTS.md, "Change a definition") is what would help. Not started: needs Travis's go-ahead.
- The second reading (Claude Opus 5.6) doesn't repeat by itself. Redo it if the labeling model changes.

## Before this
Site and research upgrade, 2026-12-24 to 25: margins of error, the claim tester, menu and home page, missed
days filled, corrections on the December 7, 11 and 18 briefings.
