#!/usr/bin/env python3
"""Pinned-number consistency guard — publish iron rules §6 made executable.

Every surface that states a CURRENT gate number must state the same number.
Before this suite existed, §6 was a checklist read by a human, and the same
drift kept recurring: a release bumped the site badge while `docs/features/*`
still quoted the previous release's console-smoke and locale-pack counts.

Truth sources (never a remembered number):
  - gate counts  -> the `docs/handover/HANDOVER.md` section 3 gate table,
                    which the repo designates as the single source of truth
                    for gate numbers (the suite totals themselves are proven
                    by running the suites; this file proves the SURFACES
                    agree with each other);
  - pack / module / doc / LOC counts -> measured from the tree right here.

Surfaces checked:
  - `docs/features/*` "Standing gates" blocks (the only present-tense claims
    in those documents; point-in-time and version-annotated statements such
    as "610/610 at the v0.5.103 baseline" are history and are never touched);
  - `README.md` + `README_cn.md` badges, prose test count, packs/modules/LOC;
  - `site/index.html` badge + fact strip + the desktop-shell tile and its
    `caps.c7B` "desktop suite N/N" copy (car SITE-3), plus the same claim in
    both site packs and both llms surfaces;
  - `site/i18n/{en,zh}.json` hero badge and architecture sentence;
  - `site/llms.txt` + `site/llms-full.txt` Evidence line and Current release.

Offline, stdlib only, no network, no service. Exit 0 = every surface agrees.
English output per repo i18n policy.
"""
from __future__ import annotations

import html
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FAILURES: list[str] = []


def fail(where: str, what: str) -> None:
    FAILURES.append(f"{where}: {what}")


def check(where: str, label: str, got: str, want: str) -> None:
    if got != want:
        fail(where, f"{label} = {got!r}, expected {want!r}")


# ---------------------------------------------------------------- truth

def handover_gates() -> dict[str, str]:
    """Parse the section-3 gate table: label -> first `N/N` in the row."""
    text = (REPO / "docs/handover/HANDOVER.md").read_text(encoding="utf-8")
    gates: dict[str, str] = {}
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 3:
            continue
        label = cells[0].lower()
        m = re.search(r"\b(\d{2,5})/(\d{2,5})\b", cells[2])
        if m:
            gates[label] = m.group(0)
    return gates


def measured() -> dict[str, str]:
    packs = json.loads((REPO / "overlay/locales/en.json").read_text(encoding="utf-8"))
    modules = subprocess.check_output(
        ["bash", "-c", "find mycore -maxdepth 1 -name '*.py' ! -name '__init__.py' | wc -l"],
        cwd=REPO, text=True).strip()
    docs = subprocess.check_output(
        ["bash", "-c", "find docs/features -maxdepth 1 -name '*.md' | wc -l"],
        cwd=REPO, text=True).strip()
    # Same tenths-of-a-thousand rounding as deploy/deploy_site.sh's probe.
    loc = subprocess.check_output(
        ["bash", "-c",
         "LC_ALL=C awk 'END { t = int((NR + 50) / 100); printf \"%d.%d\", int(t / 10), t % 10 }' mycore/*.py"],
        cwd=REPO, text=True).strip()
    return {"packs": str(len(packs)), "modules": modules, "docs": docs, "loc": loc}


def truth() -> tuple[dict[str, str], dict[str, str]]:
    g = handover_gates()
    missing = [k for k in ("core", "web smoke") if k not in g]
    if missing:
        raise SystemExit(f"BLOCKED: HANDOVER section 3 has no parseable row for {missing}")
    return g, measured()


# ---------------------------------------------------------------- surfaces

def scan_standing_gates(g: dict[str, str], m: dict[str, str]) -> None:
    """The present-tense 'Standing gates' bullet in each feature document."""
    for path in sorted((REPO / "docs/features").glob("*.md")):
        lines = path.read_text(encoding="utf-8").splitlines()
        for i, line in enumerate(lines):
            if "**Standing gates**" not in line:
                # An unbolded or parenthetically-qualified "Standing gates
                # (after the CKX-P2 car)" is a point-in-time record, not a
                # present-tense claim — history is never rewritten.
                continue
            block = [line]
            j = i + 1
            while j < len(lines) and lines[j].startswith((" ", "\t")) and lines[j].strip():
                block.append(lines[j])
                j += 1
            blob = " ".join(block)
            rel = f"{path.relative_to(REPO)}:{i + 1}"
            for want in (g["core"], g["web smoke"]):
                found = re.findall(r"\b(\d{2,5}/\d{2,5})\b", blob)
                if found and want not in found:
                    fail(rel, f"gate block states {sorted(set(found))}, HANDOVER section 3 says {want}")
            pm = re.search(r"locale packs\s+\*\*(\d+)\*\*|\bpacks\s+\*\*(\d+)\*\*", blob)
            if pm and (pm.group(1) or pm.group(2)) != m["packs"]:
                fail(rel, f"locale packs = {pm.group(1) or pm.group(2)}, measured {m['packs']}")


def scan_readme(g: dict[str, str], m: dict[str, str]) -> None:
    for name in ("README.md", "README_cn.md"):
        text = (REPO / name).read_text(encoding="utf-8")
        rel = name
        for badge, want in (("core_tests", g["core"]), ("console_smoke", g["web smoke"])):
            bm = re.search(rf"{badge}-(\d+)%2F(\d+)", text)
            if not bm:
                fail(rel, f"missing {badge} badge")
            else:
                check(rel, badge, f"{bm.group(1)}/{bm.group(2)}", want)
        # Prose test total ("3,243 tests" and its zh wording) = the core gate.
        core_total = g["core"].split("/")[0]
        prose = {t.replace(",", "") for t in
                 re.findall(r"\b([\d,]{3,6})\s*(?:tests|\u6d4b\u8bd5)\b", text)}
        if prose and core_total not in prose:
            fail(rel, f"prose test counts {sorted(prose)} do not include core total {core_total}")
        pm = re.search(r"\*\*(\d[\d,]*)\s*(?:keys|\u952e)\*\*", text)
        if pm and pm.group(1).replace(",", "") != m["packs"]:
            fail(rel, f"locale packs = {pm.group(1)}, measured {m['packs']}")
        mm = re.search(r"(\d+)\s*(?:modules|\u6a21\u5757)", text)
        if mm and mm.group(1) != m["modules"]:
            fail(rel, f"modules = {mm.group(1)}, measured {m['modules']}")
        lm = re.search(r"[≈~]\s*(\d+\.\d)k", text)
        if lm and lm.group(1) != m["loc"]:
            fail(rel, f"LOC = {lm.group(1)}k, measured {m['loc']}k")
        # car AB-1: the README states how many capability documents exist. It
        # had drifted to 60 while the tree held 72, because nothing measured
        # it — a number with no gate is a number that is wrong somewhere.
        dm = re.search(r"(\d+)\s*(?:capability documents|\u4efd\u80fd\u529b\u6587\u6863)", text)
        if not dm:
            fail(rel, "docs/features bullet states no capability-doc count")
        else:
            check(rel, "capability documents", dm.group(1), m["docs"])


def scan_site(g: dict[str, str], m: dict[str, str]) -> None:
    index = (REPO / "site/index.html").read_text(encoding="utf-8")
    # car SITE-10: the "Self-developed core · N modules · N/N tests" line is
    # gone from the hero (it lives in the fact strip, pinned below), so the
    # badge regex is gone with it -- but the words must not come back
    # unpinned: a returning badge with numbers in it has to be re-gated here.
    if "Self-developed core ·" in index:
        fail("site/index.html", "the retired core badge is back -- add it to this gate, "
                                "or the numbers in it ship unverified")
    # car SITE-18: the fold button is gone (car SITE-10 built it, this car threw
    # it out), and with it the label that used to state "18 capabilities". The
    # count is still a fact about the page -- it is counted here so no copy can
    # advertise a number the grid does not hold.
    cards = len(re.findall(r'data-i18n="caps\.c\d+T"', index))
    if cards != 18:
        fail("site/index.html", f"the capability grid holds {cards} cards, expected 18")
    facts = set(re.findall(r"<b>([^<]+)</b>", index))
    if g["core"] not in facts:
        fail("site/index.html", f"fact strip has no {g['core']} core fact (saw {sorted(facts)})")
    if g["web smoke"] not in facts:
        fail("site/index.html", f"fact strip has no {g['web smoke']} smoke fact")
    if m["packs"] not in facts:
        fail("site/index.html", f"fact strip has no {m['packs']} locale-key fact")
    if m["modules"] not in facts:
        fail("site/index.html", f"fact strip has no {m['modules']} module fact")
    if f"≈{m['loc']}k" not in facts:
        fail("site/index.html", f"fact strip has no ≈{m['loc']}k LOC fact")

    for lang in ("en", "zh"):
        data = json.loads((REPO / f"site/i18n/{lang}.json").read_text(encoding="utf-8"))
        rel = f"site/i18n/{lang}.json"
        # car SITE-10 retired `hero.badgeCore`: the hero now says two facts in
        # one quiet line, and the module and test counts live only in the fact
        # strip above, which the checks above already pin. A number that is
        # printed in two places is a number that will disagree with itself, so
        # the rule is "one home per number", not "one pin per home".
        if "hero.badgeCore" in data:
            fail(rel, "hero.badgeCore has no element on the page -- delete the key "
                      "rather than leaving a fact nothing renders")
        # The site's own prose states the capability-doc count ("... the
        # capability docs, 67 of them in the repository today"). deploy_site.sh
        # verifies it before a deploy; the LOCAL gate has to catch the same
        # drift before a push, not after (v0.5.151: it was stuck at 65 for a
        # whole release and only CI noticed).
        sub = data.get("caps.sub", "")
        for pat in (r"docs, (\d+) of them", r"\u80fd\u529b\u6587\u6863\uff0c(\d+) \u4efd"):
            hit = re.search(pat, sub)
            if hit:
                check(rel, "caps.sub capability docs", hit.group(1), m["docs"])
        arch = data.get("arch.kB", "")
        if m["modules"] not in arch:
            fail(rel, f"arch.kB = {arch!r} lacks {m['modules']} modules")
        # zh renders the LOC figure in its own numeral system (ten-thousands).
        loc_cn = f"{float(m['loc']) / 10:.1f} \u4e07"
        if f"{m['loc']}k" not in arch and loc_cn not in arch:
            fail(rel, f"arch.kB = {arch!r} lacks {m['loc']}k LOC ({loc_cn} in zh)")

    version = (REPO / "VERSION").read_text(encoding="utf-8").strip()
    for name in ("llms.txt", "llms-full.txt"):
        text = (REPO / "site" / name).read_text(encoding="utf-8")
        rel = f"site/{name}"
        ev = next((ln for ln in text.splitlines() if ln.startswith("- Evidence")), "")
        for want, label in ((g["core"], "core"), (g["web smoke"], "smoke"),
                            (m["packs"], "locale keys"), (m["modules"], "modules"),
                            (m["loc"], "LOC")):
            if want not in ev:
                fail(rel, f"Evidence line lacks {label} {want}")
        # The Evidence line also states the capability-doc count ("63
        # capability documents") and that copy had no guard: it sat SIX
        # documents behind the tree while every other surface agreed (car
        # X-2 found it). Same lesson as the site's `caps.sub` last car —
        # every human-readable number gets a local gate.
        got = re.search(r"(\d+)\s+capability\s+documents", ev)
        if not got:
            fail(rel, "Evidence line lost its capability-documents figure")
        else:
            check(rel, "Evidence capability docs", got.group(1), m["docs"])
        cr = re.search(r"- Current release: ([0-9]+\.[0-9]+\.[0-9]+)", text)
        if not cr:
            fail(rel, "missing Current release line")
        else:
            check(rel, "Current release", cr.group(1), version)

    # The download page must name the files the release actually ships. It
    # used to spell them `aidog-desktop-VERSION-mac-arm64.zip` — a placeholder
    # that reads as a real name and matches no asset on the releases page, so
    # the one person who needs it (the novice who was told "pick the row with
    # your machine") copies a filename that does not exist. Nothing compared
    # it with VERSION, which is why it could rot: this pin is that comparison.
    dl = (REPO / "site" / "download.html").read_text(encoding="utf-8")
    names = re.findall(r"<code>(aidog-desktop-([0-9.]+)-[a-z0-9-]+\.(?:zip|exe))</code>", dl)
    if len(names) != 3:
        fail("site/download.html", f"expected three window filenames, found {len(names)}")
    else:
        for full, num in names:
            check("site/download.html", f"window filename {full}", num, version)


def scan_deploy_pins(g: dict[str, str]) -> None:
    """deploy_site.sh asserts the live llms facts with its own grep pin.

    That pin is the one place the deploy gate reads a gate number directly,
    and it drifted once (a car moved core without moving it, so the deploy
    verification failed on the live site). Read it and hold it to the same
    truth as every other surface.
    """
    path = REPO / "deploy" / "deploy_site.sh"
    text = path.read_text(encoding="utf-8")
    pins = re.findall(r'grep -q "(\d{2,5}/\d{2,5})" "\$verify_dir/llms\.txt"', text)
    if not pins:
        fail("deploy/deploy_site.sh", "no llms core pin found (did the guard move?)")
    for pin in pins:
        if pin != g["core"]:
            fail("deploy/deploy_site.sh",
                 f"llms core pin {pin} != HANDOVER section 3 {g['core']}")


# ------------------------------------------------------ i18n fallbacks
# Every `data-i18n` node also carries a LITERAL fallback in the markup. That
# literal is what a browser shows before the pack is applied — and it is what
# the deploy probe and the CI arch probe read off the page. The
# v0.5.124 car learned this the hard way: one fallback still said 39.6k
# after the core grew to 39.7k, so both probes went red AFTER the tag.
# This guard is narrow on purpose — only the four number shapes that name
# a CURRENT gate figure, never a full-text equality (most fallbacks differ
# from the pack on purpose: older copy, placeholders, legal router/memory
# pairs such as 37/37 inside `caps.*`).
I18N_NODE = re.compile(
    r'<([a-zA-Z][\w-]*)\b[^>]*?\bdata-i18n="([^"]+)"[^>]*>([^<]{0,600})')

FALLBACK_SHAPES = (
    (r"(\d+\.\d+)k", "loc"),
    (r"(\d+)\s+(?:self-developed\s+)?modules", "modules"),
    (r"(\d+)\s+(?:\u4e2a\s*)?(?:self-developed\s+)?\u6a21\u5757", "modules"),
    (r"(\d+)\s+locale\s+keys", "packs"),
    (r"(\d+)\s*\u952e", "packs"),
    (r"(\d+)\s+capability\s+doc(?:ument)?s", "docs"),
    (r"(\d+)\s*\u4efd", "docs"),
)


def scan_i18n_fallbacks(m: dict[str, str]) -> None:
    for rel in ("web/static/index.html", "site/index.html"):
        path = REPO / rel
        text = path.read_text(encoding="utf-8")
        for node in I18N_NODE.finditer(text):
            inner = node.group(3)
            line_no = text.count("\n", 0, node.start()) + 1
            for shape, what in FALLBACK_SHAPES:
                for got in re.findall(shape, inner, re.I):
                    if got != m[what]:
                        fail(f"{rel}:{line_no}",
                             f"data-i18n fallback {node.group(2)} states {what} "
                             f"{got}, measured {m[what]}")


def scan_fact_strip_docs(m: dict[str, str]) -> None:
    """The fact strip's capability-docs figure has no other guard.

    deploy/deploy_site.sh compares the ARCH BAND and the packs, and
    docs_numbers compares the badge; the `docs.html` fact tile (`<b>N</b>`
    next to `capability docs`) was the one copy that stayed at 51 after the
    tree reached 52 — the page's own prose said 52, so the tile was simply
    stale. Pin it to the measured count.
    """
    index = (REPO / "site/index.html").read_text(encoding="utf-8")
    m2 = re.search(r"<b>(\d+)</b>\s*<span data-i18n=\"facts\.docs\">", index)
    if not m2:
        fail("site/index.html", "the capability-docs fact tile is gone")
        return
    check("site/index.html", "facts.docs tile", m2.group(1), m["docs"])
    # The page's own sentence ALSO carries the count ("...the capability docs,
    # 70 of them in the repository today..."). It is the no-JS fallback for
    # caps.sub, and it drifted one release behind in v0.5.154 — caught only by
    # the dev CI's deploy_site run, which is exactly the gate we do not want to
    # be the first to notice. Pin every "<N> of them" copy here as well.
    m3 = re.search(r"capability docs,\s*(\d+)\s+of them", index)
    if not m3:
        fail("site/index.html", "the caps.sub fallback sentence lost its doc count")
    else:
        check("site/index.html", "caps.sub capability docs", m3.group(1), m["docs"])


def scan_desktop_claims(g: dict[str, str]) -> None:
    """The desktop app's own gate number, on every surface that states it.

    Car SITE-3: the site still said "desktop suite 37/37" in the HTML fallback
    and "38/38" in the pack while the suite had reached 135 — and the fact
    strip said 135 when it was 140. Four copies, three different numbers, and
    no gate reading any of them, because `scan_site` only pins the numbers
    that existed when it was written. A number with no gate is a number that
    is wrong somewhere; the desktop one is now pinned like the rest.
    """
    want = g.get("desktop shell")
    if not want:
        fail("docs/handover/HANDOVER.md", "no 'desktop shell' row in section 3")
        return
    index = (REPO / "site/index.html").read_text(encoding="utf-8")
    tile = re.search(r"<b>(\d+/\d+)</b>\s*<span data-i18n=\"facts\.desktop\">", index)
    if not tile:
        fail("site/index.html", "the desktop-shell fact tile is gone")
    else:
        check("site/index.html", "facts.desktop tile", tile.group(1), want)
    # the capability card: the HTML fallback and both packs
    fallback = re.search(
        r'data-i18n="caps\.c7B"[^>]*>[^<]*?desktop suite (\d+/\d+)', index)
    if not fallback:
        fail("site/index.html", "caps.c7B fallback lost its 'desktop suite N/N' claim")
    else:
        check("site/index.html", "caps.c7B fallback desktop suite", fallback.group(1), want)
    for lang, pat in (("en", r"desktop suite (\d+/\d+)"), ("zh", r"\u684c\u9762\u5957\u4ef6 (\d+/\d+)")):
        data = json.loads((REPO / f"site/i18n/{lang}.json").read_text(encoding="utf-8"))
        hit = re.search(pat, data.get("caps.c7B", ""))
        if not hit:
            fail(f"site/i18n/{lang}.json", "caps.c7B lost its desktop-suite claim")
        else:
            check(f"site/i18n/{lang}.json", "caps.c7B desktop suite", hit.group(1), want)
    for name in ("llms.txt", "llms-full.txt"):
        text = (REPO / "site" / name).read_text(encoding="utf-8")
        ev = next((ln for ln in text.splitlines() if ln.startswith("- Evidence")), "")
        hit = re.search(r"desktop shell (\d+/\d+)", ev)
        if not hit:
            fail(f"site/{name}", "Evidence line lacks the desktop-shell figure")
        else:
            check(f"site/{name}", "Evidence desktop shell", hit.group(1), want)
        # the summary line's own copy of the same claim
        for got in re.findall(r"desktop suite (\d+/\d+)", text):
            check(f"site/{name}", "desktop suite", got, want)


def scan_site_faq() -> None:
    """The download page's FAQ is copy, so it needs a copy gate.

    Car SITE-4: five questions that stop people (unsigned publisher, blocked
    github.com, which file, "something is not configured", which version) were
    answered only in docs nobody finds. The failure mode of a FAQ is the quiet
    one: a question with no answer, or an answer in one language only, renders
    as a heading followed by nothing. So every `dl.faq*` key the page names
    must exist in BOTH site packs, and each question must carry an answer.
    """
    page = (REPO / "site/download.html").read_text(encoding="utf-8")
    keys = re.findall(r'data-i18n="(dl\.faq[^"]*)"', page)
    questions = [k for k in keys if k.endswith("q")]
    answers = [k for k in keys if k.endswith("a")]
    if len(questions) < 5:
        fail("site/download.html", f"the FAQ lost questions (found {len(questions)})")
    if len(questions) != len(answers):
        fail("site/download.html",
             f"{len(questions)} FAQ questions but {len(answers)} answers")
    for lang in ("en", "zh"):
        data = json.loads((REPO / f"site/i18n/{lang}.json").read_text(encoding="utf-8"))
        for key in keys:
            val = data.get(key, "")
            if not str(val).strip():
                fail(f"site/i18n/{lang}.json", f"FAQ key {key} is missing or empty")
        # an FAQ answer that quotes a credential-shaped value is a leak, and a
        # one whose length is a single word is not an answer.
        for key in answers:
            val = str(data.get(key, ""))
            if 0 < len(val) < 40:
                fail(f"site/i18n/{lang}.json", f"FAQ answer {key} is {len(val)} chars — too short to answer anything")
            if re.search(r"(?i)\b(bearer|sk-[a-z0-9]{8,}|ghp_[a-z0-9]{10,}|api[_-]?key\s*=)", val):
                fail(f"site/i18n/{lang}.json", f"FAQ answer {key} quotes something credential-shaped")


def scan_site_shot() -> None:
    """Car SITE-5: the site's console picture must be a capture, not a drawing.

    The `#console` block was a hand-drawn mock (honestly labelled). It now sits
    under a REAL capture taken by `deploy/capture_site_shots.py` from a
    throwaway run (empty secrets, temp settings), so the picture can only show
    the first-run state. The failure modes worth a gate:
      * the image file disappears while the page still points at it;
      * the capture grows past the weight budget (site_weight has the page
        total; this one keeps the single file small);
      * it stops being lazy (a below-the-fold image that blocks the first
        screen is a slow site for one picture);
      * the caption/alt exist in one language only.
    """
    page = (REPO / "site/index.html").read_text(encoding="utf-8")
    shots = re.findall(r'<img[^>]*src="(assets/shot-[^"]+)"[^>]*>', page)
    if not shots:
        fail("site/index.html", "the real console capture is gone from the page")
        return
    for src in shots:
        tag = re.search(rf'<img[^>]*src="{re.escape(src)}"[^>]*>', page).group(0)
        path = REPO / "site" / src
        if not path.is_file():
            fail("site/index.html", f"{src} is referenced but not on disk")
            continue
        kb = path.stat().st_size / 1024
        if kb > 60:
            fail(src, f"{kb:.1f} KB — a single picture past 60 KB costs the first screen")
        if 'loading="lazy"' not in tag:
            fail("site/index.html", f"{src} must stay lazy (it is below the fold)")
        if 'data-i18n-alt=' not in tag:
            fail("site/index.html", f"{src} has no translated alt text")
    keys = re.findall(r'data-i18n(?:-alt)?="(console\.(?:shot|window)[^"]*)"', page)
    for lang in ("en", "zh"):
        data = json.loads((REPO / f"site/i18n/{lang}.json").read_text(encoding="utf-8"))
        for key in keys:
            if not str(data.get(key, "")).strip():
                fail(f"site/i18n/{lang}.json", f"{key} is missing or empty")


def scan_site_anchors() -> None:
    """Car SITE-7: a link that lands nowhere is a beginner's dead end.

    The site is four hand-written pages and one nav, and car SITE-3 reordered
    the front page by renaming every section id. Nothing checked that the nav
    still points at something: a renamed `#desktop` would leave twelve links
    landing at the top of the page with no error anywhere. So every in-site
    link that names a page or a fragment must resolve -- the target page exists
    on disk, and the fragment is an id that page really carries. External
    (http/mailto/root-relative routes the server answers) are out of scope:
    this gate knows the files, not the server.
    """
    pages = {q.name: q.read_text(encoding="utf-8") for q in (REPO / "site").glob("*.html")}
    ids = {n: set(re.findall(r'\bid="([^"]+)"', s)) for n, s in pages.items()}
    broken = []
    for name, text in pages.items():
        for href in re.findall(r'href="([^"]+)"', text):
            if href.startswith(("http", "mailto:", "//", "/")):
                continue
            if not (href.startswith("#") or ".html" in href):
                continue
            page, _, frag = href.partition("#")
            target = page or name
            if page and page not in pages:
                broken.append(f"{name} -> {href} (no such page)")
            elif frag and frag not in ids[target]:
                broken.append(f"{name} -> {href} (no such id in {target})")
    for b in broken:
        fail("site anchors", b)


def scan_product_handoff(g: dict[str, str], m: dict[str, str]) -> None:
    """The one "current tree" row in the product handoff.

    It states modules / LOC / core tests inline and had drifted a whole
    release behind (3669 tests, 39.6k LOC while the tree measured 3691 /
    39.7k) because nothing read it. The `(current tree)` marker is the
    contract: those numbers describe THIS tree, so they are pinned; the
    `(… at the v0.5.113 release baseline)` half right next to it is history
    and is never touched.
    """
    rel = "docs/handover/PRODUCT_HANDOFF.md"
    text = (REPO / rel).read_text(encoding="utf-8")
    for got in re.findall(r"[≈~](\d+\.\d+)k LOC \(current tree", text):
        check(rel, "current-tree LOC", got, m["loc"])
    for got in re.findall(r"(\d{3,5}) tests \(current tree", text):
        check(rel, "current-tree core tests", got, g["core"].split("/")[0])
    for got in re.findall(r"(\d+) modules [≈~]", text):
        check(rel, "current-tree modules", got, m["modules"])



def scan_site_docs_all() -> None:
    """Every shipped document is reachable from the page that promises them.

    Car SITE-13: `site/docs.html` says "every feature ships with its own
    document in the repository" and linked 38 of the 87 in `docs/features/`.
    The other 49 were shipped and invisible -- reachable only by browsing
    GitHub, which is only reachable by someone who already knows.

    The list is generated (`deploy/gen_site_docs.py`) and this gate regenerates
    it in memory, so the ways it can lie are all failures:

      * a document in the tree and not in the list (invisible);
      * a list row with no file behind it (a dead link);
      * a row whose visible label is not that document's heading after the
        generator's own rule (a paraphrase nobody can check);
      * a row whose `title` attribute does not carry the raw heading (something
        hidden instead of sorted);
      * the block not being byte-for-byte what the generator writes (order,
        indentation, escaping, markers).

    The count is never typed: the honest number is the tree's.
    """
    sys.path.insert(0, str(REPO / "deploy"))
    import gen_site_docs as gen
    page = (REPO / "site" / "docs.html").read_text(encoding="utf-8")
    if gen.BEGIN not in page or gen.END not in page:
        fail("site/docs.html", "the generated document block is gone")
        return
    block = page[page.index(gen.BEGIN):page.index(gen.END, page.index(gen.BEGIN))]
    tree = {p.stem: gen.title_of(p) for p in sorted(gen.FEATURES.glob("*.md"))}
    row_re = re.compile(
        r'<a href="' + re.escape(gen.BASE) + r'([a-z0-9_]+)\.md" target="_blank" '
        r'rel="noopener" title="([^"]*)"><code>([a-z0-9_]+)</code>([^<]*)</a>')
    listed: dict[str, tuple[str, str, str]] = {}
    for stem, raw, code, label in row_re.findall(block):
        if stem in listed:
            fail("site/docs.html", f"document {stem!r} is listed twice")
        if stem != code:
            fail("site/docs.html", f"row {stem!r} shows the code {code!r}")
        listed[stem] = (html.unescape(raw), html.unescape(label), label)
    missing = sorted(set(tree) - set(listed))
    extra = sorted(set(listed) - set(tree))
    if missing:
        fail("site/docs.html",
             f"{len(missing)} shipped document(s) are not in the list: {missing[:5]}")
    if extra:
        fail("site/docs.html",
             f"{len(extra)} row(s) point at documents that do not exist: {extra[:5]}")
    for stem in sorted(set(tree) & set(listed)):
        raw, label, escaped = listed[stem]
        if raw != tree[stem]:
            fail("site/docs.html",
                 f"row {stem!r} keeps {raw[:40]!r} as its title attribute but the "
                 f"heading is {tree[stem][:40]!r}")
            continue
        if label != gen.short_title(tree[stem]):
            fail("site/docs.html",
                 f"row {stem!r} reads {label[:40]!r} but the generator's rule "
                 f"makes it {gen.short_title(tree[stem])[:40]!r}")
        if escaped != html.escape(gen.short_title(tree[stem])):
            fail("site/docs.html", f"row {stem!r} is not HTML-escaped as generated")
    # and the generator's own output must be what the page holds, byte for byte
    if gen.block(gen.entries()) not in page:
        fail("site/docs.html",
             "the generated block is not what deploy/gen_site_docs.py writes")
    # curated rows (the guided path) may word a document their own way, but may
    # never point at a file that does not exist
    for stem in re.findall(r'docs/features/([a-z0-9_]+)\.md"', page):
        if stem not in tree:
            fail("site/docs.html", f"a link points at docs/features/{stem}.md, "
                                   "which is not in the tree")


def main() -> int:
    g, m = truth()
    scan_standing_gates(g, m)
    scan_readme(g, m)
    scan_site(g, m)
    scan_deploy_pins(g)
    scan_i18n_fallbacks(m)
    scan_fact_strip_docs(m)
    scan_desktop_claims(g)
    scan_site_faq()
    scan_site_shot()
    scan_site_anchors()
    scan_site_docs_all()
    scan_product_handoff(g, m)
    if FAILURES:
        print(f"docs numbers: {len(FAILURES)} mismatch(es)")
        for item in FAILURES:
            print(f"  FAIL {item}")
        return 1
    print(f"docs numbers: all surfaces agree "
          f"(core {g['core']} · smoke {g['web smoke']} · packs {m['packs']} · "
          f"modules {m['modules']} · docs {m['docs']} · LOC {m['loc']}k)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
