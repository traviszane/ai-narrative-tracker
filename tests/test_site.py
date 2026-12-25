"""Website build: real data, empty data, minimum sample, no post text, OG images. No network."""

import json
import re
import shutil
from pathlib import Path

import pytest
from PIL import Image

from tracker.web import build as site_build
from tracker.web import charts

from conftest import REPO

PAGES = ["index.html", "mood/index.html", "bubble/index.html", "slop/index.html", "launches/index.html",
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


def build(repo, data, tmp_path):
    out = tmp_path / "out"
    site_build.build(out=out, data=data, repo=repo)
    return out


def all_text(out: Path) -> str:
    return "\n".join(p.read_text(errors="ignore") for p in out.rglob("*")
                     if p.is_file() and p.suffix in {".html", ".json", ".txt", ".xml", ".css", ".js"})


def test_builds_with_real_data(project, repo, tmp_path):
    out = build(repo, REPO / "data", tmp_path)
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


def test_og_image_is_light_even_in_dark_mode(project, repo, tmp_path):
    out = build(repo, REPO / "data", tmp_path)
    img = Image.open(out / "og" / "home.png").convert("RGB")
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


def test_internal_links_point_at_pages_that_exist(project, repo, tmp_path):
    out = build(repo, REPO / "data", tmp_path)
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
