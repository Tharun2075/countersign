"""Docs checks: T1 (MEKO-USE rows point at real code) and T2 (README theme line)."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_meko_use_check_allow_pending():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "meko_use_check.py"), "--allow-pending"],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "rows=7 fail=0" in r.stdout


def test_readme_theme_line():
    head = "\n".join((ROOT / "README.md").read_text(encoding="utf-8").splitlines()[:5])
    assert "Theme 07 Best auditability" in head
    assert not re.search(r"theme 0[1-68]", (ROOT / "README.md").read_text(encoding="utf-8"), re.I)


def test_docs_avoid_banned_claims():
    # split literals so the repo-wide scan in test_data.py does not flag this file
    banned = re.compile("audit" "-grade|" "SO" "X-ready|" "DP" "DP compliant|93%|45%", re.I)
    for name in ("README.md", "ARCHITECTURE.md", "MEKO-USE.md", "METRICS.md", "LIMITS.md", "WALKTHROUGH.md",
                 "docs/criteria-map.md"):
        assert not banned.search((ROOT / name).read_text(encoding="utf-8")), name


def _check(*args):
    return subprocess.run([sys.executable, str(ROOT / "tools" / "meko_use_check.py"), *args],
                          capture_output=True, text=True, cwd=ROOT)


def test_meko_use_check_strict():
    r = _check("--strict")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "strict fail=0" in r.stdout


def _doc_with(tmp_path, old, new):
    text = (ROOT / "MEKO-USE.md").read_text(encoding="utf-8")
    assert old in text
    doc = tmp_path / "MEKO-USE.md"
    doc.write_text(text.replace(old, new, 1), encoding="utf-8")
    return doc


def _first_ref():
    m = re.search(r"`(countersign/orchestrator\.py):(\d+)` \(conversation_create\)",
                  (ROOT / "MEKO-USE.md").read_text(encoding="utf-8"))
    return m.group(0), m.group(1), int(m.group(2))


def test_meko_use_strict_fails_on_blank_line(tmp_path):
    ref, f, n = _first_ref()
    lines = (ROOT / f).read_text(encoding="utf-8").splitlines()
    blank = next(i + 1 for i, ln in enumerate(lines) if not ln.strip() and abs(i + 1 - n) > 5
                 and not any("conversation_create" in x for x in lines[max(0, i - 3):i + 2]))
    doc = _doc_with(tmp_path, ref, f"`{f}:{blank}` (conversation_create)")
    r = _check("--strict", "--doc", str(doc))
    assert r.returncode != 0
    assert f"FAIL strict {f}:{blank}" in r.stdout and f"Fix: change it to `{f}:{n}`" in r.stdout


def test_meko_use_strict_fails_on_wrong_call(tmp_path):
    ref, f, n = _first_ref()
    doc = _doc_with(tmp_path, ref, f"`{f}:{n}` (memory_promote)")
    r = _check("--strict", "--doc", str(doc))
    assert r.returncode != 0
    assert f"FAIL strict {f}:{n} does not hold memory_promote" in r.stdout and "Fix:" in r.stdout


def test_meko_use_fix_regenerates_ref(tmp_path):
    ref, f, n = _first_ref()
    doc = _doc_with(tmp_path, ref, f"`{f}:{n + 40}` (conversation_create)")
    assert _check("--fix", "--doc", str(doc)).returncode == 0
    assert ref in doc.read_text(encoding="utf-8")


# T3: docs/criteria-map.md names only real paths and no stale "missing" lines.
STALE = ("not yet", "not recorded", "--allow-pending", "not in this commit")
PATHISH = re.compile(r"^[\w.-]+(/[\w.-]+)*/?$")


def _slug(heading):
    return re.sub(r"[^\w\- ]", "", heading.strip().lower()).replace(" ", "-")


def criteria_map_problems(path):
    text = path.read_text(encoding="utf-8")
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        low = line.lower()
        for s in STALE:
            if s in low:
                out.append(f"{path.name}:{n} says '{s}'. Fix: re-check it against MEKO-USE.md / LIMITS.md; "
                           "drop the line if it is done, or state the limit and its LIMITS.md reason")
        refs = []
        for code in re.findall(r"`([^`]+)`", line):
            refs += [w for w in code.split() if PATHISH.match(w) and ("/" in w or "." in w.strip("."))
                     and "=" not in w and not w.startswith("out/")]
        for target in re.findall(r"\]\(([^)\s]+)\)", line):
            if target.startswith("http"):
                continue
            f, _, anchor = target.partition("#")
            p = (path.parent / f).resolve()
            if not p.exists():
                out.append(f"{path.name}:{n} links {target}, which does not exist. Fix: point it at the real file")
            elif anchor and p.suffix == ".md":
                slugs = {_slug(h) for h in re.findall(r"^#+ (.+)$", p.read_text(encoding="utf-8"), re.M)}
                if anchor not in slugs:
                    out.append(f"{path.name}:{n} links #{anchor}, no such heading in {f}. Fix: use one of the "
                               "headings in that file")
        for r in refs:
            if not (ROOT / r).exists():
                out.append(f"{path.name}:{n} names `{r}`, which does not exist. Fix: correct the path or drop it")
    return out


def test_criteria_map_paths_and_claims():
    probs = criteria_map_problems(ROOT / "docs" / "criteria-map.md")
    assert not probs, "\n".join(probs)


def test_criteria_map_check_fails_on_stale_line(tmp_path):
    bad = tmp_path / "docs" / "criteria-map.md"
    bad.parent.mkdir()
    good = (ROOT / "docs" / "criteria-map.md").read_text(encoding="utf-8")
    bad.write_text(good + "\n| Postgres inside the context | Not yet: see `tools/no_such_tool.py` |\n", encoding="utf-8")
    probs = criteria_map_problems(bad)
    assert any("'not yet'" in p and "Fix:" in p for p in probs), probs
    assert any("no_such_tool.py" in p and "Fix:" in p for p in probs), probs


def test_meko_use_quota_table_matches_phase_caps():
    sys.path.insert(0, str(ROOT))
    from countersign.config import LIFETIME, PHASE_CAPS
    text = (ROOT / "MEKO-USE.md").read_text(encoding="utf-8")
    want = {p: c for p, c in PHASE_CAPS.items()}
    want["**lifetime**"] = LIFETIME
    for phase, c in want.items():
        row = f"| {phase} | {c['turns']} | {c['searches']} | {c['mem']} | {c['datapacks']} |"
        assert row in text, (f"MEKO-USE.md quota row for {phase} differs from countersign/config.py. "
                             f"Fix: set the row to '{row}'")
