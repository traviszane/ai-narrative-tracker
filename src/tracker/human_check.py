"""A person labels a random sample of posts, blind, to check the pipeline's labels.

    python -m tracker.human_check             # open the private labeling page on this computer
    python -m tracker.human_check --publish   # after finishing: write the results into the repo

The page runs on this computer only (127.0.0.1). It never receives the pipeline's labels until the
last post is labeled, so the reader can't be steered by them. Post text and progress stay in
data/raw/human-check/ (gitignored). --publish writes ids and labels, never text, to
data/audit/human.json and the results into docs/methodology.md. It commits nothing.
"""

from __future__ import annotations

import argparse
import json
import logging
import random
import re
import threading
import urllib.request
import webbrowser
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import agreement, mood, stats
from .aggregate import read_json, write_json
from .classify import excerpt
from .config import Config, load_config
from .http import HttpClient, SourceError
from .modules import load_modules
from .sources.bluesky import HOST as BLUESKY, Bluesky
from .sources.text import clean_html

log = logging.getLogger("tracker.human_check")

PORT = 8791          # if another app has it, the next free one is used
# Stance is the label the two models disagreed on most, so the Bubble Meter gets as many posts as Mood.
QUOTAS = {"mood": 40, "bubble": 40, "slop": 20}
SPARE = 3            # draw this many times the quota: some posts have been deleted since
SEED = "human-check-1"
START = "2026-11-28"  # first day all three modules were labeled with today's prompts
HN_ITEM = "https://hacker-news.firebaseio.com/v0/item/{}.json"
MARKERS = ("<!-- human-check:start -->", "<!-- human-check:end -->")

# The questions, worded as in prompts/classify_*.md so both readers use the same definitions.
_FEELING = {
    "field": "sentiment", "ask": "How does the author feel about the AI in this post?",
    "options": [("positive", "Positive", ""), ("negative", "Negative", ""),
                ("neutral", "Neutral", "Neither, mixed, or plain news")]}
QUESTIONS = {
    "mood": [_FEELING, {
        "field": "framing", "ask": "Which lens does the post use?",
        "options": [("doom", "Doom", "Existential risk, catastrophe, collapse, AI taking over"),
                    ("utopia", "Utopia", "Abundance, breakthroughs, curing disease, AI changing everything for the better"),
                    ("economic", "Economic", "Jobs, money, markets, investment, a bubble, costs"),
                    ("everyday", "Everyday", "Using AI tools and products, practical experience, features"),
                    ("regulation_ethics", "Rules and ethics", "Laws, policy, safety rules, copyright, bias, fairness")]}],
    "bubble": [_FEELING, {
        "field": "stance", "ask": "What is the author's position on AI?",
        "options": [("skeptic", "Skeptic", "Says AI is overhyped, a bubble, overvalued, failing, or heading for a crash"),
                    ("booster", "Booster", "Says AI is undervalued, transformative, unstoppable, or that bubble talk is wrong"),
                    ("analysis", "Analysis", "Weighs evidence or explains the debate without clearly taking a side; most headlines"),
                    ("joke", "Joke", "Mainly humor, sarcasm, or a meme"),
                    ("other", "Other", "Unclear, or none of these")]}],
    "slop": [_FEELING, {
        "field": "where", "ask": "Where does the AI-generated content show up, according to the post?",
        "options": [("search", "Search", "Search results, AI answers in search, SEO spam sites"),
                    ("feeds", "Feeds", "Social media, video platforms, recommendation feeds"),
                    ("marketing", "Marketing", "Ads, product listings, emails, brand content, PR"),
                    ("books_and_art", "Books and art", "Books, articles, journalism, images, music, video as creative work"),
                    ("code", "Code", "Code, pull requests, bug reports, open-source projects"),
                    ("customer_support", "Customer support", "Chatbots, support agents, help desks"),
                    ("other", "Other", "Anywhere else, several places equally, or not stated")]}],
}
NAMES = {"sentiment": "Mood: positive, negative or neutral", "framing": "Framing: doom, utopia, economic, everyday, rules",
         "stance": "Bubble: skeptic, booster, analysis, joke", "where": "Slop: where it shows up"}
SET_ASIDE = ("off_topic", "unsure")   # answers that replace the questions


# ------------------------------------------------------------------ the sample
def draw(data: Path) -> dict[str, list[dict]]:
    """Per module, a random order of on-topic labeled posts (more than needed). News headlines are
    left out: their text isn't stored and GDELT has no lookup by id."""
    out, taken = {}, set()
    for module, quota in QUOTAS.items():
        pool = {}
        for path in sorted((data / "labels" / module).glob("*.json")):
            if path.stem < START:
                continue
            for r in read_json(path, []):
                if r["off_topic"] is False and r["source"] in ("bluesky", "hn") and r["id"] not in taken:
                    pool[r["id"]] = {"module": module, "date": path.stem, "id": r["id"], "url": r["url"],
                                     "topics": r.get("topics", []),
                                     "first": {q["field"]: r["labels"][q["field"]] for q in QUESTIONS[module]}}
        ids = sorted(pool)
        random.Random(f"{SEED}:{module}").shuffle(ids)
        out[module] = [pool[i] for i in ids[: quota * SPARE]]
        taken.update(i for i in ids[: quota * SPARE])
    return out


def fetch_texts(ids: list[str], config: Config, client: HttpClient) -> dict[str, str]:
    """Current text by post id, from the official APIs. Deleted posts are missing from the result."""
    texts = {}
    sky = [i.removeprefix("bluesky:") for i in ids if i.startswith("bluesky:")]
    if sky:
        source = Bluesky(client, config.section("sources", "bluesky"))
        head = {"Authorization": f"Bearer {source._login()}"}
        for n in range(0, len(sky), 25):   # getPosts takes at most 25
            reply = client.get_json(f"{BLUESKY}/app.bsky.feed.getPosts", {"uris": sky[n:n + 25]}, headers=head,
                                    min_interval=source.min_interval)
            texts.update({f"bluesky:{p['uri']}": p.get("record", {}).get("text", "") for p in reply.get("posts", [])})
    for i in ids:
        if not i.startswith("hn:"):
            continue
        try:
            item = client.get_json(HN_ITEM.format(int(i.removeprefix("hn:"))), min_interval=0.1)
        except SourceError as exc:
            log.warning("%s", exc)
            continue
        if item and not item.get("deleted") and not item.get("dead"):
            texts[i] = "\n".join(p for p in (item.get("title"), clean_html(item.get("text"))) if p)
    return {i: t for i, t in texts.items() if t.strip()}


def build_sample(config: Config, client: HttpClient) -> dict:
    data = config.path("data")
    modules = load_modules(config)
    topics = {t.id: t for t in mood.load_topics(modules["mood"])}
    order, posts, missing = draw(data), [], 0
    for module, quota in QUOTAS.items():
        kept, rows = [], order[module]
        while rows and len(kept) < quota:   # in random order, topping up for the posts that are gone
            batch, rows = rows[: quota - len(kept)], rows[quota - len(kept):]
            texts = fetch_texts([r["id"] for r in batch], config, client)
            for r in batch:
                if r["id"] not in texts:
                    missing += 1
                    continue
                flat = " ".join(texts[r["id"]].split())
                named = [topics[t] for t in r["topics"] if t in topics]
                hit = (named[0] if named else modules[module]).first_match(flat)
                kept.append({**r, "topics": [t.name for t in named], "text": excerpt(flat, hit, config.max_chars)})
        posts += kept
    random.Random(SEED).shuffle(posts)   # mix the modules, so no question gets all the tired answers
    days = [p.stem for m in QUOTAS for p in (data / "labels" / m).glob("*.json")
            if p.stem >= START]
    return {"drawn_on": date.today().isoformat(), "days": [min(days), max(days)], "gone": missing, "posts": posts}


# ------------------------------------------------------------------ answers and results
class Session:
    """The sample and the answers so far, saved after every click."""

    def __init__(self, folder: Path) -> None:
        self.folder, self.lock = folder, threading.Lock()
        self.sample = read_json(folder / "sample.json")
        self.state = read_json(folder / "answers.json") or {"answers": {}, "finished": False}

    def view(self) -> dict:
        """What the page gets. The pipeline's labels are included only once finished."""
        posts = [{"module": p["module"], "text": p["text"], "topics": p["topics"],
                  "source": "Hacker News" if p["id"].startswith("hn:") else "Bluesky"} for p in self.sample["posts"]]
        answers = [self.state["answers"].get(p["id"]) for p in self.sample["posts"]]
        out = {"posts": posts, "answers": answers, "finished": self.state["finished"],
               "questions": {m: [{**q, "options": [dict(zip(("value", "name", "help"), o)) for o in q["options"]]}
                                 for q in qs] for m, qs in QUESTIONS.items()}}
        if self.state["finished"]:
            for view, p in zip(posts, self.sample["posts"]):
                view.update(first=p["first"], url=p["url"])
            out["results"] = results(record(self.sample, self.state))
        return out

    def answer(self, n: int, value) -> None:
        with self.lock:
            if self.state["finished"]:
                raise ValueError("already finished; the labels are locked")
            if type(n) is not int or not 0 <= n < len(self.sample["posts"]):
                raise ValueError("no such post")
            post = self.sample["posts"][n]
            if value is None:
                self.state["answers"].pop(post["id"], None)
            elif value in SET_ASIDE or _valid(post["module"], value):
                self.state["answers"][post["id"]] = value
            else:
                raise ValueError("not one of the choices")
            write_json(self.folder / "answers.json", self.state)

    def finish(self) -> None:
        with self.lock:
            if any(p["id"] not in self.state["answers"] for p in self.sample["posts"]):
                raise ValueError("some posts have no label yet")
            self.state.update(finished=True, finished_on=self.state.get("finished_on") or date.today().isoformat())
            write_json(self.folder / "answers.json", self.state)


def _valid(module: str, value) -> bool:
    allowed = {q["field"]: {o[0] for o in q["options"]} for q in QUESTIONS[module]}
    return isinstance(value, dict) and set(value) == set(allowed) and all(
        isinstance(v, str) and v in allowed[f] for f, v in value.items())


def record(sample: dict, state: dict) -> dict:
    """The public file: ids and labels, no text. Same shape as second-rater.json, plus the posts set aside."""
    rows = [(p, state["answers"][p["id"]]) for p in sample["posts"]]
    keep = ("module", "date", "id", "first")
    return {"rater": "Travis Zane", "labeled_on": state.get("finished_on"), "drawn_on": sample["drawn_on"],
            "days": sample["days"], "gone": sample["gone"],
            "posts": [{**{k: p[k] for k in keep}, "second": a} for p, a in rows if isinstance(a, dict)],
            "set_aside": [{**{k: p[k] for k in keep}, "why": a} for p, a in rows if isinstance(a, str)]}


def results(rec: dict) -> dict:
    fields = agreement.compare(rec["posts"])
    rows = []
    for fld, name in NAMES.items():
        if f := fields.get(fld):
            low, high = stats.wilson(round(f["agree"] * f["n"]), f["n"])
            rows.append({"field": fld, "name": name, "n": f["n"], "agree": f["agree"], "low": low, "high": high,
                         "kappa": f["kappa"]})
    skeptic = None
    if f := fields.get("stance"):
        skeptic = {"n": f["n"], **{who: round(f[who].get("skeptic", 0) * f["n"]) for who in ("first", "second")}}
    return {"rows": rows, "skeptic": skeptic, "total": len(rec["posts"]) + len(rec["set_aside"]),
            **{why: sum(r["why"] == why for r in rec["set_aside"]) for why in SET_ASIDE}}


# ------------------------------------------------------------------ publishing
def _day(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d:%B} {d.day}, {d.year}"


def method_text(rec: dict) -> str:
    r = results(rec)
    lines = [
        f"On {_day(rec['labeled_on'])}, Travis Zane, who runs this site, finished labeling {r['total']} posts drawn at "
        f"random from {_day(rec['days'][0])} to {_day(rec['days'][1])}, using the same definitions and without seeing "
        "the model's labels. This is how often the model gave the same label as a person.", "",
        "| Question | Posts | Same label | Likely range | Kappa |", "|---|---|---|---|---|",
        *(f"| {x['name']} | {x['n']} | {x['agree']:.0%} | {x['low']:.0%} to {x['high']:.0%} | {x['kappa']:.2f} |"
          for x in r["rows"]), ""]
    aside = (f"Travis judged {r['off_topic']} of the {r['total']} posts off topic and couldn't decide on "
             f"{r['unsure']}; those are left out of the table. ")
    if r["skeptic"]:
        s = r["skeptic"]
        aside += f"On the Bubble Meter's {s['n']} posts, the model said skeptic {s['first']} times and Travis {s['second']}. "
    lines += [aside + "The mood question was asked about posts from all three modules. News headlines and posts "
              "deleted since are not in the sample. One person's reading is a check, not the truth: people also "
              "disagree with each other about tone.", "",
              "The labels are in [`data/audit/human.json`](../data/audit/human.json)."]
    return "\n".join(lines)


def publish(config: Config, folder: Path) -> dict:
    session = Session(folder)
    if not session.sample or not session.state["finished"]:
        raise SystemExit("Not finished yet: label every post and press Finish first.")
    rec = record(session.sample, session.state)
    doc = config.root / "docs" / "methodology.md"
    text = doc.read_text()
    if any(text.count(m) != 1 for m in MARKERS):
        raise SystemExit("docs/methodology.md has lost its human-check markers.")
    before, rest = text.split(MARKERS[0])
    after = rest.split(MARKERS[1])[1]
    write_json(config.path("data") / "audit" / "human.json", rec)
    doc.write_text(f"{before}{MARKERS[0]}\n{method_text(rec)}\n{MARKERS[1]}{after}")
    return results(rec)


# ------------------------------------------------------------------ the page
FILES = {"/": ("index.html", "text/html"), "/label.js": ("label.js", "text/javascript"),
         "/label.css": ("label.css", "text/css")}


def make_server(session: Session, pages: Path, port: int = PORT) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, body: bytes, kind: str) -> None:
            self.send_response(status)
            for k, v in {"Content-Type": f"{kind}; charset=utf-8", "Content-Length": str(len(body)),
                         "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                         "Referrer-Policy": "no-referrer",
                         "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, value) -> None:
            self._send(status, json.dumps(value).encode(), "application/json")

        def _ours(self) -> bool:
            """Only this page on this computer: other websites can't read or change anything."""
            here = {f"{h}:{self.server.server_address[1]}" for h in ("127.0.0.1", "localhost")}
            origin = self.headers.get("Origin")
            return self.headers.get("Host") in here and (origin is None or re.sub(r"^http://", "", origin) in here)

        def do_GET(self) -> None:
            if not self._ours():
                self._json(403, {"error": "not allowed"})
            elif self.path == "/api/state":
                self._json(200, session.view())
            elif self.path in FILES:
                name, kind = FILES[self.path]
                self._send(200, (pages / name).read_bytes(), kind)
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            if not self._ours() or self.headers.get("Content-Type") != "application/json":
                return self._json(403, {"error": "not allowed"})
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 <= size <= 10_000:
                    raise ValueError("too large")
                body = json.loads(self.rfile.read(size) or b"{}")
                if self.path == "/api/answer":
                    session.answer(body.get("n"), body.get("value"))
                    self._json(200, {"ok": True})
                elif self.path == "/api/finish":
                    session.finish()
                    self._json(200, session.view())
                else:
                    self._json(404, {"error": "not found"})
            except (ValueError, AttributeError, TypeError) as exc:
                self._json(400, {"error": str(exc)})

        def log_message(self, *args) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def is_ours(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as r:
            return b"<title>Label posts" in r.read(2000)
    except (OSError, ValueError):
        return False


def start(session: Session, pages: Path, port: int = PORT, tries: int = 10) -> tuple[int, ThreadingHTTPServer | None]:
    """(port, server), or (port, None) if the labeling page is already running there."""
    for p in range(port, port + tries):
        try:
            return p, make_server(session, pages, p)
        except OSError:
            if is_ours(p):
                return p, None
    raise SystemExit("No free port for the labeling page.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Label a random sample of posts yourself, blind.")
    parser.add_argument("--publish", action="store_true", help="write the finished results into the repo")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    config = load_config()
    folder = config.path("raw") / "human-check"
    if args.publish:
        for row in publish(config, folder)["rows"]:
            print(f"{row['name']}: {row['agree']:.0%} of {row['n']}")
        print("Written to data/audit/human.json and docs/methodology.md. Nothing is committed yet.")
        return
    if not (folder / "sample.json").is_file():
        print("Drawing the sample and looking up the posts (about a minute)...", flush=True)
        sample = build_sample(config, HttpClient(config))
        if len(sample["posts"]) < sum(QUOTAS.values()):
            raise SystemExit("Could not look up enough posts. Check the connection and try again.")
        write_json(folder / "sample.json", sample)
    port, server = start(Session(folder), config.root / "labeling", args.port)
    url = f"http://localhost:{port}/"
    if server is None:
        print(f"Already open at {url}")
        if not args.no_browser:
            webbrowser.open(url)
        return
    print(f"Your labeling page: {url}\nKeep this window open while you label. Progress is saved after every post.", flush=True)
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
