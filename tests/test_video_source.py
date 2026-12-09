"""docs/VIDEO.json is the one source for the demo video's duration, link and chapters; every doc that names them must agree."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
V = json.loads((ROOT / "docs" / "VIDEO.json").read_text(encoding="utf-8"))
DUR = re.compile(r"\b[0-9]:[0-5][0-9]\b")


def test_video_json_shape():
    assert re.fullmatch(r"[0-9]:[0-5][0-9]", V["duration"]), "Fix: docs/VIDEO.json duration must be m:ss"
    assert V["url"].startswith("https://"), "Fix: docs/VIDEO.json url must be the full https link"
    assert len(V["chapters"]) == 6, "Fix: docs/VIDEO.json lists the six story sections"


def test_docs_use_video_link():
    for rel in ("README.md", "docs/criteria-map.md"):
        text = (ROOT / rel).read_text(encoding="utf-8")
        assert V["url"] in text, f"Fix: {rel} must link the video as {V['url']} (docs/VIDEO.json url)"


def test_deck_and_meko_use_match_duration():
    deck = (ROOT / "docs" / "deck" / "DECK.txt").read_text(encoding="utf-8")
    line = next(l for l in deck.splitlines() if "Video," in l)
    assert DUR.findall(line) == [V["duration"]], (
        f"{line.strip()!r}  Fix: rerun DECK_VIDEO=docs/VIDEO.json python3 docs/deck/src/build.py and copy deck.pdf + DECK.txt into docs/deck/")
    assert V["url"].split("://", 1)[1] in deck, "Fix: rebuild the deck from docs/VIDEO.json (link differs)"
    flat = " ".join(deck.split())  # slide cells wrap; compare words, not line breaks
    for _, name in V["chapters"]:
        assert name in flat, f"Fix: slide 06 misses chapter {name!r}; rebuild the deck from docs/VIDEO.json"
    meko = (ROOT / "MEKO-USE.md").read_text(encoding="utf-8")
    vline = next(l for l in meko.splitlines() if l.startswith("Video ("))
    assert f"({V['duration']})" in vline, f"Fix: MEKO-USE.md 'Video (m:ss)' line must say ({V['duration']}) as in docs/VIDEO.json"
