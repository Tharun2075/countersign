#!/usr/bin/env python3
"""Portable brand check for CI: the viewer may only use colours from brand-tokens/tokens.css.

Scans the viewer sources (site/, countersign/site.py, countersign/chart_svg.py), every committed bench chart
(results/**/chart.svg) and, if given, a built site folder. Any hex, rgb(),
hsl() or oklch() colour literal that is not one of the locked token values is a failure.
Usage: python3 tools/brand_check.py [out/site]
       python3 tools/brand_check.py --all [out/site]   all four surfaces + docs/brand/contact-sheet.png

--all also checks the four places a judge sees the brand:
  site    viewer sources (above) + renders in docs/brand/site/ (metrics.png is the metrics page with its chart)
  chart   a chart drawn now by countersign/chart_svg.py: colours and first font of every font-family from BRAND.lock
  README  the header logo is site/assets/logo-final.svg, with token colours only
  deck    deck sources in docs/deck/src/ + renders in docs/brand/deck/ + text in docs/deck/DECK.txt
  video   frames in docs/brand/video/
A render passes when at least 98% of its pixels sit on a token colour or on the straight line between two
token colours (anti-aliased edges and photo-like compression), within a small distance.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COLOUR = re.compile(r"#[0-9a-fA-F]{8}\b|#[0-9a-fA-F]{6}\b|#[0-9a-fA-F]{3}\b|(?:rgba?|hsla?|oklch)\([^)]*\)")
SUFFIXES = {".css", ".js", ".j2", ".html", ".svg", ".py"}


FONT = re.compile(r'font-family="([^"]*)"')


def font_fails(text: str, fonts: set) -> list[str]:
    """font-family values whose first family is not a BRAND.lock type token (generic sans-serif included)."""
    return [f for f in FONT.findall(text) if f.split(",")[0].strip().strip("'\"") not in fonts]


def norm(v: str) -> str:
    return re.sub(r"\s+", "", v.lower())


BRAND = ROOT / "docs" / "brand"
SURFACES = ("site", "deck", "video")
TOL = 24.0          # RGB distance allowed from a token colour or a blend of two
MIN_ON = 0.98       # share of pixels that must be on-brand


def _hex(v: str) -> tuple[int, int, int]:
    v = v.lstrip("#")
    v = "".join(c * 2 for c in v) if len(v) == 3 else v[:6]
    return tuple(int(v[i:i + 2], 16) for i in (0, 2, 4))


def on_brand_share(path: Path, palette) -> float:
    import numpy as np
    from PIL import Image
    im = Image.open(path).convert("RGB")
    im.thumbnail((640, 640), Image.NEAREST)
    px, counts = np.unique(np.asarray(im).reshape(-1, 3).astype(float), axis=0, return_counts=True)
    t = np.array(palette, float)
    best = np.full(len(px), np.inf)
    for i in range(len(t)):
        for j in range(i, len(t)):
            a, d = t[i], t[j] - t[i]
            dd = float(d @ d)
            k = np.clip(((px - a) @ d) / dd, 0, 1)[:, None] if dd else 0.0
            best = np.minimum(best, np.linalg.norm(px - a - k * d, axis=1))
    return float(counts[best <= TOL].sum() / counts.sum())


def contact_sheet(groups: dict, palette, out: Path) -> None:
    from PIL import Image, ImageDraw
    tw, th, pad, label = 384, 216, 24, 40
    cols = max(len(v) for v in groups.values())
    w = pad + cols * (tw + pad)
    h = 80 + sum(label + th + pad for _ in groups) + pad
    bg, ink = _hex("#F7F5EF"), _hex("#14120F")
    sheet = Image.new("RGB", (w, h), bg)
    dr = ImageDraw.Draw(sheet)
    sw = (w - 2 * pad) / len(palette)
    for i, c in enumerate(palette):
        dr.rectangle([pad + i * sw, pad, pad + (i + 1) * sw - 2, 64], fill=c)
    y = 80
    for name, files in groups.items():
        dr.text((pad, y + 12), f"{name} ({len(files)})", fill=ink)
        y += label
        for i, f in enumerate(files):
            im = Image.open(f).convert("RGB")
            im.thumbnail((tw, th))
            sheet.paste(im, (pad + i * (tw + pad), y))
        y += th + pad
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, optimize=True)


def check_all(allowed: set, palette, fonts: set) -> int:
    bad = 0

    def fail(msg: str) -> None:
        nonlocal bad
        bad += 1
        print("FAIL " + msg)

    # the chart as chart_svg.py draws it today (not only the committed copies)
    sys.path.insert(0, str(ROOT))
    from countersign.chart_svg import bar_chart
    svg = bar_chart({"A": [0.9, 1.0], "B": [0.5, 0.6], "C": []}, title="brand check", colours=[])
    off = sorted({c for c in COLOUR.findall(svg) if norm(c) not in allowed})
    if off or font_fails(svg, fonts):
        fail(f"countersign/chart_svg.py draws off-brand: colours {off} fonts {font_fails(svg, fonts)}. Fix: read every "
             'colour and font in chart_svg.py from BRAND.lock (_LOCK["light"], _LOCK["chart"], _LOCK["type"])')
    else:
        print(f"ok   chart_svg.bar_chart: {len(set(COLOUR.findall(svg)))} colours, all BRAND.lock tokens; fonts from BRAND.lock type")

    # README header: the logo it shows is the brand logo and uses token colours only
    m = re.search(r'<img src="([^"]+)"', (ROOT / "README.md").read_text(encoding="utf-8").split("\n", 3)[0])
    logo = ROOT / "site" / "assets" / "logo-final.svg"
    if not m or (ROOT / m.group(1)).resolve() != logo:
        fail("README.md:1: header logo is not site/assets/logo-final.svg. Fix: put "
             '<img src="site/assets/logo-final.svg" ...> on README line 1')
    elif any(norm(c) not in allowed for c in COLOUR.findall(logo.read_text(encoding="utf-8"))):
        fail("site/assets/logo-final.svg: off-token colour. Fix: use only brand-tokens/tokens.css values in the logo")
    deck_txt = ROOT / "docs" / "deck" / "DECK.txt"
    if not deck_txt.exists() or len(deck_txt.read_text(encoding="utf-8").split()) < 100:
        fail("docs/deck/DECK.txt has no slide text. Fix: rebuild the deck with deck/build.py (text PDF) and copy "
             "deck.pdf + DECK.txt to docs/deck/")
    groups = {}
    for s in SURFACES:
        files = sorted((BRAND / s).glob("*.png"))
        if not files:
            fail(f"docs/brand/{s}/ has no renders. Fix: add PNG renders of the {s} (see docs/brand/README.md)")
        groups[s] = files
        for f in files:
            share = on_brand_share(f, palette)
            if share < MIN_ON:
                fail(f"{f.relative_to(ROOT)}: only {share:.1%} of pixels on BRAND.lock tokens (need {MIN_ON:.0%}). "
                     "Fix: restyle that surface with brand-tokens/tokens.css colours and re-render it")
            else:
                print(f"ok   {f.relative_to(ROOT)} {share:.1%} on-brand")
    if all(groups.values()):
        contact_sheet(groups, palette, BRAND / "contact-sheet.png")
        print("wrote docs/brand/contact-sheet.png")
    return bad


def main(argv: list[str]) -> int:
    full = "--all" in argv
    argv = [a for a in argv if a != "--all"]
    tokens = ROOT / "brand-tokens" / "tokens.css"
    allowed = {norm(m) for m in COLOUR.findall(tokens.read_text(encoding="utf-8"))}
    lock = json.loads((ROOT / "BRAND.lock").read_text(encoding="utf-8"))
    fonts = set(lock["type"].values())
    roots = [ROOT / "site", ROOT / "countersign" / "site.py", ROOT / "countersign" / "chart_svg.py"]
    roots += sorted((ROOT / "results").rglob("chart.svg")) + [Path(a) for a in argv]
    if full and (ROOT / "docs" / "deck" / "src").exists():
        roots.append(ROOT / "docs" / "deck" / "src")
    bad = 0
    for r in roots:
        files = [r] if r.is_file() else sorted(p for p in r.rglob("*") if p.suffix in SUFFIXES)
        for f in files:
            if f.name == "tokens.css":
                continue
            for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if f.suffix == ".svg" and f.name == "chart.svg":
                    for ff in font_fails(line, fonts):
                        bad += 1
                        print(f"FAIL {f.relative_to(ROOT) if f.is_relative_to(ROOT) else f}:{n}: font-family {ff!r} is not a"
                              " BRAND.lock type font. Fix: redraw it with countersign.bench.write_chart(<bench dir>)")
                for m in COLOUR.findall(line):
                    if norm(m) not in allowed:
                        bad += 1
                        fix = {"chart_svg.py": 'read the colour from BRAND.lock (_LOCK["light"] / _LOCK["chart"])',
                               "chart.svg": "redraw it with countersign.bench.write_chart(<bench dir>)"}.get(
                            f.name, "use var(--token) from brand-tokens/tokens.css")
                        print(f"FAIL {f.relative_to(ROOT) if f.is_relative_to(ROOT) else f}:{n}: {m} is not a BRAND.lock token."
                              f" Fix: {fix}")
    if full:
        palette = sorted({_hex(c) for c in allowed if c.startswith("#")})
        bad += check_all(allowed, palette, fonts)
    print(f"brand_check: {'PASS' if not bad else 'FAIL'} ({bad} off-token colour(s), {len(allowed)} tokens)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
