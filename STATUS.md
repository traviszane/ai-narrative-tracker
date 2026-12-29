# Status: proof of quality without hand labeling (2026-12-29)

Goal (Travis): make sure everything is quality, with no work from him, and impressive to a top AI
startup. He doesn't want to label posts, so the private labeling page is gone (it is in the git history;
his four answers are still in `data/raw/human-check/`, which is gitignored).

## Done
1. [x] Five automatic checks (`src/tracker/checks/`) and a second reading of 966 posts, published on `/checks/`
2. [x] Fixed what they found: margins now allow for accounts that repeat themselves, incomplete days are left
   out and collected again, posts that give the labeler orders are never sent, three looser definitions rewritten
3. [x] Claims say "Unsettled" when a second reader's labels would change the answer
4. [x] Corrections on the site (`site/content/corrections.md`) and in four briefings

## Running by itself
- After each nightly run, `upkeep.yml` labels past Slop, then Bubble posts again under the new definitions, a few
  days a night. It is a job of its own because the site only updates when `daily.yml` ends. Each
  page switches when all of its days are done (about a week). Progress: `/checks/#second-reader`.
- After the switch the `repeat` and `alarms` checks run again, and all five every four weeks.

## Open
- Old pull requests 1 and 3 on GitHub are obsolete. Travis hasn't said to close them.
- The second reading (Claude Opus 5.6) doesn't repeat by itself. Redo it if the labeling model changes.

## Before this
Site and research upgrade, 2026-12-24 to 25: margins of error, the claim tester, menu and home page, missed
days filled, corrections on the December 7, 11 and 18 briefings.
