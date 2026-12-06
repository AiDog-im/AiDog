#!/usr/bin/env python3
"""Offline regression legs for the proxy default (mass-market car J).

Defect locked here: `deploy/boot_services.sh` used to default the service
egress to `http://127.0.0.1:12334` (a local-proxy default this product used to bake in), so a fresh
user without that proxy had every outbound request sent to a dead endpoint.
The fix ships DIRECT BY DEFAULT: only an explicit value (env
`HTTPS_PROXY`/`https_proxy`, or a non-empty first line of
`deploy/proxy.local`) switches a service into proxy mode.

What is asserted, against the SHIPPED text (not a copy of the logic):

  1. `bash -n` parses boot_services.sh / watchdog.sh / profile_ctl.sh;
  2. no `deploy/*.sh` still bakes a proxy URL into its default expansion;
  3. the marked PROXY RESOLVE block of boot_services.sh, evaluated verbatim
     in a bash subshell, resolves DIRECT when nothing is configured;
  4. an env proxy still wins when there is no proxy.local;
  5. an empty deploy/proxy.local forces DIRECT over an env proxy;
  6. a non-empty deploy/proxy.local pins the URL over the env chain.

No network, no tmux, no service, no file outside a temp dir. Stdlib only.
Run: python3 tests/proxy_default_offline.py
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PASS: list[str] = []
FAIL: list[str] = []
BEGIN = "# --- PROXY RESOLVE BEGIN"
END = "# --- PROXY RESOLVE END ---"


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))


def resolve_block() -> str:
    """The shipped PROXY RESOLVE block, verbatim, between the two markers."""
    text = (REPO / "deploy" / "boot_services.sh").read_text(encoding="utf-8")
    lines = text.splitlines()
    starts = [i for i, l in enumerate(lines) if l.startswith(BEGIN)]
    ends = [i for i, l in enumerate(lines) if l.startswith(END)]
    if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
        raise SystemExit(f"proxy block markers not unique ({len(starts)}/{len(ends)})")
    return "\n".join(lines[starts[0]:ends[0] + 1])


def run_block(block: str, repo: Path, env_proxy: str | None) -> dict[str, str]:
    """Evaluate the block in a clean bash subshell and read back its variables."""
    script = [
        "set -u",
        "shq() { python3 -c 'import shlex,sys; print(shlex.quote(sys.argv[1]), end=\"\")' \"$1\"; }",
        f"REPO={sh_quote(str(repo))}",
        block,
        'printf "URL=%s\\n" "$PROXY_URL"',
        'printf "DIRECT=%s\\n" "$PROXY_DIRECT"',
        'printf "ENV=%s\\n" "$PROXY_ENV"',
        'printf "NOPROXY=%s\\n" "$NO_PROXY_VAL"',
    ]
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp")}
    if env_proxy is not None:
        env["HTTPS_PROXY"] = env_proxy
    proc = subprocess.run(["bash", "-c", "\n".join(script)], capture_output=True,
                          text=True, env=env, timeout=30)
    if proc.returncode != 0:
        raise SystemExit(f"subshell failed: {proc.stderr.strip()[:300]}")
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if "=" in line:
            k, _, v = line.partition("=")
            out[k] = v
    return out


def sh_quote(value: str) -> str:
    import shlex
    return shlex.quote(value)


def write_proxy_local(repo: Path, content: str | None) -> None:
    deploy = repo / "deploy"
    deploy.mkdir(parents=True, exist_ok=True)
    pf = deploy / "proxy.local"
    if content is None:
        pf.unlink(missing_ok=True)
    else:
        pf.write_text(content, encoding="utf-8")


def main() -> int:
    # ---- 1. syntax of every script this fix touched ----
    for name in ("boot_services.sh", "watchdog.sh", "profile_ctl.sh"):
        proc = subprocess.run(["bash", "-n", str(REPO / "deploy" / name)],
                              capture_output=True, text=True, timeout=30)
        check(f"bash -n deploy/{name}", proc.returncode == 0,
              proc.stderr.strip()[:200])

    # ---- 2. no baked proxy default survives anywhere in deploy/*.sh ----
    baked: list[str] = []
    for path in sorted((REPO / "deploy").glob("*.sh")):
        for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            # an EXPLANATORY mention in a comment is fine; an expansion default
            # (`proxy:-http://...`) is the defect itself.
            if re.search(r":-https?://", line) and not line.lstrip().startswith("#"):
                baked.append(f"{path.name}:{i}")
    check("no deploy/*.sh bakes a proxy URL into a default expansion",
          not baked, ",".join(baked))

    block = resolve_block()
    check("boot_services.sh carries one marked PROXY RESOLVE block",
          block.count("PROXY_URL=") >= 1, "")

    with tempfile.TemporaryDirectory(prefix="aidog_proxy_") as td:
        root = Path(td)

        # ---- 3. nothing configured -> DIRECT MODE (the car J fix) ----
        repo = root / "fresh"
        write_proxy_local(repo, None)
        got = run_block(block, repo, env_proxy=None)
        check("no env, no proxy.local -> DIRECT (env -u prefix)",
              got.get("DIRECT") == "1" and got.get("URL") == ""
              and "-u HTTP_PROXY" in got.get("ENV", ""),
              str(got))
        check("direct mode never mentions the old machine port",
              "12334" not in got.get("ENV", "") and "12334" not in got.get("URL", ""),
              str(got))
        check("NO_PROXY default kept for the proxy mode",
              got.get("NOPROXY") == "localhost,127.0.0.1,::1", str(got))

        # ---- 4. an explicit env proxy still switches to proxy mode ----
        got = run_block(block, repo, env_proxy="http://10.0.0.1:8080")
        check("env HTTPS_PROXY -> proxy mode (no -u prefix)",
              got.get("DIRECT") == "" and "-u HTTP_PROXY" not in got.get("ENV", "")
              and "HTTP_PROXY=http://10.0.0.1:8080" in got.get("ENV", ""),
              str(got))

        # ---- 5. empty proxy.local forces DIRECT over an env proxy ----
        write_proxy_local(repo, "\n")
        got = run_block(block, repo, env_proxy="http://10.0.0.1:8080")
        check("empty deploy/proxy.local -> DIRECT even with an env proxy",
              got.get("DIRECT") == "1" and got.get("URL") == ""
              and "-u HTTP_PROXY" in got.get("ENV", ""),
              str(got))

        # ---- 6. a pinned proxy.local wins over the env chain ----
        write_proxy_local(repo, "  http://127.0.0.1:9999 \n")
        got = run_block(block, repo, env_proxy="http://10.0.0.1:8080")
        check("non-empty deploy/proxy.local pins the URL over the env chain",
              got.get("DIRECT") == "" and got.get("URL") == "http://127.0.0.1:9999"
              and "HTTP_PROXY=http://127.0.0.1:9999" in got.get("ENV", ""),
              str(got))

        # ---- 6b. pinned file with no env at all is still proxy mode ----
        got = run_block(block, repo, env_proxy=None)
        check("pinned proxy.local alone still enables the proxy",
              got.get("DIRECT") == "" and got.get("URL") == "http://127.0.0.1:9999",
              str(got))

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
