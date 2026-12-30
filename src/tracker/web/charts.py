"""Hand-drawn SVG charts: one accent series, everything else grey, values labeled at the end.

Colors come from CSS classes (`c-accent`, `c-grey`, ...) so charts follow light/dark mode. Every
chart is drawn twice, wide and narrow; CSS shows one per screen size so labels stay readable on
phones. Each figure carries an aria-label and a "Show the data" table.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

WIDE, NARROW = 680, 360


@dataclass
class Series:
    name: str
    values: list[float | None]
    accent: bool = False


def pct(v: float | None, digits: int = 0) -> str:
    return "–" if v is None else f"{v * 100:.{digits}f}%"


def points(v: float | None) -> str:
    """A difference between two shares, in points with its sign: 0.027 -> "+2.7"."""
    return "–" if v is None else f"{v * 100:+.1f}".replace("-", "−").replace("+0.0", "0").replace("−0.0", "0")


def _nice_max(v: float) -> float:
    """A top value that divides into 4 round ticks (2%, 5%, 10%... for shares)."""
    for top in (0.04, 0.08, 0.12, 0.2, 0.4, 0.6, 0.8, 1.0):
        if v <= top:
            return top
    return v


def _ticks(ymax: float) -> list[float]:
    step = ymax / 4
    return [round(step * k, 6) for k in range(5)]


def line(series: list[Series], x_labels: list[str], *, label: str, height: int = 240,
         fmt=pct, ymax: float | None = None, show_data: bool = True) -> str:
    vals = [v for s in series for v in s.values if v is not None]
    top = ymax or _nice_max(max(vals) * 1.1 if vals else 0.1)
    wide = _line_svg(series, x_labels, WIDE, height, top, fmt, ticks_every=1, label_all=True)
    narrow = _line_svg(series, x_labels, NARROW, int(height * 0.9), top, fmt, ticks_every=2,
                       label_all=False)
    return _figure(label, wide, narrow, _table(series, x_labels, fmt) if show_data else "")


def _line_svg(series, xs, w, h, top, fmt, *, ticks_every, label_all) -> str:
    ends = [f"{s.name} {fmt(v)}" for s in series if (v := next((v for v in reversed(s.values) if v is not None), None)) is not None]
    left, right, bottom, topm = 40, (max(118, 18 + 7 * max(map(len, ends), default=0)) if label_all else 64), 26, 12      # room for the end labels
    n = max(len(xs), 1)
    x = (lambda i: left + i * (w - left - right) / (n - 1)) if n > 1 else (lambda i: left + (w - left - right) / 2)
    y = lambda v: topm + (h - topm - bottom) * (1 - v / top)
    out = [f'<svg viewBox="0 0 {w} {h}" aria-hidden="true" focusable="false">']
    for t in _ticks(top):
        out.append(f'<line x1="{left}" x2="{w - right}" y1="{y(t):.1f}" y2="{y(t):.1f}" class="grid"/>'
                   f'<text x="{left - 6}" y="{y(t) + 4:.1f}" class="tick" text-anchor="end">{escape(fmt(t))}</text>')
    shown = {0, n - 1} | ({n // 2} if n > 4 else set())
    for i, d in enumerate(xs):
        if i in shown:
            anchor = "start" if i == 0 and n > 1 else ("end" if i == n - 1 and n > 1 else "middle")
            out.append(f'<text x="{x(i):.1f}" y="{h - 6}" class="tick" text-anchor="{anchor}">{escape(d)}</text>')
    labels = []
    for s in sorted(series, key=lambda s: s.accent):
        cls = "c-accent" if s.accent else "c-grey"
        pts = [(x(i), y(v)) for i, v in enumerate(s.values) if v is not None]
        if not pts:
            continue
        for run in _runs(s.values):       # the line breaks where days are missing
            if len(run) > 1:
                path = " ".join(f"{x(i):.1f},{y(s.values[i]):.1f}" for i in run)
                out.append(f'<polyline points="{path}" class="ln {cls}"/>')
            else:
                i = run[0]
                out.append(f'<circle cx="{x(i):.1f}" cy="{y(s.values[i]):.1f}" r="1.6" class="dot {cls}"/>')
        last_i = max(i for i, v in enumerate(s.values) if v is not None)
        lx, ly = x(last_i), y(s.values[last_i])
        out.append(f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="{4 if s.accent else 3}" class="dot {cls}"/>')
        if label_all or s.accent:
            text = f"{s.name} {fmt(s.values[last_i])}" if label_all else fmt(s.values[last_i])
            labels.append([ly + 4, lx, text, s.accent])
    # Space end labels at least 15px apart, top to bottom, keeping them inside the chart.
    labels.sort(key=lambda t: t[0])
    gap = 15
    for i in range(1, len(labels)):
        labels[i][0] = max(labels[i][0], labels[i - 1][0] + gap)
    overflow = labels[-1][0] - (h - bottom + 4) if labels else 0
    if overflow > 0:
        for lab in labels:
            lab[0] -= overflow
        for i in range(len(labels) - 2, -1, -1):
            labels[i][0] = min(labels[i][0], labels[i + 1][0] - gap)
    for ty, lx, text, hot in labels:
        out.append(f'<text x="{lx + 8:.1f}" y="{ty:.1f}" class="lab {"hot" if hot else ""}">{escape(text)}</text>')
    out.append("</svg>")
    return "".join(out)


def _runs(values: list) -> list[list[int]]:
    """Stretches of positions with a value: [1, None, 2, 3] -> [[0], [2, 3]]."""
    out: list[list[int]] = []
    for i, v in enumerate(values):
        if v is not None:
            if out and out[-1][-1] == i - 1:
                out[-1].append(i)
            else:
                out.append([i])
    return out


def intervals(items: list[tuple[str, float, float, bool]], *, label: str, ref: float | None = None,
              ref_name: str = "", fmt=pct, value_name: str = "Share") -> str:
    """A dot per row with its 95% margin of error. items: (name, share, margin, highlighted).
    `ref` draws a dashed line to compare with. The axis starts at 0, or runs as far below it as above
    when a value is negative (differences)."""
    top = _nice_max(max([abs(v) + m for _, v, m, _ in items] + [ref or 0]) * 1.02) if items else 1
    low = -top if any(v < 0 for _, v, _, _ in items) else 0

    def svg(w, left, row):
        x = lambda v: left + (w - left - 52) * (min(max(v, low), top) - low) / (top - low)
        h = len(items) * row + 30
        out = [f'<svg viewBox="0 0 {w} {h}" aria-hidden="true" focusable="false">']
        for t in (low, (low + top) / 2, top):
            out.append(f'<line x1="{x(t):.1f}" x2="{x(t):.1f}" y1="4" y2="{h - 22}" class="grid"/>'
                       f'<text x="{x(t):.1f}" y="{h - 6}" class="tick" text-anchor="middle">{fmt(t).removesuffix(".0")}</text>')
        if ref is not None:
            out.append(f'<line x1="{x(ref):.1f}" x2="{x(ref):.1f}" y1="4" y2="{h - 22}" class="ref"/>')
        for i, (name, v, m, hot) in enumerate(items):
            y = i * row + (row * 0.5 if left else row * 0.68) + 4
            cls, on = ("c-accent", " hot") if hot else ("c-grey-strong", "")
            start, end = x(v - m) - 8, x(v + m) + 8
            crossed = ref is not None and end - 5 < x(ref) < end + 40 and start - 40 > left      # the dashed line would run through the number
            place = f'x="{start:.1f}" text-anchor="end"' if crossed else f'x="{end:.1f}"'
            out.append(f'<text x="0" y="{y + 5 if left else y - 11:.1f}" class="lab{on}">{escape(name)}</text>'
                       f'<line x1="{x(v - m):.1f}" x2="{x(v + m):.1f}" y1="{y:.1f}" y2="{y:.1f}" class="whisker {cls}"/>'
                       f'<circle cx="{x(v):.1f}" cy="{y:.1f}" r="5" class="dot {cls}"/>'
                       f'<text {place} y="{y + 5:.1f}" class="lab{on}">{fmt(v)}</text>')
        out.append("</svg>")
        return "".join(out)
    exact = (lambda v: pct(v, 1)) if fmt is pct else fmt
    rows = "".join(f"<tr><th scope=row>{escape(n)}</th><td>{exact(v)}</td><td>± {m * 100:.1f}</td></tr>"
                   for n, v, m, _ in items)
    if ref is not None and ref_name:
        rows += f"<tr><th scope=row>{escape(ref_name)}</th><td>{exact(ref)}</td><td></td></tr>"
    table = (f'<div class="table-wrap"><table><thead><tr><th></th><th scope=col>{escape(value_name)}</th>'
             f'<th scope=col>Margin (points)</th></tr></thead><tbody>{rows}</tbody></table></div>')
    return _figure(label, svg(WIDE, 170, 32), svg(NARROW, 0, 44), table)


def moved(items: list[tuple[str, float, float]], *, label: str, names: tuple[str, str], ref: float,
          ref_name: str) -> str:
    """Before and after on one line per row (before grey, after in the accent), with a dashed line at
    the value to aim for. items: (name, before, after)."""
    top = _nice_max(max([max(a, b) for _, a, b in items] + [ref]) * 1.02) if items else 1

    def svg(w, left, row):
        x = lambda v: left + (w - left - 48) * v / top
        h = len(items) * row + 30
        out = [f'<svg viewBox="0 0 {w} {h}" aria-hidden="true" focusable="false">']
        for t in (0, top / 2, top):
            out.append(f'<line x1="{x(t):.1f}" x2="{x(t):.1f}" y1="4" y2="{h - 22}" class="grid"/>'
                       f'<text x="{x(t):.1f}" y="{h - 6}" class="tick" text-anchor="middle">{pct(t)}</text>')
        out.append(f'<line x1="{x(ref):.1f}" x2="{x(ref):.1f}" y1="4" y2="{h - 22}" class="ref"/>')
        for i, (name, a, b) in enumerate(items):
            y = i * row + (row * 0.5 if left > 60 else row * 0.7) + 4
            side = 1 if a >= b else -1            # numbers sit outside the pair of dots
            tag = lambda v, s, cls: (f'<text x="{x(v) + 10 * s:.1f}" y="{y + 5:.1f}" class="lab over{cls}" '
                                     f'text-anchor="{"start" if s > 0 else "end"}">{pct(v)}</text>')
            out.append(f'<text x="0" y="{y + 5 if left > 60 else y - 12:.1f}" class="lab over">{escape(name)}</text>'
                       f'<line x1="{x(a):.1f}" x2="{x(b):.1f}" y1="{y:.1f}" y2="{y:.1f}" class="whisker c-grey"/>'
                       f'<circle cx="{x(a):.1f}" cy="{y:.1f}" r="5" class="dot c-grey-strong"/>'
                       f'<circle cx="{x(b):.1f}" cy="{y:.1f}" r="5" class="dot c-accent"/>'
                       + tag(a, side, "") + tag(b, -side, " hot"))
        out.append("</svg>")
        return "".join(out)
    table = _table([Series(n, [a, b]) for n, a, b in items] + [Series(ref_name, [ref, ref])], list(names), lambda v: pct(v, 1))
    return _figure(label, svg(WIDE, 210, 30), svg(NARROW, 34, 46), table)


def bars(items: list[tuple[str, float]], *, label: str, accent: str | None = None, fmt=pct,
         show_data: bool = True) -> str:
    """Horizontal bars; `accent` names the highlighted bar (default: the largest)."""
    accent = accent if accent is not None else (max(items, key=lambda t: t[1])[0] if items else None)
    wide = _bars_svg(items, WIDE, accent, fmt, label_w=170)
    narrow = _bars_svg(items, NARROW, accent, fmt, label_w=120)
    table = _table([Series(name, [v]) for name, v in items], ["share"], fmt) if show_data else ""
    return _figure(label, wide, narrow, table)


def _bars_svg(items, w, accent, fmt, *, label_w) -> str:
    top = max((v for _, v in items), default=0) or 1
    row = 30
    out = [f'<svg viewBox="0 0 {w} {len(items) * row + 4}" aria-hidden="true" focusable="false">']
    for i, (name, v) in enumerate(items):
        bw = (w - label_w - 56) * v / top
        hot = name == accent
        out.append(f'<text x="0" y="{i * row + 19}" class="lab">{escape(name)}</text>'
                   f'<rect x="{label_w}" y="{i * row + 6}" width="{max(bw, 1):.1f}" height="18" rx="2" class="{"c-accent" if hot else "c-grey"} fill"/>'
                   f'<text x="{label_w + bw + 6:.1f}" y="{i * row + 20}" class="lab {"hot" if hot else ""}">{escape(fmt(v))}</text>')
    out.append("</svg>")
    return "".join(out)


def diverging(values: list[float | None], x_labels: list[str], *, label: str, fmt=pct,
              pos_name: str = "more doom", neg_name: str = "more utopia") -> str:
    """Columns above/below zero (above = accent)."""
    def svg(w, h):
        vals = [abs(v) for v in values if v is not None] or [0.01]
        top = _nice_max(max(vals) * 1.15)
        left, right, bottom, topm = max(44, 8 + 7.3 * len(f"+{fmt(top)}")), 12, 26, 14
        n = max(len(values), 1)
        bw = (w - left - right) / n * 0.62
        cx = lambda i: left + (i + 0.5) * (w - left - right) / n
        mid = topm + (h - topm - bottom) / 2
        scale = (h - topm - bottom) / 2 / top
        out = [f'<svg viewBox="0 0 {w} {h}" aria-hidden="true" focusable="false">',
               f'<line x1="{left}" x2="{w - right}" y1="{mid:.1f}" y2="{mid:.1f}" class="axis"/>',
               f'<text x="{left - 6}" y="{topm + 10}" class="tick" text-anchor="end">+{escape(fmt(top))}</text>',
               f'<text x="{left - 6}" y="{h - bottom}" class="tick" text-anchor="end">−{escape(fmt(top))}</text>',
               f'<text x="{w - right}" y="{topm + 10}" class="tick" text-anchor="end">{escape(pos_name)}</text>',
               f'<text x="{w - right}" y="{h - bottom}" class="tick" text-anchor="end">{escape(neg_name)}</text>']
        for i, v in enumerate(values):
            if v is None:
                continue
            hgt = abs(v) * scale
            yy = mid - hgt if v >= 0 else mid
            out.append(f'<rect x="{cx(i) - bw / 2:.1f}" y="{yy:.1f}" width="{bw:.1f}" height="{max(hgt, 1):.1f}" '
                       f'class="{"c-accent" if v >= 0 else "c-grey"} fill"/>')
        for i, d in enumerate(x_labels):
            if i in (0, n - 1) or (n > 4 and i == n // 2):
                out.append(f'<text x="{cx(i):.1f}" y="{h - 6}" class="tick" text-anchor="middle">{escape(d)}</text>')
        out.append("</svg>")
        return "".join(out)
    return _figure(label, svg(WIDE, 220), svg(NARROW, 200), _table([Series("balance", values)], x_labels, fmt))


def stacked(rows: list[tuple[str, dict[str, int]]], order: list[str], *, label: str,
            accent: str, strong: str | None = None, compact: bool = False, ends: list[str] | None = None) -> str:
    """One 100% bar per row (e.g. theme -> sentiment counts). `accent` part highlighted. `ends`: what
    to print after each bar instead of its total.
    compact: a single bar with no row label, total or data table (the numbers sit beside it)."""
    def svg(w, label_w):
        if compact:
            label_w = 0
        row = 30
        out = [f'<svg viewBox="0 0 {w} {len(rows) * row + 4}" aria-hidden="true" focusable="false">']
        for i, (name, counts) in enumerate(rows):
            total = sum(counts.values())
            if not compact:
                out.append(f'<text x="0" y="{i * row + 19}" class="lab">{escape(name)}</text>')
            xx = label_w
            span = w - label_w - (0 if compact else 44)
            for part in order:
                c = counts.get(part, 0)
                if not total or not c:
                    continue
                pw = span * c / total
                cls = "c-accent" if part == accent else ("c-grey-strong" if part == strong else "c-grey")
                out.append(f'<rect x="{xx:.1f}" y="{i * row + 6}" width="{pw:.1f}" height="18" class="{cls} fill"/>')
                xx += pw
            if not compact:
                out.append(f'<text x="{w - 38}" y="{i * row + 20}" class="lab">{escape(ends[i]) if ends else total}</text>')
        out.append("</svg>")
        return "".join(out)
    table = "" if compact else _table([Series(name, [c.get(p, 0) for p in order]) for name, c in rows], order, str)
    return _figure(label, svg(WIDE, 150), svg(NARROW, 104), table)


def spark(values: list[float | None], *, label: str, w: int = 480, h: int = 72) -> str:
    """Tiny accent line for cards (no axes)."""
    pts = [(i, v) for i, v in enumerate(values) if v is not None]
    if len(pts) < 2:
        return ""
    lo, hi = min(v for _, v in pts), max(v for _, v in pts)
    span = (hi - lo) or 1
    n = len(values)
    at = lambda i, v: f"{4 + i * (w - 8) / (n - 1):.1f},{h - 6 - (v - lo) / span * (h - 12):.1f}"
    lines = "".join(f'<polyline points="{" ".join(at(i, values[i]) for i in run)}" class="ln c-accent"/>'
                    for run in _runs(values) if len(run) > 1)
    lx, ly = at(*pts[-1]).split(",")
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" role="img" aria-label="{escape(label)}">'
            f'{lines}<circle cx="{lx}" cy="{ly}" r="3.5" class="dot c-accent"/></svg>')


def _figure(label: str, wide: str, narrow: str, table: str) -> str:
    data = f'<details class="data"><summary>Show the data</summary>{table}</details>' if table else ""
    return (f'<figure class="chart" role="img" aria-label="{escape(label)}">'
            f'<div class="wide">{wide}</div><div class="narrow">{narrow}</div></figure>{data}')


def _table(series: list[Series], cols: list[str], fmt) -> str:
    head = "".join(f"<th scope=col>{escape(c)}</th>" for c in cols)
    body = "".join(f"<tr><th scope=row>{escape(s.name)}</th>" + "".join(
        f"<td>{escape(fmt(v) if v is not None else '–')}</td>" for v in s.values) + "</tr>" for s in series)
    return f'<div class="table-wrap"><table><thead><tr><th></th>{head}</tr></thead><tbody>{body}</tbody></table></div>'
