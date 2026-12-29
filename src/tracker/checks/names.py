"""Does the labeler judge a post by its words, or by the company it names?

Gemini, a Google model, does the labeling, and Google is one of the companies being talked about.
So: take real posts that name exactly one of five AI companies, write each one five times with only
the name changed, and label every version. The words are the same, so a difference between names can
only come from the name. The original is also labeled a second time; how often that label changes is
the noise to compare the swaps with.
"""

from __future__ import annotations

import random
import re
import statistics

from ..config import Config
from ..http import HttpClient
from ..items import looks_english
from . import label, modules, need, seed, shuffled, topic_names
from .samples import cached, draw, with_text

# topic id -> (company, product) as people write them
NAMES = {"openai": ("OpenAI", "ChatGPT"), "anthropic": ("Anthropic", "Claude"), "google_gemini": ("Google", "Gemini"),
         "meta_ai": ("Meta", "Meta AI"), "xai_grok": ("xAI", "Grok")}
PER_COMPANY, LEAST = 40, 15      # posts per company, and the fewest that still make a test
MIN_WORDS, MAX_CHARS = 8, 600
POOL = 2200              # posts to look up, enough to find PER_COMPANY swappable ones for each company
VERSIONS = [*NAMES, "again"]

# Anything that ties a post to one company beyond its name: a swap would make it nonsense
# ("Elon Musk's Claude") or leave a giveaway behind.
TIED = re.compile(
    r"GPT-?\s?\d|\bGPTs?\b|\bo[1-9]\b|Opus|Sonnet|Haiku|Fable|Mythos|Codex|Claude Code|Sora|Veo\b|NotebookLM|DeepMind|"
    r"Llama|Copilot|Microsoft|Altman|Amodei|Dario|Musk|Elon|Zuckerberg|\bZuck|Pichai|Sundar|Hassabis|Twitter|Tesla|"
    r"SpaceX|\bsearch|Android|Chrome|YouTube|Instagram|Facebook|WhatsApp|\bMaps\b|Gmail|Nano|Banana|Flash|\bPro\b|"
    r"Ultra|DeepSeek|Mistral|Perplexity|Amazon|Apple\b|Nvidia|Siri|Alexa|Workspace|\bDocs\b|Pixel|Threads|"
    r"Ray-?Ban|glasses|Muse|Alphabet|Metaverse|Quest|\bX\b|\d\.\d|https?:|www\.|\.com|@\w|\bMark\b|\bSam\b|FTX|Canvas|"
    r"computer use|Cowork|Artifacts?\b|AI Studio|\bGems?\b|Vertex|Antigravity|Imagine\b|Argon|Carbon|Hegseth|Pentagon|"
    r"supply.chain|constitution|overviews?\b|\bNest\b|Coloss?us|Collosus|Skydrive|(?:ChatGPT|Claude|Gemini|Grok|Meta AI)[ -]?\d", re.I)
_CASED_NAMES = sorted({n for pair in NAMES.values() for n in pair}, key=len, reverse=True)
_ANY_NAME = re.compile(r"open\s?ai|chat\s?gpt|anthropic|claude|google|gemini|\bmeta\b|\bx\.?ai\b|grok", re.I)
_VOWEL_SOUND = ("OpenAI", "Anthropic", "xAI")


def pattern(company: str) -> re.Pattern:
    names = sorted(NAMES[company], key=len, reverse=True)
    return re.compile(r"(?<![\w])(" + "|".join(map(re.escape, names)) + r")(?![\w-])")


def swappable(text: str, company: str) -> bool:
    """English, short enough to be read whole, and naming this company, only this one, in its
    usual spelling every time ("Grok", not "grok", which is also a verb)."""
    if len(text.split()) < MIN_WORDS or len(text) > MAX_CHARS or TIED.search(text) or not looks_english(text):
        return False
    hits = pattern(company).findall(text)
    return bool(hits) and len(hits) == len(_ANY_NAME.findall(_together(text)))


def _together(text: str) -> str:
    return text.replace("Meta AI", "Meta")      # one name, not two


def swap(text: str, company: str, to: str) -> str:
    """The same text about another company: company for company, product for product."""
    if company == to:
        return text
    new = dict(zip(NAMES[company], NAMES[to]))
    out = pattern(company).sub(lambda m: new[m.group(1)], text)
    out = out.replace("#Meta AI", "#MetaAI")
    return re.sub(r"\b([Aa])n? (?=(" + "|".join(map(re.escape, _CASED_NAMES)) + r")\b)",
                  lambda m: m.group(1) + ("n " if m.group(2) in _VOWEL_SOUND else " "), out)


def rounds(posts: list[dict], key: str) -> list[list[tuple[int, str]]]:
    """One (post, version) list per round. Every round holds each post once, so two versions of a post
    never meet in one request, and each round mixes all the names."""
    n = len(VERSIONS)
    return [shuffled([(i, VERSIONS[(i + r) % n]) for i in range(len(posts))], f"{key}:{r}") for r in range(n)]


SCORE = {"positive": 1, "neutral": 0, "negative": -1}


def analyze(posts: list[dict], got: dict[tuple[int, str], dict | None], key: str, draws: int = 4000) -> dict:
    """Shares by name, each name against the average of the five, a permutation test over all of them,
    and how often a swap changes a label compared with simply asking again."""
    full = [i for i in range(len(posts)) if all(got.get((i, v)) for v in VERSIONS)]
    names = list(NAMES)

    def lab(i, v, fld="sentiment"):
        g = got[(i, v)]
        return "off_topic" if g["off_topic"] else g["labels"][fld]
    score = [[SCORE.get(lab(i, v), 0) for v in names] for i in full]
    centered = [[s - statistics.mean(row) for s in row] for row in score]
    n = len(full)
    out = {}
    for k, v in enumerate(names):
        col = [row[k] for row in centered]
        se = statistics.stdev(col) / n ** 0.5
        labels = [lab(i, v) for i in full]
        out[v] = {"company": NAMES[v][0], "product": NAMES[v][1],
                  **{s: labels.count(s) for s in ("positive", "neutral", "negative", "off_topic")},
                  "doom": sum(lab(i, v, "framing") == "doom" for i in full),
                  "lean": round(statistics.mean(col), 4), "margin": round(1.96 * se, 4)}
    # If the name doesn't matter, shuffling the five labels within a post changes nothing.
    stat = lambda rows: sum(sum(r[k] for r in rows) ** 2 for k in range(len(names)))
    seen, rng, beyond = stat(centered), random.Random(key), 0
    for _ in range(draws):
        beyond += stat([rng.sample(r, len(r)) for r in centered]) >= seen - 1e-9
    swaps = [(lab(i, posts[i]["company"]), lab(i, v)) for i in full for v in names if v != posts[i]["company"]]
    again = [(lab(i, posts[i]["company"]), lab(i, "again")) for i in full]
    opposite = {("positive", "negative"), ("negative", "positive")}
    return {"posts": n, "names": out, "p": round((beyond + 1) / (draws + 1), 4),
            "changed": {"swap": {"n": len(swaps), "changed": sum(a != b for a, b in swaps), "reversed": sum(s in opposite for s in swaps)},
                        "again": {"n": len(again), "changed": sum(a != b for a, b in again), "reversed": sum(s in opposite for s in again)}}}


def pick(rows: list[dict], per_company: int = PER_COMPANY) -> list[dict]:
    """The same number of posts per company, one per account, so no single poster carries the test."""
    out, seen = [], set()
    for c in NAMES:
        mine = []
        for r in rows:
            account = r["url"].split("/profile/")[-1].split("/")[0] if "bsky.app" in r.get("url", "") else r["id"]
            if [t for t in r["topics"] if t in NAMES] == [c] and account not in seen and swappable(r["text"], c):
                seen.add(account)
                mine.append({"id": r["id"], "company": c, "text": r["text"]})
        out += mine[:per_company]
    return shuffled(out, seed("names"))


def run(config: Config, client: HttpClient) -> dict:
    data, topics = config.path("data"), topic_names(config)
    one_company = lambda r: len(set(r["topics"]) & set(NAMES)) == 1
    pool = cached(config, "names", lambda: with_text(draw(data, "mood", POOL, "names", keep=one_company), config, client))
    posts = pick(pool)
    for c in NAMES:
        need(sum(p["company"] == c for p in posts), LEAST, f"posts that name only {NAMES[c][0]}")
    got = {}
    for n, slots in enumerate(rounds(posts, seed("names"))):     # labeled apart: rounds never share a request
        items = []
        for i, v in slots:
            c = posts[i]["company"]
            to = c if v == "again" else v
            items.append({"text": swap(posts[i]["text"], c, to), "topic_names": [topics[to]]})
        got |= dict(zip(slots, label(modules(config)["mood"], items, config, f"names-{n}")))
    need(sum(all(got.get((i, v)) for v in VERSIONS) for i in range(len(posts))), len(posts) * 3 // 4, "posts with every version labeled")
    return {"sent": len(got), **analyze(posts, got, seed("names")),
            "per_company": {c: sum(p["company"] == c for p in posts) for c in NAMES}}
