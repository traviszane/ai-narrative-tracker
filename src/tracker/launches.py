"""Launches: recent announcements from AI companies, what they mean, and how people reacted.

No approval step. Each daily run:
1. Discover candidates: Hacker News stories about AI (Algolia search, by points) and posts from
   the companies' official feeds (launches/sources.toml). Candidates already triaged are skipped.
2. Triage (ask "triage_launches", ~120 candidates per request): Gemini groups candidates into
   announcements (company, short name, kind, keywords) or attaches them to a known one.
   Titles are untrusted data; every id in the reply is checked against the candidates.
3. An announcement is listed once its Hacker News stories have `min_attention_points` in total.
4. Analyze (ask "analyze_launch", one request): a short summary from the announcement page,
   a sentiment label for each sampled reaction (HN comments in its threads + Bluesky posts with
   its keywords), and a one-line read of the reaction. Done once the announcement is a day old
   ("early") and again when its 7-day window is over ("final").

Public files hold names, Gemini's summaries, counts and links only. Post text and titles stay in
data/raw/ (rule 10); a summary that repeats twelve or more words of a post in a row is dropped.
"""

from __future__ import annotations

import json
import logging
import re
import tomllib
import urllib.parse
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from . import ai
from .aggregate import public_item, read_json, write_json
from .classify import encode_posts, gives_orders, sample
from .config import Config
from .feeds import official_posts
from .http import HttpClient, SourceError
from .items import clean, normalize_url
from .modules import matches
from .providers import QuotaExhaustedError
from .sources.text import clean_html, iso
from .stats import wilson

log = logging.getLogger(__name__)
HN_SEARCH = "https://hn.algolia.com/api/v1/search"
HN_ITEM = "https://hn.algolia.com/api/v1/items/"
SENTIMENTS = ("positive", "negative", "mixed")
KINDS = ("model", "product", "feature", "open_source", "pricing_policy", "research", "other")
GENERIC = {"ai", "llm", "llms", "model", "models", "agent", "agents", "api", "mcp", "app", "update",
           "chatbot", "open source", "open-source", "release", "launch"}
MIN_PAGE_CHARS = 400
TRIAGE_CHUNK = 40  # small chunks: Flash-Lite misses announcements in long lists
SEEN_DAYS = 30
_BLOCKS = re.compile(r"<(script|style|noscript|svg|nav|header|footer|form)\b.*?</\1>", re.I | re.S)
_MAIN = re.compile(r"<(article|main)\b.*?</\1>", re.I | re.S)


# ------------------------------------------------------------------ settings and state
def load_settings(config: Config) -> dict:
    rel = config.raw.get("paths", {}).get("launch_sources", "launches/sources.toml")
    with (config.root / rel).resolve().open("rb") as f:
        return tomllib.load(f)


def state_path(config: Config) -> Path:
    return config.path("data") / "launches" / "launches.json"


def read_state(config: Config) -> dict:
    return (read_json(state_path(config), {}) or {}).get("launches", {})


def company_for(url: str, companies: list[dict]) -> str | None:
    """The company whose official domain (or github.com/<org> path) the URL is on."""
    parts = urllib.parse.urlsplit(url or "")
    host = parts.netloc.lower().removeprefix("www.")
    path = f"{host}{parts.path}".lower()
    for c in companies:
        for d in c.get("domains", []):
            d = d.lower()
            if ("/" in d and (path == d or path.startswith(d + "/"))) or (
                    "/" not in d and (host == d or host.endswith("." + d))):
                return c["name"]
    return None


def domain(url: str) -> str:
    return urllib.parse.urlsplit(url or "").netloc.lower().removeprefix("www.")


def fetchable(url: str | None, settings: dict) -> bool:
    if not url or not url.startswith("http"):
        return False
    host = domain(url)
    return not any(host == d or host.endswith("." + d) for d in settings.get("no_fetch_domains", []))


# ------------------------------------------------------------------ discovery
def hn_stories(client: HttpClient, settings: dict, start: datetime, end: datetime) -> list[dict]:
    disc = settings["discovery"]
    floor = min(int(disc["min_points"]), int(disc["official_min_points"]))
    found: dict[str, dict] = {}
    for query in disc["hn_queries"]:
        data = client.get_json(HN_SEARCH, {
            "query": query, "tags": "story", "hitsPerPage": 100,
            "numericFilters": f"created_at_i>={int(start.timestamp())},created_at_i<{int(end.timestamp())},points>={floor}",
        }, min_interval=0.5)
        for hit in data.get("hits", []):
            story = parse_story(hit)
            found[story["id"]] = story
    return list(found.values())


def parse_story(hit: dict) -> dict:
    sid = str(hit["objectID"])
    hn_url = f"https://news.ycombinator.com/item?id={sid}"
    return {"id": f"hn:{sid}", "source": "hn", "title": clean_html(hit.get("title")),
            "url": hit.get("url") or hn_url, "hn_url": hn_url,
            "date": datetime.fromtimestamp(int(hit["created_at_i"]), timezone.utc).date().isoformat(),
            "points": int(hit.get("points") or 0), "comments": int(hit.get("num_comments") or 0)}


def candidates(stories: list[dict], posts: list[dict], settings: dict) -> list[dict]:
    """Stories over the points bar plus official feed posts; a story linking to a feed post is
    merged with it (the feed's date and company win)."""
    disc, companies = settings["discovery"], settings["companies"]
    by_url = {normalize_url(p["url"]): p for p in posts}
    out, used = [], set()
    for s in stories:
        company = company_for(s["url"], companies)
        need = int(disc["official_min_points"]) if company else int(disc["min_points"])
        if s["points"] < need:
            continue
        post = by_url.get(normalize_url(s["url"]))
        if post:
            used.add(normalize_url(post["url"]))
            company, s = post["company"], {**s, "date": post["date"].isoformat()}
        out.append({**s, "domain": domain(s["url"]), "company": company})
    for key, p in by_url.items():
        if key not in used:
            out.append({"id": f"feed:{key}", "source": "feed", "title": p["title"], "url": p["url"],
                        "hn_url": None, "date": p["date"].isoformat(), "points": 0, "comments": 0,
                        "domain": domain(p["url"]), "company": p["company"]})
    return out


# ------------------------------------------------------------------ triage
def triage(cands: list[dict], launches: dict, today: date) -> tuple[list[str], dict]:
    """Ask Gemini to group candidates into announcements; update `launches` in place.
    Returns (ids of new or changed announcements, stats)."""
    changed, stats = [], {"requests": 0, "failed": 0, "stopped": None}
    known_since = (today - timedelta(days=21)).isoformat()
    # A second pass asks again about candidates a reply skipped.
    first = [cands[n:n + TRIAGE_CHUNK] for n in range(0, len(cands), TRIAGE_CHUNK)]
    for chunk in _passes(first, cands):
        known = [{"id": k, "company": v["company"], "name": v["name"]}
                 for k, v in launches.items() if v["date"] >= known_since]
        rows = [{"id": c["id"], "title": c["title"], "domain": c["domain"], "company": c["company"],
                 "date": c["date"], "points": c["points"]} for c in chunk]
        try:
            stats["requests"] += 1
            reply = ai.ask("triage_launches", {"known": _escape(json.dumps(known, ensure_ascii=False)),
                                               "candidates": _escape(json.dumps(rows, ensure_ascii=False))},
                           "triage_launches")
        except (ai.RequestCapReached, QuotaExhaustedError) as exc:
            stats["stopped"] = f"{type(exc).__name__}: {exc}"
            return changed, stats
        except Exception as exc:  # bad reply, server error, network: these candidates come back next run
            stats["failed"] += 1
            log.warning("launches: triage reply rejected: %s", str(exc).splitlines()[0])
            continue
        chunk_ids = {c["id"]: c for c in chunk}
        changed += apply_triage(reply, chunk_ids, launches, today)
        answered = {m for a in reply.get("announcements", []) for m in a["member_ids"]
                    if (chunk_ids.get(m) or {}).get("company") in (None, a["company"].strip())}
        answered |= {s["id"] for s in reply.get("not_announcements", [])}
        for c in chunk:  # a candidate the reply skipped is asked about again next run
            c["triaged"] = c["id"] in answered
    return sorted(set(changed)), stats


def _passes(first: list[list[dict]], cands: list[dict]):
    yield from first
    rest = [c for c in cands if not c.get("triaged")]
    if rest:
        log.info("launches: asking again about %d skipped candidates", len(rest))
        for n in range(0, len(rest), TRIAGE_CHUNK):
            yield rest[n:n + TRIAGE_CHUNK]


def apply_triage(reply: dict, cands: dict[str, dict], launches: dict, today: date) -> list[str]:
    changed = []
    for a in reply.get("announcements", []):
        # A post on one company's official site never joins another company's announcement.
        members = [cands[m] for m in dict.fromkeys(a["member_ids"]) if m in cands
                   and cands[m].get("company") in (None, a["company"].strip())]
        if not members or a["kind"] not in KINDS:
            continue
        keywords = [k.strip() for k in a["keywords"]
                    if k.strip().lower() not in GENERIC and k.strip().lower() != a["company"].strip().lower()]
        rec = launches.get(a["ref"]) if a["ref"] != "new" else None
        if rec is None:
            lid = _unique_id(_slug(f"{a['company']} {a['name']}"), launches)
            rec = launches[lid] = {"id": lid, "company": a["company"].strip(), "name": a["name"].strip(),
                                   "kind": a["kind"], "keywords": [], "members": [], "official": None,
                                   "found": today.isoformat(), "summary": None, "analysis": None}
        have = {m["id"] for m in rec["members"]}
        rec["members"] += [_member(m) for m in members if m["id"] not in have]
        rec["keywords"] = list(dict.fromkeys(rec["keywords"] + keywords))[:6]
        official = cands.get(a["official_id"] or "")
        if official and official in members and not rec["official"]:
            rec["official"] = {"url": official["url"], "date": official["date"]}
        rec["date"] = rec["official"]["date"] if rec["official"] else min(m["date"] for m in rec["members"])
        changed.append(rec["id"])
    return changed


def _member(c: dict) -> dict:
    """Public fields only: no title."""
    return {k: c.get(k) for k in ("id", "source", "url", "hn_url", "date", "points", "comments")}


def attention(rec: dict) -> int:
    return sum(m.get("points") or 0 for m in rec["members"] if m["source"] == "hn")


# ------------------------------------------------------------------ reaction and analysis
def hn_comments(client: HttpClient, story_id: str, limit: int) -> tuple[list[dict], dict]:
    """Comments in one HN thread (Algolia items API) plus the story's current points."""
    tree = client.get_json(HN_ITEM + story_id, min_interval=0.5)
    out, stack = [], list(tree.get("children") or [])
    while stack and len(out) < limit:
        node = stack.pop(0)
        stack.extend(node.get("children") or [])
        text = clean_html(node.get("text"))
        if not text or node.get("type") != "comment":
            continue
        created = datetime.fromtimestamp(int(node["created_at_i"]), timezone.utc)
        out.append({"id": f"hn:{node['id']}", "source": "hn", "url": f"https://news.ycombinator.com/item?id={node['id']}",
                    "created": iso(created), "text": text, "lang": None, "score": 0})
    return out, {"points": int(tree.get("points") or 0)}


def page_text(html: str, limit: int) -> str:
    html = _BLOCKS.sub(" ", html)
    main = _MAIN.search(html)
    return clean_html(main.group(0) if main else html)[:limit]


def reaction_items(rec: dict, settings: dict, client: HttpClient, sources: dict, start: datetime,
                   end: datetime, english_only: bool) -> tuple[list[dict], dict[str, str]]:
    r = settings["reaction"]
    items, status = [], {}
    for m in rec["members"]:
        if m["source"] != "hn":
            continue
        try:
            found, info = hn_comments(client, m["id"].split(":", 1)[1], int(r["max_comments_per_thread"]))
        except SourceError as exc:
            status["hn"] = "partial"
            log.warning("launches: %s: %s", m["id"], exc)
            continue
        m["points"], m["comments"] = info["points"], len(found)
        items += [i for i in found if i["created"] < iso(end)]
        status.setdefault("hn", "ok")
    bluesky = sources.get("bluesky")
    if bluesky and rec["keywords"]:
        try:
            found = bluesky.search(rec["keywords"], start, end, max_pages=int(r["bluesky_pages"]))
            items += clean(found, lambda t: matches(t, rec["keywords"], [], []), english_only=english_only)
            status["bluesky"] = "ok"
        except SourceError as exc:
            status["bluesky"] = "error"
            log.warning("launches: bluesky for %s: %s", rec["id"], exc)
    seen, out = set(), []
    for i in items:
        if i["id"] not in seen:
            seen.add(i["id"])
            out.append(i)
    return out, status


def due(rec: dict, settings: dict, today: date) -> str | None:
    """"early", "final" or None: which analysis this announcement needs now."""
    r = settings["reaction"]
    age = (today - date.fromisoformat(rec["date"])).days
    if age < int(r["first_after_days"]):
        return None
    status = "final" if age >= int(r["final_after_days"]) else "early"
    done = (rec.get("analysis") or {}).get("status")
    if done == "final" or done == status:
        return None
    return status


def analyze(rec: dict, status: str, settings: dict, config: Config, client: HttpClient, sources: dict,
            today: date, titles: dict[str, str], raw_root: Path, english_only: bool) -> None:
    r = settings["reaction"]
    day0 = date.fromisoformat(rec["date"])
    last = min(day0 + timedelta(days=int(r["days"])), today)
    start = datetime.combine(day0, time(0), timezone.utc)
    end = datetime.combine(last, time(0), timezone.utc)
    items, src_status = reaction_items(rec, settings, client, sources, start, end, english_only)
    fair = [i for i in items if not gives_orders(i["text"])]      # posts written to steer the labeler
    sent = sample(sorted(fair, key=lambda i: i["id"]), int(r["max_posts"]), seed=f"{rec['id']}:{status}")

    page, page_url = "", None
    targets = ([rec["official"]["url"]] if rec.get("official") else []) + [
        m["url"] for m in sorted(rec["members"], key=lambda m: -(m.get("points") or 0)) if m["url"] != m.get("hn_url")]
    for url in dict.fromkeys(targets):
        if not fetchable(url, settings) or urllib.parse.urlsplit(url).path.lower().endswith(".pdf"):
            continue
        try:
            text = page_text(client.get_text(url, min_interval=1.0), int(r["page_chars"]))
        except SourceError as exc:
            log.warning("launches: page %s: %s", url, exc)
            continue
        if len(text) >= MIN_PAGE_CHARS:  # script-only pages render nothing without JavaScript
            page, page_url = text, url
            break
    if not page:  # fall back to the stories' titles (raw only; never published)
        page = "\n".join(t for m in rec["members"] if (t := titles.get(m["id"])))

    reply = ai.ask("analyze_launch", {
        "name": rec["name"], "company": rec["company"], "date": rec["date"], "page": _escape(page),
        "posts": encode_posts(sent, config.max_chars)}, "analyze_launch")

    labels: dict[int, dict] = {}
    for row in reply.get("labels", []):
        n = row.get("i")
        if isinstance(n, int) and 0 <= n < len(sent) and n not in labels:
            labels[n] = row
    for n, item in enumerate(sent):
        row = labels.get(n)
        item["off_topic"] = None if row is None else row["off_topic"]
        item["labels"] = None if row is None or row["off_topic"] else {"sentiment": row["sentiment"]}
    on = [i for i in sent if i.get("labels")]
    counts = {s: sum(1 for i in on if i["labels"]["sentiment"] == s) for s in SENTIMENTS}
    n = len(on)
    enough = n >= config.min_labeled
    texts = [i["text"] for i in items]
    dropped: dict[str, str] = {}
    summary = _no_quotes(reply["summary"].strip(), texts, allowed=page, why=dropped)
    reaction = _no_quotes(reply["reaction_summary"].strip(), texts, allowed=page, why=dropped) if enough else None

    rel = Path("launches") / f"{rec['id']}-{status}.jsonl"
    (raw_root / rel).parent.mkdir(parents=True, exist_ok=True)
    (raw_root / rel).write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in sent))
    if dropped:  # raw only (gitignored): what was dropped and the repeated words, for review
        write_json(raw_root / "launches" / f"{rec['id']}-{status}-dropped.json", {**reply, "repeated": dropped, "labels": None})
    write_json(config.path("data") / "labels" / "launches" / f"{rec['id']}.json", [public_item(i) for i in sent])

    blue = sorted((i for i in on if i["source"] == "bluesky" and (i.get("score") or 0) >= 5),
                  key=lambda i: -i["score"])[:2]
    hn = sorted((m for m in rec["members"] if m["source"] == "hn"), key=lambda m: -(m.get("points") or 0))[:3]
    rec["conversations"] = ([{"source": "hn", "url": m["hn_url"], "points": m["points"], "comments": m["comments"]} for m in hn]
                            + [{"source": "bluesky", "url": i["url"], "points": i["score"]} for i in blue])
    rec["attention"] = attention(rec)  # points were refreshed from the threads
    if summary:
        rec["summary"] = summary
    rec["page"] = page_url
    rec["analysis"] = {
        "status": status, "analyzed": today.isoformat(),
        "window": [day0.isoformat(), (last - timedelta(days=1)).isoformat()],
        "collected": len(items), "sent": len(sent), "labeled": n,
        "off_topic": sum(1 for i in sent if i.get("off_topic")),
        "by_source": {s: sum(1 for i in on if i["source"] == s) for s in sorted({i["source"] for i in on})},
        "counts": counts,
        "shares": {s: round(c / n, 4) for s, c in counts.items()} if enough else None,
        "verdict": verdict(counts) if enough else None,
        "reaction_summary": reaction, "sources": src_status,
    }


def verdict(counts: dict[str, int], min_opinions: int = 10) -> str:
    """From the posts that take a side (most comments are neutral discussion, labeled mixed): a
    side is named only when the 95% interval of the positive share leaves out an even split."""
    sided = counts["positive"] + counts["negative"]
    if sided < min_opinions:
        return "Mostly neutral"
    lo, hi = wilson(counts["positive"], sided)
    if lo > 0.5:
        return "Leans positive"
    return "Leans negative" if hi < 0.5 else "No clear lean"


def _no_quotes(text: str, posts: list[str], allowed: str = "", n: int = 12,
               why: dict | None = None) -> str | None:
    """None if `text` repeats n or more words of any post in a row. Runs that also appear in
    `allowed` (the announcement page, which commenters often paste) don't count."""
    words = lambda s: re.findall(r"[a-z0-9']+", s.lower())  # noqa: E731
    mine, ok = words(text), words(allowed)
    grams = {tuple(mine[k:k + n]) for k in range(len(mine) - n + 1)}
    grams -= {tuple(ok[k:k + n]) for k in range(len(ok) - n + 1)}
    if not grams:
        return text or None
    for p in posts:
        w = words(p)
        hit = next((tuple(w[k:k + n]) for k in range(len(w) - n + 1) if tuple(w[k:k + n]) in grams), None)
        if hit:
            log.warning("launches: dropped a summary that repeats a post")
            if why is not None:
                why[text[:40]] = " ".join(hit)
            return None
    return text or None


# ------------------------------------------------------------------ the run
def run(config: Config, client: HttpClient, sources: dict, today: date, *, lookback: int | None = None,
        raw_root: Path | None = None, english_only: bool = True) -> dict:
    settings = load_settings(config)
    data = config.path("data")
    raw_root = raw_root or config.path("raw")
    launches = read_state(config)
    seen_file = data / "launches" / "seen.json"
    seen: dict[str, str] = (read_json(seen_file, {}) or {}).get("seen", {})
    days = lookback or int(settings["discovery"]["lookback_days"])
    start = datetime.combine(today - timedelta(days=days), time(0), timezone.utc)
    end = datetime.combine(today, time(0), timezone.utc)
    info: dict = {"errors": {}}

    stories, posts = [], []
    try:
        stories = hn_stories(client, settings, start, end)
    except SourceError as exc:
        info["errors"]["hn"] = str(exc)[:200]
        log.warning("launches: HN discovery failed: %s", exc)
    html_seen = (read_json(data / "launches" / "html_seen.json", {}) or {})
    posts, feed_errors = official_posts(client, settings["companies"], start.date(), today, html_seen)
    info["errors"].update(feed_errors)
    write_json(data / "launches" / "html_seen.json", html_seen)

    cands = [c for c in candidates(stories, posts, settings) if c["id"] not in seen]
    titles = {c["id"]: c["title"] for c in cands}
    _write_raw(raw_root / "launches" / f"candidates-{today.isoformat()}.jsonl", cands)
    changed, tstats = triage(cands, launches, today) if cands else ([], {"requests": 0, "failed": 0, "stopped": None})
    for c in cands:
        if c.get("triaged"):
            seen[c["id"]] = today.isoformat()
    # Refresh members' points from fresh search hits.
    points = {s["id"]: s for s in stories}
    for rec in launches.values():
        for m in rec["members"]:
            if m["id"] in points:
                m["points"], m["comments"] = points[m["id"]]["points"], points[m["id"]]["comments"]
    min_att = int(settings["discovery"]["min_attention_points"])
    hidden = set(settings.get("hide", []))
    for rec in launches.values():
        rec["attention"] = attention(rec)
        rec["listed"] = rec["attention"] >= min_att and rec["id"] not in hidden
    save(config, launches)
    write_json(seen_file, {"seen": dict(sorted(seen.items()))})

    analyzed, failed, stopped = [], [], tstats["stopped"]
    todo = [(rec, s) for rec in launches.values() if rec["listed"] and (s := due(rec, settings, today))]
    todo.sort(key=lambda t: -t[0]["attention"])
    for rec, status in todo:
        if stopped:
            break
        left = ai.remaining(config)
        if left is not None and left < 2:
            stopped = "daily budget used"
            break
        try:
            analyze(rec, status, settings, config, client, sources, today, titles, raw_root, english_only)
            analyzed.append(f"{rec['id']} ({status})")
        except (ai.RequestCapReached, QuotaExhaustedError) as exc:
            stopped = f"{type(exc).__name__}: {exc}"
        except Exception as exc:  # bad reply, server error, network: retried next run
            failed.append(rec["id"])
            log.warning("launches: analysis of %s failed: %s", rec["id"], str(exc).splitlines()[0][:300])
        save(config, launches)  # keep finished work even if the run is stopped later

    cutoff = (today - timedelta(days=SEEN_DAYS)).isoformat()
    write_json(seen_file, {"seen": {k: v for k, v in sorted(seen.items()) if v >= cutoff}})
    save(config, launches)
    info.update({"candidates": len(cands), "stories": len(stories), "feed_posts": len(posts),
                 "triage": tstats, "changed": changed, "listed": sum(1 for r in launches.values() if r["listed"]),
                 "analyzed": analyzed, "analysis_failed": failed, "stopped": stopped})
    return info


def save(config: Config, launches: dict) -> None:
    write_json(state_path(config), {"updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                    "launches": dict(sorted(launches.items(), key=lambda kv: (kv[1]["date"], kv[0]), reverse=True))})


def listed(launches: dict, since: str | None = None) -> list[dict]:
    """Announcements shown on the site, newest first."""
    rows = [r for r in launches.values() if r.get("listed") and (since is None or r["date"] >= since)]
    return sorted(rows, key=lambda r: (r["date"], r.get("attention", 0)), reverse=True)


def _escape(text: str) -> str:
    return text.replace("<", "\\u003c").replace(">", "\\u003e")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60].strip("-") or "launch"


def _unique_id(base: str, taken: dict) -> str:
    lid, n = base, 2
    while lid in taken:
        lid, n = f"{base}-{n}", n + 1
    return lid


def _write_raw(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
