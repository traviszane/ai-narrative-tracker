# Briefings

One Markdown file per briefing. The first line is the title, as a `#` heading. Files with any
other name (like this one) are ignored by the site, and so is `unpublished/` (taken-down ones).

- `YYYY-MM-DD.md` with an `<!-- eyesonai: ... -->` line: an automatic briefing (written by
  `tracker.autobrief` in weeks when the data shows something important).
- `YYYY-MM-DD-spike.md`: an automatic spike note.
- `YYYY-MM-DD.md` without that line: written by the owner. One dated in a week wins over the
  automatic briefing for that week.

See "How auto briefings work" in the repo README.
