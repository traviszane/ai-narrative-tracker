"""Automatic briefings: significance rules, ranking, number/style checks with template fallback,
manual override, spike-note limits, takedown, notification issues. Offline: synthetic series,
a scripted provider and a fake GitHub API."""

import json
import re
from datetime import date, datetime, timedelta, timezone

import pytest

from tracker import autobrief as A
from tracker import notify, takedown
from tracker.config import load_config
from tracker.providers import PROVIDERS
from tracker.web import build as site_build

from conftest import REPO

FRIDAY = date(2026, 12, 11)   # checks the week 12-04 .. 12-10
END = FRIDAY - timedelta(days=1)


@pytest.fixture
def cfg(project):
    """The test config plus [briefings] with publishing on."""
    path = project / "config.toml"
    path.write_text(path.read_text() + "\n[briefings]\nauto_publish = true\n")
    (project / "briefings").mkdir()
    return project


def write_series(root, module, weekly_shares, per_day=100, field="stance", label="skeptic", other="analysis"):
    """weekly_shares: oldest week first, the last one ends on END. Each day has per_day labeled posts."""
    days = []
    weeks = len(weekly_shares)
    start = END - timedelta(days=7 * weeks - 1)
    for i in range(7 * weeks):
        share = weekly_shares[i // 7]
        hit = round(per_day * share)
        d = (start + timedelta(days=i)).isoformat()
        days.append({"date": d, "collected": per_day, "on_topic": per_day, "off_topic": 0, "classified": per_day,
                     "labels": {field: {label: hit, other: per_day - hit}}, "shares": {}, "estimated": False})
    folder = root / "data" / "series"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{module}.json").write_text(json.dumps({"days": days}))


def write_spike(root, day, count, mean=5.0, sd=3.0, label="skeptic"):
    folder = root / "data" / "spikes"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{day}.json"
    old = json.loads(path.read_text())["spikes"] if path.exists() else []
    path.write_text(json.dumps({"date": day, "spikes": old + [
        {"module": "bubble", "field": "stance", "label": label, "count": count, "baseline_mean": mean,
         "baseline_stdev": sd, "ratio": count / mean, "links": []}]}))


@pytest.fixture
def scripted(monkeypatch):
    """A provider that writes from the facts it is given; state["wrong"] plants a wrong number."""
    state = {"calls": 0, "wrong": None, "extra": "", "flip": False}

    def complete(prompt, *, config, prompt_name, schema):
        state["calls"] += 1
        facts = json.loads(re.search(r"<facts>\n(.*)\n</facts>", prompt, re.S).group(1))
        paras = []
        filler = (" The count covers posts on Hacker News, Bluesky and in the news that the tracker"
                  " labeled this week, using the same method as every other week of the series.")
        for f in facts["findings"]:
            move = "rose" if (f["direction"] == "up") != state["flip"] else "fell"
            if f["rule"] == "change":
                text = (f"On the {f['page']}, {f['measure']} {move} from {f['last_week']} to "
                        f"{state['wrong'] or f['this_week']} of labeled posts, a change of {f['change_points']} points.")
            elif f["rule"] == "spike":
                text = f"On {f['date']}, {f['measure']} reached {f['count']} posts on the {f['page']}."
            else:
                text = f"On the {f['page']}, {f['measure']} {move} this week."
            paras.append({"finding_id": f["id"], "text": text + filler * max(1, round(3 / len(facts["findings"])))
                          + state["extra"]})
        top = facts["findings"][0]
        number = top.get("this_week") or top.get("count")
        return json.dumps({"headline": f"{top['measure'].capitalize()} reached {number}",
                           "paragraphs": paras, "linkedin": f"{number}. That is the number this week.\n\nI keep a tracker."})

    monkeypatch.setitem(PROVIDERS, "script", complete)
    monkeypatch.setenv("TRACKER_PROVIDER", "script")
    return state


# ---------------------------------------------------------------- the rules
def test_rule_change_qualifies_and_small_change_is_quiet(cfg):
    write_series(cfg, "bubble", [0.5, 0.6])
    found = A.find(load_config(), END)
    assert [f.id for f in found] == ["bubble:stance:skeptic", "bubble:stance:analysis"]
    f = found[0]
    assert f.rule == "change" and f.direction == "up" and f.facts["change_points"] == "10.0"
    write_series(cfg, "bubble", [0.5, 0.53])
    assert A.find(load_config(), END) == []


def test_rule_change_needs_100_items_both_weeks(cfg):
    write_series(cfg, "bubble", [0.5, 0.7], per_day=10)  # 70 a week
    assert A.find(load_config(), END) == []


def test_rule_baseline_needs_four_weeks(cfg):
    write_series(cfg, "bubble", [0.50, 0.51, 0.50, 0.51, 0.50, 0.545], per_day=1000)  # under the change rule
    found = A.find(load_config(), END)
    assert found and {f.rule for f in found} == {"baseline"}
    assert found[0].facts["baseline_weeks"] == "5"
    # Four alike weeks don't make an ordinary wobble remarkable: the week's own sampling error counts.
    write_series(cfg, "bubble", [0.50, 0.51, 0.50, 0.51, 0.50, 0.54], per_day=40)
    assert A.find(load_config(), END) == []
    write_series(cfg, "bubble", [0.50, 0.51, 0.50, 0.545], per_day=1000)  # only 3 earlier weeks
    assert all(f.rule != "baseline" for f in A.find(load_config(), END))


def test_rule_launch_final_read_this_week(cfg):
    folder = cfg / "data" / "launches"
    folder.mkdir(parents=True)

    def save(points):
        rec = {"id": "x-model", "company": "ExampleAI", "name": "Example-9", "date": "2026-12-01", "listed": True, "attention": points,
               "analysis": {"status": "final", "analyzed": "2026-12-08", "labeled": 80, "verdict": "Leans positive",
                            "counts": {"positive": 50, "negative": 10, "mixed": 20}, "shares": {"positive": 0.625}}}
        (folder / "launches.json").write_text(json.dumps({"launches": {"x-model": rec}}))
    save(600)
    [f] = A.find(load_config(), END)
    assert f.rule == "launch" and f.facts["positive"] == "50" and f.size == pytest.approx(1.2)
    save(300)
    assert A.find(load_config(), END) == []


def launch_and_change(cfg):
    write_series(cfg, "bubble", [0.5, 0.56])                                 # 6 points: size 1.2
    rec = {"id": "x-model", "company": "ExampleAI", "name": "Example-9", "date": "2026-12-01", "listed": True, "attention": 2000,
           "analysis": {"status": "final", "analyzed": "2026-12-08", "labeled": 80, "verdict": "Leans positive",
                        "counts": {"positive": 50, "negative": 10, "mixed": 20}, "shares": {"positive": 0.625}}}
    folder = cfg / "data" / "launches"
    folder.mkdir(parents=True)
    (folder / "launches.json").write_text(json.dumps({"launches": {"x-model": rec}}))


def test_changes_in_the_talk_come_before_launches(cfg, scripted):
    launch_and_change(cfg)
    found = A.find(load_config(), END)
    assert found[0].rule == "launch"                                         # the bigger of the two
    assert [f.rule for f in A.top(found, 3)] == ["change", "launch"]
    assert A.weekly(load_config(), FRIDAY, publish=True)["findings"][0]["id"].startswith("bubble:")


def test_a_launch_alone_gets_a_headline_about_the_reaction(cfg, scripted):
    launch_and_change(cfg)
    write_series(cfg, "bubble", [0.5, 0.5])
    A.run(load_config(), FRIDAY)
    text = (cfg / "briefings" / "2026-12-11.md").read_text()
    title = text.splitlines()[0]
    assert title.startswith("# Reaction to ") and title.endswith("50 positive posts, 10 negative") and "Example-9" in title


def test_a_scaled_up_count_says_about(cfg):
    write_spike(cfg, "2026-12-07", 40)
    path = cfg / "data" / "spikes" / "2026-12-07.json"
    path.write_text(path.read_text().replace('"count": 40', '"count": 40, "estimated": true'))
    [f] = A.find(load_config(), END)
    assert f.facts["count"] == "about 40"


def test_rule_spike_needs_3_sd_and_30_items(cfg):
    write_spike(cfg, "2026-12-07", 40)               # z = 11.7
    write_spike(cfg, "2026-12-08", 25, label="booster")   # under 30
    write_spike(cfg, "2026-12-09", 32, mean=20, sd=10, label="joke")  # z = 1.2
    write_spike(cfg, "2026-11-20", 90, label="analysis")  # another week
    found = A.find(load_config(), END)
    assert [f.id for f in found] == ["spike:2026-12-07:bubble:stance:skeptic"]


def test_ranking_keeps_the_biggest_three(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.65], per_day=100)                    # 15 points: size 3
    write_series(cfg, "slop", [0.3, 0.36], per_day=100, field="where", label="search", other="feeds")  # 6 points: 1.2
    write_spike(cfg, "2026-12-07", 40, mean=5, sd=5)                          # z 7: size 2.33
    found = A.find(load_config(), END)
    assert [round(f.size, 2) for f in found] == [3.0, 3.0, 2.33, 1.2, 1.2]
    out = A.weekly(load_config(), FRIDAY, publish=True)
    # One per field: the falling mirror image of the rising skeptic share is left out.
    assert [f["id"] for f in out["findings"]] == ["bubble:stance:skeptic", "spike:2026-12-07:bubble:stance:skeptic",
                                                  "slop:where:search"]


# ---------------------------------------------------------------- publishing and checks
def test_qualifying_week_publishes_the_checked_ai_draft(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.6])
    out = A.run(load_config(), FRIDAY)
    w = out["weekly"]
    assert w["status"] == "published" and w["draft"] == "ai" and w["problems"] == [] and scripted["calls"] == 1
    text = (cfg / "briefings" / "2026-12-11.md").read_text()
    assert text.startswith("# Skeptical takes reached 60.0%") and "from 50.0% to 60.0%" in text
    assert "[Bubble Meter](https://eyesonai.traviszane.com/bubble/)" in text
    assert A.meta(cfg / "briefings" / "2026-12-11.md")["type"] == "auto"
    log = json.loads((cfg / "data" / "briefings" / "log.json").read_text())
    assert log["weeks"][0]["status"] == "published"
    assert A.notify_items(out) == [w]
    usage = [json.loads(p.read_text()) for p in (cfg / "data" / "runs").glob("*autobrief*.json")]
    assert usage and usage[0]["gemini_requests"] == 1
    # The same Friday again does nothing.
    assert A.run(load_config(), FRIDAY)["weekly"]["status"] == "already_done" and scripted["calls"] == 1


def test_wrong_number_falls_back_to_the_template(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.6])
    scripted["wrong"] = "64.0%"
    w = A.run(load_config(), FRIDAY)["weekly"]
    assert w["draft"] == "template" and any("64.0" in p for p in w["problems"])
    text = (cfg / "briefings" / "2026-12-11.md").read_text()
    assert "64.0" not in text
    assert "skeptical takes rose from 50.0% to 60.0% of labeled posts, a change of 10.0 points" in text
    assert "Skeptical takes rose from 50.0% to 60.0% of labeled posts" in text.splitlines()[0]
    assert scripted["calls"] == 2                     # one retry with the check's findings, then the template
    assert "64.0%" in w["rejected"]
    calls = []
    notify.send([w], "o/r", lambda m, u, b: calls.append(b))
    assert "The AI draft that failed the check (not published)" in calls[0]["body"]


def test_retry_fixes_the_draft(cfg, scripted, monkeypatch):
    write_series(cfg, "bubble", [0.5, 0.6])
    scripted["wrong"] = "64.0%"
    original = PROVIDERS["script"]

    def once_wrong(prompt, **kw):
        if "FAILED THESE CHECKS" in prompt and "number 64.0 not in the data" in prompt:
            scripted["wrong"] = None
        return original(prompt, **kw)
    monkeypatch.setitem(PROVIDERS, "script", once_wrong)
    w = A.run(load_config(), FRIDAY)["weekly"]
    assert w["draft"] == "ai" and scripted["calls"] == 2


def test_wrong_direction_falls_back(cfg, scripted):
    write_series(cfg, "bubble", [0.6, 0.5])  # skeptic share fell; the draft says it rose
    scripted["flip"] = True
    w = A.run(load_config(), FRIDAY)["weekly"]
    assert w["draft"] == "template" and any("direction" in p for p in w["problems"])


def test_style_breaches_fall_back(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.6])
    scripted["extra"] = " This was driven by a massive story."
    w = A.run(load_config(), FRIDAY)["weekly"]
    assert w["draft"] == "template" and '"driven by"' in w["problems"] and '"massive"' in w["problems"]


@pytest.mark.parametrize("text,problem", [
    ("Skeptic talk rose because of a launch.", '"because"'),
    ("OpenAI is the winner this week.", '"winner"'),
    ("Google beat Meta.", '"beat"'),
    ("Talk skyrocketed.", '"skyrocketed"'),
    ('People said "it is over".', "quotation marks"),
    ("See https://example.com now.", "links in the text"),
    ("Wow!", "exclamation mark"),
])
def test_style_check(text, problem):
    assert problem in A.check_style(text, None)


def test_style_check_passes_neutral_text_and_counts_words():
    assert A.check_style("Skeptical takes rose from 50.0% to 60.0% of labeled posts.", None) == []
    assert A.check_style("Too short.", (150, 250)) == ["2 words (needs 150-250)"]


def test_quiet_week_logs_one_line_and_writes_nothing(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.52])
    w = A.run(load_config(), FRIDAY)["weekly"]
    assert w["status"] == "quiet" and scripted["calls"] == 0
    assert list((cfg / "briefings").glob("*.md")) == []
    log = json.loads((cfg / "data" / "briefings" / "log.json").read_text())
    assert log["weeks"] == [{"date": "2026-12-11", "period": "Dec 4–Dec 10", "status": "quiet"}]


def test_owner_briefing_wins(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.6])
    (cfg / "briefings" / "2026-12-08.md").write_text("# My own read\n\nWritten by hand.\n")
    w = A.run(load_config(), FRIDAY)["weekly"]
    assert w["status"] == "manual" and w["file"] == "2026-12-08.md" and scripted["calls"] == 0
    assert not (cfg / "briefings" / "2026-12-11.md").exists()


def test_owner_briefing_dated_on_the_first_day_belongs_to_the_week_before(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.6])
    (cfg / "briefings" / "2026-12-04.md").write_text("# Last week\n\nWritten Friday about the week before.\n")
    assert A.run(load_config(), FRIDAY)["weekly"]["status"] == "published"


def test_catch_up_publishes_a_missed_week(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.6])
    out = A.catch_up(load_config(), END)          # a Thursday: any weekday works
    assert out["weekly"]["status"] == "published" and (cfg / "briefings" / "2026-12-11.md").exists()
    assert A.notify_items(out) == [out["weekly"]]


def test_dry_run_writes_nothing(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.6])
    out = A.run(load_config(), FRIDAY, dry_run=True)
    assert out["weekly"]["status"] == "would_publish" and "text" in out["weekly"]
    assert not (cfg / "briefings" / "2026-12-11.md").exists() and not (cfg / "data" / "briefings").exists()


def test_not_friday_runs_no_weekly_check(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.6])
    assert A.run(load_config(), FRIDAY + timedelta(days=1))["weekly"] is None


# ---------------------------------------------------------------- spike notes
def test_spike_notes_one_a_day_three_a_week(cfg, scripted):
    write_spike(cfg, "2026-12-07", 40)
    write_spike(cfg, "2026-12-07", 60, label="booster")
    out = A.run(load_config(), date(2026, 12, 8))
    assert [n["status"] for n in out["notes"]] == ["published", "over_limit"]
    note = out["notes"][0]
    assert note["finding"].endswith(":booster") and note["draft"] == "template"   # the bigger one first
    assert scripted["calls"] == 0                     # one number needs no model
    text = (cfg / "briefings" / "2026-12-08-spike.md").read_text()
    assert A.meta(cfg / "briefings" / "2026-12-08-spike.md")["type"] == "spike"
    assert text.startswith("# Booster takes: 60 posts on Dec 7") and "One busy day is not a trend" in text
    for day in ("2026-12-08", "2026-12-09", "2026-12-10"):
        write_spike(cfg, day, 50)
    results = [A.run(load_config(), date.fromisoformat(d) + timedelta(days=1))["notes"]
               for d in ("2026-12-08", "2026-12-09", "2026-12-10")]
    assert [r[0]["status"] for r in results] == ["published", "published", "over_limit"]  # 3 in 7 days


def test_a_move_inside_the_noise_is_quiet(cfg):
    """10 points on 210 posts a week is under two standard errors: not a finding."""
    write_series(cfg, "bubble", [0.5, 0.6], per_day=30)
    assert A.find(load_config(), END) == []


def test_post_counts_and_uncharted_labels_are_never_findings(cfg):
    write_spike(cfg, "2026-12-07", 90, label="other")
    assert A.find(load_config(), END) == []


# ---------------------------------------------------------------- takedown and the site
def test_takedown_moves_the_file_and_the_site_drops_it(cfg, scripted, tmp_path):
    write_series(cfg, "bubble", [0.5, 0.6])
    A.run(load_config(), FRIDAY)
    assert takedown.takedown(load_config(), "2026-12-11.md") == "briefings/unpublished/2026-12-11.md"
    assert not (cfg / "briefings" / "2026-12-11.md").exists()
    assert (cfg / "briefings" / "unpublished" / "2026-12-11.md").exists()
    log = json.loads((cfg / "data" / "briefings" / "log.json").read_text())
    assert log["weeks"][0]["status"] == "taken_down"
    assert A.run(load_config(), FRIDAY)["weekly"]["status"] == "already_done"  # never republished
    with pytest.raises(ValueError):
        takedown.takedown(load_config(), "../config.toml")
    with pytest.raises(FileNotFoundError):
        takedown.takedown(load_config(), "2026-12-11.md")
    body = notify.issue({"kind": "weekly", "text": "# T\n\nx", "url": "u", "file": "2026-12-11.md"}, "o/r")["body"]
    assert takedown.from_issue(body) == "2026-12-11.md"


def _site(cfg, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "site").symlink_to(REPO / "site")
    (repo / "docs").symlink_to(REPO / "docs")
    (repo / "briefings").symlink_to(cfg / "briefings")
    out = tmp_path / "out"
    site_build.build(out=out, data=cfg / "data", repo=repo)
    return out


def test_site_shows_auto_briefing_with_label_chart_and_quiet_weeks(cfg, scripted, tmp_path, monkeypatch):
    write_series(cfg, "bubble", [0.5, 0.52])
    A.run(load_config(), FRIDAY - timedelta(days=7))           # quiet
    write_series(cfg, "bubble", [0.5, 0.52, 0.6])
    A.run(load_config(), FRIDAY)
    (cfg / "briefings" / "2026-11-20.md").write_text("# Owner piece\n\nHand written.\n")
    out = _site(cfg, tmp_path, monkeypatch)
    page = (out / "briefing" / "2026-12-11" / "index.html").read_text()
    assert "Written automatically from Eyes on AI data" in page and "/methodology/#briefings" in page
    assert "<svg" in page and "og/briefing-2026-12-11.png" in page and "eyesonai:" not in page
    index = (out / "briefing" / "index.html").read_text()
    assert "Quiet week: nothing moved by more than its margin of error" in index and "Owner piece" in index
    assert index.index("Weekly briefing") < index.index("Quiet week:") < index.index("Owner piece")
    assert ">Briefings<" in index
    assert (out / "og" / "briefing-2026-12-11.png").exists()
    methodology = (out / "methodology" / "index.html").read_text()
    assert 'id="briefings"' in methodology and "every\nnumber in the draft matches the data" in methodology


def test_home_page_shows_the_latest_uncorrected_briefing(cfg, scripted, tmp_path, monkeypatch):
    write_series(cfg, "bubble", [0.5, 0.6])
    A.run(load_config(), FRIDAY)

    class Day(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(site_build, "datetime", Day)
    (cfg / "briefings" / "2026-12-12-spike.md").write_text('# A spike\n\n<!-- eyesonai: {"type": "spike"} -->\n\nOne day.\n')
    (cfg / "briefings" / "2026-12-13.md").write_text("# Withdrawn\n\n> **Correction, December 14.** It was noise.\n")
    home = (_site(cfg, tmp_path, monkeypatch) / "index.html").read_text()
    assert "Skeptical takes reached 60.0%" in home and 'href="/briefing/2026-12-11/"' in home
    assert "A spike" not in home and "Withdrawn" not in home


# ---------------------------------------------------------------- notification issues
def test_issue_contents_and_auto_close(cfg, scripted):
    write_series(cfg, "bubble", [0.5, 0.6])
    item = A.notify_items(A.run(load_config(), FRIDAY))[0]
    calls = []

    def fake_api(method, url, body):
        calls.append((method, url, body))
        if method == "GET":
            return [{"number": 1, "created_at": "2026-12-01T07:30:00Z"},
                    {"number": 2, "created_at": "2026-12-10T07:30:00Z"}]
        return {"number": 3}
    notify.send([item], "traviszane/ai-narrative-tracker", fake_api)
    method, url, body = calls[0]
    assert method == "POST" and url.endswith("/repos/traviszane/ai-narrative-tracker/issues")
    assert body["assignees"] == ["traviszane"] and body["labels"] == ["auto-briefing"]
    assert body["title"] == "Weekly briefing: Skeptical takes reached 60.0%"
    text = body["body"]
    assert "https://eyesonai.traviszane.com/briefing/2026-12-11/" in text
    assert "from 50.0% to 60.0%" in text and "eyesonai:" not in text            # published text, no metadata
    assert "LinkedIn draft" in text and "60.0%. That is the number this week." in text
    assert "nothing posts automatically" in text and "**First comment:** https://eyesonai" in text
    assert "`takedown`" in text and "<!-- takedown-path: 2026-12-11.md -->" in text
    closed = notify.close_old("o/r", fake_api, 7, now=datetime(2026, 12, 11, 8, tzinfo=timezone.utc))
    assert closed == [1] and calls[-1] == ("PATCH", "https://api.github.com/repos/o/r/issues/1",
                                           {"state": "closed", "state_reason": "completed"})


def test_takedown_workflow_is_owner_only_and_rebuilds_the_site():
    wf = (REPO / ".github" / "workflows" / "takedown.yml").read_text()
    assert "github.actor == github.repository_owner" in wf and "labels.*.name, 'auto-briefing'" in wf
    assert "workflow_dispatch" in wf and "python -m tracker.takedown" in wf
    assert "${{ github.event.issue.body }}" not in wf.split("run:", 1)[1]  # body only via env
    assert "takedown]" in (REPO / ".github" / "workflows" / "pages.yml").read_text()


def workflow(name):
    """(the whole file, {step name: its text}) of a GitHub Actions workflow."""
    text = (REPO / ".github" / "workflows" / f"{name}.yml").read_text()
    return text, dict(s.split("\n", 1) for s in text.split("      - name: ")[1:])


def test_nightly_job_saves_the_data_and_ends():
    text, steps = workflow("daily")
    assert list(steps) == ["Run the pipeline", "Upload raw text", "Automatic briefing", "Commit new data", "Notify the owner",
                           "Close week-old notification issues"]       # the site updates once this job ends: nothing slow after the data
    assert all("continue-on-error: true" in steps[s] for s in list(steps)[2:3] + list(steps)[4:])
    assert "tracker.autobrief" in steps["Automatic briefing"] and "issues: write" in text
    script = REPO / ".github" / "commit-data.sh"
    assert script.name in steps["Commit new data"] and script.stat().st_mode & 0o100
    assert "git add data/ briefings/" in script.read_text() and "git pull --rebase && git push" in script.read_text()
    assert "--no-verify" in script.read_text()


def test_upkeep_runs_after_the_nightly_job_and_never_beside_it():
    text, steps = workflow("upkeep")
    daily, pages = workflow("daily")[0], workflow("pages")[0]
    assert "workflows: [daily]" in text and "workflows: [daily, upkeep, takedown]" in pages
    group = re.compile(r"concurrency:\n  group: (\w+)\n  cancel-in-progress: false")
    assert group.search(text).group(1) == group.search(daily).group(1)          # never two processes calling Gemini
    assert list(steps) == ["Label past posts again under a clearer definition", "Repeat the checks that are a month old", "Commit the results"]
    assert "tracker.relabel" in text and "tracker.checks --due" in text and "commit-data.sh" in steps["Commit the results"]
    job = text.split("jobs:")[1].split("steps:")[0]
    assert "continue-on-error: true" in job                                     # a red run would email the owner
    limits = [int(n) for n in re.findall(r"timeout-minutes: (\d+)", text)]
    assert limits[0] > sum(limits[1:])


def test_shipped_config_publishes_with_the_spec_thresholds():
    s = A.settings(load_config(REPO / "config.toml"))
    assert s["auto_publish"] is True                              # turned on by the owner, 2026-12-08
    assert s["share_change_pp"] == 5.0 and s["notes_per_week"] == 3


def test_workflow_commands_are_valid_yaml():
    """On December 29, 2026 `run: script "daily: ..."` was pushed: a colon and a space inside an unquoted value.
    GitHub refuses the whole file then, so the nightly job would not have started."""
    files = sorted((REPO / ".github" / "workflows").glob("*.yml"))
    assert len(files) == 6
    for path in files:
        for n, line in enumerate(path.read_text().splitlines(), 1):
            value = re.match(r"\s*(?:- )?[\w-]+: +(?![|>\"'\[{#])(.*)", line)
            text = re.sub(r"\s#.*", "", value.group(1)) if value else ""        # without a comment at the end
            assert ": " not in text and not text.endswith(":"), f"{path.name}:{n} needs quotes or a block: {line.strip()}"
