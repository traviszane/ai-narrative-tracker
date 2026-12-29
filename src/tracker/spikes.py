"""Spike detection: flag a count that is well above its recent baseline.

For each topic module and day, the metrics are the on-topic post count plus every label's
estimated count (off-topic posts are never counted). A metric spikes when ALL of these
hold ([spikes] in config.toml):

    baseline = the same metric on up to `baseline_days` earlier days that have data
    len(baseline) >= min_baseline_days
    count >= min_count
    count >= ratio x mean(baseline)
    count >= mean(baseline) + z x stdev(baseline)

A day with more than a tenth of its posts unlabeled never spikes. Its counts are scaled up from the
labeled ones, and on Dec 15 that turned 11 posts out of 50 into a published "88 posts".
"""

from __future__ import annotations

import statistics
from datetime import date

from .aggregate import GOOD_ENOUGH, labeled_posts


def metrics(day: dict) -> dict[tuple[str, str], int]:
    on_topic = day.get("on_topic")
    out = {("total", "all"): int(on_topic if on_topic is not None else day.get("collected") or 0)}
    for field, counts in (day.get("estimated") or {}).items():
        if not any(counts.values()):
            continue  # a field with no labels that day was not measured
        for label, count in counts.items():
            out[(field, label)] = int(count)
    return out


def detect(series_days: list[dict], target: date, settings: dict) -> tuple[list[dict], int]:
    """Spikes for `target` from one module's series rows. Returns (spikes, baseline days used)."""
    baseline_days = int(settings.get("baseline_days", 14))
    min_days = int(settings.get("min_baseline_days", 5))
    min_count = int(settings.get("min_count", 10))
    ratio = float(settings.get("ratio", 2.0))
    z = float(settings.get("z", 3.0))

    by_date = {d["date"]: d for d in series_days}
    today = by_date.get(target.isoformat())
    if today is None:
        return [], 0
    done, total = labeled_posts(today)
    if done < GOOD_ENOUGH * total:
        return [], 0
    earlier = sorted(d for d in by_date if d < target.isoformat())[-baseline_days:]
    if len(earlier) < min_days:
        return [], len(earlier)
    history = [metrics(by_date[d]) for d in earlier]

    spikes = []
    for key, count in metrics(today).items():
        # Only days that measured this label count as baseline (a label added later, like
        # sentiment, must not read as a jump from zero).
        values = [h[key] for h in history if key in h]
        if len(values) < min_days:
            continue
        mean = statistics.fmean(values)
        stdev = statistics.pstdev(values)
        if count >= min_count and count >= ratio * mean and count >= mean + z * stdev:
            spikes.append({
                "field": key[0],
                "label": key[1],
                "count": count,
                "estimated": done < total,      # some posts unlabeled: the count is scaled up to the whole day
                "baseline_mean": round(mean, 2),
                "baseline_stdev": round(stdev, 2),
                "ratio": round(count / mean, 2) if mean else None,
            })
    spikes.sort(key=lambda s: (s["ratio"] is not None, s["ratio"] or 0, s["count"]), reverse=True)
    return spikes, len(earlier)


def top_links(items: list[dict], field: str, label: str, limit: int) -> list[dict]:
    """Highest-scoring items behind a spike (public fields only: url, source, score)."""
    items = [i for i in items if not i.get("off_topic")]
    if field == "total":
        chosen = items
    else:
        chosen = [i for i in items if (i.get("labels") or {}).get(field) == label]
    chosen = sorted(chosen, key=lambda i: (i.get("score") or 0, i.get("created") or ""), reverse=True)
    return [{"url": i["url"], "source": i["source"], "score": i.get("score") or 0} for i in chosen[:limit]]
