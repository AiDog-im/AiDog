#!/usr/bin/env python3
"""Every site key is used, and every used key exists (car SITE-15, 0.5.181).

Two failures a translation pack invites, and neither is visible on the page:

  * **a dead key** -- a sentence nobody renders any more. It costs nothing at
    runtime and misleads the next person twice: they translate it, and they
    trust it as a description of the page.
  * **a missing key** -- the page asks for `caps.mor` instead of `caps.more`. The
    dictionary lookup returns nothing and the JS falls back to whatever English
    the author typed into the call site, so the page looks fine in English and
    stays English in Chinese.

Both are answered by walking the same two lists: what the packs hold, and what
the site asks for. The ways a key can be *asked for* are enumerated below
because the site uses six of them -- `data-i18n`, `data-i18n-alt`,
`data-i18n-href`, `tt(...)`, `dictVal(...)`, and a key chosen into a variable
and applied later. The last one cannot be found by reading a literal, so those
keys are named in `CHOSEN` with the reason, and the gate refuses a stale entry:
a name in `CHOSEN` that has stopped being unreferenced is a lie the registry
tells about itself.

    python3 tests/site_i18n_keys.py       (rc 0 = pass)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / "site"
LANGS = ("en", "zh")

# Key families built at runtime from data: a family prefix answers for every key
# under it, because the slug or category name comes from catalog.json.
FAMILIES = (
    "skills.card.",     # data-i18n = "skills.card." + entry.slug
    "skills.cat.",      # data-i18n = "skills.cat." + cat
    "skills.catd.",     # data-i18n = "skills.catd." + cat
    "dl.os",            # OS_KEY = {mac: "dl.osMac", win: "dl.osWin", ...}
)

# Keys picked into a variable and applied through it -- real, but unreadable as a
# literal. Each entry says where the choice is made.
CHOSEN = {
    "caps.less": "desktop/assets/main.js: key = folded ? 'caps.more' : 'caps.less'",
    "skills.badgeBundled": "site/skills.html: ? 'skills.badgeBundled' : 'skills.badgeCatalog'",
    "skills.badgeCatalog": "site/skills.html: ? 'skills.badgeBundled' : 'skills.badgeCatalog'",
}

REFERENCE_PATTERNS = (
    r'data-i18n="([^"]+)"',
    r'data-i18n-alt="([^"]+)"',
    r'data-i18n-href="([^"]+)"',
    r'setAttribute\(\s*"data-i18n",\s*"([^"]+)"\)',
    r'\btt\(\s*"([^"]+)"',
    r"\btt\(\s*'([^']+)'",
    r'\bdictVal\(\s*"([^"]+)"',
)


def sources() -> list[Path]:
    return sorted(list(SITE.glob("*.html")) + list(SITE.glob("assets/*.js")))


def references() -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for path in sources():
        text = path.read_text(encoding="utf-8")
        for pattern in REFERENCE_PATTERNS:
            for key in re.findall(pattern, text):
                found.setdefault(key, [])
                where = f"{path.relative_to(REPO)}"
                if where not in found[key]:
                    found[key].append(where)
    return found


def main() -> int:
    fails: list[str] = []
    packs = {}
    for lang in LANGS:
        path = SITE / "i18n" / f"{lang}.json"
        try:
            packs[lang] = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"FAIL site/i18n/{lang}.json is not JSON: {exc}")
            return 1

    en, zh = packs["en"], packs["zh"]
    for extra, missing in ((sorted(set(en) - set(zh)), "en only"),
                           (sorted(set(zh) - set(en)), "zh only")):
        if extra:
            fails.append(f"{len(extra)} key(s) are {missing}: {extra[:5]}")
    for lang in LANGS:
        for key, value in packs[lang].items():
            if not isinstance(value, str) or not value.strip():
                fails.append(f"site/i18n/{lang}.json {key!r} is empty")

    refs = references()
    for key, where in sorted(refs.items()):
        for lang in LANGS:
            if key not in packs[lang]:
                fails.append(f"{where[0]} asks for {key!r}, which is not in "
                             f"site/i18n/{lang}.json -- the page will silently "
                             "keep its English fallback")

    def covered(key: str) -> bool:
        return key in refs or key in CHOSEN or key.startswith(FAMILIES)

    dead = sorted(key for key in en if not covered(key))
    for key in dead:
        fails.append(f"site/i18n/*.json {key!r} = {en[key][:40]!r} is rendered by "
                     "nothing -- delete it or wire it")

    for key, reason in CHOSEN.items():
        if key not in en:
            fails.append(f"CHOSEN names {key!r} ({reason}) but no pack holds it")
        elif key in refs:
            fails.append(f"CHOSEN names {key!r} as unreadable-at-runtime, but "
                         f"{refs[key][0]} now references it literally -- drop "
                         "the registry entry")

    for key in sorted(k for k in en if k.startswith("skills.card.")):
        pass  # family keys are answered by the prefix rule; nothing to add

    if fails:
        for line in fails:
            print(f"FAIL {line}")
        print(f"\n{len(fails)} failure(s)")
        return 1
    print(f"OK — site packs agree ({len(en)} keys, en == zh): every key is used, "
          f"every reference resolves, {len(CHOSEN)} named as chosen at runtime")
    return 0


if __name__ == "__main__":
    sys.exit(main())
