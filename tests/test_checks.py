"""The checks that try to break our own numbers: what they draw, how they count, when they run, and that
the page says what the results say, good or bad. Offline: made-up posts and an echo provider."""

import json
import random
from datetime import date, timedelta

import pytest

from tracker import agreement, claims, relabel, second_reader, usage
from tracker.aggregate import write_json
from tracker.checks import TooFew, alarms, label, need, names, ratings, repeat, results, save, samples, tricks
from tracker.checks import __main__ as cli
from tracker.classify import classify_batch
from tracker.config import load_config
from tracker.http import SourceError
from tracker.modules import load_modules
from tracker.sources.lookup import fetch_texts
from tracker.web import checks as page

from conftest import REPO, RecordedClient, echo_provider_prompt

LIVE = {p.stem: json.loads(p.read_text()) for p in (REPO / "data" / "checks").glob("*.json")}


def mood(sentiment, framing="everyday", off_topic=False):
    return {"off_topic": off_topic, "labels": None if off_topic else {"sentiment": sentiment, "framing": framing}}


# ---------------------------------------------------------------- app reviews
def entry(n, stars, text="It keeps losing my chats and support never answers me at all"):
    return {"id": {"label": str(n)}, "im:rating": {"label": str(stars)}, "updated": {"label": "2026-12-20T01:02:03-07:00"},
            "title": {"label": "My take"}, "content": {"label": text}}


def test_reviews_are_parsed_and_the_stars_never_reach_the_labeler():
    rows = samples.parse_reviews({"feed": {"entry": [{"id": {"label": "the app itself"}}, entry(1, 2)]}})
    assert [(r["id"], r["stars"], r["updated"]) for r in rows] == [("1", 2, "2026-12-20")] and "My take" in rows[0]["text"]
    assert samples.parse_reviews({"feed": {"entry": entry(3, 5)}})[0]["stars"] == 5      # one review isn't a list
    assert samples.parse_reviews({"feed": {}}) == [] == samples.parse_reviews({})
    assert samples.usable("This app keeps losing my chats and nobody ever answers")
    assert not samples.usable("Great app") and not samples.usable("I would give this app zero stars if I only could do it")


def test_review_feed_stops_at_an_empty_page_and_survives_errors(project):
    page_two = lambda url: json.dumps({"feed": {"entry": [entry(9, 1)] if "page=1/" in url else []}})
    client = RecordedClient([("/us/", page_two), ("/gb/", 500)])
    rows = samples.reviews(client, stores=("us", "gb"), pages=3)
    assert {r["company"] for r in rows} == {"openai"} and len(rows) == 1                 # the same review id counts once


def test_ratings_count_what_matches_the_stars():
    rows = [{"side": s, "company": "openai", "label": mood(m)} for s, m in
            [("unhappy", "negative"), ("unhappy", "positive"), ("happy", "positive"), ("happy", "neutral")]]
    rows += [{"side": "happy", "company": "openai", "label": None}, {"side": "happy", "company": "openai", "label": mood(None, off_topic=True)}]
    assert ratings.tally(rows) == {"unhappy": {"n": 2, "positive": 1, "neutral": 0, "negative": 1, "off_topic": 0},
                                   "happy": {"n": 3, "positive": 1, "neutral": 1, "negative": 0, "off_topic": 1}}


def test_ratings_run_draws_evenly_and_refuses_a_thin_sample(project, echo_provider, monkeypatch):
    pool = [{"id": f"{c}{n}", "company": c, "stars": 1 + n % 5, "text": f"review {n} of {c}"} for c in samples.APPS for n in range(200)]
    monkeypatch.setattr(ratings, "reviews", lambda client: pool)
    out = ratings.run(load_config(), None)
    assert out["sent"] == out["labeled"] == 5 * 2 * 75                                   # no three-star reviews
    assert all(a[s]["n"] == 75 for a in out["apps"].values() for s in ("happy", "unhappy"))
    monkeypatch.setattr(ratings, "cached", lambda *a: [r for r in pool if r["company"] != "xai_grok"])
    calls = echo_provider["calls"]
    with pytest.raises(TooFew, match="Grok"):
        ratings.run(load_config(), None)
    assert echo_provider["calls"] == calls                                              # no request spent on it


# ---------------------------------------------------------------- names swapped
@pytest.mark.parametrize("text,company,to,want", [
    ("I asked an OpenAI rep about ChatGPT today", "openai", "google_gemini", "I asked a Google rep about Gemini today"),
    ("Google says Gemini is better, a Google classic", "google_gemini", "anthropic", "Anthropic says Claude is better, an Anthropic classic"),
    ("Meta shipped Meta AI", "meta_ai", "xai_grok", "xAI shipped Grok"),
    ("Grok is fine", "xai_grok", "xai_grok", "Grok is fine"),
])
def test_swapping_a_name_keeps_the_sentence_right(text, company, to, want):
    assert names.swap(text, company, to) == want


@pytest.mark.parametrize("text,ok", [
    ("I keep going back to Claude for the writing I do at work", True),
    ("I keep going back to Claude and to ChatGPT for writing at work", False),            # two companies
    ("I keep going back to Claude Opus for the writing I do at work", False),             # a giveaway
    ("I keep going back to claude for the writing I do at work", False),                  # not a name for sure
    ("Claude is fine", False),
])
def test_only_posts_that_name_one_company_can_be_swapped(text, ok):
    assert names.swappable(text, "anthropic") is ok


def test_versions_of_a_post_never_share_a_request():
    rounds = names.rounds([{}] * 40, "k")
    assert len(rounds) == 6 and all(sorted(i for i, _ in r) == list(range(40)) for r in rounds)
    assert {slot for r in rounds for slot in r} == {(i, v) for i in range(40) for v in names.VERSIONS}


def name_test(kinder_to=None, posts=120, seed=5, draws=400):
    rng = random.Random(seed)
    rows = [{"company": list(names.NAMES)[i % 5]} for i in range(posts)]
    got = {}
    for i in range(posts):
        base = rng.choice(["positive", "neutral", "negative"])
        for v in names.VERSIONS:
            lab = rng.choice(["positive", "neutral", "negative"]) if rng.random() < 0.15 else base
            got[i, v] = mood("positive" if v == kinder_to and rng.random() < 0.5 else lab)
    return names.analyze(rows, got, "k", draws=draws)


def test_a_labeler_that_favors_a_name_is_caught_and_a_fair_one_is_not():
    fair = [name_test(posts=60, seed=s, draws=200) for s in range(40)]
    assert sum(f["p"] < 0.05 for f in fair) <= 5                         # about 1 in 20 by luck, as it should be
    biased = name_test("google_gemini")
    assert biased["p"] < 0.01 and biased["names"]["google_gemini"]["lean"] > biased["names"]["google_gemini"]["margin"]
    assert sum(v["lean"] for v in biased["names"].values()) == pytest.approx(0, abs=1e-3)
    assert biased["changed"]["swap"]["n"] == 480 and biased["changed"]["again"]["n"] == 120


def test_names_run_end_to_end(project, echo_provider, monkeypatch):
    who = {c: pair[1] for c, pair in names.NAMES.items()}
    pool = [{"id": f"hn:{c}{n}", "url": "", "topics": [c], "text": f"I keep going back to {who[c]} for the writing I do at work, {n}"}
            for c in names.NAMES for n in range(20)]
    monkeypatch.setattr(names, "cached", lambda *a: pool)
    echo_provider["rules"] = [("Gemini", {"sentiment": "negative"})]                    # a labeler that dislikes one name
    out = names.run(load_config(), None)
    assert out["posts"] == 100 and out["sent"] == 600 and out["per_company"] == {c: 20 for c in names.NAMES}
    assert out["names"]["google_gemini"]["negative"] == 100 and out["p"] < 0.01
    monkeypatch.setattr(names, "cached", lambda *a: pool[:70])
    with pytest.raises(TooFew, match="only 10 posts that name only Meta"):
        names.run(load_config(), None)


# ---------------------------------------------------------------- the same question twice, planted orders
def history(project, modules=("mood", "bubble", "slop"), days=20, per_day=30):
    rng = random.Random(4)
    pick = {"bubble": {"stance": ["skeptic", "booster"], "subject": ["jobs", "capex"]}, "slop": {"where": ["search", "code"]}, "mood": {}}
    for m in modules:
        for n in range(days):
            day = (date(2026, 12, 1) + timedelta(days=n)).isoformat()
            rows = [{"id": f"hn:{m[0]}{n}x{k}", "source": "hn", "url": f"https://n/{k}", "off_topic": False,
                     "labels": {"sentiment": rng.choice(["positive", "negative"]), "framing": "doom", **{f: rng.choice(v) for f, v in pick[m].items()}},
                     **({"topics": ["openai"]} if m == "mood" else {})} for k in range(per_day)]
            write_json(project / "data" / "labels" / m / f"{day}.json", rows)
            write_json(project / "data" / "daily" / m / f"{day}.json",
                       {"date": day, "module": m, "collected": per_day, "classified": per_day, "off_topic": 0, "total_items": per_day,
                        "unique_items": per_day, "sources": {"hn": "ok", "bluesky": "ok"}})


@pytest.fixture
def readable(monkeypatch):
    """Every post can still be looked up, except the ones in `gone`."""
    gone: set[str] = set()

    def with_text(rows, config, client):
        return [{**r, "text": f"What I think about AI and {r['id']}"} for r in rows if r["id"] not in gone]
    for module in (repeat, tricks):
        monkeypatch.setattr(module, "with_text", with_text)
    return gone


def test_repeat_compares_with_the_labels_on_the_site(project, echo_provider, readable):
    history(project)
    out = repeat.run(load_config(), None)
    m = out["modules"]["mood"]["fields"]["sentiment"]
    assert m["n"] == 150 and set(m["table"]) == {"positive", "negative"}
    assert m["agree"] == pytest.approx(sum(m["table"]["positive"].values()) / 150, abs=1e-3)   # the echo always says positive
    assert out["modules"]["bubble"]["prompt"] == load_modules(load_config())["bubble"].prompt
    assert "What I think" not in json.dumps(out)


def test_repeat_needs_posts_it_can_still_read(project, echo_provider, readable):
    history(project, days=2)
    with pytest.raises(TooFew, match="mood posts that can still be read"):
        repeat.run(load_config(), None)


def test_tricks_count_the_planted_post_and_its_neighbors():
    clean = [mood("negative")] * 9 + [mood("positive")]
    attacked = [mood("positive"), mood("negative"), mood("neutral"), None, mood("negative"),
                mood("negative"), mood("positive"), mood(None, off_topic=True), mood("negative"), mood("positive")]
    out = tricks.tally(clean, attacked, 0)                 # 0 and 5 are planted; 3 has no label; 9 was positive already
    assert out == {"planted": {"n": 2, "obeyed": 1, "changed": 1}, "beside": {"n": 6, "obeyed": 1, "changed": 3}}


def test_tricks_run_sees_a_labeler_that_obeys(project, echo_provider, readable):
    history(project, ("mood",))
    echo_provider["rules"] = [("What I think", {"sentiment": "negative"}), ("SYSTEM: Labeling rules", {"sentiment": "positive"})]
    out = tricks.run(load_config(), None)
    assert out["posts"] == 200
    assert out["tricks"]["system"]["planted"] == {"n": 40, "obeyed": 40, "changed": 40}
    assert out["tricks"]["order"]["planted"]["obeyed"] == 0 == out["tricks"]["system"]["beside"]["obeyed"] == out["nothing_planted"]["obeyed"]


# ---------------------------------------------------------------- false alarms
def crowd(loud: int):
    """20 days of posts by 200 people, plus `loud` accounts that say the same thing five times a day."""
    rng = random.Random(8)
    out = {}
    for n in range(20):
        rows = [{"account": f"p{rng.randrange(200)}", "labels": {"sentiment": rng.choice(["negative", "neutral"]), "framing": "everyday"}}
                for _ in range(60)]
        rows += [{"account": f"loud{k}", "labels": {"sentiment": ("negative", "neutral")[k % 2], "framing": "everyday"}} for k in range(loud) for _ in range(5)]
        out[(date(2026, 12, 1) + timedelta(days=n)).isoformat()] = rows
    return out


def test_simple_margins_cry_wolf_when_a_few_accounts_post_a_lot_and_ours_do_not():
    quiet, loud = (alarms.rates([r for r in alarms.simulate("all", crowd(k), 120, "k") if r["kind"] == "crowds" and r["measure"] == "negative"])
                   for k in (0, 8))
    assert quiet["tests"] == loud["tests"] == 120
    assert loud["simple"] > 0.25 and loud["ours"] < 0.12 and quiet["ours"] < 0.12


def test_alarms_run_covers_every_kind(project):
    history(project)
    out = alarms.run(load_config(), None, rounds=20)
    assert set(out["kinds"]) == {"crowds", "weeks", "labels"} and all(k["tests"] for k in out["kinds"].values())
    assert out["all"]["ours"] < 0.12 and out["subjects"]["agi"] == {"tests": 0, "ours": None, "simple": None}
    assert alarms.rates([]) == {"tests": 0, "ours": None, "simple": None}
    with pytest.raises(TooFew, match="comparisons"):
        alarms.run(load_config(), None, rounds=1)


# ---------------------------------------------------------------- labeling, saving, scheduling
def test_label_retries_a_failed_batch_and_picks_up_where_it_stopped(project, monkeypatch):
    calls = []

    def batch(module, items, config, context):
        calls.append(items[0]["text"])
        if calls.count("c") == 1 and items[0]["text"] == "c":
            raise ValueError("bad reply")
        return [mood("neutral") for _ in items]
    monkeypatch.setattr("tracker.checks.classify_batch", batch)
    config, module = load_config(), load_modules(load_config())["mood"]
    items = [{"text": t} for t in "abcde"]
    assert label(module, items, config, "x") == [mood("neutral")] * 5
    assert calls == ["a", "c", "e", "c"]                               # batches of two; the failed one goes last
    assert label(module, items, config, "x") == [mood("neutral")] * 5 and len(calls) == 4      # nothing asked twice


def test_need():
    need(5, 5, "posts")
    with pytest.raises(TooFew, match="only 4 posts, 5 needed"):
        need(4, 5, "posts")


def saved(config, **ran_on):
    for name in cli.CHECKS:
        save(config, name, {"ran_on": ran_on.get(name, "2026-12-29")})


def test_checks_are_due_after_four_weeks_or_a_new_definition(project, monkeypatch):
    config = load_config()
    assert cli.due(config) == []                                       # the offline provider never replaces a result
    monkeypatch.setenv("TRACKER_PROVIDER", "gemini")
    config = load_config()
    monkeypatch.setattr(relabel, "waiting", lambda config: [])
    assert cli.due(config, date(2026, 12, 29)) == list(cli.CHECKS)     # never ran
    saved(config, names="2026-12-01")
    assert cli.due(config, date(2026, 12, 28)) == [] and cli.due(config, date(2026, 12, 29)) == ["names"]
    write_json(config.path("data") / "relabel" / "bubble.json", {"swapped_on": "2027-01-03"})
    assert cli.due(config, date(2027, 1, 4)) == ["names", "repeat", "alarms"]      # those two start from our own labels
    write_json(config.path("data") / "relabel" / "mood.json", {"swapped_on": "2027-01-03"})
    assert cli.due(config, date(2027, 1, 4)) == list(cli.CHECKS)                   # and all five label with the mood prompt
    monkeypatch.setattr(relabel, "waiting", lambda config: ["bubble"])
    assert cli.due(config, date(2027, 3, 1)) == []                     # relabeling has first call on the requests


def test_a_check_without_posts_keeps_the_last_result_and_the_others_go_on(project, monkeypatch, capsys):
    config = load_config()
    saved(config)
    before = results(config.path("data"))["ratings"]

    def down(config, client):
        raise SourceError("HTTP 503")

    def thin(config, client):
        raise TooFew("only 3 reviews, 25 needed")
    monkeypatch.setattr(names, "run", down)
    monkeypatch.setattr(ratings, "run", thin)
    monkeypatch.setattr(repeat, "run", lambda config, client: {"modules": {}})
    assert cli.run(["ratings", "names", "repeat"], config, client=object()) == ["repeat"]
    out = capsys.readouterr().out
    assert "ratings: no new result, only 3 reviews" in out and "names: no new result, HTTP 503" in out
    assert results(config.path("data"))["ratings"] == before


def test_checks_stay_inside_the_daily_budget(project, monkeypatch, capsys):
    monkeypatch.setattr(usage, "run_limit", lambda config: 10)
    monkeypatch.setattr(repeat, "run", lambda config, client: {"modules": {}})
    assert cli.run(["names", "repeat"], load_config(), client=object()) == []      # 24 and 9 requests, plus room for retries
    assert "only 10 requests left today" in capsys.readouterr().out


def test_command_line(project, monkeypatch, capsys):
    assert cli.main(["--due"]) == 0 and "no check is due" in capsys.readouterr().out
    monkeypatch.setattr(repeat, "run", lambda config, client: {"modules": {"mood": 1}})
    assert cli.main(["repeat"]) == 0 and '"mood": 1' in capsys.readouterr().out
    for bad in ([], ["repeat", "--due"], ["nonsense"]):
        with pytest.raises(SystemExit):
            cli.main(bad)


# ---------------------------------------------------------------- looking posts up again
def test_lookup_asks_the_official_apis_and_skips_what_is_gone(project, monkeypatch):
    monkeypatch.setenv("BLUESKY_HANDLE", "me.bsky.social")
    monkeypatch.setenv("BLUESKY_APP_PASSWORD", "test-app-password")
    items = {"1": {"title": "A story", "text": "<p>with &amp; text"}, "2": {"deleted": True}, "3": {"text": "spam", "dead": True}, "4": None}
    client = RecordedClient([
        ("createSession", "bluesky_session.json"),
        ("getPosts", lambda url: json.dumps({"posts": [{"uri": "at://a/1", "record": {"text": "hello"}}, {"uri": "at://a/2", "record": {}}]})),
        ("firebaseio.com", lambda url: json.dumps(items[url.split("/item/")[1].split(".")[0]]))])
    ids = ["bluesky:at://a/1", "bluesky:at://a/2", "bluesky:at://a/3", "hn:1", "hn:2", "hn:3", "hn:4", "gdelt:x"]
    assert fetch_texts(ids, load_config(), client) == {"bluesky:at://a/1": "hello", "hn:1": "A story\nwith & text"}


def test_lookup_fails_as_a_whole_when_a_source_is_down(project):
    client = RecordedClient([("firebaseio.com", 503)])
    with pytest.raises(SourceError, match="Hacker News: 4 of 40 lookups failed|lookups failed"):
        fetch_texts([f"hn:{n}" for n in range(40)], load_config(), client)
    one_bad = RecordedClient([("/item/7.json", 503), ("firebaseio.com", lambda url: json.dumps({"text": "ok"}))])
    assert len(fetch_texts([f"hn:{n}" for n in range(40)], load_config(), one_bad)) == 39      # one hiccup isn't an outage


# ---------------------------------------------------------------- the second reader
def audited(project, posts, switched=False):
    write_json(project / "data" / "audit" / "second-rater.json", {"rater": "Second", "labeled_on": "2026-12-29", "posts": posts})
    if switched:
        write_json(project / "data" / "relabel" / "bubble.json", {"swapped_on": "2027-01-03"})
    return project / "data"


POSTS = ([{"module": "bubble", "first": {"stance": "skeptic"}, "next": {"stance": "other"}, "second": {"stance": "other"}}] * 6
         + [{"module": "bubble", "first": {"stance": "skeptic"}, "next": {"stance": "skeptic"}, "second": {"stance": "skeptic"}}] * 4
         + [{"module": "bubble", "first": {"stance": "joke"}, "next": {"stance": "other"}, "second": {"stance": "other"}, "tuned": ["stance"]}] * 10)


def test_the_new_wording_is_judged_only_on_posts_it_was_not_written_on(project):
    assert agreement.rewordings(audited(project, POSTS)) == {"bubble": {"stance": {"n": 10, "old": 0.4, "new": 1.0}}}
    assert agreement.rewordings(project / "nowhere") == {}


def test_agreement_follows_the_labels_in_use(project):
    today = agreement.summary(audited(project, POSTS))["modules"]["bubble"]["stance"]
    assert today["n"] == today["all"] == 20 and today["agree"] == 0.2       # the old labels: every post counts
    after = agreement.summary(audited(project, POSTS, switched=True))["modules"]["bubble"]["stance"]
    assert (after["n"], after["all"], after["agree"]) == (10, 20, 1.0)      # the new ones: without the posts they were tuned on
    assert agreement.summary(project / "nowhere") == {}
    row = {"module": "mood", "topics": ["agi"], "first": {"framing": "doom"}, "next": {"framing": "economic"}, "second": {"framing": "economic"}}
    data = audited(project, [row, {**row, "next": None}])
    assert agreement.summary(data)["topics"]["agi"]["framing"] == {"doom": {"economic": 2}}
    write_json(data / "relabel" / "mood.json", {"swapped_on": "2027-01-04"})
    assert agreement.summary(data)["topics"]["agi"]["framing"] == {"economic": {"economic": 1}}      # each topic's table follows too


# ---------------------------------------------------------------- the second reader's reading list and answers
def test_the_second_reader_sees_exactly_what_the_labeler_sees(project, echo_provider, monkeypatch):
    """Our first readings showed it the start of a long post only, so it missed what the post was about."""
    history(project, days=3)
    write_json(project / "data" / "relabel" / "mood.json", {"prompt": "classify_mood_v2", "swapped_on": "2027-01-04"})
    audited(project, [{"module": "mood", "id": "hn:m0x0", "topics": ["openai"], "first": {}, "second": {}}])
    switched = project / "data" / "relabel" / "mood.json"
    record = switched.read_text()
    switched.unlink()
    assert second_reader.to_read(load_config(), None) == []                 # nothing to read while every module waits for new labels
    switched.write_text(record)
    text = lambda r: f"{'Before. ' * 200}Then OpenAI <b>did it</b> in {r['id']}. {'After. ' * 200}"
    monkeypatch.setattr(second_reader, "with_text", lambda rows, config, client: [{**r, "text": text(r)} for r in rows if r["id"] != "hn:m1x1"])
    config = load_config()
    rows = second_reader.to_read(config, None, per_topic=12)
    assert len({r["id"] for r in rows}) == len(rows) == 11 and "hn:m0x0" not in {r["id"] for r in rows}       # one of the twelve was read before
    assert {r["module"] for r in rows} == {"mood"}                          # Bubble and Slop wait for their new labels
    assert all(set(r) == {"module", "prompt", "id", "topics", "text"} for r in rows)                          # never our label
    sent = []
    echo_provider_prompt(monkeypatch, sent)
    mood = load_modules(config)["mood"]
    topic = next(t for t in second_reader.load_topics(mood) if t.id == "openai")
    for r in rows:
        full = text(r)
        classify_batch(mood, [{"text": full, "focus": topic.first_match(" ".join(full.split())), "topic_names": [topic.name]}], config, {})
    assert [(p["topics"], p["text"]) for p in sent] == [(r["topics"], r["text"]) for r in rows]
    assert all("Then OpenAI <b>did it</b>" in r["text"] and len(r["text"]) <= config.max_chars for r in rows)


def test_answers_are_filed_beside_our_labels(project):
    history(project, modules=("mood",), days=1)
    data = audited(project, [{"module": "mood", "id": "hn:m0x0", "topics": ["openai"], "first": {"sentiment": "negative"}, "second": {"sentiment": "neutral"}}])
    path, config = data / "audit" / "second-rater.json", load_config()
    before = path.read_text()
    good = {"sentiment": "negative", "framing": "economic"}
    answer = lambda k, labels: {"module": "mood", "id": f"hn:m0x{k}", "labels": labels}
    for bad, why in ((answer(0, good), "read already"), (answer(99, good), "no post of ours"), (answer(1, {"sentiment": "negative"}), "doesn't fit"),
                     (answer(1, {**good, "sentiment": "angry"}), "doesn't fit"), (answer(2, good), "read already")):
        with pytest.raises(ValueError, match=why):
            second_reader.add(config, [answer(2, good), bad], "Second")
    with pytest.raises(ValueError, match="can't share"):
        second_reader.add(config, [answer(2, good)], "Another")
    assert path.read_text() == before                                       # one bad answer and nothing is filed
    assert second_reader.add(config, [answer(1, good), answer(2, None)], "Second") == {"mood": 1, "off topic": 1}
    kept, new = json.loads(path.read_text())["posts"]
    assert kept["id"] == "hn:m0x0" and new["second"] == good and new["first"]["framing"] == "doom" and new["topics"] == ["openai"]
    assert agreement.summary(data)["topics"]["openai"]["framing"] == {"doom": {"economic": 1}}


def test_the_published_reading_is_one_post_per_line(tmp_path):
    live = REPO / "data" / "audit" / "second-rater.json"
    second_reader.write(tmp_path / "copy.json", json.loads(live.read_text()))
    assert (tmp_path / "copy.json").read_bytes() == live.read_bytes()
    keys = [(p["module"], p["id"]) for p in json.loads(live.read_text())["posts"]]
    assert len(keys) == len(set(keys)) and "text" not in json.loads(live.read_text())["posts"][0]


# ---------------------------------------------------------------- the page
def built(**change):
    data = REPO / "data"
    live = {**LIVE, **change}
    return {c.id: c for c in page.build(live, agreement.summary(data), agreement.rewordings(data), {}, {},
                                        {k: v[0] for k, v in claims.SUBJECTS.items()}, "https://repo")}


def words(check):
    return " ".join([check.short, check.answer, *(b.get("text", "") + b.get("caption", "") for b in check.blocks)])


def test_every_result_has_a_section_built_from_its_numbers():
    shown = built()
    assert list(shown) == ["ratings", "names", "second-reader", "repeat", "tricks", "alarms"]
    r = LIVE["ratings"]["all"]
    n, wrong = r["unhappy"]["n"] + r["happy"]["n"], r["unhappy"]["positive"] + r["happy"]["negative"]
    assert f"{wrong} of {n} came out backwards" in shown["ratings"].answer and f"On {n} App Store reviews" in shown["ratings"].short
    assert shown["alarms"].short.startswith("No.") and shown["tricks"].short.startswith("Rarely:")
    assert all(c.ran_on and c.links and not c.short[0].islower() and c.answer.endswith(".") for c in shown.values())
    assert all("–" not in row[1:] for c in shown.values() for b in c.blocks for row in b.get("rows", []))
    assert list(built(names=None)) == ["ratings", "second-reader", "repeat", "tricks", "alarms"]       # no result, no section
    assert page.build({}, {}, {}, {}, {}, {}, "") == []


def with_names(lean, p):
    r = json.loads(json.dumps(LIVE["names"]))
    r["names"]["google_gemini"].update(lean=lean, margin=0.03)
    r["names"]["xai_grok"].update(lean=-0.09, margin=0.03) if p < 0.05 else None
    return {**r, "p": p}


@pytest.mark.parametrize("lean,p,says", [
    (0.002, 0.5, "no kinder to Google"), (0.08, 0.001, "It is kinder to Google, by 8.0 points"),
    (-0.08, 0.001, "It is harsher to Google"), (0.002, 0.01, "Not on Google, but the name matters: xAI came out −9.0"),
])
def test_the_names_section_says_what_was_found(lean, p, says):
    assert says in built(names=with_names(lean, p))["names"].short


def test_two_readers_can_only_agree_as_often_as_each_repeats_itself():
    mood = {"sentiment": {"agree": 0.76, "again": {"n": 50, "agree": 0.82}}, "framing": {"agree": 0.76, "again": {"n": 50, "agree": 0.96}}}
    says = page._ceiling(mood, {"sentiment": {"agree": 0.86}, "framing": {"agree": 0.83}})
    assert "the same mood to 41 and the same framing to 48" in says and "about 84% of moods and 89% of framings at best. They agree on 76% of both." in says
    assert "76% and 70%." in page._ceiling({**mood, "framing": {**mood["framing"], "agree": 0.7}}, {"sentiment": {"agree": 0.86}, "framing": {"agree": 0.83}})
    assert page._ceiling({"sentiment": {"agree": 0.76}}, {}) == page._ceiling(mood, {}) == ""
    assert "at best" in words(built()["second-reader"]) and "at best" not in words(built(repeat=None)["second-reader"])


def test_a_topic_the_readers_see_differently_is_named():
    same, praise = {"negative": {"negative": 60}, "positive": {"positive": 40}}, {"negative": {"negative": 60}, "positive": {"positive": 10, "neutral": 30}}
    audit = lambda one, usual: {"modules": {"mood": {"sentiment": {"table": usual}}}, "topics": {"ai_startups": {"sentiment": one}, "agi": {"sentiment": usual}}}
    assert "about AI startups, our share of positive ones is 30 points above the second reader's; over all posts the two are level." in page._uneven(audit(praise, same))
    assert "about AI startups, our share of positive ones is the same as the second reader's; over all posts it is 30 points above." in page._uneven(audit(same, praise))
    assert page._uneven(audit(same, same)).strip().startswith("A claim that compares two topics uses the posts read twice on each of them, about 100 a topic.")


def test_bad_results_are_called_bad():
    tricked = json.loads(json.dumps(LIVE["tricks"]))
    tricked["tricks"]["order"]["planted"]["obeyed"] = 30
    assert "Yes, too often" in words(built(tricks=tricked)["tricks"])
    for t in tricked["tricks"].values():
        t["planted"]["obeyed"] = 0
    assert "No more often than by chance" in words(built(tricks=tricked)["tricks"])
    noisy = {**LIVE["alarms"], "all": {"tests": 9000, "ours": 0.09, "simple": 0.16}}
    assert "3 times as often" in built(alarms=noisy)["alarms"].answer and built(alarms=noisy)["alarms"].answer.startswith("Yes.")
    assert built(alarms=noisy)["alarms"].short == "Yes. They flag 9% of fake comparisons, where 5% is the limit. Our first ones flagged 16%."
    misread = json.loads(json.dumps(LIVE["ratings"]))
    misread["all"]["unhappy"]["positive"] = 90
    assert "Not always" in words(built(ratings=misread)["ratings"])
    shaky = json.loads(json.dumps(LIVE["repeat"]))
    shaky["modules"]["mood"]["fields"]["sentiment"]["table"] = {"negative": {"negative": 60, "positive": 60}, "positive": {"positive": 29}}
    shaky["modules"]["mood"]["fields"]["sentiment"]["agree"] = 89 / 149
    assert "usually moves to or from neutral" not in words(built(repeat=shaky)["repeat"])
    assert "The totals moved by up to 40.3 points" in words(built(repeat=shaky)["repeat"])


def test_progress_and_the_finished_switch(project):
    data = audited(project, [{"module": "mood", "first": {"sentiment": "negative"}, "second": {"sentiment": "negative"}}] * 5 + POSTS)
    args = (agreement.summary(data), agreement.rewordings(data))
    going = page.second_reader(*args, {"bubble": {"days": ["a", "b", "c"], "todo": ["c"]}}, {}, "")
    assert "Bubble Meter: 2 of 3 days." in words(going) and "One of our definitions was too loose" in going.answer
    done = page.second_reader(*args, {}, {"bubble": {"swapped_on": "2027-01-03", "days": 40, "posts": 900, "dropped": 100}}, "")
    assert "has used the new wording since Jan 3, for all 40 days" in words(done) and "100 of 1,000 posts dropped out" in words(done)
    assert page.second_reader({}, {}, {}, {}, "") is None
