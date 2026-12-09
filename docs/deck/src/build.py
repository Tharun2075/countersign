"""Render slides/*.html -> out/NN.png (3840x2160) + text deck.pdf (16:9) + DECK.txt. Usage: python3 build.py"""
import json, os, pathlib, subprocess, sys
from playwright.sync_api import sync_playwright
D = pathlib.Path(__file__).resolve().parent
OUT = D / "out"; OUT.mkdir(exist_ok=True)
slides = sorted((D / "slides").glob("*.html"))
# One video source (duration, link, chapters): docs/VIDEO.json in the repo. DECK_VIDEO overrides the path.
_cands = [os.environ.get("DECK_VIDEO", ""), D.parent.parent / "VIDEO.json", D.parent / "repo" / "docs" / "VIDEO.json"]
VJ = next((pathlib.Path(c) for c in _cands if c and pathlib.Path(c).is_file()), None)
if VJ is None:
    sys.exit("FAIL no VIDEO.json  Fix: set DECK_VIDEO=<repo>/docs/VIDEO.json (the one video source) and rerun build.py")
V = json.loads(VJ.read_text())
VIDEO = {"duration": V["duration"], "link": V["url"].split("://", 1)[-1],
         "chapters": " · ".join(n for _, n in V["chapters"])}
def fill(pg):
    """Write the VIDEO.json values into every [data-video] element before rendering."""
    pg.evaluate("v => document.querySelectorAll('[data-video]').forEach(e => { e.textContent = v[e.dataset.video]; })", VIDEO)
with sync_playwright() as p:
    b = p.chromium.launch()
    pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=2)
    pdfs = []
    for s in slides:
        pg.goto(s.as_uri(), wait_until="load")
        pg.evaluate("document.fonts.ready")
        broken = pg.evaluate("""() => [...document.querySelectorAll('link[rel=stylesheet]')].filter(l => !l.sheet).map(l => l.getAttribute('href'))
            .concat([...document.images].filter(i => !i.naturalWidth).map(i => i.getAttribute('src')))""")
        if broken:
            sys.exit(f"FAIL missing file {s.name}: {broken[:3]}  Fix: build where ../assets/ (tokens.css, deck.css, fonts, pictures) sits next to slides/; a copy without it renders unstyled")
        fill(pg)
        over = pg.evaluate("""() => [...document.querySelectorAll('.slide *')].filter(e => {
            const r = e.getBoundingClientRect(); return r.right > 1921 || r.bottom > 1081; }).map(e => e.tagName + '.' + e.className)""")
        if over:
            print(f"FAIL overflow {s.name}: {over[:3]}  Fix: shrink the named element in {s.name} until it fits 1920x1080")
        small = pg.evaluate("""() => [...document.querySelectorAll('.slide *')].filter(e => e.childElementCount === 0 && e.textContent.trim()
            && parseFloat(getComputedStyle(e).fontSize) < 28).map(e => e.textContent.trim().slice(0, 30))""")
        if small:
            print(f"FAIL text under 28px {s.name}: {small[:3]}  Fix: raise font-size to 28px+ in {s.name}")
        hit = pg.evaluate("""() => { const f = document.querySelector('.foot'); if (!f) return [];
            const top = f.getBoundingClientRect().top; return [...document.querySelectorAll('.slide *')].filter(e => !f.contains(e)
            && e.childElementCount === 0 && e.getBoundingClientRect().bottom > top + 1).map(e => e.textContent.trim().slice(0, 30)); }""")
        if hit or pg.evaluate("document.querySelector('.foot') && document.querySelector('.foot').getBoundingClientRect().height > 60"):
            print(f"FAIL footer overlap {s.name}: {hit[:3]}  Fix: shorten the .foot text to one line and cut content above it in {s.name}")
        png = OUT / (s.stem + ".png")
        pg.screenshot(path=str(png))
        print("png", png.name)
    # Text PDF: print each slide's own HTML (selectable text), then merge with pdfunite.
    PDF = os.environ.get("DECK_PDF", str(D / "deck.pdf"))
    parts = []
    for s in slides:
        pg.goto(s.as_uri(), wait_until="load")
        pg.evaluate("document.fonts.ready")
        broken = pg.evaluate("""() => [...document.querySelectorAll('link[rel=stylesheet]')].filter(l => !l.sheet).map(l => l.getAttribute('href'))
            .concat([...document.images].filter(i => !i.naturalWidth).map(i => i.getAttribute('src')))""")
        if broken:
            sys.exit(f"FAIL missing file {s.name}: {broken[:3]}  Fix: build where ../assets/ (tokens.css, deck.css, fonts, pictures) sits next to slides/; a copy without it renders unstyled")
        fill(pg)
        part = OUT / (s.stem + ".pdf")
        pg.pdf(path=str(part), width="1920px", height="1080px", print_background=True,
               margin={"top": "0", "right": "0", "bottom": "0", "left": "0"}, page_ranges="1")
        parts.append(str(part))
    b.close()
subprocess.run(["pdfunite", *parts, PDF], check=True)
for x in parts: pathlib.Path(x).unlink()
# Reading order, not -layout: -layout splits a wrapped table cell between columns.
txt = subprocess.run(["pdftotext", PDF, "-"], capture_output=True, text=True, check=True).stdout
(D / "DECK.txt").write_text(txt)
if len(txt.split()) < 50 * len(slides) // 8:
    print("FAIL DECK.txt has almost no text  Fix: slides must be printed from HTML with page.pdf, not from PNG images")
print("pdf", PDF, len(slides), "slides")
