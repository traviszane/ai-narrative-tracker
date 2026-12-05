"""Open Graph share images (1200x630 PNG), always in the light palette.

"EYES ON AI" in Anton, the headline finding in Inter Bold, a mini chart, and the site address.
Fonts and colors come from site/design-tokens.json and site/fonts/.
"""

from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1200, 630


def _font(fonts: Path, file: str, size: int, variation: str | None = None) -> ImageFont.FreeTypeFont:
    font = ImageFont.truetype(str(fonts / file), size)
    if variation:
        try:
            font.set_variation_by_name(variation)
        except (OSError, ValueError, AttributeError):
            pass  # static font or no variation support: use the default instance
    return font


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=font) <= width:
            line = trial
        else:
            if line:
                lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def render(path: Path, *, headline: str, kicker: str, series: list[tuple[str, list[float | None], bool]],
           site_dir: Path, url: str = "eyesonai.traviszane.com") -> Path:
    tokens = json.loads((site_dir / "design-tokens.json").read_text())
    c = tokens["color"]["light"]
    fonts = site_dir / "fonts"
    img = Image.new("RGB", (W, H), c["background"])
    d = ImageDraw.Draw(img)

    # Top bar: name, kicker
    logo = _font(fonts, tokens["font"]["display"]["file"], 64)
    # the site's eye icon sits in front of the name, like the favicon
    eye_png = site_dir / "og-eye.png"
    x = 64
    if eye_png.is_file():
        eye = Image.open(eye_png).convert("RGBA").resize((84, 84), Image.LANCZOS)
        img.paste(eye, (64, 46), eye)
        x = 64 + 84 + 22
    d.text((x, 52), "EYES ON", font=logo, fill=c["foreground"])
    d.text((x + d.textlength("EYES ON ", font=logo), 52), "AI", font=logo, fill=c["accent"])
    mono = _font(fonts, tokens["font"]["mono"]["file"], 22, "Bold")
    d.text((66, 140), kicker.upper(), font=mono, fill=c["muted"])

    # Headline (shrink until it fits in 3 lines)
    body_file = tokens["font"]["body"]["file"]
    for size in (54, 48, 42, 38, 34):
        head = _font(fonts, body_file, size, "Bold")
        lines = _wrap(d, headline, head, 680 if series else 1060)
        if len(lines) <= 4:
            break
    y = 188
    for ln in lines[:4]:
        d.text((64, y), ln, font=head, fill=c["foreground"])
        y += int(size * 1.18)

    # Mini chart on the right
    if series:
        _chart(d, series, (790, 200, 1136, 480), c, _font(fonts, body_file, 22, "Bold"))

    # Footer rule + URL + byline
    d.line((64, 548, W - 64, 548), fill=c["rule"], width=2)
    small = _font(fonts, tokens["font"]["mono"]["file"], 22)
    d.text((64, 566), url.upper(), font=small, fill=c["muted"])
    by = "BY TRAVIS ZANE"
    d.text((W - 64 - d.textlength(by, font=small), 566), by, font=small, fill=c["muted"])
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, "PNG", optimize=True)
    return path


def _chart(d: ImageDraw.ImageDraw, series, box, c, label_font) -> None:
    x0, y0, x1, y1 = box
    vals = [v for _, s, _ in series for v in s if v is not None]
    if not vals:
        return
    top = max(vals) * 1.15 or 1
    for k in range(5):
        yy = y1 - (y1 - y0) * k / 4
        d.line((x0, yy, x1, yy), fill=c["rule"], width=1)
    for name, values, accent in sorted(series, key=lambda t: t[2]):
        pts = [(x0 + i * (x1 - x0) / max(len(values) - 1, 1), y1 - (y1 - y0) * v / top)
               for i, v in enumerate(values) if v is not None]
        color = c["accent"] if accent else c["chart-grey"]
        if len(pts) > 1:
            d.line(pts, fill=color, width=6 if accent else 4, joint="curve")
        if pts:
            px, py = pts[-1]
            r = 8 if accent else 6
            d.ellipse((px - r, py - r, px + r, py + r), fill=color)
            if accent:
                text = f"{name} {values[-1]:.0%}" if values[-1] is not None else name
                tw = d.textlength(text, font=label_font)
                d.text((min(px - tw, x1 - tw), py - 44), text, font=label_font, fill=c["accent"])
