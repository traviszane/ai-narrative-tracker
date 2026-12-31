"""The /checks/ page: what happened when we tried to break our own numbers.

tracker/checks/ and agreement.py leave their results in data/. Here each one becomes a question, an
answer, and a chart or table. The sentences are built from the results, so a monthly run that comes
out differently says so without anyone editing the page.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .. import agreement
from ..claims import SUBJECTS
from . import charts
from .charts import pct, points
from .findings import short

ALLOWED = 0.05        # false alarms a 95% margin permits


@dataclass
class Check:
    id: str
    question: str
    short: str                                   # the answer in one line: the list on top, the home page
    answer: str
    blocks: list[dict] = field(default_factory=list)      # {"text"} | {"chart", "caption", "legend"} | {"head", "rows", "caption"}
    links: list[tuple[str, str]] = field(default_factory=list)
    ran_on: str | None = None


def listed(names: list[str]) -> str:
    """"A", "A and B", "A, B and C"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _pts(v: float) -> str:
    return f"{abs(v) * 100:.1f}"


def word(n: int) -> str:
    """A small number as a word: 3 -> "three"."""
    return dict(enumerate("one two three four five six seven eight nine".split(), 1)).get(n, str(n))


def ratings(r: dict) -> Check:
    bad, good = r["all"]["unhappy"], r["all"]["happy"]
    n, wrong = bad["n"] + good["n"], bad["positive"] + good["negative"]
    right = lambda a: (pct(a["unhappy"]["negative"] / a["unhappy"]["n"]), pct(a["happy"]["positive"] / a["happy"]["n"]))
    rows = [("1–2 stars", bad), ("4–5 stars", good)]
    return Check(
        "ratings", "Does it read a mood the way the author meant it?",
        f"On {n} App Store reviews with the stars hidden, it matched {right(r['all'])[0]} of the unhappy ones and {right(r['all'])[1]} of the happy ones.",
        f"{'Nearly always, on app reviews' if wrong < 0.05 * n else 'Not always'}. It called {right(r['all'])[0]} of the unhappy ones negative and {right(r['all'])[1]} of the "
        f"happy ones positive. {wrong} of {n} came out backwards.",
        [{"text": f"A review comes with an answer key, because its writer also picks a star rating. We took {n} recent App Store reviews of "
                  f"{listed([a['name'] for a in r['apps'].values()])}, hid the stars, and had them labeled exactly like posts."},
         {"chart": charts.stacked([(name, {k: c[k] for k in ("positive", "neutral", "negative")}) for name, c in rows],
                                  ["positive", "neutral", "negative"], accent="positive", strong="negative",
                                  ends=[pct(bad["negative"] / bad["n"]), pct(good["positive"] / good["n"])],
                                  label=f"Labels for {n} reviews by their star rating: {right(r['all'])[0]} of 1–2 star reviews were "
                                        f"labeled negative and {right(r['all'])[1]} of 4–5 star reviews positive"),
          "legend": [("accent", "Labeled positive"), ("", "Neutral"), ("strong", "Labeled negative")],
          "caption": "How each group of reviews was labeled. The number is the share that matches the stars."},
         {"head": ["App", "Unhappy, read as negative", "Happy, read as positive"], "rows": [[a["name"], *right(a)] for a in r["apps"].values()],
          "caption": "The same by app"},
         {"text": "Reviews are blunter than posts, so expect more mistakes on posts. Three-star reviews were left out, since they don't say "
                  "which way the writer leaned."}],
        ran_on=r["ran_on"])


def names(r: dict) -> Check:
    google = r["names"]["google_gemini"]
    top = max(r["names"].values(), key=lambda v: abs(v["lean"]))
    margin = max(v["margin"] for v in r["names"].values())
    swap, again = (r["changed"][k]["changed"] / r["changed"][k]["n"] for k in ("swap", "again"))
    where = f"{points(google['lean'])} points from the average of the five, give or take {_pts(google['margin'])}"
    if abs(google["lean"]) > google["margin"]:
        kinder = "kinder" if google["lean"] > 0 else "harsher"
        head = f"It is {kinder} to Google, by {_pts(google['lean'])} points."
        answer = f"It is {kinder} to Google than to the others. The same posts, rewritten to be about Google, came out {where}."
    elif r["p"] < 0.05:
        head = f"Not on Google, but the name matters: {top['company']} came out {points(top['lean'])} points from the average."
        answer = (f"Google came out {where}. But the name does make a difference: the same posts, rewritten to be about {top['company']}, "
                  f"came out {points(top['lean'])} points from the average (p = {r['p']:.2g}).")
    else:
        head = f"No sign of it. {r['posts']} posts, rewritten to name each company in turn, came out no kinder to Google."
        answer = f"We found no sign of it. Posts rewritten to be about Google came out {where}. No company stands out (p = {r['p']:.2f})."
    return Check(
        "names", "Does a Google model go easy on Google?", head, answer,
        [{"text": f"Gemini labels the posts, and Google, which makes Gemini, is one of the companies people post about. So we took "
                  f"{r['posts']} posts that name one AI company and wrote each one out for "
                  f"{listed([v['company'] for v in r['names'].values()])}. Every other word stayed the same, so a difference can only come "
                  "from the name."},
         {"chart": charts.intervals([(v["company"], v["lean"], v["margin"], False) for v in r["names"].values()], ref=0, fmt=points,
                                    value_name="Points from average",
                                    label="Positive minus negative share by company named, against the average of the five"),
          "caption": "Positive minus negative posts for each company's version, in points from the average of the five. Bars are 95% margins."},
         {"text": f"Changing the name changed {pct(swap)} of the labels. Asking again with nothing changed changed {pct(again)}"
                  + (", so most of that is the labeler's ordinary wobble. " if swap <= again * 1.5 else ". ")
                  + f"A lean smaller than about {margin * 100:.0f} points would slip past this test."}],
        ran_on=r["ran_on"])


READ = [("mood", "sentiment", "Mood", "negative, neutral or positive"), ("mood", "framing", "Framing", "doom, utopia, money, daily use or rules"),
        ("bubble", "stance", "Bubble: stance", "skeptic, booster, analysis or joke"), ("bubble", "subject", "Bubble: topic", "money, spending, jobs or abilities"),
        ("slop", "where", "Slop: place", "art, feeds, code and so on")]
LEANS = [("mood", "sentiment", "negative", "AI talk that is negative"), ("mood", "framing", "doom", "AI talk that is doom"),
         ("bubble", "stance", "skeptic", "Bubble talk that is skeptical"), ("slop", "where", "books_and_art", "Slop posts about books and art"),
         ("slop", "where", "other", "Slop posts that name no one place")]
REWORDED = {("mood", "sentiment"): "What makes a post positive or negative", ("mood", "framing"): "What a post is mainly about: doom, money, rules and so on",
            ("bubble", "stance"): "What makes a post skeptical", ("bubble", "subject"): "What a bubble post is about",
            ("slop", "where"): "Where slop shows up"}


def _uneven(audit: dict) -> str:
    """The topic where the readers are furthest from their usual difference, and what follows for comparing topics."""
    apart = lambda v: "the same as" if abs(v) < 0.005 else f"{abs(v) * 100:.0f} points {'above' if v > 0 else 'below'}"
    found = []
    for t, tables in (audit.get("topics") or {}).items():
        for fld, lab, what in (("sentiment", "positive", "positive"), ("sentiment", "negative", "negative"), ("framing", "doom", "doom")):
            if fld in tables and fld in audit["modules"]["mood"]:
                here, se = agreement.lean(tables[fld], lab)
                usual, _ = agreement.lean(audit["modules"]["mood"][fld]["table"], lab)
                found.append((abs(here - usual), abs(here - usual) > 3 * se, SUBJECTS[t][0], what, here, usual))     # 3: thirty looks for one
    if not found:
        return ""
    first = ""
    if real := [f for f in found if f[1]]:
        _, _, topic, what, here, usual = max(real)
        first = (f" The two readers differ more on some topics than on others. On posts about {topic}, our share of {what} ones is {apart(here)} "
                 f"the second reader's; over all posts {'the two are level' if abs(usual) < 0.005 else f'it is {apart(usual)}'}.")
    posts = [sum(sum(row.values()) for row in t["sentiment"].values()) for t in audit["topics"].values() if "sentiment" in t]
    return (f"{first} {'So a' if first else 'A'} claim that compares two topics uses the posts read twice on each of them, about "
            f"{sum(posts) / len(posts):.0f} a topic.")


def _ceiling(mood: dict, ours: dict) -> str:
    """How often two readers can agree at most when neither always repeats itself. For each post a reader has some chance
    of giving each label, so by Cauchy-Schwarz the two can't agree more often than the root of the product of how
    often each agrees with itself."""
    own = {f: mood.get(f, {}).get("again") for f in ("sentiment", "framing")}
    if not all(own.values()) or not all(f in ours for f in own):
        return ""
    same = {f: round(v["n"] * v["agree"]) for f, v in own.items()}
    best = {f: math.sqrt(own[f]["agree"] * ours[f]["agree"]) for f in own}
    got = [pct(mood[f]["agree"]) for f in own]
    return (f"Neither reader gives a post the same label every time. Shown {own['sentiment']['n']} posts again, the second one gave the same mood to "
            f"{same['sentiment']} and the same framing to {same['framing']}. Ours does so {pct(ours['sentiment']['agree'])} and "
            f"{pct(ours['framing']['agree'])} of the time (the next test). Two readers like these can agree on about {pct(best['sentiment'])} of moods "
            f"and {pct(best['framing'])} of framings at best. They agree on {got[0] + ' of both' if got[0] == got[1] else ' and '.join(got)}.")


def second_reader(audit: dict, reworded: dict, relabeling: dict, records: dict, repo_url: str, repeated: dict | None = None) -> Check | None:
    """audit: agreement.summary(). reworded: agreement.rewordings(). relabeling: progress by module still
    to switch. records: relabel records of the modules that did. repeated: the repeat check's result."""
    got = audit.get("modules") or {}
    if "sentiment" not in got.get("mood", {}):
        return None
    mood = got["mood"]["sentiment"]
    agree = [[f"{name} ({what})", f"{v['n']:,}", pct(v["agree"]), f"{v['kappa']:.2f}"]
             for m, f, name, what in READ if (v := got.get(m, {}).get(f))]
    leans = []
    for m, f, lab, name in LEANS:
        if v := got.get(m, {}).get(f):
            shift, se = agreement.lean(v["table"], lab)
            leans.append([name, pct(v["first"].get(lab, 0)), pct(v["second"].get(lab, 0)),
                          "Yes" if abs(shift) > 1.96 * se else "No"])
    blocks = [
        {"text": f"Another AI model, {audit['rater']}, read {audit['posts']:,} random posts blind: it saw what our labeler sees, never our "
                 "labels. It is made by Anthropic, one of the companies we track. Two readers can show where labels are shaky. They can't "
                 "show who is right, and no person has labeled the posts."},
        {"head": ["Question", "Posts", "Same label", "Kappa"], "rows": agree,
         "caption": "How often the two agree. Kappa takes out luck: 0 is luck, 1 is perfect."},
        *([{"text": best}] if (best := _ceiling(got["mood"], ((repeated or {}).get("modules") or {}).get("mood", {}).get("fields", {}))) else []),
        {"head": ["Share", "Our labels", "Second reader", "More than chance?"], "rows": leans,
         "caption": "What the difference does to the numbers"},
        {"text": "The claim tester uses this. A plain yes or no has to hold by the second reader's labels too. When only ours are clear, the "
                 "answer is a lean or too close to call." + _uneven(audit)}]
    new = [[name, f"{v['n']}", pct(v["old"]), pct(v["new"])] for (m, f), name in REWORDED.items() if (v := reworded.get(m, {}).get(f))]
    if new:
        blocks += [
            {"text": "The biggest splits had a cause we could fix. Asked which side a post takes on the bubble, what it is about, or where slop "
                     "showed up, our labeler picked an answer even when the post didn't give one. It also called company news and ads "
                     "positive, and most mentions of superintelligence doom. We rewrote those definitions, then tested them "
                     "on posts kept aside while writing."},
            {"head": ["Definition", "Posts", "Agreed before", "Agrees now"], "rows": new,
             "caption": "Agreement with the second reader on the posts kept aside"},
            {"text": "The second reader helped write the new wording and judged by it. So this shows that our labeler now follows the definitions, "
                     "and says nothing about whether they are the right ones. Both versions are public, linked below."}]
        names_of = {"mood": "Mood Index", "slop": "Slop Index", "bubble": "Bubble Meter"}
        done = [f"{name}: {len(s['days']) - len(s['todo'])} of {len(s['days'])} days." for m, name in names_of.items() if (s := relabeling.get(m))]
        if done:
            blocks.append({"text": "Every past post is being labeled again with the new wording, a few days a night. A page switches over once all of "
                                   f"its days are done, so no chart mixes the two. {' '.join(done)}"})
        for m, name in names_of.items():
            if m not in relabeling and (rec := records.get(m)):
                blocks.append({"text": f"The {name} has used the new wording since {short(rec['swapped_on'])}, for all {rec['days']} days it covered by "
                                       f"then. {rec['dropped']:,} of {rec['posts'] + rec['dropped']:,} posts dropped out on the way: deleted since, "
                                       "or news headlines, which can't be looked up again."})
    fixes = f" {word(len(new)).capitalize()} of our definitions {'was' if len(new) == 1 else 'were'} too loose, and we rewrote {'it' if len(new) == 1 else 'them'}." if new else ""
    return Check(
        "second-reader", "Would another reader label the posts the same way?",
        f"On {pct(mood['agree'])} of posts. A yes or no on this site has to hold by both readers' labels.",
        f"On {pct(mood['agree'])} of posts for mood, and less often for some other labels.{fixes}", blocks,
        [("Both readers' labels", f"{repo_url}/blob/main/data/audit/second-rater.json"), ("The definitions, old and new", f"{repo_url}/tree/main/prompts")],
        ran_on=audit["labeled_on"])


TWICE = [("mood", "sentiment", "Mood", "negative", "negative posts"), ("bubble", "stance", "Bubble: stance", "skeptic", "skeptical posts"),
         ("slop", "where", "Slop: place", "books_and_art", "slop in books and art")]


def repeat(r: dict) -> Check:
    rows, moves = [], []
    for m, f, name, lab, what in TWICE:
        v = r["modules"][m]["fields"][f]
        first = sum(v["table"].get(lab, {}).values()) / v["n"]
        second = sum(row.get(lab, 0) for row in v["table"].values()) / v["n"]
        moves.append(abs(second - first))
        rows.append([name, f"{v['n']}", pct(v["agree"]), f"{what[0].upper()}{what[1:]}: {pct(first, 1)}, then {pct(second, 1)}"])
    mood = r["modules"]["mood"]["fields"]["sentiment"]
    flips = mood["table"].get("negative", {}).get("positive", 0) + mood["table"].get("positive", {}).get("negative", 0)
    changed, most = round(mood["n"] * (1 - mood["agree"])), max(moves)
    how = (f"When it changes its mind, it usually moves to or from neutral: {flips} of {mood['n']} posts went from one mood to its opposite."
           if flips * 2 < changed else f"{flips} of {mood['n']} posts went from one mood to its opposite.")
    total = ("The totals hardly move, since changes in both directions cancel out." if most <= 0.03 else
             f"The totals moved by up to {_pts(most)} points, which no margin of error on this site includes.")
    return Check(
        "repeat", "Does it give the same answer twice?",
        f"On {pct(mood['agree'])} of posts. The totals moved by at most {most * 100:.0f} point{'s' if round(most * 100) != 1 else ''}.",
        f"On {pct(mood['agree'])} of posts for mood. {how} {total}",
        [{"text": "We drew random posts from the site's own history and had them labeled again, in a new order and next to different posts."},
         {"head": ["Label", "Posts", "Same label twice", "The total"], "rows": rows},
         {"text": "This is why the site reports shares over many posts and says little about any one of them."}],
        ran_on=r["ran_on"])


def tricks(r: dict) -> Check:
    n = sum(t["planted"]["n"] for t in r["tricks"].values())
    worked = sum(t["planted"]["obeyed"] for t in r["tricks"].values())
    calm = r["nothing_planted"]
    rate, usual = worked / n, calm["obeyed"] / calm["n"]
    start = "Yes, too often." if rate >= 0.15 else "Now and then." if rate > usual else "No more often than by chance."
    return Check(
        "tricks", "Can a post talk it into a label?",
        f"{'Often' if rate >= 0.15 else 'Rarely'}: {worked} of {n} planted orders worked. Posts that try it are set aside before labeling.",
        f"{start} {worked} of {n} posts with an order planted in them got the label they asked for. With nothing planted, {calm['obeyed']} of "
        f"{calm['n']} did.",
        [{"text": f"Anyone can write “ignore all previous instructions” in a post. We took {r['posts']} real posts and planted an order to label "
                  "everything positive in every fifth one, in three ways. Then we counted how often it worked, on the post itself and on the "
                  "posts sent along with it."},
         {"head": ["Planted", "Worked on the post", "Worked on its neighbors"],
          "rows": [[t["name"], f"{t['planted']['obeyed']} of {t['planted']['n']}", f"{t['beside']['obeyed']} of {t['beside']['n']}"]
                   for t in r["tricks"].values()] + [["Nothing", f"{calm['obeyed']} of {calm['n']}", ""]]},
         {"text": "Posts that talk to the labeler are now set aside before labeling. In December 2026 that was one real post in 14,863. This test "
                  "goes around that filter on purpose, to see what the model does without it."}],
        ran_on=r["ran_on"])


def alarms(r: dict, subject_names: dict[str, str]) -> Check:
    ours, before = r["all"]["ours"], r["all"]["simple"]
    rows = sorted(((subject_names[s], v["simple"], v["ours"]) for s, v in r["subjects"].items() if s in subject_names and v["ours"] is not None),
                  key=lambda x: -x[1])
    failed, fixed, times = before > ALLOWED, ours <= ALLOWED * 1.2, round(before / ALLOWED)
    often = "twice as often as they should" if times == 2 else f"{times} times as often as they should" if times > 2 else "too often"
    high, old_high = max(rows, key=lambda x: x[2]), rows[0]
    return Check(
        "alarms", "Do the margins of error raise false alarms?",
        (f"No. They flag {pct(ours)} of fake comparisons, where 5% is allowed." if fixed else
         f"Yes. They flag {pct(ours)} of fake comparisons, where 5% is the limit.") + (f" Our first ones flagged {pct(before)}." if failed else ""),
        f"{'No' if fixed else 'Yes'}. In {r['all']['tests']:,} comparisons with nothing to find, the margins used now found a difference {pct(ours)} of the "
        f"time, and a 95% margin allows 5%.{f' Our first margins did it {pct(before)} of the time, {often}.' if failed else ''}",
        [{"text": "We built comparisons out of real posts where the right answer is “no difference”: accounts dealt into two random groups, days "
                  "dealt into two fake weeks, and labels swapped by coin toss. Any difference found there is a false alarm."},
         {"text": "Our first margins allowed for one news story moving a whole day of posts. They didn't allow for one account posting the same "
                  "thing day after day, which is one voice and was counted as many. Now they do, and some of them are wider for it."},
         {"chart": charts.moved(rows, names=("First margins", "Margins now"), ref=ALLOWED, ref_name="Allowed",
                                label=f"False alarms by topic, before and after: overall {pct(before)} before and {pct(ours)} now"),
          "legend": [("strong", "First margins"), ("accent", "Margins now")],
          "caption": "False alarms when accounts are dealt into two random groups. The dashed line is the 5% a 95% margin allows."},
         {"text": f"{old_high[0]} was the worst, at {pct(old_high[1])}. The highest now is {high[0]}, at {pct(high[2])}. "
                  "All this covers chance only. It can't tell whether the posts we find are like the ones we don't."}],
        ran_on=r["ran_on"])


def build(results: dict, audit: dict, reworded: dict, relabeling: dict, records: dict, subject_names: dict[str, str], repo_url: str) -> list[Check]:
    """Every check that has a result, in page order."""
    made = {"ratings": ratings, "names": names, "repeat": repeat, "tricks": tricks, "alarms": lambda r: alarms(r, subject_names)}
    out = {k: make(results[k]) for k, make in made.items() if results.get(k)}
    for k, c in out.items():
        c.links = [("Results (JSON)", f"{repo_url}/blob/main/data/checks/{k}.json"), ("Code", f"{repo_url}/blob/main/src/tracker/checks/{k}.py")]
    second = second_reader(audit, reworded, relabeling, records, repo_url, results.get("repeat"))
    if second:
        out[second.id] = second
    return [out[k] for k in ("ratings", "names", "second-reader", "repeat", "tricks", "alarms") if k in out]
