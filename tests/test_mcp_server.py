import asyncio
import json

import pytest

from tracker import mcp_server
from tracker.aggregate import write_json


@pytest.fixture
def data(project):
    d = project / "data"
    for n in range(1, 4):
        day = f"2026-11-2{n}"
        write_json(d / "spikes" / f"{day}.json", {"date": day, "checked": {}, "spikes": [
            {"module": "bubble", "field": "stance", "label": "skeptic", "count": 10 * n,
             "links": [{"url": "https://x", "source": "hn", "score": 1}]}]})
    rows = [{"date": f"2026-11-2{n}", "collected": 12, "off_topic": 2, "on_topic": 10, "classified": 10,
             "by_source": {"hn": 10},
             "shares": {"stance": {"skeptic": 0.6, "booster": 0.2}, "subject": {"jobs": 1.0},
                        "where": {"code": 0.5, "feeds": 0.5}},
             "estimated": {"stance": {"skeptic": 6, "booster": 2}, "subject": {"jobs": 10},
                           "where": {"code": 5, "feeds": 5}}} for n in range(1, 4)]
    write_json(d / "series" / "bubble.json", {"module": "bubble", "updated": "t", "days": rows})
    write_json(d / "series" / "slop.json", {"module": "slop", "updated": "t", "days": rows})
    write_json(d / "launches" / "launches.json", {"launches": {
        "exampleai-ex-9": {"id": "exampleai-ex-9", "company": "ExampleAI", "name": "Ex 9", "kind": "model",
                           "date": "2026-11-29", "listed": True, "attention": 120, "summary": "A model.",
                           "official": {"url": "https://e/ex-9", "date": "2026-11-29"},
                           "members": [{"id": "hn:1", "source": "hn", "url": "https://e/ex-9"}],
                           "conversations": [{"source": "hn", "url": "https://news.ycombinator.com/item?id=1",
                                              "points": 120, "comments": 30}],
                           "analysis": {"status": "early", "labeled": 25, "counts": {"positive": 20, "negative": 5, "mixed": 0},
                                        "shares": {"positive": 0.8, "negative": 0.2, "mixed": 0.0},
                                        "verdict": "Mostly positive", "reaction_summary": "People liked it."}},
        "other-quiet": {"id": "other-quiet", "company": "Other", "name": "Quiet", "kind": "other",
                        "date": "2026-11-29", "listed": False, "attention": 5, "members": []}}})
    (d / "raw").mkdir()
    (d / "raw" / "secret.jsonl").write_text('{"text": "raw"}\n')
    return d


def test_get_status_skips_raw(data):
    paths = [f["path"] for f in mcp_server.get_status()["files"]]
    assert "series/bubble.json" in paths and not any(p.startswith("raw/") for p in paths)


def test_get_trend_spikes(data):
    result = mcp_server.get_trend_spikes(days=2)
    assert [d["date"] for d in result["days"]] == ["2026-11-23", "2026-11-22"]  # newest first
    assert result["spike_count"] == 2


def test_get_slop_index(data):
    result = mcp_server.get_slop_index(days=2)
    assert [d["date"] for d in result["days"]] == ["2026-11-22", "2026-11-23"]
    assert result["days"][0]["where"]["estimated"]["code"] == 5


def test_get_bubble_meter(data):
    day = mcp_server.get_bubble_meter(days=30)["days"][-1]
    assert day["skeptic_minus_booster"] == 0.4
    assert day["stance"]["shares"]["skeptic"] == 0.6 and day["subject"]["estimated"]["jobs"] == 10
    assert (day["posts"], day["off_topic"]) == (10, 2)  # off-topic excluded from the count


def test_get_launches(data, monkeypatch):
    out = mcp_server.get_launches(days=3650)
    assert [r["name"] for r in out["launches"]] == ["Ex 9"]  # unlisted ones are left out
    ex = out["launches"][0]
    assert ex["url"] == "https://e/ex-9" and ex["official"] and ex["reaction"]["verdict"] == "Mostly positive"
    assert ex["reaction"]["note"] is None and ex["conversations"][0]["points"] == 120
    assert mcp_server.get_launches(days=3650, company="nobody")["launches"] == []

def test_tools_work_with_no_data(project):
    assert mcp_server.get_trend_spikes()["days"] == []
    assert mcp_server.get_bubble_meter()["days"] == []
    assert mcp_server.get_slop_index()["days"] == []


def test_tools_via_mcp_protocol(data):
    async def call():
        tools = await mcp_server.mcp.list_tools()
        result = await mcp_server.mcp.call_tool("get_bubble_meter", {"days": 1})
        return tools, result

    tools, result = asyncio.run(call())
    names = {t.name: t for t in tools}
    for name in ("get_status", "get_trend_spikes", "get_slop_index", "get_bubble_meter", "get_launches"):
        assert names[name].annotations.read_only_hint is True
    assert not result.is_error
    assert len(json.loads(result.content[0].text)["days"]) == 1
