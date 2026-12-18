#!/usr/bin/env python3
"""test-brand-extraction-imports.py: CSS @import following + embedded-"logo" matching
in skills/brand-extraction/extract_brand.py.

Defect: a page whose only CSS arrived via `<style>@import url(...)</style>` produced
colors: 0 / fonts: 0, because @import targets were never followed; and a footer logo
named `...-logofooter.png` was missed because a `\\blogo\\b` pattern rejects it.

All checks are offline: `extract(entry_html=...)` with `_fetch` replaced by a stub that
serves fixture CSS. Each assertion group is re-run against a mutant and must then FAIL.
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXTRACT = HERE.parent / "extract_brand.py"

PAGE = "https://site.example/"


def _load(src: str, name: str):
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, name + ".py")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(src)
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _run(mod, html: str, sheets: dict[str, str], max_sheets: int = 10):
    """Run extract() offline; return (brand, list of URLs fetched)."""
    calls: list[str] = []

    def fake_fetch(url, timeout, *, max_bytes):
        calls.append(url)
        if url in sheets:
            return sheets[url].encode(), "text/css", None
        return None, None, "404 (fixture)"

    mod._fetch = fake_fetch
    with tempfile.TemporaryDirectory() as td:
        brand = mod.extract(
            PAGE,
            td,
            max_stylesheets=max_sheets,
            download=False,
            timeout=1,
            entry_html=html,
        )
    return brand, calls


def _page(style: str) -> str:
    return f"<html><head><style>{style}</style></head><body></body></html>"


def _import_failures(mod) -> list[str]:
    bad: list[str] = []

    # 1. inline @import followed: all five syntaxes, a condition, and a commented-out one
    css = {
        "https://site.example/a.css": "a{color:#112233}",
        "https://site.example/b.css": "b{color:#223344}",
        "https://site.example/c.css": "c{color:#334455}",
        "https://site.example/d.css": "d{color:#445566}",
        "https://site.example/e.css": "e{color:#556677}",
    }
    style = (
        '/* @import "https://site.example/hidden.css"; */ '
        "@import url(a.css); @import url(\"b.css\"); @import url('c.css') screen and "
        "(min-width:1px); @import \"d.css\" layer(x); @import 'e.css';"
    )
    brand, calls = _run(mod, _page(style), css)
    if set(calls) != set(css):
        bad.append(f"inline imports: fetched {sorted(set(calls))}")
    hexes = {p["value"].lower() for p in brand["colors"]["palette"]}
    if not {"#112233", "#556677"} <= hexes:
        bad.append(f"imported colors not mined: {sorted(hexes)}")
    if not any("Followed 5 @import" in n for n in brand["confidence_notes"]):
        bad.append(f"no 'Followed 5 @import' note: {brand['confidence_notes']}")

    # 2. nested import resolves against the importing sheet, not the page
    sheets = {
        "https://cdn.example/css/main.css": '@import url("parts/x.css"); m{color:#aa0000}',
        "https://cdn.example/css/parts/x.css": "x{color:#00aa00}",
    }
    _, calls = _run(mod, _page('@import url("https://cdn.example/css/main.css");'), sheets)
    if "https://cdn.example/css/parts/x.css" not in calls:
        bad.append(f"nested import not resolved relative to importer: {calls}")

    # 3. dedupe: a sheet reachable twice is fetched once
    sheets = {
        "https://site.example/a.css": '@import "shared.css";',
        "https://site.example/b.css": '@import "shared.css";',
        "https://site.example/shared.css": "s{color:#010203}",
    }
    _, calls = _run(mod, _page("@import 'a.css'; @import 'b.css'; @import 'a.css';"), sheets)
    if calls.count("https://site.example/shared.css") != 1:
        bad.append(f"dedupe failed (shared.css): {calls}")
    if calls.count("https://site.example/a.css") != 1:
        bad.append(f"dedupe failed (a.css): {calls}")

    # 4. cycle terminates (a -> b -> a)
    sheets = {
        "https://site.example/a.css": '@import "b.css"; a{color:#0a0a0a}',
        "https://site.example/b.css": '@import "a.css"; b{color:#0b0b0b}',
    }
    _, calls = _run(mod, _page('@import "a.css";'), sheets)
    if sorted(calls) != ["https://site.example/a.css", "https://site.example/b.css"]:
        bad.append(f"cycle not terminated cleanly: {calls}")

    # 4b. depth bound: an endless chain of distinct sheets stops
    chain = {f"https://site.example/{i}.css": f'@import "{i + 1}.css";' for i in range(50)}
    _, calls = _run(mod, _page('@import "0.css";'), chain)
    if len(calls) > mod._MAX_IMPORT_DEPTH:
        bad.append(f"depth bound not applied: {len(calls)} fetches")

    # 5. budget respected, with the note
    many = {f"https://site.example/s{i}.css": f"s{{color:#0000{i:02d}}}" for i in range(6)}
    style = " ".join(f'@import "s{i}.css";' for i in range(6))
    brand, calls = _run(mod, _page(style), many, max_sheets=2)
    if len(calls) != 2:
        bad.append(f"budget not respected: {len(calls)} fetches")
    if not any("Stopped after 2 stylesheets" in n for n in brand["confidence_notes"]):
        bad.append("budget note missing")

    # 6. Google Fonts import recorded, not fetched
    gf = "https://fonts.googleapis.com/css2?family=Lato:wght@400;700&display=swap"
    brand, calls = _run(mod, _page(f'@import url("{gf}"); @import "a.css";'), {})
    if any("fonts.googleapis.com" in c for c in calls):
        bad.append("google fonts import was fetched for mining")
    if gf not in brand["typography"]["font_links"]:
        bad.append(f"google fonts import not recorded: {brand['typography']['font_links']}")
    return bad


def _logo_failures(mod) -> list[str]:
    bad: list[str] = []
    for s in (
        "https://cdn.example/2020-01-16-logofooter.png",
        "site-logo-white",
        "footerlogo",
        "site_logo",
        "logo",
        "Company Logo",
    ):
        if not mod._LOGO_HINT_RE.search(s):
            bad.append(f"should match: {s}")
    for s in ("catalogue", "logout", "/account/logout.png", "apologo", "dialogo", "logon"):
        if mod._LOGO_HINT_RE.search(s):
            bad.append(f"should NOT match: {s}")
    return bad


def main() -> int:
    src = EXTRACT.read_text(encoding="utf-8")
    fails = 0
    for label, fn in (("imports", _import_failures), ("logo", _logo_failures)):
        problems = fn(_load(src, "eb_imp_real_" + label))
        if problems:
            fails += 1
            print("  FAIL %s: %s" % (label, "; ".join(problems)))
        else:
            print("  ok   %s holds on the real extractor" % label)

    mutants = [
        (
            "imports (inline imports skipped)",
            "    for block in parser.inline_styles:\n        enqueue_imports(",
            "    for block in []:\n        enqueue_imports(",
            _import_failures,
        ),
        (
            "imports (no dedupe)",
            "            elif abs_url not in seen:\n",
            "            else:\n",
            _import_failures,
        ),
        ("logo (logout allowed)", "logo(?!ut|n\\b)", "logo", _logo_failures),
    ]
    for label, old, new, fn in mutants:
        if old not in src:
            fails += 1
            print("  FAIL teeth %s: mutation anchor not found (update this test)" % label)
            continue
        if fn(_load(src.replace(old, new, 1), "eb_imp_mut")):
            print("  ok   teeth: the %s mutant is caught" % label)
        else:
            fails += 1
            print("  FAIL teeth: the %s mutant passed; assertions have no teeth" % label)

    if fails:
        print("FAIL: test-brand-extraction-imports.py (%d failing)" % fails)
        return 1
    print("PASS: test-brand-extraction-imports.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
