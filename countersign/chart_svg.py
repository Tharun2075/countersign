"""Stdlib-only SVG bar chart (no plotting library). Synthetic demo data only."""
from __future__ import annotations

import json
import statistics
from pathlib import Path
from xml.sax.saxutils import escape

# Every colour and font comes from BRAND.lock at import time; this file holds no colour literals.
_LOCK = json.loads((Path(__file__).resolve().parent.parent / "BRAND.lock").read_text(encoding="utf-8"))
CHART_COLOURS: list[str] = list(_LOCK["chart"])
_BG = _LOCK["light"]["surface"]
_INK = _LOCK["light"]["ink"]
_MUTED = _LOCK["light"]["muted"]
_GRID = _LOCK["light"]["line"]
_DISPLAY = f"'{_LOCK['type']['display']}', serif"
_BODY = f"'{_LOCK['type']['body']}', system-ui"
_MONO = f"'{_LOCK['type']['mono']}', ui-monospace"


def bar_chart(series: dict[str, list[float]], *, title: str, colours: list[str]) -> str:
    """One bar per series: the mean of its values (0..1), a whisker for the min..max, dots for each run.

    Returns SVG text. Values are fractions; the axis shows percent.
    """
    names = list(series)
    n = max(len(names), 1)
    w, h = 720, 420
    left, right, top, bottom = 64, 24, 64, 96
    pw, ph = w - left - right, h - top - bottom
    slot = pw / n
    bw = min(slot * 0.55, 96)
    palette = colours or CHART_COLOURS

    def y(v: float) -> float:
        return top + ph * (1 - max(0.0, min(1.0, v)))

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
        f'role="img" aria-label="{escape(title, {chr(34): "&quot;"})}">',
        f'<rect width="{w}" height="{h}" fill="{_BG}"/>',
        f'<text x="{left}" y="34" font-family="{_DISPLAY}" font-size="20" fill="{_INK}">'
        f"{escape(title)}</text>",
    ]
    for t in (0, 0.25, 0.5, 0.75, 1.0):
        yy = y(t)
        out.append(f'<line x1="{left}" y1="{yy:.1f}" x2="{w - right}" y2="{yy:.1f}" stroke="{_GRID}" stroke-opacity="0.35" stroke-width="1"/>')
        out.append(
            f'<text x="{left - 8}" y="{yy + 4:.1f}" text-anchor="end" font-family="{_MONO}" '
            f'font-size="11" fill="{_MUTED}">{int(t * 100)}%</text>'
        )
    for i, name in enumerate(names):
        vals = [float(v) for v in series[name]]
        cx = left + slot * (i + 0.5)
        colour = palette[i % len(palette)]
        label = escape(name)
        if not vals:
            out.append(
                f'<text x="{cx:.1f}" y="{top + ph + 18}" text-anchor="middle" font-family="{_BODY}" '
                f'font-size="12" fill="{_INK}">{label}</text>'
            )
            continue
        mean = statistics.fmean(vals)
        yt = y(mean)
        out.append(
            f'<rect x="{cx - bw / 2:.1f}" y="{yt:.1f}" width="{bw:.1f}" height="{top + ph - yt:.1f}" fill="{colour}">'
            f"<title>{label}: mean {mean * 100:.1f}% over {len(vals)} runs</title></rect>"
        )
        if len(vals) >= 2:
            lo, hi = min(vals), max(vals)
            out.append(
                f'<line x1="{cx:.1f}" y1="{y(lo):.1f}" x2="{cx:.1f}" y2="{y(hi):.1f}" stroke="{_INK}" stroke-width="1.5"/>'
            )
        out.append(
            f'<text x="{cx:.1f}" y="{yt - 8:.1f}" text-anchor="middle" font-family="{_MONO}" font-size="12" '
            f'font-weight="600" fill="{_INK}">{mean * 100:.1f}%</text>'
        )
        out.append(
            f'<text x="{cx:.1f}" y="{top + ph + 18}" text-anchor="middle" font-family="{_BODY}" '
            f'font-size="12" fill="{_INK}">{label}</text>'
        )
        out.append(
            f'<text x="{cx:.1f}" y="{top + ph + 34}" text-anchor="middle" font-family="{_BODY}" '
            f'font-size="10" fill="{_MUTED}">n={len(vals)} runs</text>'
        )
    out.append(
        f'<text x="{left}" y="{h - 14}" font-family="{_BODY}" font-size="10" fill="{_MUTED}">'
        "Synthetic data. Bar = mean, line = min to max across runs.</text>"
    )
    out.append("</svg>")
    return "\n".join(out)
