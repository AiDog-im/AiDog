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
  - `site/index.html` badge + fact strip;
  - `site/i18n/{en,zh}.json` hero badge and architecture sentence;
  - `site/llms.txt` + `site/llms-full.txt` Evidence line and Current release.

Offline, stdlib only, no network, no service. Exit 0 = every surface agrees.
English output per repo i18n policy.
"""
from __future__ import annotations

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
    bm = re.search(r"Self-developed core · (\d+) modules · (\d+)/(\d+) tests", index)
    if not bm:
        fail("site/index.html", "missing core badge text")
    else:
        check("site/index.html", "badge modules", bm.group(1), m["modules"])
        check("site/index.html", "badge core", f"{bm.group(2)}/{bm.group(3)}", g["core"])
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
        badge = data.get("hero.badgeCore", "")
        if g["core"] not in badge:
            fail(rel, f"hero.badgeCore = {badge!r} lacks {g['core']}")
        if m["modules"] not in badge:
            fail(rel, f"hero.badgeCore = {badge!r} lacks {m['modules']} modules")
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


def main() -> int:
    g, m = truth()
    scan_standing_gates(g, m)
    scan_readme(g, m)
    scan_site(g, m)
    scan_deploy_pins(g)
    scan_i18n_fallbacks(m)
    scan_fact_strip_docs(m)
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
