"""Test a claim: the counts table, verdicts, and that the browser's copy of the math and the wording
gives the same answers as Python (run side by side in node)."""

import json
import random
import shutil
import subprocess
from datetime import date, timedelta

import pytest

from tracker import claims as C

from conftest import REPO

START = date(2026, 11, 1)
NODE = shutil.which("node")
JS = REPO / "site" / "static" / "claims.js"


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    """40 days of made-up labels, with one day missing."""
    root = tmp_path_factory.mktemp("data")
    rng = random.Random(3)
    for module in ("mood", "bubble", "slop"):
        folder = root / "labels" / module
        folder.mkdir(parents=True)
        for n in range(40):
            if n == 17:
                continue
            day = (START + timedelta(days=n)).isoformat()
            rows = []
            for k in range(60):
                src = "hn" if k % 4 == 0 else "bluesky"
                topic = ["openai", "agi", "ai_jobs"][k % 3]
                neg = 0.75 if topic == "agi" else 0.35
                labels = {"sentiment": "negative" if rng.random() < neg else rng.choice(["neutral", "positive"]),
                          "framing": rng.choice(["doom", "utopia", "economic", "everyday"])}
                if module == "bubble":
                    labels |= {"stance": rng.choice(["skeptic", "skeptic", "booster"]), "subject": "jobs"}
                if module == "slop":
                    labels |= {"where": rng.choice(["code", "feeds"])}
                url = f"https://bsky.app/profile/user{k % 20}.example/post/{n}-{k}" if src == "bluesky" else f"https://n/{n}-{k}"
                rows.append({"id": f"{module}:{n}:{k}", "source": src, "url": url, "off_topic": k == 59, "labels": labels,
                             "text": "PLANTED", **({"topics": [topic]} if module == "mood" else {})})
            (folder / f"{day}.json").write_text(json.dumps(rows))
    (root / "audit").mkdir()
    twice = [{"module": "bubble", "first": {"stance": a}, "second": {"stance": b}}
             for a, b in [("skeptic", "skeptic"), ("skeptic", "analysis"), ("booster", "booster")] * 100]
    # The second reader keeps every "negative" about jobs and only half of those about AGI.
    twice += [{"module": "mood", "topics": [t], "first": {"sentiment": a}, "second": {"sentiment": b}}
              for t, a, b in [("ai_jobs", "negative", "negative"), ("agi", "negative", "negative"), ("agi", "negative", "neutral"),
                              ("ai_jobs", "neutral", "neutral"), ("agi", "neutral", "neutral"),
                              ("ai_jobs", "positive", "positive"), ("agi", "positive", "positive")] * 20]
    (root / "audit" / "second-rater.json").write_text(json.dumps({"rater": "Second", "labeled_on": "2026-12-24", "posts": twice}))
    return root


@pytest.fixture(scope="module")
def tab(data):
    return C.table(data)[0]


def ask(tab, measure, subject, more, against, days=30):
    c = C.Claim("", measure, subject, more, against, days)
    assert C.problem(tab, c) is None
    return C.test(tab, c)


def test_table_counts_and_samples_hold_no_text(data):
    tab, samples = C.table(data)
    assert tab["subjects"]["all"]["counts"]["bluesky"][0][0] + tab["subjects"]["all"]["counts"]["hn"][0][0] == 59  # off-topic left out
    once, every = (sum(d[0] for d in tab["subjects"]["bubble"][k]["bluesky"]) for k in ("once", "counts"))
    assert once < every                                       # a prolific account counts once a day
    assert "PLANTED" not in json.dumps([tab, samples])
    assert all(len(row) == 4 for row in samples["agi"])
    assert not any("bsky.app" in row[2] for row in samples["bubble"])   # its accounts all post constantly: not linked


def test_what_accounts_add_matches_the_plain_formula(data):
    """claims._Voices works all labels out in one pass; stats.account_se is the definition."""
    by_day = C.posts(data)["bubble"]
    voices, days = C._Voices(by_day), sorted(by_day)
    for lo, hi in ((days[0], days[-1]), (days[-7], days[-1])):
        wanted = [("sentiment", "negative", None), ("stance", "skeptic", None), ("stance", "skeptic", "booster"), ("framing", "doom", "utopia")]
        for (fld, lab, minus), fast in zip(wanted, voices.lean(wanted, (lo, hi))):
            cells = {}
            for d in days:
                for r in by_day[d] if lo <= d <= hi else []:
                    x, n = cells.get((d, r["account"]), (0, 0))
                    cells[d, r["account"]] = (x + (r["labels"][fld] == lab) - (r["labels"][fld] == minus), n + 1)
            value = sum(x for x, _ in cells.values()) / sum(n for _, n in cells.values())
            assert fast == pytest.approx(C.stats.account_se(((a, x, n) for (_, a), (x, n) in cells.items()), value)), (fld, lab, minus)
    se = C.Accounts({"bubble": by_day}).se
    assert se("bubble", "stance", "skeptic", (days[-7], days[-1])) == pytest.approx(voices.lean([("stance", "skeptic", None)], (days[-7], days[-1]))[0])
    assert se("bubble", "stance", "skeptic", (days[0], days[-1]), "hn") == 0.0        # Hacker News posts carry no account
    assert se("nothing", "stance", "skeptic", (days[0], days[-1])) == 0.0


def test_incomplete_days_and_missing_labels_are_left_out(data, tmp_path):
    folder = tmp_path / "data"
    shutil.copytree(data, folder)
    days = sorted(p.stem for p in (folder / "labels" / "bubble").glob("*.json"))
    early = folder / "labels" / "bubble" / f"{days[0]}.json"                 # a day from before posts got a mood label
    early.write_text(json.dumps([{**r, "labels": {"stance": r["labels"]["stance"], "subject": "jobs"}} for r in json.loads(early.read_text())]))
    (folder / "daily" / "bubble").mkdir(parents=True)
    (folder / "daily" / "bubble" / f"{days[-1]}.json").write_text(json.dumps({"date": days[-1], "sources": {"bluesky": "down", "hn": "ok"}}))
    (folder / "daily" / "bubble" / f"{days[-2]}.json").write_text(json.dumps(
        {"date": days[-2], "sources": {"bluesky": "ok", "hn": "ok"}, "collected": 100, "classified": 20, "off_topic": 5}))
    tab = C.table(folder)[0]
    span = (days[0], days[-1])
    assert len(C.rows(tab, "bubble", ["skeptic"], span)) == len(tab["days"]) and sum(n for _, n in C.rows(tab, "bubble", ["skeptic"], span)[-2:]) == 0
    assert len(C.rows(tab, "bubble", ["negative"], span)) == len(tab["days"]) - 1            # not counted as 0% negative
    assert days[-1] not in C.posts(folder)["bubble"] and days[-1] in C.posts(folder)["slop"]


def test_verdicts(tab):
    assert ask(tab, "negative", "agi", True, "topic:openai")["verdict"] == "yes"
    assert ask(tab, "negative", "agi", False, "topic:openai")["verdict"] == "no"
    assert ask(tab, "doom", "agi", True, "topic:openai")["verdict"] == "unclear"
    assert ask(tab, "negative", "openai", True, "share:50")["verdict"] == "no"
    assert ask(tab, "negative", "all", True, "before", 7)["verdict"] in ("yes", "no", "unclear")
    assert ask(tab, "negative", "anthropic", True, "share:50")["verdict"] == "none"   # no posts at all


def test_the_second_reader_can_turn_a_yes_into_a_lean(tab):
    c = C.Claim("", "skeptic", "bubble", True, "share:50")
    r = C.test(tab, c)       # about 67%, but the second reader keeps only half of the skeptics
    assert r["verdict"] == "yes" and r["labels_matter"]
    assert r["reread"].value + 0.5 == pytest.approx((r["d"].value + 0.5) / 2) and r["reread"].se > r["d"].se
    assert "A second AI reader puts the share at 3" in C.aside(c, r)
    assert C.shown(ask(tab, "skeptic", "bubble", True, "share:10")) == "yes"          # still far above 10%
    assert ask(tab, "doom", "bubble", True, "measure:utopia")["reread"] is None       # nobody read those labels twice
    assert ask(tab, "skeptic", "bubble", True, "before", 7)["reread"] is None         # both weeks were read by the same model


def test_two_topics_are_compared_with_what_was_read_twice_on_each(tab):
    r = ask(tab, "negative", "agi", True, "topic:ai_jobs")
    ours, theirs = r["d"].value, r["reread"].value
    a, b = (C._mix(tab, s, "sentiment", 30) for s in ("agi", "ai_jobs"))
    # Over both topics together 2 in 3 stay negative. AGI falls short of that rate and jobs beat it.
    expected = (a["negative"] - b["negative"]) * 2 / 3 - (20 / 3) / 80 - (20 / 3) / 60
    assert theirs == pytest.approx(expected) and theirs < ours - 0.2
    assert r["verdict"] == "yes" and C.shown(r) != "yes"
    assert C._mix(tab, "slop", "where", 30).keys() == {"code", "feeds"} and sum(a.values()) == pytest.approx(1)


@pytest.mark.parametrize("ours, theirs, margin, want", [
    (0.10, 0.04, 0.06, "leans-yes"),      # the same way, not certain
    (0.10, -0.01, 0.06, "leans-yes"),     # just across, and the two together still say yes
    (0.03, -0.08, 0.14, "unclear"),       # together they point the other way
    (0.20, -0.09, 0.06, "unclear")])      # the readers contradict each other
def test_when_a_yes_becomes_a_lean(ours, theirs, margin, want):
    e = lambda v, m: C.stats.Estimate(v, m / C.stats.t_crit(29, 0.95), 29)
    r = {"verdict": "yes", "labels_matter": True, "d": e(ours, 0.02), "reread": e(theirs, margin)}
    assert C.shown(r) == want and want in C.VERDICTS
    assert C.shown({**r, "labels_matter": False}) == "yes"
    says = C.aside(C.Claim("", "doom", "all", True, "measure:utopia"), r)
    assert ("the other way" in says) == (theirs < 0) and ("we call it a lean" in says) == (want == "leans-yes")
    level = {**r, "reread": e(-0.0002, 0.06)}
    assert C.aside(C.Claim("", "doom", "all", True, "measure:utopia"), level) == "A second AI reader finds no gap, give or take 6.0 points, so we call it a lean."


def test_home_claims_are_the_ones_with_a_clear_answer(tab, monkeypatch):
    monkeypatch.setattr(C, "STANDING", [C.Claim("a", "negative", "agi", True, "topic:openai"), C.Claim("b", "doom", "agi", True, "topic:openai"),
                                        C.Claim("c", "skeptic", "bubble", True, "share:50"), C.Claim("d", "negative", "anthropic", True, "share:50"),
                                        C.Claim("e", "negative", "openai", True, "share:50")])
    got = C.standing(tab)
    assert [s["text"] for s in got] == list("abcde")                 # all of them, in order, whatever the answer
    assert [s["text"] for s in got if s["clear"]] == ["a", "e"] and got[3]["name"] == "Not enough posts"
    assert len({c.slug for c in C.STANDING}) == len(C.STANDING)


def test_standing_claims_are_sound():
    assert len({c.slug for c in C.STANDING}) == len({c.text for c in C.STANDING}) == len(C.STANDING) == 16
    for c in C.STANDING:       # no company is on the list
        assert not {c.subject, c.against.partition(":")[2]} & {"openai", "anthropic", "google_gemini", "meta_ai", "xai_grok"}


def test_lean_is_the_gap_between_the_readers_with_its_error():
    from tracker.agreement import lean
    table = {"a": {"a": 40, "b": 20}, "b": {"b": 40}}
    shift, se = lean(table, "a")
    assert shift == pytest.approx(0.2)                                # 60 of 100 against 40 of 100
    diffs = [0] * 40 + [1] * 20 + [0] * 40
    mean = sum(diffs) / 100
    plain = (sum((d - mean) ** 2 for d in diffs) / 100 / 100) ** 0.5
    assert plain < se < 1.1 * plain                                   # one more disagreement than was seen
    assert lean(table, "a", "b")[0] == pytest.approx(0.4)             # a's lead shrinks from both ends
    assert lean({"a": {"a": 50}}, "a") == (0.0, pytest.approx(1 / 50))    # no disagreement seen, still not certain
    assert lean({}, "a") == lean(None, "a") == (0.0, 0.0)


def test_rereading_a_group_of_posts():
    from tracker.agreement import reread
    table = {"a": {"a": 80, "b": 20}, "b": {"a": 10, "b": 90}}
    value, variance = reread([(1, {"a": 0.6, "b": 0.4}, table, None)], "a")
    assert value == pytest.approx(0.6 * 0.8 + 0.4 * 0.1)
    assert variance == pytest.approx(0.36 * (0.81 - 0.64) / 100 + 0.16 * (0.11 - 0.01) / 100)
    assert reread([(1, {"a": 0.6, "b": 0.4}, table, None)], "a", "b")[0] == pytest.approx(0.6 * 0.6 - 0.4 * 0.8)
    # On its own topic the second reader kept 5 of 10, not 8: three in ten less.
    value, wider = reread([(1, {"a": 0.6, "b": 0.4}, table, {"a": {"a": 5, "b": 5}})], "a")
    assert value == pytest.approx(0.52 - 0.3) and wider > 10 * variance
    # Two topics share their rates, so an equal mix cancels out exactly; two modules do not.
    assert reread([(1, {"a": 1.0}, table, None), (-1, {"a": 1.0}, table, None)], "a") == (0, 0)
    assert reread([(1, {"a": 1.0}, table, None), (-1, {"a": 1.0}, dict(table), None)], "a")[1] > 0
    assert reread([(1, {"c": 1.0}, table, None)], "a") == (0.0, 1.0)        # a label it never saw: anything goes


def test_the_second_readers_margin_holds_when_a_topic_stands_out():
    """95% margins on "topic A is more negative than topic B", where the second reader sees topic A its own way."""
    from tracker.agreement import reread
    rng, hits, runs = random.Random(7), 0, 300
    keeps = {t: (0.35 if t == 0 else 0.76, 0.08) for t in range(6)}
    ours = {t: 0.45 if t % 2 else 0.6 for t in keeps}
    for _ in range(runs):
        tables, every = {}, {"x": {"x": 0, "y": 0}, "y": {"x": 0, "y": 0}}
        for t, (keep, add) in keeps.items():
            tables[t] = {"x": {"x": 0, "y": 0}, "y": {"x": 0, "y": 0}}
            for _ in range(40):
                a = "x" if rng.random() < ours[t] else "y"
                b = "x" if rng.random() < (keep if a == "x" else add) else "y"
                tables[t][a][b] += 1
                every[a][b] += 1
        value, variance = reread([(s, {"x": ours[t], "y": 1 - ours[t]}, every, tables[t]) for s, t in ((1, 0), (-1, 1))], "x")
        truth = [ours[t] * keeps[t][0] + (1 - ours[t]) * keeps[t][1] for t in (0, 1)]
        hits += abs(value - (truth[0] - truth[1])) <= 1.96 * variance ** 0.5
    assert 0.92 <= hits / runs <= 0.99


def test_bad_claims_are_refused(tab):
    for bad in (("skeptic", "agi", "share:50", 30), ("negative", "agi", "topic:agi", 30), ("negative", "agi", "before", 0),
                ("negative", "agi", "measure:doom", 30), ("negative", "agi", "share:x", 30), ("negative", "agi", "share:50", 9)):
        assert C.problem(tab, C.Claim("", bad[0], bad[1], True, bad[2], bad[3])), bad


def node(script: str, payload) -> object:
    run = subprocess.run([NODE, "-e", f"const C=require({json.dumps(str(JS))});let s='';process.stdin.on('data',d=>s+=d)"
                          f".on('end',()=>{{const I=JSON.parse(s);console.log(JSON.stringify({script}))}})"],
                         input=json.dumps(payload), capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


@pytest.mark.skipif(not NODE, reason="node is not installed")
@pytest.mark.parametrize("theirs", [0.04, -0.04, 0.0002, -0.0002])
def test_browser_and_python_word_the_second_reader_the_same(theirs):
    r = {"verdict": "yes", "labels_matter": True, "d": C.stats.Estimate(0.08, 0.01, 29), "reread": C.stats.Estimate(theirs, 0.03, 29)}
    js = {**r, **{k: {"value": r[k].value, "margin": r[k].margin()} for k in ("d", "reread")}}
    for against in ("topic:openai", "share:50"):
        c = C.Claim("", "positive", "agi", True, against)
        assert node("C.aside(I.c,I.r)", {"c": {"against": against}, "r": js}) == C.aside(c, r)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_browser_and_python_round_the_same():
    shares = [a / b for b in (40, 80, 400, 800, 97) for a in range(b + 1)]        # 1 in 80 is exactly 1.25%
    assert node("I.map(C.one)", shares) == [f"{v * 100:.1f}" for v in shares]


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_browser_and_python_agree(tab):
    cases = [C.Claim("", m, s, more, against, days)
             for s, m, against in [("agi", "negative", "topic:openai"), ("agi", "negative", "topic:ai_jobs"), ("ai_jobs", "negative", "topic:all"),
                                   ("agi", "positive", "measure:negative"), ("slop", "negative", "topic:all"), ("bubble", "skeptic", "measure:booster"),
                                   ("ai_jobs", "negative", "share:50"), ("agi", "doom", "measure:utopia"), ("all", "negative", "before"),
                                   ("bubble", "skeptic", "share:50"), ("slop", "code", "measure:feeds"), ("all", "positive", "share:25"),
                                   ("anthropic", "negative", "share:50")]
             for more in (True, False) for days in (7, 30, 0)]
    cases = [c for c in cases if C.problem(tab, c) is None]
    got = node("I.cases.map(c=>{const r=C.test(I.tab,c);return {...r,shown:C.shown(r),"
               "text:r.verdict==='none'?null:C.sentence(I.tab,c,r),aside:r.labels_matter?C.aside(c,r):null,slug:C.slug(c),ok:C.valid(I.tab,c)}})",
               {"tab": tab, "cases": [{"source": "any", **{k: getattr(c, k) for k in ("measure", "subject", "more", "against", "days")}} for c in cases]})
    assert len(got) > 30
    assert {"yes", "no", "leans-yes", "leans-no", "unclear", "none"} <= {js["shown"] for js in got}
    for c, js in zip(cases, got):
        py = C.test(tab, c)
        assert js["aside"] == (C.aside(c, py) if py["labels_matter"] else None), c
        assert (js["reread"] or {}).get("value") == (pytest.approx(py["reread"].value) if py["reread"] else None), c
        assert js["ok"] and js["slug"] == c.slug and js["shown"] == C.shown(py), c
        assert js["flips"] == py["flips"] and [k["verdict"] for k in js["checks"]] == [k["verdict"] for k in py["checks"]], c
        if py["verdict"] != "none":
            assert js["d"]["margin"] == pytest.approx(py["d"].margin(), rel=1e-6)
            assert js["text"] == C.sentence(tab, c, py)


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_typed_claims_are_read_as_meant():
    want = {
        "Everyone hates AI": "negative/all/more/share:50/30/any",
        "People like Claude more than ChatGPT": "positive/anthropic/more/topic:openai/30/any",
        "People are more negative about data centers than AGI": "negative/data_centers/more/topic:agi/30/any",
        "Skeptics outnumber boosters": "skeptic/bubble/more/measure:booster/30/any",
        "Doom about AI is growing": "doom/all/more/before/7/any",
        "Google is getting less popular": "positive/google_gemini/less/before/7/any",
        "Nobody loves Grok": "positive/xai_grok/less/share:10/30/any",
        "People aren't scared of AGI": "doom/agi/less/share:50/30/any",
        "More than 30% of data center posts are negative": "negative/data_centers/more/share:30/30/any",
        "AI slop is mostly in art": "art/slop/more/share:50/30/any",
        "Is Meta more hated than Google?": "negative/meta_ai/more/topic:google_gemini/30/any",
        # "than AI" means all of it
        "People are more scared of AGI than AI": "doom/agi/more/topic:all/30/any",
        "AI startups get more love than AI": "positive/ai_startups/more/topic:all/30/any",
        "Data centers are more hated than AI overall": "negative/data_centers/more/topic:all/30/any",
        "Data centers are more hated than AI in general": "negative/data_centers/more/topic:ai_general/30/any",
        # a bubble
        "AI is a bubble": "skeptic/bubble/more/share:50/30/any",
        "Most people think AI is a bubble": "skeptic/bubble/more/share:50/30/any",
        "AI is not a bubble": "skeptic/bubble/less/share:50/30/any",
        "The AI bubble is about to pop": "skeptic/bubble/more/share:50/30/any",
        "AI startups are overvalued": "skeptic/bubble/more/share:50/30/any",
        "Bubble talk is more about valuations than jobs": "valuations/bubble/more/measure:jobs/30/any",
        "Bubble talk is more about what AI can do than about jobs": "capabilities/bubble/more/measure:jobs/30/any",
        # fear depends on what is feared
        "People fear AGI": "doom/agi/more/share:50/30/any",
        "People are scared of losing their jobs to AI": "negative/ai_jobs/more/share:50/30/any",
        "People are worried about AI taking jobs": "negative/ai_jobs/more/share:50/30/any",
        "People are more excited than scared about AI": "positive/all/more/measure:negative/30/any",
        "More people talk about using AI than fearing it": "everyday/all/more/measure:doom/30/any",
        "Doomers outnumber optimists": "doom/all/more/measure:utopia/30/any",
        "Skeptics are louder than the optimists": "skeptic/bubble/more/measure:booster/30/any",
        # one site
        "Hacker News hates AI": "negative/all/more/share:50/30/hn",
        "Bluesky is mostly negative about AI": "negative/all/more/share:50/30/bluesky",
        # time
        "OpenAI is losing popularity": "positive/openai/less/before/7/any",
        "People are warming up to AI": "positive/all/more/before/7/any",
        "People are more negative about AI than last week": "negative/all/more/before/7/any",
        "AI talk is mostly negative this week": "negative/all/more/share:50/7/any",
        # shares
        "Less than half of AI talk is negative": "negative/all/less/share:50/30/any",
        "More than 42% of AI talk is negative": "negative/all/more/share:42/30/any",
        # words that look like a mood and aren't
        "It looks like people hate AI": "negative/all/more/share:50/30/any",
        "People love AI tools more than they fear them": "positive/all/more/measure:negative/30/any",
        "People like AI more than you'd think": "positive/all/more/share:50/30/any",
        "People prefer Claude to ChatGPT": "positive/anthropic/more/topic:openai/30/any",
    }
    want |= {c.text: f"{c.slug}" for c in C.STANDING}      # typing one of ours gives the same claim
    got = node("I.map(t=>{const r=C.parse(t);return r.claim?C.slug(r.claim):null})", list(want))
    assert dict(zip(want, got)) == want
    assert all(node("I.map(t=>C.parse(t).claim).map(c=>{const s=C.slug(c);return s.split('/').length===6})", list(want)))


@pytest.mark.skipif(not NODE, reason="node is not installed")
def test_what_the_tester_cannot_answer_it_says_plainly():
    want = {
        "People hate Nvidia": "don't track “nvidia”", "People hate AI art": "don't track “art”", "People hate AI more than crypto": "“crypto”",
        "Reddit hates AI": "don't collect posts from Reddit", "Hacker News is more negative than Bluesky": "two sites",
        "Grok is the most hated AI": "don't rank", "Founders are more optimistic than the public": "can't tell who is posting",
        "People care more about jobs than AGI": "how much people talk", "Hype is dying down": "how much people talk",
        "AI is more negative than practical": "two different kinds of label", "AI will be big": "couldn't find a mood",
        "AI will take our jobs": "couldn't find a mood", "People like AI more than broccoli": "nothing to compare",
        "<script>alert(1)</script>": "couldn't find a mood",
    }
    got = node("I.map(t=>C.parse(t).problem||null)", list(want))
    assert all(why and part in why for part, why in zip(want.values(), got)), dict(zip(want, got))


def test_mcp_tool(data, monkeypatch):
    from tracker import mcp_server

    class Config:
        def path(self, _):
            return data
    monkeypatch.setattr(mcp_server, "load_config", Config)
    r = mcp_server.test_claim("negative", "agi", True, "topic:openai")
    assert r["verdict"] == "yes" and r["margin_points"] > 0 and len(r["checks"]) == 5
    assert "error" in mcp_server.test_claim("skeptic", "agi")
