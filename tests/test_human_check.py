import json
import re
import shutil
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tracker import human_check as hc
from tracker.config import Config, load_config

REPO = Path(__file__).resolve().parents[1]
SKY = "bluesky:at://did:plc:abc/app.bsky.feed.post/"


def fields(module, **over):
    return {q["field"]: over.get(q["field"], q["options"][0][0]) for q in hc.QUESTIONS[module]}


def make_sample():
    mods = [("mood", "hn:1"), ("bubble", SKY + "b"), ("slop", "hn:3"), ("bubble", "hn:4")]
    return {"drawn_on": "2026-12-25", "days": ["2026-11-21", "2026-12-24"], "gone": 1, "posts": [
        {"module": m, "date": "2026-12-01", "id": i, "url": "https://example.com/" + str(n), "topics": [],
         "text": "SECRET TEXT", "first": fields(m)} for n, (m, i) in enumerate(mods)]}


@pytest.fixture
def session(tmp_path):
    (tmp_path / "sample.json").write_text(json.dumps(make_sample()))
    return hc.Session(tmp_path)


def fill(session):
    session.answer(0, fields("mood"))
    session.answer(1, fields("bubble", stance="joke"))
    session.answer(2, "off_topic")
    session.answer(3, fields("bubble"))


def test_choices_match_the_labels_the_model_uses():
    modules = hc.load_modules(load_config())
    for module, qs in hc.QUESTIONS.items():
        allowed = {**modules[module].labels, **modules[module].optional_labels}
        for q in qs:
            assert [o[0] for o in q["options"]] and {o[0] for o in q["options"]} == set(allowed[q["field"]])


def test_ai_labels_stay_hidden_until_finished_then_answers_lock(session):
    assert "first" not in json.dumps(session.view()["posts"])
    with pytest.raises(ValueError):
        session.finish()
    fill(session)
    assert "first" not in json.dumps(session.view()["posts"]) and "results" not in session.view()
    assert hc.Session(session.folder).state == session.state      # progress survives a restart
    session.finish()
    assert session.view()["posts"][0]["first"]
    with pytest.raises(ValueError):
        session.answer(0, "unsure")


@pytest.mark.parametrize("n,value", [(9, "unsure"), (-1, "unsure"), (True, "unsure"), (0, "nope"), (0, {}),
                                     (0, {"sentiment": "positive"}), (0, {"sentiment": "x", "framing": "doom"}),
                                     (0, {"sentiment": ["positive"], "framing": "doom"})])
def test_bad_answers_are_refused(session, n, value):
    with pytest.raises(ValueError):
        session.answer(n, value)


def test_results(session):
    fill(session)
    r = hc.results(hc.record(session.sample, session.state))
    rows = {x["field"]: x for x in r["rows"]}
    assert (rows["stance"]["n"], rows["stance"]["agree"]) == (2, 0.5)
    assert rows["sentiment"]["n"] == 3 and "where" not in rows    # the only slop post was set aside
    assert r["skeptic"] == {"n": 2, "first": 2, "second": 1}
    assert (r["total"], r["off_topic"], r["unsure"]) == (4, 1, 0)


def test_publish_writes_labels_but_no_text(session, tmp_path):
    (tmp_path / "docs").mkdir()
    doc = tmp_path / "docs" / "methodology.md"
    shutil.copy(REPO / "docs" / "methodology.md", doc)
    config = Config(root=tmp_path, raw={"paths": {"data": "data"}})
    with pytest.raises(SystemExit):
        hc.publish(config, session.folder)                       # not finished
    fill(session)
    session.finish()
    hc.publish(config, session.folder)
    once = doc.read_text()
    hc.publish(config, session.folder)
    assert doc.read_text() == once                               # safe to run twice
    assert "No person has labeled" not in once and "| Bubble: skeptic, booster, analysis, joke | 2 | 50% |" in once
    public = (tmp_path / "data" / "audit" / "human.json").read_text()
    assert "SECRET" not in public + once and '"text"' not in public


def test_published_results_match_the_method_page():
    text = (REPO / "docs" / "methodology.md").read_text()
    assert all(text.count(m) == 1 for m in hc.MARKERS)
    path = REPO / "data" / "audit" / "human.json"
    if path.is_file():
        assert hc.method_text(json.loads(path.read_text())) in text
    else:
        assert "No person has labeled a sample yet" in text


class FakeClient:
    def post_json(self, url, payload, **kw):
        return {"accessJwt": "t"}

    def get_json(self, url, params=None, **kw):
        if "getPosts" in url:
            assert len(params["uris"]) <= 25
            return {"posts": [{"uri": u, "record": {"text": "the AI bubble will pop"}} for u in params["uris"]
                              if not u.endswith("0")]}
        n = int(re.search(r"(\d+)\.json", url).group(1))
        return None if n % 10 == 0 else {"id": n, "deleted": n % 10 == 1, "text": "AI <p>is &lt;fine&gt;"}


def test_sample_replaces_deleted_posts_and_skips_news_and_off_topic(tmp_path, monkeypatch):
    monkeypatch.setenv("BLUESKY_HANDLE", "h")
    monkeypatch.setenv("BLUESKY_APP_PASSWORD", "p")
    base = 0
    for module in hc.QUOTAS:
        rows = []
        for n in range(base, base + 200):
            source = ("hn", "bluesky", "gdelt")[n % 3]
            rows.append({"id": {"hn": f"hn:{n}", "bluesky": f"{SKY}{n}", "gdelt": f"gdelt:{n}"}[source], "source": source,
                         "url": "https://example.com", "off_topic": n % 7 == 0, "labels": fields(module), "topics": ["agi"]})
        base += 200
        folder = tmp_path / "labels" / module
        folder.mkdir(parents=True)
        (folder / "2026-12-01.json").write_text(json.dumps(rows))
        (folder / "2026-11-27.json").write_text(json.dumps([{**rows[1], "id": "hn:9999", "labels": {}}]))  # old prompt
    real = load_config()
    config = Config(root=real.root, raw={**real.raw, "paths": {**real.raw["paths"], "data": str(tmp_path)}})
    sample = hc.build_sample(config, FakeClient())
    assert {m: sum(p["module"] == m for p in sample["posts"]) for m in hc.QUOTAS} == hc.QUOTAS
    assert sample["days"] == ["2026-12-01", "2026-12-01"]
    assert sample["gone"] > 0 and len({p["id"] for p in sample["posts"]}) == 100
    nums = [int(re.search(r"\d+$", p["id"]).group()) for p in sample["posts"]]
    assert all(n % 7 and n % 10 and n % 3 != 2 for n in nums)
    assert sample["posts"] == hc.build_sample(config, FakeClient())["posts"]


def test_server_only_answers_its_own_page(session):
    server = hc.make_server(session, REPO / "labeling", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]

    def call(path, body=None, **headers):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, r.read().decode(), r.headers
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read().decode(), exc.headers
    try:
        js = {"Content-Type": "application/json"}
        status, body, headers = call("/")
        assert status == 200 and "script-src 'self'" in headers["Content-Security-Policy"]
        assert call("/label.js")[0] == call("/label.css")[0] == 200
        assert '"first"' not in call("/api/state")[1]
        assert call("/../config.toml")[0] == 404
        assert call("/api/state", Host="evil.example")[0] == 403
        assert call("/api/answer", {"n": 0, "value": "unsure"}, **js, Origin="https://evil.example")[0] == 403
        assert call("/api/answer", {"n": 0, "value": "unsure"}, **{"Content-Type": "text/plain"})[0] == 403
        assert call("/api/answer", [1], **js)[0] == 400
        assert call("/api/finish", {}, **js)[0] == 400
        assert session.state["answers"] == {}
        assert call("/api/answer", {"n": 0, "value": "unsure"}, **js, Origin=f"http://localhost:{port}")[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_a_port_used_by_another_app_is_skipped_and_a_second_start_finds_the_first(session):
    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<title>Another app</title>")

        def log_message(self, *args):
            pass

    other = ThreadingHTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    taken = other.server_address[1]
    port, server = hc.start(session, REPO / "labeling", taken)
    try:
        assert server is not None and port > taken
        threading.Thread(target=server.serve_forever, daemon=True).start()
        assert hc.start(session, REPO / "labeling", taken) == (port, None)
    finally:
        for s in (other, server):
            s.shutdown()
            s.server_close()
