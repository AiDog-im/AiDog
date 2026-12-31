#!/usr/bin/env python3
"""P5 integration UI regression against an isolated live console."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from playwright.sync_api import sync_playwright  # noqa: E402
import frontend_touch4 as F  # noqa: E402

PORT = 19975
TOKEN = "p5token123"
BASE = f"http://127.0.0.1:{PORT}"


def wait_health() -> None:
    for _ in range(50):
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=1) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.2)
    raise SystemExit("server did not start")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="p5ui_"))
    state = tmp / "state"
    state.mkdir()
    env = os.environ.copy()
    env.update({
        "AIDOG_SECRETS_FILE": str(tmp / "secrets.env"),
        "AIDOG_SETTINGS_FILE": str(tmp / "settings.json"),
        "AIDOG_MC_STATE": str(state),
        "AIDOG_WEB_PORT": str(PORT),
    })
    (tmp / "secrets.env").write_text("WEB_TOKEN=" + TOKEN + "\n", encoding="utf-8")
    (tmp / "settings.json").write_text("{}\n", encoding="utf-8")
    target = ROOT / "tmp" / "p5_workmerge_ui.txt"
    target.parent.mkdir(exist_ok=True)
    target.write_text("before\n", encoding="utf-8")
    log = (tmp / "server.log").open("wb")
    srv = subprocess.Popen([sys.executable, str(ROOT / "web" / "server.py")],
                           cwd=str(ROOT), env=env, stdout=log, stderr=log)
    fails: list[str] = []
    try:
        wait_health()
        req = urllib.request.Request(BASE + "/api/teamrooms",
            data=json.dumps({"action": "add_employee", "name": "Rev", "role": "reviewer"}).encode(),
            headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json",
                     "Origin": BASE})
        with urllib.request.urlopen(req, timeout=10) as r:
            emp_doc = json.loads(r.read().decode() or "{}")
        reviewer_id = str((emp_doc.get("employee") or {}).get("id") or "")
        work = tmp / "work.txt"
        work.write_text("hello ui\n", encoding="utf-8")
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=F.chromium_path(),
                                  args=["--disable-background-networking"])
            page = b.new_page()
            errs: list[str] = []
            page.on("pageerror", lambda e: errs.append(str(e)))
            page.add_init_script(
                "try{localStorage.setItem('aidog_token',%s);"
                "localStorage.setItem('aidog_simple_mode_v2','0');"
                "localStorage.setItem('aidog_settings_tier','advanced');}catch(e){}"
                % json.dumps(TOKEN))
            page.goto(BASE + "/?skipboot=1&lang=en&view=settings")
            page.wait_for_timeout(2800)
            page.evaluate("() => { const a=document.getElementById('alertLayer'); if(a) a.hidden=true; }")
            cards = page.evaluate("""() => ['workbenchCard','knowledgeCard','taskJournalCard',
              'modelUxCard','accessBoundaryCard','extensionsCard','mediaChannelsCard',
              'errorUpdatesCard','workmergeCard'].map(id => !!document.getElementById(id))""")
            if not all(cards):
                fails.append("cards missing: " + str(cards))

            def ok(label, cond, detail=""):
                print(("PASS " if cond else "FAIL ") + label + ("" if cond else " " + detail))
                if not cond:
                    fails.append(label)

            # workbench preview/edit/undo
            page.evaluate("""(p) => { document.getElementById('wbkPath').value=p;
              document.getElementById('wbkPreview').click(); }""", str(work))
            page.wait_for_timeout(500)
            box = page.evaluate("() => document.getElementById('wbkPreviewBox').textContent")
            ok("workbench preview", "hello ui" in box, box[:80])
            page.evaluate("""() => { document.getElementById('wbkText').value='edited\\n';
              document.getElementById('wbkSave').click(); }""")
            page.wait_for_timeout(450)
            ok("workbench edit", work.read_text() == "edited\n", work.read_text()[:40])
            page.evaluate("() => document.getElementById('wbkUndo').click()")
            page.wait_for_timeout(500)
            ok("workbench undo", work.read_text() == "hello ui\n", work.read_text()[:40])

            # knowledge save + search
            page.evaluate("""() => { document.getElementById('knTitle').value='P5 Note';
              document.getElementById('knBody').value='hello wiki';
              document.getElementById('knSave').click(); }""")
            page.wait_for_timeout(500)
            page.evaluate("""() => { document.getElementById('knQuery').value='P5 Note';
              document.getElementById('knSearch').click(); }""")
            page.wait_for_timeout(500)
            kn = page.evaluate("() => document.getElementById('knResults').textContent")
            ok("knowledge save/search", "P5 Note" in kn, kn[:80])

            # journal create
            page.evaluate("""() => { document.getElementById('tjTitle').value='P5 Task';
              document.getElementById('tjAdd').click(); }""")
            page.wait_for_timeout(500)
            tj = page.evaluate("() => document.getElementById('tjList').textContent")
            ok("journal task create", "P5 Task" in tj, tj[:80])

            # modelux thinking
            page.evaluate("""() => { const s=document.getElementById('mxThinking');
              s.value='high'; s.dispatchEvent(new Event('change')); }""")
            page.wait_for_timeout(500)
            mx = page.evaluate("() => document.getElementById('mxInfo').textContent")
            ok("model thinking high", "high" in mx, mx[:120])

            # access read
            page.evaluate("() => document.getElementById('acRefresh').click()")
            page.wait_for_timeout(500)
            ac = page.evaluate("() => document.getElementById('acInfo').textContent")
            ok("access read", "auth_mode" in ac, ac[:80])

            # extensions read
            page.evaluate("() => document.getElementById('exRefresh').click()")
            page.wait_for_timeout(450)
            ex = page.evaluate("() => document.getElementById('exInfo').textContent")
            ok("extensions read", "MCP" in ex or "No MCP" in ex, ex[:80])

            # media read
            page.evaluate("() => document.getElementById('mcRefresh').click()")
            page.wait_for_timeout(450)
            mc = page.evaluate("() => document.getElementById('mcInfo').textContent")
            ok("media read", "limits" in mc, mc[:80])

            # error classify
            page.evaluate("""() => { document.getElementById('euMessage').value='401';
              document.getElementById('euClassify').click(); }""")
            page.wait_for_timeout(500)
            eu = page.evaluate("() => document.getElementById('euOut').textContent")
            ok("error classify", "auth" in eu or "401" in eu, eu[:80])

            # workmerge propose / approve / merge / undo
            page.evaluate("""(p) => { document.getElementById('wmEmp').value='emp1';
              document.getElementById('wmTarget').value=p;
              document.getElementById('wmText').value='after\\n';
              document.getElementById('wmPropose').click(); }""", "tmp/p5_workmerge_ui.txt")
            page.wait_for_timeout(550)
            wm = page.evaluate("() => document.getElementById('wmList').textContent")
            ok("workmerge propose listed", "p5_workmerge_ui" in wm, wm[:80])
            page.evaluate("""(rid) => { document.getElementById('wmReviewer').value=rid; }""", reviewer_id)
            # click approve then merge on first row
            page.evaluate("""() => { const b=document.querySelector('#wmList [data-wm-act="review"]'); if(b) b.click(); }""")
            page.wait_for_timeout(450)
            page.evaluate("""() => { const b=document.querySelector('#wmList [data-wm-act="merge"]'); if(b) b.click(); }""")
            page.wait_for_timeout(500)
            ok("workmerge merge writes file", target.read_text() == "after\n", target.read_text()[:40])
            page.evaluate("""() => { const b=document.querySelector('#wmList [data-wm-act="undo"]'); if(b) b.click(); }""")
            page.wait_for_timeout(500)
            ok("workmerge undo restores file", target.read_text() == "before\n", target.read_text()[:40])
            ok("zero page errors", not errs, str(errs[:2]))
            b.close()
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
        log.close()
        try:
            target.unlink()
        except OSError:
            pass
        shutil.rmtree(tmp, ignore_errors=True)
    print("P5 UI REGRESSION:", "OK" if not fails else "FAIL " + ", ".join(fails))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
