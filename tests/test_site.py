"""Website build: real data, empty data, minimum sample, no post text, OG images. No network."""

import json
import re
import shutil
from html import unescape
from pathlib import Path

import pytest
from PIL import Image

from tracker.aggregate import write_json
from tracker.web import build as site_build
from tracker.web import charts

from conftest import REPO, write_config

PAGES = ["index.html", "checks/index.html", "mood/index.html", "bubble/index.html", "slop/index.html", "launches/index.html",
         "briefing/index.html", "claims/index.html", "methodology/index.html", "about/index.html", "404.html"]
SCRIPTS = ['<script src="/assets/theme.js">', '<script src="/assets/claims.js" defer>']
SECRET = "SECRET-POST-TEXT-must-never-appear"


@pytest.fixture
def repo(tmp_path):
    """A repo-shaped folder: the real site/ and docs/, plus a briefings/ folder for the test."""
    root = tmp_path / "repo"
    root.mkdir()
    (root / "site").symlink_to(REPO / "site")
    (root / "docs").symlink_to(REPO / "docs")
    (root / "briefings").mkdir()
    return root


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    """The site as it ships, with the real data and briefings. Built once; tests only read it."""
    root = tmp_path_factory.mktemp("live")
    with pytest.MonkeyPatch.context() as m:
        m.setenv("TRACKER_CONFIG", str(write_config(root)))
        return site_build.build(out=root / "out", data=REPO / "data", repo=REPO)


def build(repo, data, tmp_path):
    out = tmp_path / "out"
    site_build.build(out=out, data=data, repo=repo)
    return out


def all_text(out: Path) -> str:
    return "\n".join(p.read_text(errors="ignore") for p in out.rglob("*")
                     if p.is_file() and p.suffix in {".html", ".json", ".txt", ".xml", ".css", ".js"})


def test_builds_with_real_data(live):
    out = live
    for page in PAGES:
        html = (out / page).read_text()
        assert "Eyes on AI" in html and "<h1" in html, page
    home = (out / "index.html").read_text()
    assert 'property="og:image" content="https://eyesonai.traviszane.com/og/home.png"' in home
    assert "Test it" in home and "<svg" in home and 'class="pill' in home
    assert (out / "CNAME").read_text().strip() == "eyesonai.traviszane.com"
    assert Image.open(out / "favicon.ico").size == (256, 256) and '<link rel="icon" href="/favicon.ico"' in home
    assert Image.open(out / "apple-touch-icon.png").size == (180, 180)
    assert "https://eyesonai.traviszane.com/mood/" in (out / "sitemap.xml").read_text()
    assert (out / "assets" / "tokens.css").read_text().count("--accent:") == 3  # light, dark x2
    for font in ("Anton-Regular", "Inter", "JetBrainsMono"):  # small WOFF2s, all preloaded: no font flash
        assert f'<link rel="preload" href="/fonts/{font}.woff2" as="font"' in home
        assert (out / "fonts" / f"{font}.woff2").stat().st_size < 150_000
    assert not list((out / "fonts").glob("*.ttf")) and ".ttf" not in (out / "assets" / "tokens.css").read_text()
    assert re.findall(r"<script\b[^>]*>", home) == SCRIPTS                     # no trackers
    mood = (out / "mood" / "index.html").read_text()
    assert re.findall(r"<script\b[^>]*>", mood) == SCRIPTS[:1]


def test_builds_with_empty_data(project, repo, tmp_path):
    empty = tmp_path / "empty-data"
    empty.mkdir()
    out = build(repo, empty, tmp_path)
    for page in PAGES:
        assert (out / page).is_file(), page
    assert "collecting its first week" in (out / "index.html").read_text()
    assert "no data yet" in (out / "mood" / "index.html").read_text()
    assert "No announcements with enough discussion" in (out / "launches" / "index.html").read_text()
    assert "No briefing yet" in (out / "briefing" / "index.html").read_text()
    assert "No check has run yet" in (out / "checks" / "index.html").read_text()
    assert "Should you trust" not in (out / "index.html").read_text()
    assert Image.open(out / "og" / "home.png").size == (1200, 630)


def topic_block(html: str, name: str) -> str:
    return next(b.split("</tr>")[0] for b in html.split('<tr class="topic">')[1:] if f'<th scope="row">{name}</th>' in b)


def mood_day(day: str, labeled: dict[str, int]) -> dict:
    topics = {}
    for tid, n in labeled.items():
        neg = n // 2
        topics[tid] = {"name": tid.title(), "labeled": n,
                       "counts": {"sentiment": {"positive": n - neg, "negative": neg, "neutral": 0},
                                  "framing": {"doom": n // 4, "utopia": 0, "economic": n - n // 4,
                                              "everyday": 0, "regulation_ethics": 0}}}
    total = sum(labeled.values())
    return {"date": day, "total_items": total, "doom_share": 0.25, "utopia_share": 0.0,
            "doom_utopia_balance": 0.25, "topics": topics,
            "counts": {"sentiment": {"positive": total - total // 2, "negative": total // 2, "neutral": 0},
                       "framing": {"doom": total // 4, "utopia": 0, "economic": total - total // 4,
                                   "everyday": 0, "regulation_ethics": 0}}}


def test_topics_under_minimum_show_not_enough_data(project, repo, tmp_path):
    data = tmp_path / "pubdata"
    (data / "series").mkdir(parents=True)
    days = [mood_day(f"2026-11-2{d}", {"openai": 30, "anthropic": 3}) for d in range(2, 9)]
    (data / "series" / "mood.json").write_text(json.dumps({"days": days}))
    html = (build(repo, data, tmp_path) / "mood" / "index.html").read_text()
    anthropic = topic_block(html, "Anthropic")
    assert "Not enough data" not in anthropic  # 3 x 7 = 21 >= 20 over the week
    days = [mood_day(f"2026-11-2{d}", {"openai": 30, "anthropic": 2}) for d in range(2, 9)]
    (data / "series" / "mood.json").write_text(json.dumps({"days": days}))
    html = (build(repo, data, tmp_path) / "mood" / "index.html").read_text()
    anthropic = topic_block(html, "Anthropic")
    assert "Not enough data (20 posts needed)" in anthropic
    assert "%" not in anthropic  # no shares for a small sample
    openai = topic_block(html, "Openai")
    assert "50.0% (±" in openai
    assert "not a ranking" in html


def test_no_post_text_anywhere(project, repo, tmp_path):
    data = tmp_path / "pubdata"
    shutil.copytree(REPO / "data", data, ignore=shutil.ignore_patterns("raw"))
    # Plant post text where a careless build might pick it up.
    (data / "raw" / "bubble").mkdir(parents=True)
    (data / "raw" / "bubble" / "2026-11-27.jsonl").write_text(json.dumps({"text": SECRET}) + "\n")
    labels = data / "labels" / "bubble" / "2026-11-27.json"
    rows = json.loads(labels.read_text())
    rows[0]["text"] = SECRET
    labels.write_text(json.dumps(rows))
    spikes = sorted((data / "spikes").glob("*.json"))[-1]   # the newest: the home page lists recent ones
    payload = json.loads(spikes.read_text())
    payload["spikes"] = [{"module": "bubble", "field": "stance", "label": "skeptic", "count": 99,
                          "baseline_mean": 9, "ratio": 11, "text": SECRET,
                          "links": [{"url": "https://news.ycombinator.com/item?id=1", "source": "hn",
                                     "score": 5, "text": SECRET}]}]
    spikes.write_text(json.dumps(payload))
    out = build(repo, data, tmp_path)
    assert "news.ycombinator.com/item?id=1" in (out / "index.html").read_text()  # links are shown
    assert SECRET not in all_text(out)  # not in pages, not in the public data copies
    assert not (out / "data" / "raw").exists() and not (out / "data" / "labels").exists()


def test_briefings_render_with_archive_and_og(project, repo, tmp_path):
    (repo / "briefings" / "2026-11-23.md").write_text("# First look\n\nDoom talk was **low**.\n")
    (repo / "briefings" / "2026-11-30.md").write_text("# Data centers in the spotlight\n\nNegative talk rose.\n")
    (repo / "briefings" / "notes.md").write_text("ignored: not a dated file")
    out = build(repo, REPO / "data", tmp_path)
    index = (out / "briefing" / "index.html").read_text()
    assert "Data centers in the spotlight" in index and "First look" in index  # latest + archive
    page = (out / "briefing" / "2026-11-23" / "index.html").read_text()
    assert "<strong>low</strong>" in page
    assert "og/briefing-2026-11-23.png" in page
    for day in ("2026-11-23", "2026-11-30"):
        img = Image.open(out / "og" / f"briefing-{day}.png")
        assert img.size == (1200, 630) and img.mode == "RGB"
    assert not (out / "briefing" / "notes").exists()


def test_og_image_is_light_even_in_dark_mode(live):
    img = Image.open(live / "og" / "home.png").convert("RGB")
    assert img.getpixel((5, 5)) == (0xFA, 0xFA, 0xFC)  # light background token


def test_charts_are_accessible():
    svg = charts.line([charts.Series("Doom", [0.1, 0.2], True)], ["a", "b"], label="Doom rose to 20%")
    assert 'role="img" aria-label="Doom rose to 20%"' in svg and "Show the data" in svg
    assert 'class="wide"' in svg and 'class="narrow"' in svg


def test_external_links_open_in_a_new_tab(project, repo, tmp_path):
    import re
    (repo / "briefings" / "2026-11-30.md").write_text("# T\n\nSee [HN](https://news.ycombinator.com) and [mood](/mood/).\n")
    out = build(repo, REPO / "data", tmp_path)
    anchors = [a for p in out.rglob("*.html") for a in re.findall(r"<a\b[^>]*>", p.read_text())]
    external = [a for a in anchors if re.search(r'href="https?://', a) and "eyesonai.traviszane.com" not in a]
    internal = [a for a in anchors if re.search(r'href="/', a)]
    assert external and internal
    assert all('target="_blank"' in a and "noopener" in a for a in external)
    assert not any("target=" in a for a in internal)
    assert 'href="https://traviszane.com" target="_blank" rel="noopener"' in (out / "index.html").read_text()  # footer credit


def test_hostile_content_never_runs(project, repo, tmp_path):
    """Raw HTML and script links in a briefing (say, from an AI draft) are shown as text or
    neutralized; every page carries the Content-Security-Policy."""
    (repo / "briefings" / "2026-12-01.md").write_text(
        "# Planted\n\n<script>alert(1)</script>\n\n<img src=x onerror=alert(2)>\n\n"
        "Click [here](javascript:alert(3)) or [there](JaVaScRiPt&#58;alert(4)) or "
        "[data](data:text/html;base64,PHNjcmlwdD4=) or [fine](https://example.com/ok).\n\n"
        "<!-- a hidden note -->\n")
    out = build(repo, REPO / "data", tmp_path)
    page = (out / "briefing" / "2026-12-01" / "index.html").read_text()
    body = page.split('id="bt"', 1)[1]
    assert "<script>alert" not in body and "&lt;script&gt;alert(1)&lt;/script&gt;" in body
    assert "<img" not in body and "onerror=alert" not in body.replace("&lt;img src=x onerror=alert(2)&gt;", "")
    assert "javascript:" not in page.lower() and "data:text/html" not in page
    assert 'href="https://example.com/ok"' in body and "hidden note" not in page
    for html in out.rglob("*.html"):
        text = html.read_text()
        assert ("Content-Security-Policy" in text and "script-src 'self'" in text
                and "object-src 'none'" in text), html
        assert re.findall(r"<script\b[^>]*>", text) in ([], SCRIPTS[:1], SCRIPTS), html


@pytest.mark.parametrize("url,safe", [
    ("https://news.ycombinator.com/item?id=1", True), ("/mood/", True), ("#top", True),
    ("mailto:a@example.com", True), ("javascript:alert(1)", False), (" java\tscript:alert(1)", False),
    ("&#106;avascript:alert(1)", False), ("vbscript:x", False), ("data:text/html,x", False),
])
def test_safe_urls(url, safe):
    html = site_build.safe_urls(f'<a href="{url}">x</a>')
    assert (html == f'<a href="{url}">x</a>') is safe and (safe or html == '<a href="#">x</a>')


def test_charts_leave_missing_days_blank():
    from tracker.web import periods
    rows = periods.on_calendar([{"date": "2026-12-01"}, {"date": "2026-12-02"}, {"date": "2026-12-04"}, {"date": "2026-12-05"}])
    assert [r["date"][-2:] for r in rows] == ["01", "02", "03", "04", "05"]
    svg = charts.line([charts.Series("Doom", [0.1, 0.2, None, 0.2, 0.1], True)], list("abcde"), label="x")
    assert svg.count("<polyline") == 4            # two stretches, drawn wide and narrow


def test_internal_links_point_at_pages_that_exist(live):
    out = live
    ids = {}
    for page in out.rglob("*.html"):
        for href in re.findall(r'href="(/[^"]*)"', page.read_text()):
            path, _, frag = href.partition("#")
            target = out / path.lstrip("/")
            target = target / "index.html" if path.endswith("/") else target
            assert target.is_file(), (page, href)
            if frag and "/claims/" not in path:
                ids.setdefault(target, set(re.findall(r'id="([^"]+)"', target.read_text())))
                assert frag in ids[target], (page, href)


def test_checks_page_shows_every_result_and_the_mistakes(live):
    page = (live / "checks" / "index.html").read_text()
    for name in [p.stem for p in (REPO / "data" / "checks").glob("*.json")] + ["second-reader", "corrections"]:
        assert f'id="{name}"' in page, name
        assert name == "corrections" or f'href="#{name}"' in page
    assert "no person has labeled the posts" in page and "made by Anthropic" in page        # who the second reader is
    assert ">Corrections</h2>" in page and 'href="/briefing/2026-12-16-spike/"' in page
    home = (live / "index.html").read_text()
    assert 'href="/checks/#names"' in home and ">Checks</a>" in home
    assert "eyesonai.traviszane.com/checks/" in (live / "llms.txt").read_text() and "/checks/" in (live / "sitemap.xml").read_text()


def reader_says(data, module, ours, theirs, fld, n=200):
    """A second reader who says `theirs` for one post in five that we call `ours`."""
    path = data / "audit" / "second-rater.json"
    old = json.loads(path.read_text())["posts"] if path.is_file() else []
    rows = [{"module": module, "first": {fld: ours}, "second": {fld: ours if k % 5 else theirs}} for k in range(n)]
    write_json(path, {"rater": "Second", "labeled_on": "2026-12-29", "posts": old + rows})


def topic_day(day, module, labels):
    n = sum(next(iter(labels.values())).values())
    return {"date": day, "module": module, "collected": n, "off_topic": 0, "on_topic": n, "classified": n, "by_source": {"hn": n},
            "labels": labels, "shares": {f: {k: v / n for k, v in c.items()} for f, c in labels.items()}, "estimated": labels}


@pytest.fixture
def week(tmp_path):
    """Seven days of made-up counts for every module, no labels files."""
    data = tmp_path / "week"
    (data / "series").mkdir(parents=True)
    dates = [f"2026-12-0{d}" for d in range(1, 8)]
    (data / "series" / "mood.json").write_text(json.dumps({"days": [mood_day(d, {"openai": 40, "agi": 40}) for d in dates]}))
    bubble = {"stance": {"skeptic": 60, "booster": 10, "analysis": 30, "joke": 0, "other": 0},
              "subject": {"valuations": 50, "capex": 10, "jobs": 10, "capabilities": 20, "other": 10}}
    slop = {"where": {"books_and_art": 40, "feeds": 30, "search": 5, "marketing": 5, "code": 5, "customer_support": 5, "other": 10}}
    for m, labels in (("bubble", bubble), ("slop", slop)):
        (data / "series" / f"{m}.json").write_text(json.dumps({"days": [topic_day(d, m, labels) for d in dates]}))
    return data


def test_pages_give_the_second_readers_number_in_one_plain_line(project, repo, week, tmp_path):
    read = lambda out, page: unescape((out / page / "index.html").read_text())
    out = build(repo, week, tmp_path)
    assert all("second AI model read" not in read(out, p) for p in ("mood", "bubble", "slop"))      # no second reading, nothing to say
    reader_says(week, "mood", "negative", "neutral", "sentiment")
    reader_says(week, "bubble", "skeptic", "other", "stance")
    reader_says(week, "slop", "books_and_art", "other", "where")
    out = build(repo, week, tmp_path)
    # By our labels 50%, 60% and 40%. The second reader takes one in five of those away.
    for page, says in (("mood", "the negative share nearer 40%, with the positive share at 50%."), ("bubble", "skeptics nearer 48%, with boosters at 10%."),
                       ("slop", "books and art nearer 32%, with social feeds next at 30%.")):
        html = read(out, page)
        assert f"It would put {says}" in html, page
        assert html.count("A second AI model read") == 1 and 'href="/checks/#second-reader"' in html
        assert not re.search("unsettled|upper estimate|isn't settled|days done", html, re.I)


def test_a_card_and_the_page_it_opens_agree(live):
    """Both say "this week", so both have to mean the same days."""
    read = lambda page: unescape((live / page / "index.html").read_text())
    for page in ("mood", "bubble", "slop"):
        card = re.search(rf'<a href="/{page}/">([^<]+)</a></h2>\s*<p>([^<]+)</p>', read("."))
        first, second = re.findall(r"\d+\.\d% \(±\d+\.\d\)", card[2])[:2]
        lede = re.search(r'<p class="lede">([^<]+)</p>', read(page))[1]
        assert first in lede and (second in lede or page == "slop"), page
        assert re.sub(r" about AI ", " ", card[1]) in re.sub(r" about AI ", " ", read(page)), page


def test_doom_against_utopia_says_how_firm_the_lead_is(project, repo, week, tmp_path):
    read = lambda out: unescape((out / "mood" / "index.html").read_text())
    assert "Over the whole period doom leads by 25.0 points, give or take" in read(build(repo, week, tmp_path))
    reader_says(week, "mood", "doom", "utopia", "framing")                       # a fifth of the doom moves across
    html = read(build(repo, week, tmp_path))
    assert re.search(r"doom leads by 25\.0 points, give or take \d\.\d\. A second AI reader puts the gap at \d+\.\d points, give or take \d+\.\d, "
                     r"so (we call it a lean|it's too close to call)\.", html)


def test_what_came_up_most():
    from tracker.web.findings import ahead, came_up, outnumber
    words = {"a": "social feeds", "b": "code", "c": "search", "other": "other"}
    assert came_up(words, {"a": 60, "b": 20, "c": 1, "other": 90}, 200, "posts") == ("Social feeds came up 3.0 times as often as code in posts", "a", "b")
    assert came_up(words, {"a": 38, "b": 46, "c": 1, "other": 0}, 100, "posts")[0] == "Code and social feeds came up most in posts: 46% and 38% of posts"
    assert came_up(words, {"a": 38, "b": 0, "c": 0, "other": 0}, 100, "posts")[0] == "Social feeds came up most in posts: 38% of posts"
    assert outnumber("negative", "positive", 30, 10, 100, "today") == "Negative posts outnumbered positive ones about 3 to 1 today"
    assert outnumber("negative", "positive", 10, 30, 100, "today", "posts about AI") == "Positive posts about AI outnumbered negative ones about 3 to 1 today"
    assert outnumber("negative", "positive", 70, 15, 100, "today") == "Negative posts outnumbered positive ones about 5 to 1 today"
    assert ahead("Skeptics", "Believers", 12, 58, True) == "Believers, by about 5 to 1" and ahead("Skeptics", "Believers", 5, 0, True) == "Skeptics"
    assert ahead("Negative", "Positive", 40, 30, True) == "Negative, by 1.3 to 1" and ahead("Negative", "Positive", 40, 38, False) == "About even"
    assert outnumber("negative", "positive", 30, 28, 100, "today") == "Negative and positive posts ran close today: 30% vs. 28%"


def test_topic_title_names_topics_and_only_counts_companies():
    from types import SimpleNamespace
    from tracker.web.build import _topics_title
    overall = SimpleNamespace(value=0.4)
    row = lambda name, v, clear=True: (name, v, 0.05, clear)
    assert _topics_title([row("Data centers", 0.6), row("AI and jobs", 0.55), row("AI startups", 0.2), row("OpenAI", 0.7)], overall, "this week") == \
        "Data centers and “AI and jobs” drew more negative talk than AI overall this week, and AI startups less"
    assert _topics_title([row("AGI", 0.6), row("Data centers", 0.6), row("AI and jobs", 0.55)], overall, "this week") == \
        "AGI, data centers and “AI and jobs” drew more negative talk than AI overall this week"
    assert _topics_title([row("OpenAI", 0.7), row("AGI", 0.4, False)], overall, "this week").startswith("1 of 2 topics differ")
    assert _topics_title([row("AGI", 0.4, False)], overall, "this week").startswith("No topic differs")


def test_site_breakdown_says_whether_the_sites_differ(live):
    for page in ("mood", "bubble", "slop", "mood/30-days", "bubble/30-days"):
        html = unescape((live / page / "index.html").read_text())
        title = re.search(r"Bluesky and Hacker News looked alike [^<]+|More posts were [^<]+ on [^<]+ than on [^<]+", html)
        gap, margin = map(float, re.search(r"are (\d+\.\d) points apart, give or take (\d+\.\d)", html).groups())
        assert title and title[0].startswith("Bluesky and Hacker News looked alike") == (gap <= margin), page


def test_home_shows_the_clear_answers_and_says_how_many_were_checked(live):
    home, claims_page = (unescape((live / p / "index.html").read_text()) for p in (".", "claims"))
    pills = lambda html: re.findall(r'class="pill pill-([\w-]+)"', html)
    assert len(pills(claims_page)) == 16 and set(pills(claims_page)) <= {"yes", "no", "leans-yes", "leans-no", "unclear", "none"}
    assert set(pills(home)) <= {"yes", "no"} and 0 < len(pills(home)) <= 8 and "All 16 we check" in home
    for page in (home, claims_page):
        assert "nsettled" not in page


def test_a_page_being_relabeled_says_how_far_it_is(project, repo, week, tmp_path):
    reader_says(week, "bubble", "skeptic", "other", "stance")
    reader_says(week, "mood", "negative", "neutral", "sentiment")
    rewritten = json.loads((week / "audit" / "second-rater.json").read_text())
    changed = {"module": "bubble", "first": {"stance": "skeptic"}, "next": {"stance": "other"}, "second": {"stance": "other"}}
    rewritten["posts"] += [changed] * 30 + [{**changed, "tuned": ["stance"]}]
    write_json(week / "audit" / "second-rater.json", rewritten)
    state = {"bubble": {"days": ["a", "b", "c", "d"], "todo": ["d"]}}
    site_build.Site(repo, week, tmp_path / "out", 20, state).build()
    page, on_checks = ((tmp_path / "out" / p / "index.html").read_text() for p in ("bubble", "checks"))
    assert "Bubble Meter: 3 of 4 days." in on_checks and "days done" not in page and "3 of 4 days" not in page


def test_older_briefings_say_when_their_posts_were_labeled_again(project, repo, week, tmp_path):
    def write(day, body, meta=""):
        (repo / "briefings" / f"{day}.md").write_text(f"# Title {day}\n\n{meta}\n\n{body}\n")
    spec = {"module": "bubble", "kind": "share", "field": "stance", "label": "skeptic"}
    auto = '<!-- eyesonai: ' + json.dumps({"type": "auto", "findings": [{"module": "bubble", "rule": "x", "facts": {}, "chart": spec}]}) + ' -->'
    write("2026-12-02", "Skeptics won the [week](/bubble/).")                       # the owner's own
    write("2026-12-03", "Skeptical takes rose.", auto)
    write("2026-12-04", "Only about the [mood](/mood/).")
    write("2026-12-07", "Skeptical takes fell.", auto)
    write_json(week / "relabel" / "bubble.json", {"swapped_on": "2026-12-05", "days": 5, "posts": 90, "dropped": 10})
    out = build(repo, week, tmp_path)
    page = lambda day: (out / "briefing" / day / "index.html").read_text().split("<article")[1].split("</article>")[0]
    note = "every post behind the Bubble Meter has been labeled again"
    assert [note in page(f"2026-12-0{d}") for d in (2, 3, 4, 7)] == [True, True, False, False]
    assert "<svg" not in page("2026-12-03") and "<svg" in page("2026-12-07")          # no chart of new labels under old numbers


def test_the_dashed_line_never_runs_through_a_number():
    line = lambda svg: float(re.search(r'x1="([\d.]+)" x2="\1" y1="4" y2="\d+" class="ref"', svg).group(1))
    for share in (0.02, 0.2, 0.3, 0.32, 0.34, 0.36, 0.4, 0.5):
        whole = charts.intervals([("A", share, 0.045, False), ("B", 0.6, 0.03, True)], label="x", ref=0.4)
        for svg in re.findall(r"<svg.*?</svg>", whole, re.S):
            at, anchor = re.search(rf'<text x="([\d.]+)"( text-anchor="end")? y="[\d.]+" class="lab">{charts.pct(share)}</text>', svg).groups()
            left = float(at) - 34 if anchor else float(at)
            assert left >= 0 and not left <= line(svg) <= left + 34, (share, svg[:40])


def test_charts_of_differences_and_of_before_and_after():
    svg = charts.intervals([("Google", 0.02, 0.03, False), ("Meta", -0.02, 0.03, False)], label="x", ref=0, fmt=charts.points, value_name="Points")
    assert ">−8<" in svg and ">+8<" in svg and ">+2.0<" in svg and "Points" in svg
    dot = lambda name: float(re.search(rf">{name}</text>.*?<circle cx=\"([\d.]+)\"", svg, re.S).group(1))
    zero = float(re.search(r'x1="([\d.]+)" x2="\1" y1="4" y2="\d+" class="ref"', svg).group(1))
    assert dot("Google") > zero > dot("Meta") and dot("Google") - zero == pytest.approx(zero - dot("Meta"), abs=0.2)
    positive = charts.intervals([("A", 0.4, 0.03, False)], label="x")
    assert ">0%<" in positive and "−" not in positive                    # shares still start at zero
    assert [charts.points(v) for v in (0.027, -0.023, 0.0004, -0.0004, None)] == ["+2.7", "−2.3", "0", "0", "–"]
    moved = charts.moved([("Grok", 0.36, 0.04), ("OpenAI", 0.02, 0.03)], label="x", names=("Before", "After"), ref=0.05, ref_name="Allowed")
    assert "Show the data" in moved and "36.0%" in moved and "Allowed" in moved and moved.count("<circle") == 8


def test_lists_render_as_lists(live):
    """Markdown needs a blank line before a list; without one it becomes a run-on paragraph with hyphens."""
    for page in live.rglob("*.html"):
        for text in re.findall(r"<p[^>]*>((?:(?!</p>).)*)</p>", page.read_text(), flags=re.S):
            assert not re.search(r"\n\s*(?:- |\d+\. )", text), f"{page.relative_to(live)}: {text[:80]}"
