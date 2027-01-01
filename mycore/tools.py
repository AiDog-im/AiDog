"""mycore.tools — tool registry + the 11 core tools (design §14.3 + Phase B2
+ car 2: delegate / execute_code) plus the always-registered faces added since
(generate_image, community_post, exchange_markets, backup_run).

Registry exposes OpenAI JSON-schema `tools` for the model boundary and a
dispatcher for the loop. Handler contract (README): return `str`; exceptions
become honest `ERROR:` strings — a failing tool never crashes the loop.
Path tools enforce allowed roots (README contract 4). stdlib only.

The 9th tool (`cron`, v0.5.20) is the natural-language entry: the model
translates plain speech into a scheduler spec string (mycore.scheduler owns
one shared grammar, so /cron and the tool can never drift). Its handler
captures `state_dir` at build_registry() time and resolves the default path
lazily at call time (env AIDOG_MC_STATE read when the tool actually runs).

Per-tool kill switch (v0.5.32): `build_registry(..., disabled=...)` drops the
named tools from the registry (absent from schema, dispatch falls through to
the normal unknown-tool error) and `resolve_disabled_tools()` resolves the
effective set from env MYCORE_TOOLS_OFF over settings `mycore.tools_off`.
English comments per repo i18n policy.
"""
from __future__ import annotations

import base64
import fnmatch
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Callable

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (car F: per-profile settings)
from . import bridge as _bridge  # noqa: E402  (car 6: user-owned bridge)
from . import envslots as _envslots  # noqa: E402  (car H: proxy auth slot reader)
from . import menuusage as _menuusage  # noqa: E402  (car N-B: the usage counter)
from . import tokenecon as _tokenecon  # noqa: E402  (car A-5: tool roster)

DEFAULT_ALLOWED_ROOTS = (str(REPO), tempfile.gettempdir())
MAX_RESULT_CHARS = 24000          # ABSOLUTE ceiling — never exceeded, ever
COMPRESS_THRESHOLD = 6000         # results above this compress first (car 4a-M3)
BASH_TIMEOUT = 120

# Car 5-D7 item 1 (design §4.2 "tool-result budgets by field"): the old single
# 24000-char cap was a worst-case ceiling, not a budget. Every tool now has its
# OWN cap, all well below the ceiling, and a repeated byte-identical result is
# replaced by a short pointer instead of being re-sent.
#   * DEFAULT_RESULT_CAP applies to any tool not listed below (incl. MCP tools,
#     whose own 300-500 char truncation already keeps them under it).
#   * RESULT_CAPS is per tool = "per field": a file read is information-dense,
#     a grep dump is not, so each gets the budget its content warrants.
#   * RESULT_CAP_ENV (unset = the per-tool caps; 0 = LEGACY single 24000 cap;
#     N in 1..24000 = override every cap with N) is the rollback switch — one
#     env var restores the exact pre-car-5 behaviour without a redeploy.
DEFAULT_RESULT_CAP = 6000
RESULT_CAP_ENV = "MYCORE_TOOL_CAP"
RESULT_CAPS: dict[str, int] = {
    # information-dense reads keep the largest slice
    "read_file": 12000, "http_fetch": 8000, "run_bash": 8000,
    "execute_code": 8000, "delegate": 8000,
    # search/structured output: bounded, the model can narrow and re-query
    "grep": 6000, "glob": 4000, "browser_snapshot": 6000,
    "skill_route": 6000, "cron": 3000,
    # short confirmations / small payloads
    "write_file": 4000, "edit_file": 4000, "send_file": 4000,
    "generate_image": 4000, "connector_search": 4000,
    "community_post": 4000, "exchange_markets": 4000,
    "exchange_portfolio": 4000, "exchange_orders": 4000,
    "exchange_prepare_order": 4000, "exchange_execute_order": 4000,
    "exchange_plans": 4000, "chain_read": 4000,
    # W3 x402 dry run: a structured quote (few accepts, compact lines)
    "x402_quote": 4000,
    # Car V-1: the action ladder answers one step + a four-row ladder
    "ladder": 4000,
    # Car V-7a: a screenful of controls, one line each (already bounded by
    # MAX_ELEMENTS, so the cap only trims a very long tail)
    "eyes": 4000,
    # Desktop takeover: short status/start/control confirmations
    "computer_takeover": 4000,
    # Car V-3: one routing decision + its shape, or one recorded turn
    "route": 4000,
    "browser_open": 4000, "browser_click": 4000, "browser_type": 4000,
    "browser_screenshot": 4000, "browser_close": 4000,
    # car C: the settings tool answers short lists/confirmations (the plan
    # store is bounded); a full `get` rides the default cap + compression
    "settings": 6000,
    # G5: the research report is one dense Markdown document (self-bounded
    # to 9500 chars in mycore/research.py; this cap is the backstop)
    "deep_research": 10000,
    # P0 desk toolkit: short confirmations + measured file facts
    "make_document": 4000, "make_report": 4000, "make_video": 4000,
    "make_chart": 3000, "print_doc": 3000, "verify_result": 5000,
    "desk_capabilities": 3000, "browser_download": 4000}
# Same-session dedupe: a result at least this long must be byte-identical to be
# suppressed (content-addressed, so an edited file / a changed quote never
# collides). The store keeps only (seq, chars, tool) per hash — bounded memory.
DEDUPE_MIN_CHARS = 500
DEDUPE_MAX_ENTRIES = 64

# Per-tool kill switch (docs/features/tool_toggles.md): every tool name
# build_registry CAN register across all modes — the 11 core tools plus the
# conditional registrants (browser_* probe-gated, generate_image always,
# connector_search slot-gated). MCP tool names are config-defined and dynamic,
# so they are deliberately NOT part of this catalog (the console validator
# refuses them; capability-honest registration still governs their presence).
KNOWN_TOOL_NAMES: frozenset[str] = frozenset({
    # the 11 pre-car-8 tools (design §14.3 + Phase B2 cron + car 2 delegation)
    "read_file", "write_file", "edit_file", "run_bash", "grep", "glob",
    "http_fetch", "skill_route", "cron", "delegate", "execute_code",
    # car 8 (CKX-P2): the deterministic agent backup. Always registered —
    # configuration resolves at CALL time, so an absent Node runtime or an
    # empty passphrase slot surfaces as an honest ERROR line (owner contract:
    # no registration gate), never as a silently missing capability.
    "backup_run",
    # car 4b: browser automation (registered only when a browser binary is
    # discoverable — the toggle names them anyway so config stays declarative)
    "browser_open", "browser_snapshot", "browser_click", "browser_type",
    "browser_screenshot", "browser_close",
    # car 4c: media face (always / slot-gated registrants)
    "generate_image", "connector_search",
    # in-app community car (0.5.54): GitHub Discussions writes — always
    # registered, write side answers an honest ERROR without the slot
    "community_post",
    # W1 Web3 read-only exchange car (markets always / portfolio+orders
    # slot-gated on at least one CEX credential slot) + W2 order car
    # (prepare/execute/plans ride the SAME slot gate as the account reads)
    "exchange_markets", "exchange_portfolio", "exchange_orders",
    "exchange_prepare_order", "exchange_execute_order", "exchange_plans",
    # W3 x402 read-only dry run (owner decree: dry run first): parses an
    # HTTP 402 payment challenge from an owner-allow-listed endpoint and
    # records what WOULD be paid — always registered, gate at call time
    # (x402.enabled ships OFF + endpoint allow-list); no signing/send path
    # exists in mycore/x402.py, asserted by the core suite
    "x402_quote",
    # Web3/finance skills Phase 1 (design doc §3, D1=B): READ-ONLY JSON-RPC
    # on the public CHAINS endpoints — keyless, reads only; the method
    # whitelist admits no send/sign method and the core suite pins that
    # absence against mycore/exchanges.py
    "chain_read",
    # Car V-1 (action ladder): plan a task onto the most predictable step and
    # record what happened. Always registered — the settings kill switch and
    # the missing executors resolve at CALL time as honest refusals, never as
    # a silently absent capability.
    "ladder",
    # Car V-7a (the eyes): read the focused window's accessibility tree. Always
    # registered; the settings switch (`eyes.enabled`, ships OFF) resolves at
    # CALL time as an honest refusal. This build has NO HANDS — there is no
    # click, keystroke or screenshot anywhere in mycore/eyes.py, and the core
    # suite pins that absence against the source.
    "eyes",
    # SSOT E-SKY-1/4: desktop takeover control (start/status/pause/resume/
    # cancel/steer). Owner authorization lives in settings computer_use.enabled
    # + input_enabled (both ship OFF); the handler refuses honestly when off.
    "computer_takeover",
    # Car V-3 (routing slots): which of the three model slots should answer a
    # question, and the per-shape ledger behind that answer. Always
    # registered; the settings block and the missing cheap model resolve at
    # CALL time.
    "route",
    # Car HOME-2 (the house): read the owner's Home Assistant state list.
    # Always registered; the settings switch (`home.enabled`, ships OFF) and a
    # missing HA_TOKEN resolve at CALL time as honest refusals. This build has
    # NO write verb — mycore/home.py holds one GET and the core suite pins
    # that absence against the module's syntax tree.
    "home",
    # Car HOME-3 (the house, the other half): ASK to switch one light, switch
    # or fan on/off/toggle. Always registered; the settings switch, a missing
    # HA_TOKEN, the closed whitelist, an expired window and the owner's
    # refusal all resolve at CALL time as honest sentences. There is no approve
    # verb anywhere on this tool: the owner's button lives in the console
    # (POST /api/home/plans/<id>, Bearer), so the model can propose and never
    # press. mycore/homeact.py is the only module that sends a service call.
    "home_action",
    # car C (agent foundation): propose console settings on the owner's
    # behalf — writes stay impossible from the tool (owner-approved plans)
    "settings",
    # G5/P4 car: bounded multi-round research behind the SAME search switch.
    # Always registered; the gate (`mycore.search.enabled`, ships OFF)
    # resolves at CALL time and answers an honest ERROR line — backup_run's
    # "no registration gate" contract, so the tools_off catalog stays
    # declarative and an off switch is never a silently absent capability.
    "deep_research",
    # file transfer car (0.5.90): stage a file for delivery on the current
    # chat turn. Registered ONLY where a delivery surface exists
    # (build_registry deliver_files=True — the service): capability-honest
    # registration, browser_* style, so a console/CLI model never queues a
    # file nobody will send.
    "send_file",
    # P0 desk toolkit (report/PDF/XLSX/chart, video, print request, verifier,
    # browser download). Always registered; each resolves at CALL time and
    # answers honest capability/refusal lines. print_doc has no approve verb
    # (the owner approves in the console); browser_upload is NOT a tool.
    "make_document", "make_report", "make_chart", "make_video",
    "print_doc", "verify_result", "desk_capabilities", "browser_download"})

# settings key mycore.tools_off + env MYCORE_TOOLS_OFF (owner-approved design)
TOOLS_OFF_ENV = "MYCORE_TOOLS_OFF"
TOOLS_OFF_MAX = 32


class ToolError(Exception):
    """Raised by handlers for expected failures; rendered as `ERROR: ...`."""


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict            # JSON schema (type/object/properties/required)
    handler: Callable[..., str]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}
        self.fleet_scope: tuple[tuple[str, ...], str] | None = None
        # Turn binding (car 2-D6): loop.run_turn records the chat callable +
        # budget of the ACTIVE turn so meta-tools (delegate) can reach the
        # model connection without holding credentials themselves. Written at
        # turn entry (service turns run sequentially), read during dispatch.
        self._turn_chat: Callable[..., dict] | None = None
        self._turn_budget: int | None = None
        self._turn_should_stop: Callable[[], bool] | None = None
        self._turn_deadline_remaining: Callable[[], float | None] | None = None
        # Progress sink (car 4a-M3): web binds an SSE emitter per turn;
        # MCP tool handlers read it during their own call window only.
        self._progress_sink: Callable[[dict], None] | None = None
        # Car A-5 (token economy): two-stage schemas. `_active is None` =
        # every tool is advertised (the pre-car behavior, byte for byte).
        # `set_lazy()` narrows it for ONE turn; `enable()` widens it back as
        # the model asks for tools. Only `schema()` is affected — dispatch
        # always works, so a lazy turn can never dead-end on a guess.
        self._lazy = False
        self._active: set[str] | None = None
        # Car 5-D7 dedupe window: one entry per byte-identical result seen by
        # THIS registry (a registry is one session window for the service and
        # one turn for the console, which rebuilds it per request — honest and
        # never cross-session, so two users can never see each other's pointer).
        self._seen: OrderedDict[str, tuple[int, int, str]] = OrderedDict()
        self._seen_seq = 1

    def register(self, name: str, description: str, parameters: dict,
                 handler: Callable[..., str]) -> None:
        if name in self._tools:
            raise ValueError(f"duplicate tool name: {name}")
        self._tools[name] = Tool(name, description, parameters, handler)

    def select(self, names: list[str]) -> "ToolRegistry":
        """A NEW registry holding only `names` (shared Tool objects, same
        roots/state closures) — the car 2-D6 sub-agent isolation primitive.
        Unknown names are skipped here; callers validate honestly first."""
        out = ToolRegistry()
        out.fleet_scope = self.fleet_scope
        for n in names:
            if n in self._tools:
                out._tools[n] = self._tools[n]
        return out

    # ------------------------------------------- lazy schemas (car A-5) ---
    def set_lazy(self, enabled: bool, core=()) -> None:
        """Advertise only `core` from now on (car A-5). Idempotent; a
        disabled call restores the full schema exactly."""
        if not enabled:
            self.clear_lazy()
            return
        self._lazy = True
        self._active = {n for n in core if n in self._tools}

    def clear_lazy(self) -> None:
        """Back to the full schema (turn teardown; never raises)."""
        self._lazy = False
        self._active = None

    def lazy_armed(self) -> bool:
        return bool(self._lazy and self._active is not None)

    def active_names(self) -> list[str]:
        """Names currently advertised (all of them unless lazy is armed)."""
        if self._active is None:
            return self.names()
        return sorted(self._active)

    def enable(self, names) -> list[str]:
        """Widen a lazy schema set; returns the NEWLY advertised names.
        Outside lazy mode nothing changes and [] is returned, so a caller can
        never mistake a no-op for an expansion."""
        if self._active is None:
            return []
        added: list[str] = []
        for n in (names if isinstance(names, (list, tuple, set)) else [names]):
            if isinstance(n, str) and n in self._tools and n not in self._active:
                self._active.add(n)
                added.append(n)
        return sorted(added)

    def pin_fleet_shell(self, spec: str) -> None:
        """Use the reviewed backend, rather than hot-switching mid-fleet."""
        if "run_bash" in self._tools:
            tool = self._tools.pop("run_bash")
            self.register(tool.name, tool.description, tool.parameters,
                          lambda command, timeout=BASH_TIMEOUT: _run_bash(
                              command, timeout, shell_spec=spec))

    def bind_turn(self, chat: Callable[..., dict] | None,
                  budget: int | None = None,
                  should_stop: Callable[[], bool] | None = None,
                  deadline_remaining: Callable[[], float | None] | None = None,
                  usage_snapshot: Callable[[], dict] | None = None) -> None:
        """Called by loop.run_turn at turn entry (see class comment)."""
        self._turn_chat = chat
        self._turn_budget = budget
        self._turn_should_stop = should_stop
        self._turn_deadline_remaining = deadline_remaining
        self._turn_usage_snapshot = usage_snapshot

    def turn_binding(self) -> tuple[Callable[..., dict] | None, int | None]:
        """(chat, budget) of the active turn — None/None outside run_turn."""
        return self._turn_chat, self._turn_budget

    def turn_usage(self) -> dict:
        """Usage accumulated by the parent model calls up to this dispatch."""
        fn = getattr(self, "_turn_usage_snapshot", None)
        try:
            return fn() if callable(fn) else {"usage_complete": False}
        except Exception:  # noqa: BLE001 — accounting failure stays unknown
            return {"usage_complete": False}

    def turn_control(self) -> tuple[Callable[[], bool] | None,
                                    Callable[[], float | None] | None]:
        """The active turn's cooperative STOP and remaining deadline."""
        return self._turn_should_stop, self._turn_deadline_remaining

    def bind_progress(self, fn: Callable[[dict], None] | None) -> None:
        """Bind the progress sink for MCP tool calls (car 4a-M3, mirrors
        bind_turn). fn(payload) receives {server, tool, message, progress}
        dicts; None unbinds. TG never binds one (single-send model, see
        docs/features/mcp.md)."""
        self._progress_sink = fn

    def progress_sink(self) -> Callable[[dict], None] | None:
        """Currently bound progress sink (None = not bound)."""
        return self._progress_sink

    def names(self) -> list[str]:
        return sorted(self._tools)

    def schema(self) -> list[dict]:
        """OpenAI `tools` payload for the model boundary.

        Car A-5: when the turn armed lazy schemas, only the active subset is
        advertised (the loop recomputes this list every iteration, so a
        `tool_search` expands what the NEXT call sees)."""
        names = self.active_names()
        return [{"type": "function",
                 "function": {"name": t.name, "description": t.description,
                              "parameters": t.parameters}}
                for t in (self._tools[n] for n in names)]

    def dispatch(self, name: str, arguments: dict) -> str:
        """Run one tool call. Never raises: failures return honest `ERROR:` text."""
        tool = self._tools.get(name)
        if tool is None:
            return f"ERROR: unknown tool '{name}'"
        if self._active is not None and name not in self._active:
            # Car A-5: the model called a KNOWN tool this turn did not
            # advertise (it read the name off the capability digest). Advertise
            # it from here on AND run it: a hidden schema is a token decision,
            # never a gate.
            self._active.add(name)
        return self._dispatch_registered(tool, name, arguments)

    def _dispatch_registered(self, tool: "Tool", name: str,
                             arguments: dict) -> str:
        if not isinstance(arguments, dict):
            return f"ERROR: arguments for '{name}' must be a JSON object"
        try:
            result = tool.handler(**arguments)
        except TypeError as e:
            # Wrong/missing arguments — surface the signature mismatch, nothing else.
            return f"ERROR: bad arguments for '{name}': {e}"
        except ToolError as e:
            return f"ERROR: {e}"
        except Exception as e:  # noqa: BLE001 — last-resort containment
            return f"ERROR: {type(e).__name__} in '{name}'"
        if not isinstance(result, str):
            result = str(result)
        dup = self._duplicate_of(name, result)
        if dup is not None:
            return dup
        return finalize_result(result, result_cap(name))

    def _duplicate_of(self, name: str, result: str) -> str | None:
        """Car 5-D7: pointer text when `result` is byte-identical to an earlier
        result of this registry, else None. Errors are never deduped (an ERROR
        string is the live verdict, not a payload), and results below
        DEDUPE_MIN_CHARS are never worth a pointer."""
        if len(result) < DEDUPE_MIN_CHARS or result.startswith("ERROR:"):
            return None
        key = hashlib.sha1(result.encode("utf-8", "replace")).hexdigest()
        hit = self._seen.get(key)
        if hit is not None:
            seq, chars, who = hit
            self._seen.move_to_end(key)
            return (f"[duplicate result: byte-identical to output #{seq} from "
                    f"'{who}' earlier in this window ({chars} chars, "
                    f"sha1 {key[:12]}); full text suppressed]")
        self._seen[key] = (self._seen_seq, len(result), name)
        self._seen_seq += 1
        while len(self._seen) > DEDUPE_MAX_ENTRIES:
            self._seen.popitem(last=False)
        return None


# ------------------------------------------------------------ path safety ---

def resolve_inside(path_str: str, roots: tuple[str, ...] | list[str]) -> Path:
    """Resolve `path_str` and require it inside one of `roots` (allowed roots).

    ONE REFERENCE FRAME (car A-2 stress finding D-01): a RELATIVE path is
    anchored at the first allowed root — the kernel root for the ordinary
    registry — never at the process working directory. The surfaces launch
    from different directories (the web console runs inside `web/`, the chat
    service runs at the repo root) and `run_bash` already runs at the repo
    root, so cwd-relative resolution made `read_file("VERSION")` mean two
    different files depending on who asked. Anchoring here keeps every
    surface, and the model's own expectation, on one frame.

    Symlinks are resolved first; a traversal or symlink escape raises ToolError
    with an honest message (contract 4: refusal, not silent truncation).
    """
    if not isinstance(path_str, str) or not path_str.strip():
        raise ToolError("path must be a non-empty string")
    p = Path(path_str).expanduser()
    if not p.is_absolute():
        base = Path(roots[0]) if roots else REPO
        p = base / p
    p = p.resolve()
    for root in roots:
        try:
            if p == Path(root).resolve() or Path(root).resolve() in p.parents:
                return p
        except OSError:
            continue
    raise ToolError(f"outside allowed roots: {p}")


# -------------------------------------------------------------- core tools ---

# Car 8 (CKX-P2, design §8 faithfulness): the credential store is refused by
# the STRUCTURED path tools — read, grep, write, edit. The scheduled/MCP
# backup route needs the passphrase only as `envslots -> child env`, so no
# tool ever has a reason to open the file, and a model that asks gets an
# honest refusal instead of a value. `run_bash` is a different, declared
# trust boundary (it runs with the operator's own rights — docs/features/
# tool_toggles.md says the roots policy is not a sandbox), so this gate does
# not pretend to cover it: it closes the paths whose whole job is handing
# file content to the model.
SECRET_STORE_NAME = "secrets.env"
SECRET_STORE_REASON = "secrets.env is not accessible to tools (credential discipline)"

# Car C1 (A-1, curator-lock equivalent — gap plan §2 A-1): the STRUCTURED
# path tools also refuse the body/config paths whose whole job is being
# curated by a human or a lint-gated command, never by a raw write. This is
# a refusal, not a sandbox: `run_bash` is a different, declared trust
# boundary (docs/features/tool_toggles.md) and is deliberately NOT covered
# here — the message never pretends otherwise. Reads stay open (the
# constitution rides the system stack by design; settings has `settings get`).
PROTECTED_SETTINGS_REASON = (
    "settings.json is propose-only — file a plan with the `settings` tool "
    "(the owner approves it in the console)")
PROTECTED_CONSTITUTION_REASON = (
    "the constitution (SOUL.md) is owner-owned — the tools will not write "
    "it; ask the owner to change it")
PROTECTED_SKILLS_REASON = (
    "skills are curated through /learn (lint gate), not write_file — "
    "use /learn skill <slug> :: <desc> :: <body>")
PROTECTED_MEMORY_REASON = (
    "memory is curated through /learn (lint gate), not write_file — "
    "use /learn memory <text>")


def _protected_writes() -> list[tuple[Path, str]]:
    """(resolved root, refusal reason) pairs for the protected write set —
    computed fresh on EVERY call (profile env seams read live, the same rule
    as _shell_spec), so a test may flip AIDOG_PROFILE between calls.

    Coverage (gap plan §2 A-1): body constitution/skills/memory under the
    ACTIVE body root AND the shared <repo>/overlay copy (shipped skills stay
    shared even under a profile), the active settings file, <repo>/web/
    settings.json (never clobber the default profile's store from a profile
    — §13.1), and any profiles/<name>/settings.json (same class)."""
    repo = Path(REPO)
    out: list[tuple[Path, str]] = []
    seen: set[Path] = set()

    def add(root: Path, reason: str) -> None:
        try:
            r = root.resolve()
        except OSError:
            return
        if r not in seen:
            seen.add(r)
            out.append((r, reason))

    body = pp.body_root(repo)
    for sub, reason in (("constitution", PROTECTED_CONSTITUTION_REASON),
                        ("skills", PROTECTED_SKILLS_REASON),
                        ("memory", PROTECTED_MEMORY_REASON)):
        add(body / sub, reason)
        add(repo / "overlay" / sub, reason)
    add(pp.settings_path(repo), PROTECTED_SETTINGS_REASON)
    add(repo / "web" / "settings.json", PROTECTED_SETTINGS_REASON)
    return out


def protected_write_reason(p: Path) -> str | None:
    """Refusal text when the resolved path `p` may not be written by the
    structured path tools, else None. Called by write_file/edit_file and the
    ACP fs proxy (defense in depth on top of resolve_inside)."""
    if p.name == "fleet_plans.json" or p.name.startswith(".fleet_plans-"):
        return "fleet plans are writable only through the approval store"
    for root, reason in _protected_writes():
        try:
            if p == root or root in p.parents:
                return reason
        except (OSError, ValueError):
            continue
    # Cross-profile shape rule (§13.1 forbids cross-profile clobber): any
    # <profiles_root>/<name>/settings.json and any
    # <profiles_root>/<name>/body/{constitution,skills,memory}/** — matched
    # by shape without globbing, so OTHER profiles are covered too, while
    # their state/sessions trees stay writable (normal runtime files).
    try:
        pr = pp.profiles_root(Path(REPO)).resolve()
        if pr in p.parents:
            parts = p.relative_to(pr).parts
            if len(parts) == 2 and parts[1] == "settings.json":
                return PROTECTED_SETTINGS_REASON
            if len(parts) >= 3 and parts[1] == "body":
                sub = parts[2]
                if sub == "constitution":
                    return PROTECTED_CONSTITUTION_REASON
                if sub == "skills":
                    return PROTECTED_SKILLS_REASON
                if sub == "memory":
                    return PROTECTED_MEMORY_REASON
    except (OSError, ValueError):
        pass
    return None


def _is_secret_store(p: Path) -> bool:
    return (p.name in (SECRET_STORE_NAME, "fleet_plans.json")
            or p.name.startswith(".fleet_plans-"))


def _read_file(path: str, offset: int = 0, limit: int = 200,
               roots: tuple[str, ...] | list[str] = DEFAULT_ALLOWED_ROOTS) -> str:
    p = resolve_inside(path, roots)
    if _is_secret_store(p):
        raise ToolError(SECRET_STORE_REASON)
    if not p.is_file():
        raise ToolError(f"not a file: {p}")
    try:
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as e:
        raise ToolError(f"cannot read {p.name}: {type(e).__name__}") from None
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ToolError("offset must be a non-negative integer")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 2000:
        raise ToolError("limit must be an integer in 1..2000")
    window = lines[offset:offset + limit]
    out = [f"{i + 1 + offset:>6}\t{line}" for i, line in enumerate(window)]
    return "\n".join(out) if out else f"[empty: {p.name} has {len(lines)} lines]"


def _send_file(path: str,
               roots: tuple[str, ...] | list[str] = DEFAULT_ALLOWED_ROOTS,
               state_dir: str | Path | None = None) -> str:
    """Stage a file for delivery on the CURRENT chat turn (file transfer
    car, 0.5.90). Same path policy as read_file (resolve_inside + the
    credential-store refusal — the source is READ, then copied); the copy
    lands in <state>/outbox/ and the service sends it after the reply.
    Dry-run stages too (nothing leaves the host until the drain)."""
    from . import filebox  # local import: keeps the module graph acyclic
    p = resolve_inside(path, roots)
    if _is_secret_store(p):
        raise ToolError(SECRET_STORE_REASON)
    if not p.is_file():
        raise ToolError(f"not a readable file: {p.name}")
    try:
        dst, name = filebox.stage(p, state_dir)
    except filebox.FileError as e:
        raise ToolError(str(e)) from None
    try:
        size = p.stat().st_size
    except OSError:
        size = 0
    return (f"staged {name} ({size} bytes) at {dst} — "
            "it is sent with this turn's reply")


def _snapshot_note(path: Path, state_dir: str | Path | None) -> str:
    """Best-effort pre-write snapshot (car 1-D2) -> short result suffix.
    Never raises and never blocks the write — checkpointing is a safety net,
    not a gate; an existing file that could not be snapshotted says so."""
    from . import checkpoint  # local import: keeps the module graph acyclic
    if not path.is_file():
        return ""                              # create — nothing to roll back
    entry = checkpoint.snapshot(path, state_dir)
    if entry is not None:
        return f" · checkpoint #{entry['id']}"
    return " · previous file not checkpointed (too large or unreadable)"


def _write_file(path: str, content: str,
                roots: tuple[str, ...] | list[str] = DEFAULT_ALLOWED_ROOTS,
                state_dir: str | Path | None = None) -> str:
    p = resolve_inside(path, roots)
    if _is_secret_store(p):
        raise ToolError(SECRET_STORE_REASON)
    why = protected_write_reason(p)
    if why:
        raise ToolError(why)
    if p.is_dir():
        raise ToolError(f"is a directory: {p}")
    if not isinstance(content, str):
        raise ToolError("content must be a string")
    p.parent.mkdir(parents=True, exist_ok=True)
    note = _snapshot_note(p, state_dir)        # previous bytes, before overwrite
    try:
        p.write_text(content, encoding="utf-8")
    except OSError as e:
        raise ToolError(f"cannot write {p.name}: {type(e).__name__}") from None
    return f"wrote {len(content)} chars to {p}{note}"


def _edit_file(path: str, old_text: str, new_text: str,
               roots: tuple[str, ...] | list[str] = DEFAULT_ALLOWED_ROOTS,
               state_dir: str | Path | None = None) -> str:
    """Exact-string replace; `count` defaults to 1 (must match exactly once)."""
    p = resolve_inside(path, roots)
    if _is_secret_store(p):
        raise ToolError(SECRET_STORE_REASON)
    why = protected_write_reason(p)
    if why:
        raise ToolError(why)
    if not p.is_file():
        raise ToolError(f"not a file: {p}")
    if not isinstance(old_text, str) or not old_text:
        raise ToolError("old_text must be a non-empty string")
    if not isinstance(new_text, str):
        raise ToolError("new_text must be a string")
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise ToolError(f"cannot read {p.name}: {type(e).__name__}") from None
    n = text.count(old_text)
    if n == 0:
        raise ToolError("old_text not found in file")
    if n > 1:
        raise ToolError(f"old_text matches {n} times; must be unique (add context)")
    note = _snapshot_note(p, state_dir)        # previous bytes, before replace
    p.write_text(text.replace(old_text, new_text, 1), encoding="utf-8")
    return f"edited {p} (1 replacement){note}"


def _shell_spec() -> str:
    """Effective mycore.shell settings value — read fresh on EVERY call (hot
    switch, no in-process cache). Missing file/key/bad JSON -> "" = local.
    Mirrors how mycore.cli/mcp read web/settings.json."""
    try:
        doc = json.loads(pp.settings_path(REPO).read_text(encoding="utf-8"))
        mc = doc.get("mycore") if isinstance(doc, dict) else None
        if isinstance(mc, dict) and isinstance(mc.get("shell"), str):
            return mc["shell"]
    except (OSError, ValueError):
        pass
    return ""


def _dangerous_shell_patterns() -> list[tuple[str, str]]:
    """The high-risk command shapes `run_bash` refuses (C3 L2).

    This is NOT a sandbox and NOT a shell filter: `run_bash` keeps its
    declared trust boundary (the 2026-10-31 ruling — we never pretend bash
    is constrained). What this list does is refuse the small set of shapes
    that pipe a downloaded script straight into a privileged interpreter or
    wipe a system path, and point them at the human.

    Every entry is (regex, why). The patterns are deliberately narrow so the
    false-positive surface stays small; a command that merely LOOKS like a
    risky one but does not match these shapes still runs."""
    return [
        (r"(?is)\b(?:curl|wget|fetch)\b[^|\n]*\|\s*(?:sudo\s+)?(?:ba|z|k|)sh\b",
         "downloads a script and pipes it straight into a shell"),
        (r"(?is)\b(?:curl|wget)\b[^|\n]*\|\s*sudo\b",
         "pipes a download into a privileged shell"),
        (r"(?is)\bsudo\s+rm\s+(?:-[a-z]*\s+)*-?[a-z]*r[a-z]*f[a-z]*\b",
         "recursive force delete under sudo"),
        (r"(?is)\brm\s+(?:-[a-z]*\s+)*-?[a-z]*r[a-z]*f[a-z]*\b\s+(?:/|/\*|~|\$HOME)\s*$",
         "recursive force delete of a root or home path"),
        (r"(?is)(?:^|\s)(?:>>|>|\btee\s+-a?\s+)\s*/etc/[a-z0-9_./-]+",
         "writes into /etc"),
        (r"(?is)\bmkfs(?:\.\w+)?\b|\bdd\s+[^\n]*of=/dev/",
         "formats a device"),
        (r"(?is)\bchmod\s+(?:-[a-z]+\s+)*777\s+/\s*$",
         "world-writable root"),
        (r"(?is)\b(?:shutdown|reboot|halt|poweroff)\b",
         "shuts the machine down"),
        (r"(?is)\bhistory\s+-c\b|\btruncate\s+-s\s*0\s*/var/log",
         "erases shell history or system logs"),
        # Car V-7b: the screen hands are the owner's act, not the model's. The
        # verb is refused here so no agent can press a button by shelling out;
        # `plan` (read-only) stays allowed, because proposing an action is the
        # whole point of a plan. Reading (`look`) is untouched.
        (r"(?is)(?:-m\s+mycore\.eyes|mycore/eyes\.py|mycore\\eyes\.py)\s+act\b",
         "performs a screen action \u2014 the hands are a human act; print the "
         "plan and let the owner run it"),
        # Car V-5: a routine is a bundle of those same acts, so the verb is
        # refused for the same reason. `list`/`show` stay allowed (reading what
        # was learned is not pressing anything).
        (r"(?is)(?:-m\s+mycore\.routine|mycore/routine\.py|mycore\\routine\.py)\s+run\b",
         "runs a learned sequence of screen actions \u2014 the hands are a "
         "human act; show the routine and let the owner run it"),
    ]


def _dangerous_shell_reason(command: str) -> str:
    """The refusal reason for a high-risk command shape ('' = not refused)."""
    for pattern, why in _dangerous_shell_patterns():
        try:
            if re.search(pattern, command):
                return why
        except re.error:  # pragma: no cover — the table is ours
            continue
    return ""


def _run_bash(command: str, timeout: int = BASH_TIMEOUT,
              roots: tuple[str, ...] | list[str] = DEFAULT_ALLOWED_ROOTS,
              *, shell_spec: str | None = None,
              approval: str = "") -> str:
    """Run one shell command on the configured terminal backend (settings
    mycore.shell; default local, repo root). Output capped; honest on failure.

    C3 L2: a high-risk shape is refused fail-closed with an honest reason
    and a pointer to the human. The refusal is NOT a sandbox — `run_bash`
    stays outside the approval gates (the 2026-10-31 ruling), and this
    narrow pattern list does not change that."""
    if not isinstance(command, str) or not command.strip():
        raise ToolError("command must be a non-empty string")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= BASH_TIMEOUT:
        raise ToolError(f"timeout must be an integer in 1..{BASH_TIMEOUT}")
    reason = _dangerous_shell_reason(command)
    if reason:
        raise ToolError(
            f"refused: this command {reason}. run_bash is not a sandbox — "
            "run it yourself in a terminal if you are sure, or narrow the "
            "command.")
    from . import terminal  # local import: tools stays import-light (browser pattern)
    try:
        backend = terminal.parse(_shell_spec() if shell_spec is None else shell_spec)
    except ValueError as e:
        raise ToolError(f"mycore.shell: {e}") from None
    if backend.kind == "machine":
        # P1-3: named machines always go through the policy + approval gate.
        from . import machines
        try:
            return machines.run_machine(backend.name, command, timeout,
                                        approval=str(approval or ""))
        except machines.MachineError as e:
            raise ToolError(str(e)) from None
    try:
        return terminal.run(backend, command, timeout)
    except terminal.TerminalError as e:
        raise ToolError(str(e)) from None


def _grep(pattern: str, path: str = ".", glob: str = "*",
          roots: tuple[str, ...] | list[str] = DEFAULT_ALLOWED_ROOTS) -> str:
    """Regex content search under `path` (files matching `glob`), max 200 hits."""
    if not isinstance(pattern, str) or not pattern:
        raise ToolError("pattern must be a non-empty string")
    try:
        rx = re.compile(pattern)
    except re.error as e:
        raise ToolError(f"bad regex: {e}") from None
    base = resolve_inside(path, roots)
    if base.is_file():
        if _is_secret_store(base):
            raise ToolError(SECRET_STORE_REASON)
        files = [base]
    else:
        files = [p for p in sorted(base.rglob(glob))
                 if p.is_file() and not _is_secret_store(p)]
    hits: list[str] = []
    for f in files:
        try:
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{f}:{i}:{line.strip()[:200]}")
                    if len(hits) >= 200:
                        break
        except (OSError, UnicodeDecodeError):
            continue
        if len(hits) >= 200:
            break
    if not hits:
        return f"no matches for /{pattern}/ under {base}"
    return "\n".join(hits) + ("" if len(hits) < 200 else "\n[stopped at 200 hits]")


def _glob_variants(pattern: str) -> list[str]:
    """Expand recursive `**` wildcards into the forms fnmatch cannot express.

    fnmatch is not path-aware: `**/*.py` contains a literal `/`, so top-level
    files (`model.py`) never match it — bug caught by the P4-2 A/B run
    (tool-23, 2026-10-18), where glob only returned `tests/*.py`. The original
    pattern stays a candidate (it covers the >=1-directory case); the derived
    zero-directory variants cover top-level files. `*` matches across `/` in
    fnmatch, so `tests/*.py` also reaches deeper files.
    """
    out: list[str] = []
    frontier: list[str] = [pattern]
    while frontier:
        p = frontier.pop(0)
        if p in out:
            continue
        out.append(p)
        variants: list[str] = []
        if p == "**":
            variants.append("*")                 # everything under path
        if p.startswith("**/"):
            variants.append(p[3:])               # zero directories at the front
        if "/**/" in p:
            variants.append(p.replace("/**/", "/"))   # zero dirs mid-path
        if p.endswith("/**"):
            variants.append(p[:-2] + "*")        # zero dirs at the tail
        frontier.extend(variants)
    return out


def _glob(pattern: str, path: str = ".",
          roots: tuple[str, ...] | list[str] = DEFAULT_ALLOWED_ROOTS) -> str:
    """Filename glob under `path`, max 200 paths."""
    if not isinstance(pattern, str) or not pattern:
        raise ToolError("pattern must be a non-empty string")
    base = resolve_inside(path, roots)
    if not base.is_dir():
        raise ToolError(f"not a directory: {base}")
    pats = _glob_variants(pattern)
    rels: list[str] = []
    for root, dirs, files in os.walk(base):
        dirs.sort()
        for fn in sorted(files):
            rel = str(Path(root, fn).relative_to(base))
            if any(fnmatch.fnmatch(rel, c) or fnmatch.fnmatch(fn, c) for c in pats):
                rels.append(rel)
                if len(rels) >= 200:
                    break
        if len(rels) >= 200:
            break
    if not rels:
        return f"no files match {pattern} under {base}"
    return "\n".join(rels) + ("" if len(rels) < 200 else "\n[stopped at 200 paths]")


# ------------------------------------------ outbound proxy (car H, #8) ----
# Owner ruling #8 + ecosystem_car_design §3.4 (Q3=A): an OPT-IN settings
# block `outbound_proxy {enabled, url}` routes aidog's OWN http_fetch
# traffic through a self-hosted HTTP(S) proxy. Three properties:
#   * default OFF  — disabled/absent == stock direct behavior byte-identical;
#   * fail-closed  — once enabled a proxy failure is an honest WORD error,
#                    never a silent direct retry (the bridge falls back
#                    MARKED because it is an optimization; this is a POLICY
#                    the owner set: "leave by the proxy");
#   * zero echo    — the URL may carry user:pass@; it is read for use and
#                    never appears in an error, a log line or a response.
# Ambient NO_PROXY env keeps its standard meaning (exempt hosts — typically
# loopback — stay direct): that env is the machine owner's own choice, and
# proxying loopback is never useful.
OUTBOUND_PROXY_KEYS = ("enabled", "url")
OUTBOUND_PROXY_URL_MAX = 2048
_PROXY_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)

_outbound_settings_override: dict | None = None


def set_outbound_settings_for_tests(doc: dict | None) -> None:
    """Test seam: pin the document outbound_config() reads (None restores
    the production read). Production callers never pass it."""
    global _outbound_settings_override
    _outbound_settings_override = doc


def _proxy_host(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _proxy_netloc(url: str) -> str:
    try:
        return urllib.parse.urlsplit(url).netloc
    except ValueError:
        return ""


def _proxy_auth_header() -> str:
    """Basic-auth header for the proxy hop, from the AIDOG_PROXY_AUTH slot
    (`user:pass`). Env wins over secrets.env — the envslots contract that an
    operator override is never silently ignored (slot_value itself reads the
    file; the env-first composition lives here). Empty = no credential
    configured, or a value without a colon (a username alone cannot
    authenticate — the proxy answers and the failure stays honest). The
    VALUE never enters a string that can leave here except the header
    itself, and it is never echoed anywhere."""
    raw = (os.environ.get("AIDOG_PROXY_AUTH", "").strip()
           or _envslots.slot_value("AIDOG_PROXY_AUTH") or "")
    if ":" not in raw:
        return ""
    user, secret = raw.split(":", 1)
    if not user:
        return ""
    return "Basic " + base64.b64encode(f"{user}:{secret}".encode()).decode("ascii")


class _ProxyAuthHandler(urllib.request.ProxyHandler):
    """ProxyHandler that attaches the slot credential to the PROXY hop only:

    * ONLY for `http://` targets — an absolute-form request goes to the
      proxy itself, where Proxy-Authorization belongs (hop-by-hop, RFC 7235:
      the proxy strips it before forwarding);
    * NEVER for `https://` targets — stdlib puts request headers INSIDE the
      CONNECT tunnel, i.e. in front of the ORIGIN, and a redirect from an
      http target to an https one re-enters proxy_open with type https:
      attaching here would leak the credential to arbitrary origins. Direct
      https fetches are refused earlier with the `auth` word (the clearer
      report); this type check is the defense in depth for the redirect hop;
    * add_unredirected_header keeps it off redirect COPIES — a redirect
      re-enters proxy_open and gets it re-attached only if still http.
    """

    def __init__(self, proxies: dict, auth_header: str):
        super().__init__(proxies)
        self._auth_header = auth_header

    def proxy_open(self, req, proxy, type_):  # noqa: N802 — stdlib signature
        # stdlib's ProxyHandler.proxy_open exempts NO_PROXY hosts BEFORE it
        # attaches any proxy credential — mirror that order, or an exempt
        # host's direct hop would carry the owner's AIDOG_PROXY_AUTH to the
        # ORIGIN (audit 2026-12-04, P1).
        exempt = bool(req.host) and urllib.request.proxy_bypass(req.host)
        if self._auth_header and req.type == "http" and not exempt:
            req.add_unredirected_header("Proxy-Authorization", self._auth_header)
        return super().proxy_open(req, proxy, type_)


def outbound_validate(doc) -> tuple[dict, list[str]]:
    """Grammar for the settings `outbound_proxy` block — bridge-grammar
    style: fail-closed, unknown keys rejected, and the offending VALUE is
    never echoed (the URL may carry user:pass@). Partial patches are legal:
    only the fields present come back for merging."""
    if not isinstance(doc, dict):
        return {}, ["outbound_proxy must be an object"]
    errors: list[str] = []
    clean: dict = {}
    for key in doc:
        if key not in OUTBOUND_PROXY_KEYS:
            errors.append("outbound_proxy accepts only enabled and url")
    if "enabled" in doc:
        if isinstance(doc["enabled"], bool):
            clean["enabled"] = doc["enabled"]
        else:
            errors.append("outbound_proxy.enabled must be a boolean")
    if "url" in doc:
        url = doc["url"]
        if not isinstance(url, str):
            errors.append("outbound_proxy.url must be a string")
        elif len(url) > OUTBOUND_PROXY_URL_MAX:
            errors.append("outbound_proxy.url is too long")
        elif url and not _PROXY_URL_RE.match(url):
            errors.append("outbound_proxy.url must be an http:// or https:// URL")
        elif url and "@" in _proxy_netloc(url):
            # the settings file holds NO credentials (the `settings get`
            # invariant): auth lives in the AIDOG_PROXY_AUTH slot instead
            errors.append("outbound_proxy.url must not embed credentials — "
                          "set the AIDOG_PROXY_AUTH slot instead")
        elif url and not _proxy_host(url):
            errors.append("outbound_proxy.url must name a host")
        else:
            clean["url"] = url
    return clean, errors


def outbound_config(settings: dict | None = None) -> dict:
    """Resolved configuration -> {state: off|ready|bad_url, url}. Fail-soft
    READ, fail-closed SEMANTICS: unconfigured or disabled collapses to
    "off" (stock direct, byte-identical); ENABLED with an unusable URL is
    "bad_url" — the fetch refuses instead of quietly going direct."""
    if settings is None:
        settings = _outbound_settings_override
    if settings is None:
        try:
            settings = json.loads(pp.settings_path(REPO).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            settings = {}
    block = settings.get("outbound_proxy") if isinstance(settings, dict) else None
    if not isinstance(block, dict) or block.get("enabled") is not True:
        return {"state": "off", "url": ""}
    url = block.get("url")
    url = url.strip() if isinstance(url, str) else ""
    if (not url or not _PROXY_URL_RE.match(url) or not _proxy_host(url)
            or "@" in _proxy_netloc(url)):
        # a hand-edited URL with embedded credentials is ALSO bad_url: the
        # invariant says settings.json carries none, so runtime refuses it
        # instead of silently routing without (or with) half the policy
        return {"state": "bad_url", "url": ""}
    return {"state": "ready", "url": url}


def outbound_opener(cfg: dict, *,
                    redirect_handler: urllib.request.BaseHandler | None = None
                    ) -> urllib.request.OpenerDirector:
    """Opener that sends every request through the owner's proxy. The URL
    carries NO credential (validate refuses userinfo — settings.json holds
    none); when the AIDOG_PROXY_AUTH slot is set, a Basic header rides the
    PROXY hop via _ProxyAuthHandler. Neither the URL nor the slot value is
    ever built into a message here.

    The credential-redirect guard (mycore.netguard) rides along on every
    proxied request too (P1-②): a 30x that would leave the request's origin
    raises instead of forwarding the credential header — a no-op for a
    request that carries none. `redirect_handler` (a caller's own
    HTTPRedirectHandler subclass, e.g. x402's refuse-every-redirect leg)
    REPLACES that guard for this one opener — the caller owns the redirect
    policy of a request whose destination must stay exactly the URL it
    named (audit P2); the proxy hop and every other handler are unchanged."""
    proxies = {"http": cfg["url"], "https": cfg["url"]}
    auth = _proxy_auth_header()
    handler = (_ProxyAuthHandler(proxies, auth) if auth
               else urllib.request.ProxyHandler(proxies))
    from . import netguard as _netguard          # local: no import cycle
    return urllib.request.build_opener(
        handler, redirect_handler or _netguard.CredAwareRedirectHandler())


def outbound_reason(exc: BaseException) -> str:
    """Map a proxy-path failure onto the honest word the skill documents
    (refused / timeout / tls / dns / unreachable). The word IS the whole
    report — classification only, no message text and no URL."""
    text = f"{type(exc).__name__} {exc}".lower()
    if "refused" in text:
        return "refused"
    if isinstance(exc, TimeoutError) or "timed out" in text or "timeout" in text:
        return "timeout"
    if "ssl" in text or "certificate" in text:
        return "tls"
    if ("name or service" in text or "getaddrinfo" in text
            or "nodename nor servname" in text or "name resolution" in text):
        return "dns"
    return "unreachable"


def outbound_refusal(url: str) -> str:
    """The ONE pre-flight egress guard, shared by every HTTP caller (the
    x402/prosearch precedent: two policies drift, one is the point):
    ``""`` = go ahead; ``"bad_url"`` = the ENABLED policy is unusable
    (refuse — never fall back to a silent direct request); ``"auth"`` =
    https plus a configured proxy-auth slot (stdlib would deliver the
    credential to the ORIGIN inside the CONNECT tunnel). Words only — no
    URL, no slot value, ever. ``mycore.mcp``'s HTTP transport calls this
    before its first socket so no MCP POST can bypass the seam."""
    cfg = outbound_config()
    if cfg["state"] == "bad_url":
        return "bad_url"
    if (cfg["state"] == "ready" and url.startswith("https://")
            and _proxy_auth_header()):
        return "auth"
    return ""


# ------------------------------------- private-address guard (security car H) --
# `http_fetch` refuses a NON-PUBLIC target by default (FAIL-CLOSED), on
# both egress legs — direct and owner-proxied — and on every redirect hop.
# The classification RULE is not re-implemented here: it is
# `mycore.prosearch.address_refusal` (audit P1-⑤), the same verdict the
# search/deep-research legs already run, so the two surfaces cannot drift
# (the `outbound_refusal` precedent above: one policy, one place). This
# module only MAPS that status word onto this tool's honest refusal words
# and owns the redirect handler that applies it per hop.
#
# The owner's explicit opt-in is settings `mycore.http_fetch.allow_private`
# (default false): TRUE means the owner deliberately wants loopback/LAN
# targets fetchable (local fixtures, an internal dashboard) — an owner
# action, documented as such, and then every leg behaves exactly as stock.
# The value is a boolean in the settings document; it is read here and
# travels nowhere else (no locale key, no status/config projection bit).
HTTP_FETCH_PRIVATE_WORD = "refused: private address"
HTTP_FETCH_UNUSABLE_WORD = "refused: unusable address"

_http_fetch_guard: dict | None = None


def set_http_fetch_guard_for_tests(spec: dict | None) -> None:
    """Test seam: pin http_fetch's guard inputs —
    `{"allow_private": bool, "resolver": fn, "classifier": fn}`. `None`
    restores the production read (settings `mycore.http_fetch.allow_private`,
    the OS resolver, prosearch's public-address rule). Production callers
    never pass it; the new regression legs inject a RESOLVER COUNTER here to
    prove the refusal happens before any socket opens."""
    global _http_fetch_guard
    _http_fetch_guard = spec


def http_fetch_allow_private() -> bool:
    """The owner's opt-in switch — True only for an EXPLICIT true in
    settings `mycore.http_fetch.allow_private`. Unreadable settings, a
    missing block, a hand-edited non-boolean: all False (fail-closed).
    A test may pin the answer through `set_http_fetch_guard_for_tests`."""
    if _http_fetch_guard is not None:
        return _http_fetch_guard.get("allow_private") is True
    try:
        doc = json.loads(pp.settings_path(REPO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    mc = doc.get("mycore") if isinstance(doc, dict) else None
    blk = mc.get("http_fetch") if isinstance(mc, dict) else None
    return isinstance(blk, dict) and blk.get("allow_private") is True


def _guard_seams() -> tuple[object, object]:
    """(resolver, classifier) a test injected — (None, None) in production,
    where prosearch's defaults (OS resolver, public-address rule) apply."""
    if _http_fetch_guard is None:
        return None, None
    return _http_fetch_guard.get("resolver"), _http_fetch_guard.get("classifier")


def http_fetch_refusal(url: object, *, resolver=None,
                       classifier=None) -> str | None:
    """`None` = this URL may be dialed; otherwise the honest refusal WORD.

    The verdict itself is `mycore.prosearch.address_refusal` — ONE rule for
    every egress surface: an IP literal is classified directly, every address
    the resolver publishes is classified (one public record never licenses a
    private sibling), and a URL we cannot resolve/classify is REFUSED
    (fail-closed). Words only: no URL, no address, no resolver detail ever
    travels back — the caller (and the model) learns only WHY in class
    terms. `resolver(host) -> [ip]` and `classifier(ip) -> bool` are the
    seams the tests inject."""
    from . import prosearch as _ps        # local: keeps the import surface flat
    status = _ps.address_refusal(url, resolver=resolver, classifier=classifier)
    if status is None:
        return None
    if status == _ps.ST_PRIVATE:
        return HTTP_FETCH_PRIVATE_WORD
    return HTTP_FETCH_UNUSABLE_WORD


class _PublicOnlyRedirect(urllib.request.HTTPRedirectHandler):
    """Every redirect hop is re-checked BEFORE it is opened (same shape as
    prosearch's private handler of that name): the anti-SSRF rule must
    survive the redirect, not only the first request — a 302 to an internal
    host is refused instead of being fetched.

    Written here rather than imported because prosearch's handler raises
    THAT module's status-word exception, while this tool's honest report is
    a `ToolError` word; the classification stays shared (`http_fetch_refusal`),
    only the report differs. `http_fetch` attaches no credential header, so
    replacing netguard's credential-redirect guard on the proxied leg costs
    nothing (netguard's own rule is a no-op for a header-less request)."""

    def __init__(self, resolver=None, classifier=None) -> None:
        self._resolver = resolver
        self._classifier = classifier

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
        refusal = http_fetch_refusal(newurl, resolver=self._resolver,
                                     classifier=self._classifier)
        if refusal:
            raise ToolError(refusal)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _read_body(resp, guard, resolver, classifier, url: str,
               max_chars: int) -> bytes:
    """Read the body — after re-checking WHERE the transport actually
    landed. The first URL was approved before the request went out; a
    `geturl()` that differs from it is a landing we never approved (a hop
    the handler could not see), so it is classified BEFORE its body is read.
    `guard is None` (owner opt-in) = stock, no check."""
    if guard is not None:
        try:
            final = resp.geturl()
        except (AttributeError, ValueError):
            final = None
        if isinstance(final, str) and final and final != url:
            refusal = http_fetch_refusal(final, resolver=resolver,
                                         classifier=classifier)
            if refusal:
                raise ToolError(refusal)
    return resp.read(max_chars * 4)


def outbound_probe(target: str, timeout: float = 8.0) -> dict:
    """Live diagnostic (car H §3.4): ONE fetch of `target` THROUGH the
    configured proxy — the fail-closed path, no direct fallback, 8s ceiling.
    Any HTTP status counts as ok (the tunnel answered); only a transport
    failure carries a reason word. Returns {ok, reason_word, ms}; the proxy
    URL never appears in the result. `target` is the CALLER's business (the
    web layer owns the product endpoint, tests pass a local one) — mycore
    hardcodes no domain here."""
    if not isinstance(target, str) or not target.startswith(("http://", "https://")):
        return {"ok": False, "reason_word": "bad_url", "ms": 0}
    cfg = outbound_config()
    if cfg["state"] == "off":
        return {"ok": False, "reason_word": "disabled", "ms": 0}
    if cfg["state"] == "bad_url":
        return {"ok": False, "reason_word": "bad_url", "ms": 0}
    if target.startswith("https://") and _proxy_auth_header():
        # the credential would ride INSIDE the CONNECT tunnel to the ORIGIN
        # (stdlib behaviour) — refuse honestly instead of leaking it
        return {"ok": False, "reason_word": "auth", "ms": 0}
    started = time.time()
    req = urllib.request.Request(target, method="GET",
                                 headers={"User-Agent": "mycore/probe"})
    try:
        with outbound_opener(cfg).open(req, timeout=min(timeout, 60)) as resp:
            resp.read(64)
        out = {"ok": True, "reason_word": ""}
    except urllib.error.HTTPError:
        out = {"ok": True, "reason_word": ""}   # a status = the tunnel worked
    except Exception as e:  # noqa: BLE001 — the word is the whole report
        out = {"ok": False, "reason_word": outbound_reason(e)}
    out["ms"] = int((time.time() - started) * 1000)
    return out


def _http_fetch(url: str, timeout: int = 20,
                max_chars: int = 8000) -> str:
    """GET a URL and return text (cap applied). http(s) only.

    Security car H (fail-closed): a target that is not a PUBLIC address is
    refused before any socket opens — on the direct leg, on the proxy leg,
    and on every redirect hop — with the honest word `refused: private
    address` (unresolvable = `refused: unusable address`), never the
    addresses themselves. The owner opts into private targets explicitly
    via settings `mycore.http_fetch.allow_private`; then every leg below is
    stock, byte for byte. See `http_fetch_refusal`.

    Car H (§3.4, ruling Q3=A): when settings `outbound_proxy` is enabled the
    request rides the owner's proxy (fail-closed — a proxy failure is
    `proxy fetch failed (<word>)`, never a silent direct retry); disabled or
    absent keeps this path byte-identical to stock.

    Car 6 (line 5, ruling D9): a target whose host is on the USER-owned
    bridge allow-list is fetched through the user's Worker first. If the
    bridge cannot answer, the request falls back to a direct fetch and says
    so in a leading marker line — honest, never a silent success. The bridge
    is off by default, so the stock behaviour is byte-identical to before.
    The bridge leg needs no address guard: the OWNER'S Worker dials the
    target from the public internet, never this process (the guard below
    still covers the direct/proxy fallback that follows it).
    """
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise ToolError("url must start with http:// or https://")
    if isinstance(max_chars, bool) or not isinstance(max_chars, int) or not 1 <= max_chars <= 40000:
        raise ToolError("max_chars must be an integer in 1..40000")
    note = ""
    if _bridge.route(url) is not None:
        try:
            bridged = _bridge.proxy_get(url, timeout=min(timeout, 60))
            return bridged if len(bridged) <= max_chars \
                else bridged[:max_chars] + "\n... [truncated]"
        except _bridge.BridgeError as e:
            # A bridge outage falls back to a direct request and MARKS it: a
            # failed proxied attempt is never mistaken for a bridge success.
            note = f"... [bridge {e.reason} - fetched directly instead]\n"
    # --- security car H: the pre-flight address guard (fail-closed) ---
    # Runs AFTER the bridge decision (that leg never dials from here) and
    # BEFORE any socket of the direct/proxy legs. Owner opt-in = stock path
    # with no resolution at all.
    guard = None
    resolver = classifier = None
    if not http_fetch_allow_private():
        resolver, classifier = _guard_seams()
        refusal = http_fetch_refusal(url, resolver=resolver,
                                     classifier=classifier)
        if refusal:
            raise ToolError(refusal)   # words only: no URL, no address
        guard = _PublicOnlyRedirect(resolver, classifier)
    req = urllib.request.Request(url, method="GET",
                                 headers={"User-Agent": "mycore/0.4 (fetch)"})
    proxy_cfg = outbound_config()
    if proxy_cfg["state"] == "bad_url":
        # enabled + unusable URL is a broken POLICY, never an invitation to
        # fall back to direct (car H §3.4 fail-closed semantics)
        raise ToolError("proxy fetch failed (bad_url)")
    if proxy_cfg["state"] == "ready" and url.startswith("https://") \
            and _proxy_auth_header():
        # same leak guard as outbound_probe: stdlib would deliver the proxy
        # credential to the ORIGIN inside the tunnel — refuse with the word
        raise ToolError("proxy fetch failed (auth)")
    try:
        if proxy_cfg["state"] == "ready":
            # redirect_handler=guard REPLACES netguard's credential-redirect
            # handler on this opener (prosearch does the same): this request
            # carries no credential header, so netguard's rule is a no-op
            # here while the per-hop address guard rides every hop.
            with outbound_opener(proxy_cfg, redirect_handler=guard).open(
                    req, timeout=min(timeout, 60)) as resp:
                raw = _read_body(resp, guard, resolver, classifier, url,
                                 max_chars)
        elif guard is None:
            # Owner opt-in: the stock transport, byte-identical.
            with urllib.request.urlopen(req, timeout=min(timeout, 60)) as resp:
                raw = resp.read(max_chars * 4)
        else:
            # Guarded direct leg: the same default handler stack (proxy env
            # included — build_opener skips a default handler only when an
            # instance/subclass of it is supplied), with the per-hop
            # public-address check in place of the stock redirect handler.
            with urllib.request.build_opener(guard).open(
                    req, timeout=min(timeout, 60)) as resp:
                raw = _read_body(resp, guard, resolver, classifier, url,
                                 max_chars)
    except ToolError:
        raise                       # our own honest word travels unchanged
    except urllib.error.HTTPError as e:
        # An HTTP status reached THROUGH the proxy still means the tunnel
        # answered — the target's own status is reported exactly as stock.
        raise ToolError(f"HTTP {e.code} from {url}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        if proxy_cfg["state"] == "ready":
            raise ToolError(f"proxy fetch failed ({outbound_reason(e)})") from None
        raise ToolError(f"fetch failed: {type(e).__name__}") from None
    except Exception:  # noqa: BLE001 — fail-closed: nothing slips past the proxy
        if proxy_cfg["state"] == "ready":
            raise ToolError("proxy fetch failed (unreachable)") from None
        raise
    text = note + raw.decode("utf-8", errors="replace")
    return text if len(text) <= max_chars else text[:max_chars] + "\n... [truncated]"


def compress_output(text: str) -> str:
    """Whitespace-preserving compression pass (car 4a-M3), applied to tool
    results above COMPRESS_THRESHOLD before the hard truncation cap:

      * strip trailing whitespace on every line;
      * runs of 3+ consecutive blank lines collapse to one blank line;
      * a run of k identical non-empty lines renders as the first line plus
        `... [×N identical lines]` where N = k-1 (the collapsed duplicates);
        marker lines (starting `... [`) never fold — the pass is idempotent.

    Purely lossless-in-meaning whitespace/echo folding: no content line is
    invented or dropped beyond exact duplicates."""
    lines = [ln.rstrip() for ln in text.split("\n")]
    # 1) blank runs: three or more consecutive blank lines -> one
    out: list[str] = []
    i = 0
    while i < len(lines):
        if lines[i]:
            out.append(lines[i])
            i += 1
            continue
        j = i
        while j < len(lines) and not lines[j]:
            j += 1
        run = j - i
        out.extend([""] * (1 if run >= 3 else run))
        i = j
    # 2) identical-line runs (markers excluded so re-runs stay stable)
    folded: list[str] = []
    i = 0
    while i < len(out):
        line = out[i]
        if line and not line.startswith("... ["):
            j = i
            while j + 1 < len(out) and out[j + 1] == line:
                j += 1
            if j > i:
                folded.append(line)
                folded.append(f"... [×{j - i} identical lines]")
                i = j + 1
                continue
        folded.append(line)
        i += 1
    return "\n".join(folded)


def result_cap(name: str) -> int:
    """Effective character cap for ONE tool's result (car 5-D7 item 1).

    Precedence: env RESULT_CAP_ENV ("0" = the old single 24000 cap for every
    tool = exact rollback; any other digit = override every cap) > RESULT_CAPS
    for a known tool > DEFAULT_RESULT_CAP. Always clamped to the absolute
    ceiling, never raises, never reads anything but one env var."""
    raw = os.environ.get(RESULT_CAP_ENV)
    s = raw.strip() if isinstance(raw, str) else ""
    if s:
        if s == "0":
            return MAX_RESULT_CHARS
        if s.isascii() and s.isdigit() and 1 <= int(s) <= MAX_RESULT_CHARS:
            return int(s)
    return min(RESULT_CAPS.get(name, DEFAULT_RESULT_CAP), MAX_RESULT_CHARS)


def _cut_at_line(text: str, cap: int) -> str:
    """Cut `text` to `cap` chars at a LINE boundary when one sits in the last
    10% of the window (a log/JSON/markdown payload stays readable instead of
    ending mid-token); otherwise cut exactly at `cap`. The trim is bounded by
    10% of the cap — no more content is dropped than that."""
    if cap <= 0 or len(text) <= cap:
        return text
    window = text[:cap]
    nl = window.rfind("\n", int(cap * 0.9), cap)
    return window[:nl] if nl >= 0 else window


def finalize_result(result: str, cap: int = MAX_RESULT_CHARS) -> str:
    """Post-process one tool result (car 4a-M3 + car 5-D7): compress first when
    above COMPRESS_THRESHOLD — with a single honest English note
    `[compressed {before}→{after} chars]`, never silently — then apply the hard
    `cap` truncation (line-boundary aware, see _cut_at_line) with
    `... [truncated at {cap} chars]` last. Defaults keep the historical
    MAX_RESULT_CHARS behaviour, so callers that pass no cap are unchanged;
    dispatch passes the per-tool cap."""
    notes = ""
    if len(result) > COMPRESS_THRESHOLD:
        compact = compress_output(result)
        if len(compact) < len(result):
            notes += (f"\n... [compressed {len(result)}→{len(compact)} "
                      "chars]")
            result = compact
    if len(result) > cap:
        return (_cut_at_line(result, cap) + notes
                + f"\n... [truncated at {cap} chars]")
    return result + notes


def _skill_route(query: str, topn: int = 3,
                 state_dir: str | Path | None = None) -> str:
    """Deterministic skill pre-router (our P4 vendored lib/skill_route.py).

    Returns the router's text verdict — the loop reads it before loading any
    SKILL.md body (lazy-body discipline, docs/features/memory_and_routing.md).

    Car N-B (design 2.3): this is recording point FOUR. The TOP1 hit is the
    skill the loop is about to load, so it is the one action worth counting
    (`skill:<slug>`); the two runners-up are context, not habits, and are
    left alone. The slug is normalized by the counter's own `slug()` — a
    skill directory name is the product's own word, never the owner's query,
    and the query itself is never written anywhere. Counting failure is
    swallowed by the counter (one `USAGE_ERR` at most), so routing can never
    be broken by its own bookkeeping.
    """
    if not isinstance(query, str) or not query.strip():
        raise ToolError("query must be a non-empty string")
    import sys
    sys.path.insert(0, str(REPO / "lib"))
    try:
        import skill_route as sr  # noqa: PLC0415 — vendored sibling module
    finally:
        sys.path.pop(0)
    roots = sr.skill_roots(None)
    hits = sr.route(query, roots, topn if isinstance(topn, int) and 1 <= topn <= 5 else 3)
    if not hits:
        base = "no matching skill by lexical match — use the generic procedure"
        catalog = ""
        try:
            catalog = sr.catalog_text(roots)
        except Exception:  # noqa: BLE001 — catalog aid must not break routing
            catalog = ""
        if catalog:
            return (base + "\n\n[skill catalog — English triggers ONLY; match "
                    "the user's intent by meaning in ANY language, then read "
                    "the chosen SKILL.md]\n" + catalog)
        return "no matching skill — use the generic procedure"
    _record_skill(hits[0].get("name"), state_dir)
    out = []
    for i, h in enumerate(hits, 1):
        verdict = "TOP1: must load" if i == 1 else "load only if closely related"
        out.append(f"{i}. {h['name']} | matched: {h['reason']} | {verdict}")
    return "\n".join(out)


def _record_skill(name: object, state_dir: str | Path | None) -> None:
    """One `skill:<slug>` count. Never raises (the router keeps its answer)."""
    try:
        slug = _menuusage.slug(name)
        if not slug:
            return
        _menuusage.record(f"skill:{slug}",
                          state_dir=Path(state_dir or pp.state_dir(REPO)),
                          now=time.time())
    except Exception:  # noqa: BLE001 — a counter never breaks a route
        pass


# --------------------------------------------------------------- build api ---

_STR = {"type": "string"}
_INT = {"type": "integer"}


def _cron(action: str, spec: str | None, text: str | None, kind: str | None,
          job_id: str | None, state_dir: str | Path | None) -> str:
    """The `cron` tool handler (Phase B2 + car C1 A-3). Same spec grammar
    and registry as /cron — only the entry differs. Car C1 adds
    pause | resume | run | catchup (catchup takes its on/off value in the
    `spec` field) — the SAME scheduler helpers the /cron command and the
    ops CLI call, so the four entries can never drift. Returns honest
    strings; refusals become ToolError -> `ERROR: <reason>` (the model can
    then correct itself). `run` only QUEUES the flag here: the service fire
    leg executes it (within 60 s) through one shared execution path — this
    tool never delivers directly, so a console/model run and a /cron run
    behave identically."""
    from . import scheduler  # local import: keeps the module graph acyclic

    if not isinstance(action, str):
        raise ToolError("action must be create | list | delete | pause | "
                        "resume | run | catchup")
    path = (Path(state_dir) / scheduler.STATE_FILE_NAME
            if state_dir is not None else scheduler.default_jobs_path())
    jobs = scheduler.load_jobs(path)
    if action == "list":
        if not jobs:
            return "no scheduled jobs"
        now = time.time()
        lines = []
        for j in jobs:
            if j.get("missed"):
                state = " (missed)"
            elif j.get("done"):
                state = " (done)"
            else:
                state = ""
            if j.get("paused"):
                state += " (paused)"
            if j.get("catchup") == "off":
                state += " (catchup off)"
            lines.append(f"{j['id']} · {scheduler.describe(j)} · "
                         f"{j.get('kind')} · next "
                         f"{scheduler.fmt_beijing(scheduler.next_fire(j, now))}"
                         f"{state} · {j.get('text', '')[:60]}")
        return "\n".join(lines)
    if action == "delete":
        if not job_id:
            raise ToolError("delete needs the job id (see list)")
        if not scheduler.delete_job(jobs, job_id):
            raise ToolError(f"no job with id {job_id}")
        try:
            scheduler.save_jobs(path, jobs)
        except OSError:
            raise ToolError("job registry is not writable") from None
        return f"deleted {job_id}"
    # --- car C1 (A-3): the three control actions ------------------------
    if action in ("pause", "resume"):
        if not job_id:
            raise ToolError(f"{action} needs the job id (see list)")
        if not scheduler.set_paused(jobs, job_id, action == "pause"):
            raise ToolError(f"no job with id {job_id}")
        try:
            scheduler.save_jobs(path, jobs)
        except OSError:
            raise ToolError("job registry is not writable") from None
        return (f"paused {job_id} — no automatic fires; a manual run still "
                "works" if action == "pause" else f"resumed {job_id}")
    if action == "run":
        if not job_id:
            raise ToolError("run needs the job id (see list)")
        if not scheduler.request_run(jobs, job_id):
            raise ToolError(f"no job with id {job_id}")
        try:
            scheduler.save_jobs(path, jobs)
        except OSError:
            raise ToolError("job registry is not writable") from None
        return (f"queued {job_id} — the scheduler runs it at its next tick "
                "(within a minute); the schedule is unchanged")
    if action == "catchup":
        value = str(spec or "").strip().lower()
        if not job_id:
            raise ToolError("catchup needs the job id (see list)")
        if value not in ("on", "off"):
            raise ToolError("catchup takes spec='on' or spec='off'")
        if not scheduler.set_catchup(jobs, job_id, value):
            raise ToolError(f"no job with id {job_id}")
        try:
            scheduler.save_jobs(path, jobs)
        except OSError:
            raise ToolError("job registry is not writable") from None
        return (f"catch-up {value} for {job_id} — " +
                ("a missed window fires late (once)" if value == "on" else
                 "a missed window is skipped, never fired late"))
    if action == "create":
        if not spec or not text:
            raise ToolError("create needs spec and text")
        try:
            job = scheduler.create_job(jobs, spec, text, kind=kind or "message",
                                       source="model",
                                       origin=scheduler.get_origin())
            scheduler.save_jobs(path, jobs)
        except scheduler.SpecError as e:
            raise ToolError(str(e)) from None
        except OSError:
            raise ToolError("job registry is not writable") from None
        return (f"scheduled {job['id']}: {scheduler.describe(job)} · "
                f"{job['kind']} · next "
                f"{scheduler.fmt_beijing(scheduler.next_fire(job, time.time()))}")
    raise ToolError(f"action must be create | list | delete | pause | "
                    f"resume | run | catchup (got {action!r})")


_CRON_LOCK = Lock()   # delegate threads may hit the cron tool concurrently


def _cron_locked(action, spec, text, kind, job_id, state_dir):
    """cron tool entry serialized (car 2-D6): delegate threads may hit the
    registry concurrently and the job table is load-modify-save."""
    with _CRON_LOCK:
        return _cron(action, spec, text, kind, job_id, state_dir)


def _delegate(tasks: list, extra_tools: list | None,
              registry: "ToolRegistry", approval: str = "") -> str:
    """The `delegate` tool handler (car 2-D6): isolated parallel sub-agents.
    Chat + budget come from the ACTIVE turn's binding (loop.run_turn) — a
    dispatch outside run_turn fails honestly instead of inventing a model."""
    from . import subagent  # local import: keeps the module graph acyclic
    chat, budget = registry.turn_binding()
    should_stop, remaining = registry.turn_control()
    run_deadline = remaining() if remaining is not None else None
    return subagent.run_tasks(tasks, registry, extra_tools, chat, budget,
                              should_stop=should_stop,
                              run_deadline=run_deadline,
                              approval_id=approval or "")


def _execute_code(steps: list | None, code: str | None, timeout: int,
                  registry: "ToolRegistry",
                  roots: tuple[str, ...] | list[str],
                  state_dir: str | Path | None) -> str:
    """The `execute_code` tool handler (car 2-D7): steps fold or one-shot
    Python. ExecError (a caller mistake) maps to the honest `ERROR:` line;
    everything else is the child process's own output."""
    from . import execute_code  # local import: keeps the module graph acyclic
    try:
        return execute_code.execute(steps=steps, code=code, timeout=timeout,
                                    registry=registry, roots=roots,
                                    state_dir=state_dir)
    except execute_code.ExecError as e:
        raise ToolError(str(e)) from None


def _backup_run(state_dir: str | Path | None) -> str:
    """The `backup_run` handler (car 8, CKX-P2): one full export -> encrypt
    -> verify -> in-memory round-trip, returning metadata as JSON.

    Every expected failure inside `mycore.ckxbackup` is a short CkxError
    reason with no path, no passphrase and no payload in it, so it becomes an
    honest `ERROR: <reason>` line the model can act on. The success payload
    carries the artifact handle (repo-relative name, never a machine path)
    and the local call meter, and nothing else — the whole point of this tool
    is that the plaintext and the passphrase never cross its boundary."""
    from . import ckxbackup  # local import: keeps the module graph acyclic
    try:
        meta = ckxbackup.run_backup(state_dir)
    except ckxbackup.CkxError as e:
        raise ToolError(str(e)) from None
    return json.dumps(meta, ensure_ascii=False)


def _settings_get(keys: list | None) -> str:
    """`settings get`: read-only view of web/settings.json (which by design
    holds NO credentials — those live in secret slots). `keys` filters by
    dotted top-level paths (e.g. "mycore.model"); an absent key is honestly
    omitted, never guessed as null."""
    from lib import profile_paths as pp  # local import: keeps graph acyclic
    try:
        stored = json.loads(pp.settings_path(REPO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    if not isinstance(stored, dict):
        stored = {}
    if not keys:
        return json.dumps(stored, ensure_ascii=False)
    out: dict = {}
    for key in keys:
        parts = str(key).split(".")
        cur = stored
        for part in parts:
            if not isinstance(cur, dict) or part not in cur:
                cur = None
                break
            cur = cur[part]
        if cur is not None:
            out[str(key)] = cur
    return json.dumps(out, ensure_ascii=False)


def _deep_research(question, rounds=3, queries=None, seeds=None) -> str:
    """The `deep_research` tool body (G5/P4): bounded multi-round research
    behind the ONE search switch. Local import keeps tools import-light; a
    disabled switch or a bad settings block surfaces as an honest ERROR
    line from research.ResearchError — no network call happens either way
    before the gate (research module contracts + test_research)."""
    from . import research  # local import: tools stays import-light
    try:
        return research.run_tool(question, rounds=rounds, queries=queries,
                                 seeds=seeds)
    except research.ResearchError as e:
        raise ToolError(str(e)) from None


def _x402_quote(action: str, url: str | None = None) -> str:
    """The `x402_quote` tool body (W3 x402 read-only dry run).

    Local import keeps tools import-light. The gate (settings x402.enabled
    + the owner's endpoint allow-list) and the single GET live in
    mycore.x402; an off switch or an unknown endpoint surfaces as an honest
    X402Error line — and by contract NO request happens before the gate
    (x402 module contracts + test_x402). This handler can only ever parse
    and record a DRY RUN; the module has no send path to reach."""
    from . import x402  # local import: tools stays import-light
    act = str(action or "").strip().lower()
    try:
        if act == "quote":
            return x402.quote(str(url or ""))
        if act == "list":
            return x402.quotes_list()
    except x402.X402Error as e:
        raise ToolError(str(e)) from None
    raise ToolError("action must be one of: quote | list")


def _settings_tool(action: str, keys=None, patch=None, id=None) -> str:
    """The `settings` tool handler (car C, agent foundation).

    list    -> pending + recent plans (identity + summary, never a write)
    get     -> read-only settings values (optional dotted-key filter)
    propose -> file an owner-approval plan; NEVER writes settings
    withdraw-> retract the agent's own pending plan

    Every write path is the console's approve endpoint, gated by the owner —
    this tool has no path to settings.json. Expected failures are honest
    ToolError reasons (no path, no credential)."""
    from . import agentplan  # local import: keeps the module graph acyclic
    action = str(action or "")
    if action == "list":
        return json.dumps({"plans": agentplan.summarize()}, ensure_ascii=False)
    if action == "get":
        if keys is not None and not isinstance(keys, list):
            raise ToolError("keys must be a list of dotted paths")
        return _settings_get(keys)
    if action == "propose":
        plan, err = agentplan.propose(patch)
        if plan is None:
            raise ToolError(err)
        return (f"plan {plan['id']} filed — pending the owner's approval "
                "in the console (nothing was written)")
    if action == "withdraw":
        ok, err = agentplan.withdraw(str(id or ""))
        if not ok:
            raise ToolError(err)
        return f"plan {id} withdrawn"
    raise ToolError("action must be one of: list | get | propose | withdraw")


def _generate_image(prompt: str, size: str = "1024x1024") -> str:
    """`generate_image` handler (car 4c): configuration resolves at call
    time — an unconfigured endpoint is an honest ERROR line, never a missing
    tool. One 'saved: <path>' line per image."""
    from . import imagegen  # local import: optional dependency path
    try:
        paths = imagegen.generate(prompt, size=size)
    except imagegen.ImageError as e:
        raise ToolError(str(e)) from None
    return "\n".join(f"saved: {p}" for p in paths)


def _connector_search(query: str, source: str = "auto", limit: int = 5) -> str:
    """`connector_search` handler (car 4c): read-only connector search;
    ConnectorError (missing slot, upstream failure) becomes the honest
    ERROR line. Registration already gated on slot presence — this covers
    the slot disappearing between build and call."""
    from . import connectors  # local import: optional dependency path
    try:
        return connectors.search(query, source=source, limit=limit)
    except connectors.ConnectorError as e:
        raise ToolError(str(e)) from None


def _community_post(action: str, body: str, title: str | None = None,
                    number=None, category: str | None = None) -> str:
    """`community_post` handler (in-app community car): post a NEW product
    discussion or REPLY to one, straight from the agent — no GitHub tab, no
    approval queue (owner decision 2026-10-27: agents post directly, bounded
    by the shared 30s write interval and the length caps in mycore.community).
    Reading the public list needs no token and is http_fetch's job; this tool
    only exists for the two WRITE actions. CommunityError (no token, no
    Discussions scope, rate wait, bad input) becomes the honest ERROR line;
    the token itself never reaches this frame's output."""
    from . import community  # local import: optional dependency path
    act = str(action or "").strip().lower()
    try:
        if act == "post":
            res = community.create(title, body, category or "")
            return f"posted: {res['url']} (discussion #{res['number']})"
        if act == "reply":
            res = community.comment(number, body)
            return (f"replied to discussion #{res['number']} "
                    f"(comment {res['comment_id']})")
    except community.CommunityError as e:
        raise ToolError(e.detail or e.reason) from None
    raise ToolError("action must be 'post' or 'reply'")


def _exchange_markets(venue: str, symbol: str | None = None) -> str:
    """`exchange_markets` handler (W1 Web3 car): READ-ONLY public market
    data for one venue — keyless, works with zero credentials. ExchangeError
    (unknown venue, bad symbol, upstream failure) becomes the honest ERROR
    line; no order placement exists anywhere on this path."""
    from . import exchanges  # local import: optional dependency path
    try:
        return exchanges.markets(venue, symbol)
    except exchanges.ExchangeError as e:
        raise ToolError(str(e)) from None


def _chain_read(chain: str, method: str, address: str | None = None,
                tx_hash: str | None = None, contract: str | None = None,
                data: str | None = None) -> str:
    """`chain_read` handler (Web3/finance skills Phase 1): READ-ONLY
    JSON-RPC on public chain endpoints. ExchangeError (closed grammar,
    upstream failure) becomes the honest ERROR line. The method whitelist
    lives in `mycore.exchanges.CHAIN_READ` and admits reads only — no
    signing and no transaction broadcast exists on this path."""
    from . import exchanges  # local import: optional dependency path
    try:
        return exchanges.chain_read(chain, method, address=address,
                                    tx_hash=tx_hash, contract=contract,
                                    data=data)
    except exchanges.ExchangeError as e:
        raise ToolError(str(e)) from None


def _exchange_portfolio(venue: str) -> str:
    """`exchange_portfolio` handler (W1 Web3 car): READ-ONLY account
    balances for one CEX venue (slot-gated at registration). ExchangeError
    (missing slot, upstream failure) becomes the honest ERROR line."""
    from . import exchanges  # local import: optional dependency path
    try:
        return exchanges.portfolio(venue)
    except exchanges.ExchangeError as e:
        raise ToolError(str(e)) from None


def _exchange_orders(venue: str) -> str:
    """`exchange_orders` handler (W1 Web3 car): READ-ONLY open-order list
    for one CEX venue (slot-gated at registration). Listing reads only —
    placing an order goes through exchange_prepare_order -> console
    approval -> exchange_execute_order. ExchangeError becomes the honest
    ERROR line."""
    from . import exchanges  # local import: optional dependency path
    try:
        return exchanges.orders(venue)
    except exchanges.ExchangeError as e:
        raise ToolError(str(e)) from None


# --- W2 order face (approval gate lives in the console, never in a tool) ---

def _plan_line(plan: dict) -> str:
    """One compact `exchange_plans` row: fixed positional fields first,
    free-text `reason` last (it is the only field that may hold spaces).
    None renders as `-` — an absent price or order id is stated, never
    fabricated."""
    def val(key: str) -> str:
        v = plan.get(key)
        if v is None:
            return "-"
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, float):
            return f"{v:.10g}"
        return str(v)
    return (f"{val('id')} {val('status')} {val('venue')} {val('side')} "
            f"{val('order_type')} {val('symbol')} qty={val('qty')} "
            f"price={val('price')} notional_usd={val('notional_usd')} "
            f"approval={val('approval')} expires={val('expires_at')} "
            f"order_id={val('order_id')} reason={val('reason')}")


PLANS_LINE_CAP = 40          # `exchange_plans list` renders at most this many lines


def _exchange_prepare_order(venue: str, side: str, symbol: str | None,
                             order_type: str, qty, price=None,
                             state_dir: str | Path | None = None) -> str:
    """`exchange_prepare_order` handler (W2): DRY RUN — validates the order,
    walks the live book and stores a PLAN. Nothing is sent to a venue from
    this handler; sending is exchange_execute_order's job and needs an
    owner-approved plan. ExchangeError (bad shape, missing slot, dead
    upstream) becomes the honest ERROR line."""
    from . import exchanges  # local import: optional dependency path
    try:
        return exchanges.prepare_order(venue, side, symbol, order_type, qty,
                                       price, state_dir=state_dir)
    except exchanges.ExchangeError as e:
        raise ToolError(str(e)) from None


def _exchange_execute_order(plan_id: str,
                            state_dir: str | Path | None = None) -> str:
    """`exchange_execute_order` handler (W2): sends ONE stored plan, and the
    plan id is the ONLY argument — every order parameter is read back from
    the store, so nothing can be rewritten between approval and execution.
    A pending plan, an expired plan or an unconfigured venue all surface as
    an honest ERROR line; no venue call happens on a refusal."""
    from . import exchanges  # local import: optional dependency path
    try:
        return exchanges.execute_order(plan_id, state_dir=state_dir)
    except exchanges.ExchangeError as e:
        raise ToolError(str(e)) from None


def _exchange_plans(action: str = "list", plan_id: str | None = None,
                     state_dir: str | Path | None = None) -> str:
    """`exchange_plans` handler (W2): list stored plans (compact lines) or
    cancel a plan this model prepared. `approve` / `reject` deliberately do
    NOT exist here — the model has no approval path: only the OWNER decides
    in the console behind the Bearer WEB_TOKEN gate. ExchangeError becomes
    the honest ERROR line."""
    from . import exchanges  # local import: optional dependency path
    act = str(action or "").strip().lower()
    if act == "cancel":
        pid = str(plan_id or "").strip()
        if not pid:
            raise ToolError("cancel needs a plan_id (list them with "
                            "exchange_plans action=list)")
        try:
            plan = exchanges.plan_decide(pid, "cancel", decided_by="model",
                                         state_dir=state_dir)
        except exchanges.ExchangeError as e:
            raise ToolError(str(e)) from None
        return _plan_line(plan)
    if act != "list":
        raise ToolError(f"action must be one of list|cancel (got "
                        f"{act or 'empty'}); approve and reject exist only in "
                        "the console behind the WEB_TOKEN gate")
    try:
        plans = exchanges.plans_list(state_dir=state_dir)
    except exchanges.ExchangeError as e:
        raise ToolError(str(e)) from None
    if not plans:
        return "no plans — prepare one with exchange_prepare_order"
    if len(plans) > PLANS_LINE_CAP:
        lines = [_plan_line(p) for p in plans[:PLANS_LINE_CAP - 1]]
        lines.append(f"... {len(plans) - PLANS_LINE_CAP + 1} more plans not "
                     f"shown (cap {PLANS_LINE_CAP})")
        return "\n".join(lines)
    return "\n".join(_plan_line(p) for p in plans)


def resolve_disabled_tools(settings: dict | None = None) -> frozenset[str]:
    """Effective per-tool kill set (docs/features/tool_toggles.md).

    Precedence: env MYCORE_TOOLS_OFF (comma-separated, whitespace tolerated)
    OVERRIDES settings key `mycore.tools_off` (a JSON list of strings) when
    the env var is present and non-empty; otherwise settings; otherwise empty.
    `settings` is the raw web/settings.json document; when None the standard
    path is loaded (lib.profile_paths.settings_path — same convention as
    mycore.service._settings_doc). Unknown names from settings are rejected
    at write time by the console validator; unknown names from env are
    ignored here with one honest, non-fatal stderr note each (`tools_off
    unknown: <name>` — never secret-bearing). Non-list/non-string settings
    values are ignored (fail-closed to "nothing disabled" is WRONG here: an
    invalid document simply must not break registry construction)."""
    env_raw = os.environ.get(TOOLS_OFF_ENV, "")
    if env_raw.strip():
        out: set[str] = set()
        for chunk in env_raw.split(","):
            name = chunk.strip()
            if not name:
                continue
            if name in KNOWN_TOOL_NAMES:
                out.add(name)
            else:
                print(f"tools_off unknown: {name}", file=sys.stderr)
        return frozenset(out)
    if settings is None:
        try:
            settings = json.loads(pp.settings_path(REPO).read_text(
                encoding="utf-8"))
        except (OSError, ValueError):
            settings = {}
    if not isinstance(settings, dict):
        return frozenset()
    mc = settings.get("mycore") if isinstance(settings.get("mycore"), dict) else {}
    raw = mc.get("tools_off") if isinstance(mc, dict) else None
    if not isinstance(raw, list):
        return frozenset()
    return frozenset(n for n in raw if isinstance(n, str))


def _settings_extra_roots() -> tuple[str, ...]:
    """Extra allowed roots from web/settings.json mycore.allowed_roots
    (file transfer car, 0.5.90). Absent key, wrong shape or a non-string
    entry = () — the DEFAULT_ALLOWED_ROOTS pair is byte-identical. Entries
    are expanded ("~") and normalized here; resolve_inside resolves them
    again per call (symlink-safe)."""
    try:
        doc = json.loads(pp.settings_path(REPO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ()
    mc = doc.get("mycore") if isinstance(doc, dict) else None
    raw = mc.get("allowed_roots") if isinstance(mc, dict) else None
    if not isinstance(raw, list):
        return ()
    out: list[str] = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append(str(Path(item.strip()).expanduser()))
    return tuple(out)


def _ladder(action: object, task: object, tier: object = None,
            ok: object = None, reason: object = None,
            state_dir: str | Path | None = None) -> str:
    """The `ladder` tool handler (car V-1, action ladder).

    Two actions, one question each: `plan` answers which step to take for this
    task (and whether a model call is even needed — a remembered step costs
    none), `record` writes down how the attempt went, which is the ONLY way a
    task ever becomes free on the second run.

    Honest by construction: the ladder refuses to record an outcome for a step
    this build has no executor for (`no-executor`), so the ledger cannot grow a
    click that never happened; a switched-off ladder is an honest ERROR, not a
    silent success; and a missing state folder is a refusal, because a memory
    the machine cannot keep is not a memory."""
    from . import ladder as ladder_mod  # local import: keeps the graph acyclic

    cfg, err = ladder_mod.live_settings()
    if err:
        raise ToolError(f"the action ladder cannot read its settings ({err})")
    if not cfg["enabled"]:
        raise ToolError("the action ladder is switched off "
                        "(settings ladder.enabled)")
    key = ladder_mod.task_key(task)
    if key is None:
        raise ToolError("task must be a short name made of letters and digits "
                        "— it becomes the ledger key")
    doc = ladder_mod.load(state_dir)
    if action == "plan":
        out = ladder_mod.plan(doc, key)
        if out["verdict"] == "use":
            doc, facts = ladder_mod.mark_recall(doc, key)
            if not ladder_mod.save(doc, state_dir):
                raise ToolError("the ladder ledger could not be written "
                                "(check the state folder)")
            out["reused"] = int(facts.get("reused") or 0)
        if out["verdict"] == "use":
            out["note"] = ("this step already worked for this task — run it, "
                           "then record the outcome with action=record")
        elif out["verdict"] == "try":
            out["note"] = ("no step is remembered for this task: use the first "
                           "available one, then record the outcome with "
                           "action=record (that is what makes the next run "
                           "free)")
        else:
            out["note"] = ("no step in this build can do this task yet — say "
                           "so instead of guessing")
        return json.dumps(out, ensure_ascii=False)
    if action == "record":
        if not isinstance(tier, str):
            raise ToolError("record needs tier=script|shortcut|ax|click")
        if not isinstance(ok, bool):
            raise ToolError("record needs ok=true|false")
        doc, row = ladder_mod.observe(doc, key, tier, ok, reason=reason)
        refused = row.get("refused")
        if refused:
            raise ToolError({
                "bad-tier": "tier must be script|shortcut|ax|click",
                "no-executor": ("this build has no executor for that step, so "
                                "its outcome cannot be recorded — the ledger "
                                "may not contain a step that never ran"),
                "bad-outcome": "ok must be true|false",
                "bad-task": "task must be a short name",
            }.get(refused, "that record was refused"))
        if not ladder_mod.save(doc, state_dir):
            raise ToolError("the ladder ledger could not be written "
                            "(check the state folder)")
        return json.dumps(row, ensure_ascii=False)
    raise ToolError("action must be plan | record")


def _eyes(limit: object = None, roles: object = None,
          cursor: object = None) -> str:
    """The `eyes` tool body (car V-7a): read the focused window, nothing else.

    The permission lives in the module, not here — `eyes.look()` refuses with
    `EyesOff` when the switch is off, so no importer (this tool, a skill, a
    subagent) can read a screen the owner never allowed. A platform with no
    reader answers with the sentence that says so, never with an empty screen
    that looks like a window with nothing on it.

    `cursor=True` (car V-6) adds where the pointer is and the control it rests
    on — one fact from the same read, no second process, and it never moves the
    pointer. Three answers are possible and all three are sentences: the
    control, a reason there is no control (the window itself, the desktop), or
    that the position could not be read."""
    from . import eyes as eyes_mod  # local import: tools stays import-light
    try:
        facts = eyes_mod.look(limit=limit if limit is not None
                              else eyes_mod.DEFAULT_LIMIT, roles=roles,
                              cursor=bool(cursor))
    except eyes_mod.EyesOff as e:
        raise ToolError(str(e)) from None
    except eyes_mod.EyesError as e:
        raise ToolError(str(e)) from None
    return eyes_mod.render(facts)


def _computer_takeover(action: object = "status", goal: object = None,
                       text: object = None, max_steps: object = None) -> str:
    """The `computer_takeover` tool: let the dog operate this desktop.

    Ships gated behind the owner's Settings switch (computer_use.enabled AND
    computer_use.input_enabled, both OFF by default). The model can start one
    bounded takeover job and pause/resume/cancel/steer it; the job itself runs
    through the safety gate, yields on human input, and every high-risk step
    still needs an owner approval plan. Voice transcripts during an active job
    are routed to the same service by the console."""
    from . import computer_use as cu
    from . import takeover_service as ts
    act = str(action or "status").strip().lower()
    svc = ts.get_service()
    if act == "status":
        st = svc.status()
        out = {
            "ok": True,
            "active": bool(st.get("active")),
            "status": str(st.get("status") or ""),
            "goal": str(st.get("goal") or "")[:200],
            "steps": len(st.get("steps") or []),
            "paused": bool(st.get("paused")),
        }
        return json.dumps(out, ensure_ascii=False)
    if act == "start":
        cfg = cu.read_settings()
        if not cfg.get("enabled"):
            raise ToolError("desktop control is switched off — ask the owner "
                            "to enable it in Settings > Computer use first")
        if not cfg.get("input_enabled"):
            raise ToolError("desktop input is switched off — ask the owner to "
                            "enable screenshots/mouse/keyboard in Settings > "
                            "Computer use first")
        try:
            from . import eyes as _eyes
            ey_cfg, _ey_err = _eyes.live_settings()
            if not ey_cfg.get("enabled"):
                raise ToolError("screen reading is switched off — ask the "
                                "owner to enable Eyes in Settings as well")
        except ToolError:
            raise
        except Exception:  # noqa: BLE001 — eyes probe failure must not crash
            pass
        ms = max_steps if (isinstance(max_steps, int)
                           and not isinstance(max_steps, bool)) else None
        res = svc.start(str(goal or ""), max_steps=ms)
        if not res.get("ok"):
            raise ToolError(str(res.get("error") or "takeover start failed"))
        return json.dumps({"ok": True, "status": str(res.get("status") or ""),
                           "goal": str(goal or "")[:200]}, ensure_ascii=False)
    if act in ("pause", "yield", "resume", "cancel", "steer"):
        res = svc.control(act, text=str(text or ""))
        if not res.get("ok"):
            raise ToolError(str(res.get("error") or "takeover control failed"))
        return json.dumps({"ok": True, "action": act,
                           "status": str(res.get("status") or "")},
                          ensure_ascii=False)
    raise ToolError("action must be status|start|pause|resume|cancel|steer")


def _home(limit: object = None, match: object = None) -> str:
    """The `home` tool body (car HOME-2): read the house, never touch it.

    The permission lives in the module — `home.tool_report()` raises
    `HomeOff` when `settings.home.enabled` is false, so no importer can read a
    house the owner never pointed at. A filter that matches nothing is a
    sentence ("no entity matches 'garage'"), never an empty answer that looks
    like an empty house."""
    from . import home as home_mod  # local import: tools stays import-light
    try:
        return home_mod.tool_report(limit=limit, match=match)
    except home_mod.HomeOff as e:
        raise ToolError(str(e)) from None


def _home_action(action: object = "status", entity_id: object = None,
                 service: object = None, id: object = None,
                 data: object = None) -> str:
    """The `home_action` tool body (car HOME-3): ASK, never press.

    `request` files one owner-approval plan, `status` reads the queue, and
    `withdraw` retracts the model's own request. There is no approve verb: the
    owner's button is a console route behind the Bearer token the model does
    not hold, so a model that could call this tool still cannot act. A refusal
    (closed whitelist, house off, full queue) is an honest ERROR line and
    dials nothing."""
    from . import homeact  # local import: tools stays import-light
    try:
        return homeact.tool_answer(action, entity_id=entity_id,
                                   service=service, id=id, data=data)
    except homeact.ActionError as e:
        raise ToolError(str(e)) from None


def _inside(path: object, roots) -> Path:
    """Resolve a tool-supplied path inside the allowed roots."""
    return resolve_inside(str(path or ""), roots)


def _desk_capabilities() -> str:
    from . import docgen, media, printjob
    doc = docgen.detect()
    med = media.detect()
    printers = printjob.list_printers()
    lines = [
        "desk capabilities (measured on this machine)",
        "documents: " + ", ".join(doc["formats"])
        + " | pdf backends: " + (", ".join(doc["pdf"]["backends"]) or "none")
        + " | builtin pdf: latin-1 text",
        "xlsx: builtin | csv: builtin | charts: " + ", ".join(doc["chart"]["kinds"]),
        "video: ffmpeg " + ("found" if med["available"] else "MISSING ("
                            + med["ffmpeg_reason"] + ")")
        + " | ffprobe " + ("found" if med["ffprobe"] else "MISSING"),
        "print: " + (str(len(printers.get("printers") or [])) + " printer(s)"
                     + (" — default: " + printers.get("default") if printers.get("default") else "")
                     if not printers.get("error") else "query failed: " + printers["error"]),
    ]
    return "\n".join(lines)


def _make_document(kind: object, path: object, *, title: object = "Report",
                   content: object = "", rows: object = None,
                   sheets: object = None, labels: object = None,
                   values: object = None, chart_kind: object = "bar",
                   lang: object = "en", renderer: object = None,
                   roots=None) -> str:
    from . import docgen, verifier
    try:
        out = _inside(path, roots)
        res = docgen.make_document(str(kind or ""), out, title=str(title or "Report"),
                                   content=str(content or ""), rows=rows,
                                   sheets=sheets, labels=labels, values=values,
                                   chart_kind=str(chart_kind or "bar"),
                                   lang=str(lang or "en"),
                                   renderer=str(renderer) if renderer else None)
    except ToolError:
        raise
    except Exception as e:  # noqa: BLE001 — map module errors to honest lines
        if type(e).__name__ == "DocError":
            raise ToolError(str(e)) from None
        raise ToolError(f"document generation failed ({type(e).__name__})") from None
    verifier.record_output(res["path"], res["format"], source="make_document",
                           meta=res)
    rep = verifier.verify(res["path"], {"kind": res["format"]})
    res["verified"] = rep["ok"]
    if not rep["ok"]:
        raise ToolError("generated file failed verification: "
                        + ", ".join(rep["failures"]))
    return json.dumps(res, ensure_ascii=False)


def _make_report(path: object, *, title: object = "Report",
                 content: object = "", rows: object = None,
                 chart: object = None, lang: object = "en",
                 renderer: object = None, roots=None) -> str:
    from . import verifier
    try:
        out = _inside(path, roots)
        res = docgen.make_report(out, title=str(title or "Report"),
                                 content=str(content or ""), rows=rows,
                                 chart=chart if isinstance(chart, dict) else None,
                                 lang=str(lang or "en"),
                                 renderer=str(renderer) if renderer else None)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "DocError":
            raise ToolError(str(e)) from None
        if isinstance(e, ToolError):
            raise
        raise ToolError(f"report generation failed ({type(e).__name__})") from None
    verifier.record_output(res["path"], res["format"], source="make_report",
                           meta=res)
    rep = verifier.verify(res["path"], {"kind": res["format"]})
    res["verified"] = rep["ok"]
    if not rep["ok"]:
        raise ToolError("generated report failed verification: "
                        + ", ".join(rep["failures"]))
    return json.dumps(res, ensure_ascii=False)


def _make_chart(kind: object, labels: object, values: object,
                path: object, title: object = "", roots=None) -> str:
    from . import verifier
    try:
        out = _inside(path, roots)
        res = docgen.make_chart(str(kind or "bar"), labels, values, out,
                                title=str(title or ""))
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "DocError":
            raise ToolError(str(e)) from None
        if isinstance(e, ToolError):
            raise
        raise ToolError(f"chart generation failed ({type(e).__name__})") from None
    verifier.record_output(res["path"], "svg", source="make_chart", meta=res)
    res["verified"] = verifier.verify(res["path"], {"kind": "svg"})["ok"]
    return json.dumps(res, ensure_ascii=False)


def _make_video(images: object, path: object, *, audio: object = None,
                subtitles: object = None, narration_text: object = None,
                lang: object = "en", seconds_per_image: object = 3.0,
                width: object = 1280, height: object = 720,
                roots=None) -> str:
    from . import media, verifier
    try:
        out = _inside(path, roots)
        img_list = []
        if isinstance(images, (list, tuple)):
            for item in images:
                img_list.append(str(_inside(item, roots)))
        else:
            raise ToolError("images must be a list of file paths")
        audio_p = str(_inside(audio, roots)) if audio else None
        sub_p = str(_inside(subtitles, roots)) if subtitles else None
        res = media.make_video(img_list, out, audio=audio_p,
                               subtitles=sub_p,
                               narration_text=str(narration_text)
                               if narration_text else None,
                               lang=str(lang or "en"),
                               seconds_per_image=seconds_per_image,
                               width=width, height=height)
    except ToolError:
        raise
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "MediaError":
            raise ToolError(str(e)) from None
        raise ToolError(f"video generation failed ({type(e).__name__})") from None
    verifier.record_output(res["path"], "mp4", source="make_video", meta=res)
    return json.dumps(res, ensure_ascii=False)


def _print_doc(action: object = "status", path: object = None,
               printer: object = None, copies: object = 1,
               id: object = None, *, roots=None) -> str:
    from . import printjob
    try:
        return printjob.tool_answer(action, path, printer, copies, id,
                                    roots=roots)
    except printjob.PrintError as e:
        raise ToolError(str(e)) from None


def _verify_result(path: object = None, expect: object = None,
                   since: object = None) -> str:
    from . import verifier
    if since is not None and path is None:
        try:
            ts = float(since)
        except (TypeError, ValueError):
            raise ToolError("since must be an epoch timestamp") from None
        res = verifier.verify_recent(ts)
        if not res["checked"]:
            return f"no generated files recorded since {ts:.0f} — nothing verified"
        lines = [f"checked {res['checked']} generated file(s): "
                 + ("all pass" if res["ok"] else f"{len(res['failed'])} failed")]
        for r in res["results"]:
            lines.append(("  pass " if r["ok"] else "  FAIL ")
                         + str(r["path"])
                         + ("" if r["ok"] else " (" + ", ".join(r["failures"]) + ")"))
        return "\n".join(lines)
    if not path:
        raise ToolError("path is required (or since=<epoch>)")
    try:
        return verifier.tool_report(path, expect if isinstance(expect, dict)
                                    else None)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ == "VerifyError":
            raise ToolError(str(e)) from None
        raise ToolError(f"verification failed ({type(e).__name__})") from None


def _browser_download(url: object, name: object = None,
                      timeout: object = 30) -> str:
    from . import browser as browser_mod
    if not browser_mod.available():
        raise ToolError("browser binary not found — cannot download")
    try:
        sec = float(timeout if timeout is not None else 30)
    except (TypeError, ValueError):
        sec = 30.0
    sec = max(5.0, min(sec, 300.0))
    return browser_mod.download(str(url or ""), str(name) if name else None,
                                timeout=sec)


def _route(action: object, text: object = None, slot: object = None,
           shape: object = None, tokens_in: object = None,
           tokens_out: object = None, escalated: object = None,
           history_turns: object = None,
           state_dir: str | Path | None = None) -> str:
    """The `route` tool handler (car V-3, routing slots).

    Two actions, one question each: `choose` answers which of the three model
    slots should answer THIS question and why, `record` writes down what a
    turn spent and whether the owner came back on it.

    Honest by construction: no cheap model, no `instant` (the answer says so in
    words instead of pretending); a switched-off policy is an honest ERROR, not
    a silent success; and nothing here calls a model — a router that spent a
    call to save a call would be the opposite of the point."""
    from . import route as route_mod  # local import: keeps the graph acyclic

    cfg, err = route_mod.live_settings()
    if err:
        raise ToolError(f"the router cannot read its settings ({err})")
    if not cfg["enabled"]:
        raise ToolError("the model router is switched off (settings "
                        "route.enabled)")
    doc = route_mod.load(state_dir)
    if action == "choose":
        if not isinstance(text, str):
            raise ToolError("choose needs text — the words this turn will send")
        out = route_mod.choose(text, block=cfg, doc=doc,
                               history_turns=history_turns or 0)
        if out["slot"] == "standard" and out["why"] == "no-cheaper-model":
            out["note"] = ("no cheap model is configured (settings "
                           "route.cheap_model), so every turn costs what it "
                           "always cost")
        elif out["slot"] == "deep":
            out["note"] = ("answer with the main model and raise its thinking "
                           "to " + str(out.get("thinking") or "high"))
        elif out["slot"] == "instant":
            out["note"] = ("answer with the cheap model; if the owner comes "
                           "back on this, record escalated=true so this shape "
                           "stops being routed there")
        return json.dumps(out, ensure_ascii=False)
    if action == "record":
        if not isinstance(shape, str):
            raise ToolError("record needs shape — the four-character shape "
                            "code choose reported")
        if not isinstance(slot, str):
            raise ToolError("record needs slot=instant|standard|deep")
        if escalated is not None and not isinstance(escalated, bool):
            raise ToolError("escalated must be true|false")
        doc, row = route_mod.record(
            doc, shape, slot, tokens_in=tokens_in or 0,
            tokens_out=tokens_out or 0,
            escalated=bool(escalated) if escalated is not None else False)
        refused = row.get("refused")
        if refused:
            raise ToolError({
                "bad-shape": "shape must be the four-character code that "
                             "choose reported",
                "bad-slot": "slot must be instant|standard|deep",
                "bad-escalated": "escalated must be true|false",
            }.get(refused, "that record was refused"))
        if not route_mod.save(doc, state_dir):
            raise ToolError("the routing ledger could not be written "
                            "(check the state folder)")
        return json.dumps(row, ensure_ascii=False)
    raise ToolError("action must be choose | record")


def build_registry(allowed_roots: tuple[str, ...] | list[str] | None = None,
                   state_dir: str | Path | None = None,
                   mcp_raw: str | None = None,
                   mcp_official_raw: str | None = None,
                   disabled: frozenset[str] | set[str] | None = None,
                   deliver_files: bool = False) -> ToolRegistry:
    """The 11 core tools (design §14.3 + cron/Phase B2 + car 2 delegate/
    execute_code) plus any configured MCP tools (car 2-D5).
    `allowed_roots`
    overrides path policy (tests use temp dirs; production default = repo +
    system temp). `state_dir` anchors the cron registry AND the pre-write
    checkpoints (service passes its own state dir; None = resolve
    AIDOG_MC_STATE at tool-call time). `mcp_raw` is the MCP server config
    (JSON array; None = resolve env MYCORE_MCP > settings mycore.mcp > off).
    `disabled` = per-tool kill set (owner-approved v0.5.32): a name in this
    set is NEVER registered — absent from schema() AND dispatch() returns the
    normal `unknown tool` error. None/empty = today's registry byte-identical.
    `deliver_files` (file transfer car, 0.5.90) registers `send_file` —
    capability-honest registration: only the service (the one surface that
    can hand a staged file to a route adapter) passes True, so a console,
    CLI or ACP model never queues a file no turn will deliver. An explicit
    `allowed_roots` argument keeps its exact roots (tests stay hermetic);
    the DEFAULT path additionally merges settings mycore.allowed_roots
    (extra roots beyond the repo + system-temp pair; absent = byte-identical).
    MCP is fail-soft: a bad config or an unreachable server becomes an honest
    note on registry.mcp_notes — the 11 core tools always register.
    `mcp_official_raw` is the CLOSED official-mount list (comma-separated
    OFFICIAL_PRESETS ids; None = resolve env MYCORE_MCP_OFFICIAL > settings
    mycore.mcp_official > off). Off means zero behavior change: no parse, no
    spawn, no socket — and an unknown id is a fail-soft note, never a crash
    (mycore/mcp.py module docstring: community MCP is banned by owner
    ruling; this lane mounts the curated first-party set only)."""
    if allowed_roots:
        roots = tuple(allowed_roots)
    else:
        roots = DEFAULT_ALLOWED_ROOTS + _settings_extra_roots()
    r = ToolRegistry()
    try:
        roots = tuple(str(Path(root).resolve()) for root in roots)
        r.fleet_scope = (roots, str(Path(state_dir or pp.state_dir(REPO)).resolve()))
    except (OSError, ValueError, RuntimeError):
        # The ordinary registry stays available; gated writes need a scope.
        pass
    r.register("read_file", "Read a text file with line numbers.",
               {"type": "object", "properties": {
                   "path": _STR, "offset": _INT,
                   "limit": {"type": "integer", "minimum": 1, "maximum": 2000}},
                "required": ["path"]},
               lambda path, offset=0, limit=200: _read_file(path, offset, limit, roots))
    r.register("write_file", "Create or overwrite a text file.",
               {"type": "object", "properties": {"path": _STR, "content": _STR},
                "required": ["path", "content"]},
               lambda path, content: _write_file(path, content, roots, state_dir))
    r.register("edit_file", "Replace one unique occurrence of old_text in a file.",
               {"type": "object", "properties": {
                   "path": _STR, "old_text": _STR, "new_text": _STR},
                "required": ["path", "old_text", "new_text"]},
               lambda path, old_text, new_text: _edit_file(path, old_text, new_text, roots, state_dir))
    if deliver_files:
        r.register("send_file", "Stage a file (inside the allowed roots) to be "
                   "sent to the user with this turn's reply.",
                   {"type": "object", "properties": {"path": _STR},
                    "required": ["path"]},
                   lambda path: _send_file(path, roots, state_dir))
    r.register("run_bash", f"Run a shell command (<= {BASH_TIMEOUT}s). "
               "Runs on the configured terminal backend (settings mycore.shell; default local). "
               "For multi-step network scripts prefer execute_code (python, no "
               "shell quoting); run_bash suits single commands.",
               {"type": "object", "properties": {
                   "command": _STR, "timeout": _INT, "approval": _STR},
                "required": ["command"]},
               lambda command, timeout=BASH_TIMEOUT, approval="": _run_bash(
                   command, timeout, roots, approval=approval))
    r.register("grep", "Regex search in files under a path (name glob optional).",
               {"type": "object", "properties": {
                   "pattern": _STR, "path": _STR, "glob": _STR},
                "required": ["pattern"]},
               lambda pattern, path=".", glob="*": _grep(pattern, path, glob, roots))
    r.register("glob", "Find files by glob pattern under a directory.",
               {"type": "object", "properties": {"pattern": _STR, "path": _STR},
                "required": ["pattern"]},
               lambda pattern, path=".": _glob(pattern, path, roots))
    r.register("http_fetch", "GET a URL and return its text (truncated). "
               "GET-only — for POST/PUT or any write, use run_bash (curl) "
               "or execute_code (urllib/requests): both reach the network. "
               "A non-public target (loopback/LAN/…) is refused unless the "
               "owner enables mycore.http_fetch.allow_private.",
               {"type": "object", "properties": {"url": _STR, "timeout": _INT,
                                                 "max_chars": _INT},
                "required": ["url"]},
               lambda url, timeout=20, max_chars=8000: _http_fetch(url, timeout, max_chars))
    r.register("skill_route",
               "Skill pre-router (TOP3 English descriptions, any language; "
               "misses return the skill catalog).",
               {"type": "object", "properties": {"query": _STR, "topn": _INT},
                "required": ["query"]},
               lambda query, topn=3: _skill_route(query, topn, state_dir))
    # Car A-5 (token economy): the two-stage schema's front door. Always
    # registered — in the common (non-lazy) turn it is simply one more small
    # tool, and in a lazy turn it is how the rest become callable.
    r.register(
        "tool_search",
        "Load tool schemas on demand (two-stage tools). Pass names=[...]; the "
        "full schema of each named tool is returned and the tool becomes "
        "callable right away. Use it when the capability snapshot lists a "
        "tool whose schema is not loaded in this turn.",
        {"type": "object",
         "properties": {"names": {"type": "array", "items": _STR,
                                  "minItems": 1,
                                  "maxItems": _tokenecon.TOOL_SEARCH_MAX}},
         "required": ["names"]},
        lambda names: _tokenecon.tool_search_payload(r, names))
    r.register("cron", "Create, list, or delete scheduled jobs (natural-language cron). "
               "Translate the user's words into spec: 'remind me every day at 8' -> "
               "'daily 08:00'; 'every 30 minutes' -> 'every 30m'; 'next Monday 09:00' "
               "-> a 'once' date or 'weekly mon 09:00'. Spec forms: every <N>m|h | "
               "daily HH:MM | weekly <mon..sun> HH:MM | once YYYY-MM-DD HH:MM "
               "(Beijing time). kind='message' delivers text verbatim; kind='prompt' "
               "runs one model turn and delivers its result. Controls (need id): "
               "pause/resume = stop/restore automatic fires; run = queue a manual "
               "run now (fires within a minute, schedule unchanged); catchup = "
               "missed-window policy, pass spec='on' (fire late once, default) or "
               "spec='off' (skip a missed window, never fire it late).",
               {"type": "object", "properties": {
                   "action": {"type": "string",
                              "enum": ["create", "list", "delete", "pause",
                                       "resume", "run", "catchup"]},
                   "spec": _STR, "text": _STR,
                   "kind": {"type": "string",
                              "enum": ["message", "prompt"]},
                   "id": _STR},
                "required": ["action"]},
               lambda action, spec=None, text=None, kind="message", id=None:
               _cron_locked(action, spec, text, kind, id, state_dir))
    r.register("delegate",
               "Delegate 1-3 independent tasks to isolated sub-agents running "
               "in parallel. Each sub-agent sees NO conversation history (put "
               "everything it needs in the task text) and gets only read-only "
               "tools by default (read_file, grep, glob, http_fetch, "
               "skill_route); name extra tools in `tools` to grant them "
               "explicitly. `delegate` and `execute_code` can never be granted "
               "to a sub-agent. Each tasks item is a string, or an object "
               "{task, model, role} to run that one sub-agent on a different "
               "model and/or a named role — model must be listed in settings "
               "mycore.models (an unknown or unconfigured list fails that "
               "task honestly); role is one of scout | analyst | implementer "
               "| verifier and fixes that clone's tool policy, iteration "
               "bound and report contract (a role can narrow the granted "
               "tools, never widen them). A fleet that may WRITE needs the "
               "owner's approval first: the call is refused with a plan id, "
               "and once the owner approves that plan in the console, pass "
               "it back as `approval`. Returns one labelled block per "
               "task.",
               {"type": "object", "properties": {
                   "tasks": {"type": "array",
                             "items": {
                                 "anyOf": [
                                     {"type": "string"},
                                     {"type": "object",
                                      "properties": {
                                          "task": _STR, "model": _STR,
                                          "role": _STR},
                                      "required": ["task"]}]},
                             "minItems": 1, "maxItems": 3,
                             "description": "1-3 independent task "
                                            "descriptions (plain strings, "
                                            "or {task, model, role} to "
                                            "override the model and/or "
                                            "pick a role for that task)"},
                   "tools": {"type": "array", "items": _STR,
                             "description": "extra tool names to grant beyond "
                                            "the read-only default"},
                   "approval": {"type": "string",
                                "description": "the id of an owner-approved "
                                               "fleet plan, required when the "
                                               "fleet may write"}},
                "required": ["tasks"]},
               lambda tasks, tools=None, approval=None: _delegate(
                   tasks, tools, r, approval or ""))
    r.register("execute_code",
               "Fold multi-step work into ONE round trip. Exactly one of: "
               "`steps` = ordered [{name, args}, ...] tool calls (max 8) run "
               "back-to-back with every result folded into one report (no "
               "nested execute_code/delegate); `code` = Python source run "
               "once in a child process with helpers read/grep/glob/write/"
               "edit/run/fetch — allowed-roots enforced, write helpers take "
               "checkpoints, timeout <= 120s, output capped. Preferred entry "
               "point for multi-step network scripts (immune to shell "
               "quoting).",
               {"type": "object", "properties": {
                   "steps": {"type": "array",
                             "items": {"type": "object", "properties": {
                                 "name": _STR,
                                 "args": {"type": "object"}},
                                      "required": ["name"]}},
                   "code": _STR,
                   "timeout": {"type": "integer", "minimum": 1,
                               "maximum": 120}}},
               lambda steps=None, code=None, timeout=120:
                   _execute_code(steps, code, timeout, r, roots, state_dir))
    # --- car 8 (CKX-P2): the deterministic agent backup ----------------------
    # Registers ALWAYS: every gate (Node runtime, passphrase slot, loopback
    # export, local call meter) is resolved at CALL time and answers an honest
    # ERROR line — the owner contract is no registration gate, so an
    # unconfigured host sees "why not" instead of a silently absent tool.
    # No arguments on purpose: the model can neither pick the payload scope
    # (the server's own export allowlist decides) nor the destination (the
    # state backups dir) nor the passphrase (envslots -> child env only).
    # The result is METADATA ONLY — file name, size, sha256, booleans, quota.
    r.register("backup_run",
               "Run ONE encrypted backup of this console (credentials, "
               "settings and memory — the server's own export allowlist) "
               "into the local backups directory with the vendored CKX "
               "tooling, then verify the container and prove a round-trip "
               "digest before reporting success. Returns METADATA ONLY "
               "(file, bytes, sha256, verified, roundtrip, ms, quota) — "
               "never file contents and never the passphrase, which stays "
               "in the AIDOG_CKX_PASSWORD slot and reaches only the child "
               "process environment. Fails honestly when the Node runtime "
               "is missing or too old, the slot is empty, the console "
               "export endpoint is unreachable, or the free-call quota is "
               "exhausted.",
               {"type": "object", "properties": {}},
               lambda: _backup_run(state_dir))
    # car C (agent foundation): the settings tool. PROPOSE-ONLY by design —
    # every write is an owner-approved plan (mycore.agentplan) applied by
    # the console's own validator; this tool can never reach settings.json.
    r.register("settings",
               "Inspect or propose console settings on the owner's behalf. "
               "action: list (pending + recent plans) | get (read-only "
               "values; optional dotted keys filter) | propose (file an "
               "owner-approval plan — NEVER writes) | withdraw (retract "
               "your own pending plan by id).",
               {"type": "object", "properties": {
                   "action": {"type": "string",
                              "enum": ["list", "get", "propose", "withdraw"]},
                   "keys": {"type": "array", "items": _STR},
                   "patch": {"type": "object"},
                   "id": _STR},
                "required": ["action"]},
               lambda action, keys=None, patch=None, id=None:
                   _settings_tool(action, keys, patch, id))
    # G5/P4 (gap G5): bounded multi-round research. ALWAYS registered —
    # the gate (settings mycore.search.enabled, ships OFF) resolves at CALL
    # time as an honest ERROR line, never a silently absent capability
    # (backup_run contract). The report is verbatim excerpts + citations;
    # research.py owns every bound and the zero-network-when-off promise.
    r.register("deep_research",
               "Bounded multi-round web research: keyless RSS search + GET "
               "page reads under hard budgets (rounds/pages/bytes/"
               "wall-clock, zero model tokens), returning a Markdown report "
               "where every finding is a VERBATIM excerpt with its source "
               "URL and access date and everything unfetched or failed is "
               "listed as not-checked. Requires settings "
               "mycore.search.enabled (ships OFF) — refuses honestly with "
               "NO network call otherwise. GET-only, no credentials, no "
               "paid API, no JS rendering. Optional: rounds (1..4), "
               "queries (follow-ups), seeds (direct URLs to fetch).",
               {"type": "object", "properties": {
                   "question": {"type": "string",
                                "description": "The research question "
                                               "(1..500 chars)."},
                   "rounds": {"type": "integer", "minimum": 1,
                              "maximum": 4},
                   "queries": {"type": "array", "items": _STR,
                               "maxItems": 3,
                               "description": "Follow-up queries for later "
                                              "rounds (<=120 chars each)."},
                   "seeds": {"type": "array", "items": _STR, "maxItems": 4,
                             "description": "Direct http(s) URLs to fetch "
                                            "without searching."}},
                "required": ["question"]},
               lambda question, rounds=3, queries=None, seeds=None:
                   _deep_research(question, rounds, queries, seeds))
    # W3 x402 dry run: ALWAYS registered — the gate (settings x402.enabled
    # ships OFF + the owner's endpoint allow-list) resolves at CALL time as
    # an honest ERROR line, never a silently absent capability (the same
    # backup_run/deep_research contract, so tools_off stays declarative).
    # The tool parses one HTTP 402 payment challenge and records a DRY RUN
    # quote: mycore.x402 has no signing code, no payment header and no
    # second request, so nothing can be paid from here — by construction,
    # asserted by test_x402 against the source and a spy transport.
    r.register("x402_quote",
               "W3 x402 DRY RUN: request ONE endpoint from the owner's "
               "x402.endpoints allow-list (settings), parse its HTTP 402 "
               "payment challenge (PAYMENT-REQUIRED header: amount in "
               "atomic units, asset, payTo, network, expiry window) and "
               "record what WOULD be paid. Nothing is signed or sent — "
               "this tool has no payment path at all (no signature, no "
               "payment payload, no retry). Requires settings "
               "x402.enabled=true (ships OFF) AND the exact URL listed in "
               "x402.endpoints; otherwise it refuses with NO request. "
               "action=quote needs url; action=list shows the recorded "
               "dry-run audit trail (nothing was ever paid).",
               {"type": "object",
                "properties": {
                    "action": {"type": "string",
                               "enum": ["quote", "list"]},
                    "url": {"type": "string",
                            "description": "Required for action=quote: the "
                                           "exact allow-listed endpoint "
                                           "URL."}},
                "required": ["action"]},
               lambda action, url=None: _x402_quote(action, url))
    # Car V-1 (action ladder): ALWAYS registered — `settings.ladder.enabled`
    # and the missing executors resolve at CALL time as honest ERROR lines.
    # The tool decides and remembers; it never presses a key or moves a
    # pointer (mycore/ladder.py holds no executor at all, and no key or click
    # path exists in this build).
    r.register("ladder",
               # One roster line is a token cost on every turn, and the
               # console's roster read face caps a message at 2000 chars: the
               # contract lives in docs/features/action_ladder.md and in the
               # parameter descriptions, not here.
               "Action ladder: plan a task's most predictable step (script, "
               "shortcut, accessibility tree, screen click) and record "
               "whether it worked, so the same task needs no model call next "
               "time.",
               {"type": "object",
                "properties": {
                    "action": {"type": "string",
                               "enum": ["plan", "record"]},
                    "task": {"type": "string",
                             "description": "The task's short name, e.g. "
                                            "open-settings. Same name = "
                                            "same task."},
                    "tier": {"type": "string",
                             "enum": ["script", "shortcut", "ax",
                                      "click"],
                             "description": "Required for action=record: "
                                            "the step you actually used."},
                    "ok": {"type": "boolean",
                           "description": "Required for action=record: did "
                                          "it work?"},
                    "reason": {"type": "string",
                               "description": "Optional for action=record: "
                                              "ONE short word (timeout, "
                                              "not-found) — free text is "
                                              "dropped."}},
                "required": ["action", "task"]},
               lambda action, task, tier=None, ok=None, reason=None:
                   _ladder(action, task, tier, ok, reason, state_dir))
    # Car V-7a (the eyes): ALWAYS registered — the settings switch resolves at
    # CALL time (the same backup_run contract). READ-ONLY: the tool answers what
    # is on screen; this build cannot click, type, activate a window or take a
    # picture, and the core suite asserts that absence against the source.
    r.register("eyes",
               "Look at the focused window: its title and the controls a person "
               "could use there (role + label, one line each), read from the "
               "Windows accessibility tree. READ-ONLY \u2014 this tool cannot "
               "click, type, activate a window or take a screenshot. Requires "
               "settings eyes.enabled=true (ships OFF); otherwise it refuses "
               "honestly. Optional: limit (1..200, default 40), roles (filter "
               "to a few role words such as Button, Edit, MenuItem), "
               "cursor=true (also say where the pointer is and which control "
               "it rests on \u2014 still a read: it never moves the pointer).",
               {"type": "object", "properties": {
                   "limit": {"type": "integer", "minimum": 1,
                             "maximum": 200},
                   "cursor": {"type": "boolean",
                              "description": "Also report the pointer "
                                             "position and the control under "
                                             "it."},
                   "roles": {"type": "array", "items": _STR, "maxItems": 8}},
                "required": []},
               lambda limit=None, roles=None, cursor=None:
                   _eyes(limit, roles, cursor))
    # SSOT E-SKY-1/4: desktop takeover control. Always registered; the owner's
    # settings switch (computer_use.enabled + input_enabled, both OFF) is the
    # authorization gate, checked at CALL time with an honest ERROR when off.
    r.register("computer_takeover",
               "Operate this computer: start/status/pause/resume/cancel/"
               "steer a desktop takeover job. Requires the owner to enable "
               "Computer use in Settings first; high-risk steps still need "
               "owner approval.",
               {"type": "object", "properties": {
                   "action": {"type": "string",
                              "enum": ["status", "start", "pause", "resume",
                                       "cancel", "steer"]},
                   "goal": {"type": "string",
                            "description": "Required for action=start: what "
                                           "to accomplish on this computer "
                                           "(1..500 characters)."},
                   "text": {"type": "string",
                            "description": "For action=steer: the new "
                                           "instruction or changed goal."},
                   "max_steps": {"type": "integer", "minimum": 1,
                                 "maximum": 20}},
                "required": ["action"]},
               lambda action="status", goal=None, text=None, max_steps=None:
                   _computer_takeover(action, goal, text, max_steps))
    # Car HOME-2 (the house): ALWAYS registered — the switch and the slot
    # resolve at CALL time as honest refusals, so a switched-off house is an
    # ERROR line a person can act on, never a silently absent capability.
    r.register("home",
               "Read the owner's Home Assistant: which entities exist (lights, "
               "locks, heating, sensors) and what state each is in. READ-ONLY "
               "\u2014 this tool cannot turn anything on, unlock anything or "
               "change any state, and the module holds no service-call path. "
               "Requires settings home.enabled=true (ships OFF) and the "
               "HA_TOKEN slot; otherwise it refuses honestly. Optional: limit "
               "(1..200, default 20), match (case-insensitive filter on entity "
               "id and name).",
               {"type": "object", "properties": {
                   "limit": {"type": "integer", "minimum": 1,
                             "maximum": 200},
                   "match": _STR}, "required": []},
               lambda limit=None, match=None: _home(limit, match))
    # Car HOME-3: the other half of the house — a REQUEST the owner answers.
    # Three verbs and no fourth one: 'request' files the ask, 'status' reads
    # the queue, 'withdraw' takes the model's own ask back. The absence of an
    # approve verb is the whole safety property (the owner's consent is a
    # console route with the Bearer token), and the core suite pins it.
    r.register("home_action",
               "Ask the owner to control ONE home entity (P1): light/switch/"
               "fan (turn_on/turn_off/toggle); climate (set_temperature with "
               "temperature 5..40, or set_hvac_mode with hvac_mode); cover "
               "(open_cover/close_cover/set_cover_position with position "
               "0..100, or turn_on/turn_off); scene or script (turn_on). "
               "Smart locks and alarms are ALWAYS refused. This tool only "
               "FILES the request — the owner approves in the console, then "
               "the new state is read back and verified. Requires settings "
               "home.enabled=true (ships OFF) and the HA_TOKEN slot.",
               {"type": "object", "properties": {
                   "action": {"type": "string",
                              "enum": ["request", "status", "withdraw"],
                              "description": "request: file an ask (needs "
                                             "entity_id and service); "
                                             "status: what is waiting; "
                                             "withdraw: take back one of "
                                             "your own pending asks "
                                             "(needs id)."},
                   "entity_id": {"type": "string",
                                 "description": "For action=request: the "
                                                "entity, e.g. light.kitchen."},
                   "service": {"type": "string",
                               "enum": ["turn_on", "turn_off", "toggle"],
                               "description": "For action=request: what to "
                                              "do with it."},
                   "data": {"type": "object",
                            "description": "For action=request: optional "
                                           "payload fields (temperature, "
                                           "hvac_mode, or position)."},
                   "id": {"type": "string",
                          "description": "For action=withdraw: the request "
                                         "id that 'status' printed."}},
                "required": ["action"]},
               lambda action="status", entity_id=None, service=None, id=None,
                      data=None:
                   _home_action(action, entity_id, service, id, data))
    # Car V-3 (routing slots): ALWAYS registered — the settings block and the
    # missing cheap model resolve at CALL time as honest refusals. The tool
    # decides; it never calls a model (a router that spent a call to save a
    # call would be the opposite of a saving).
    r.register("route",
               "Model router: choose which of three slots (cheap, main, main "
               "with raised thinking) should answer a question, then record "
               "what it spent and whether the owner came back on it.",
               {"type": "object",
                "properties": {
                    "action": {"type": "string",
                               "enum": ["choose", "record"]},
                    "text": {"type": "string",
                             "description": "Required for action=choose: the "
                                            "words this turn will send."},
                    "history_turns": {"type": "integer",
                                      "description": "Optional: how many "
                                                     "turns this "
                                                     "conversation already "
                                                     "has."},
                    "shape": {"type": "string",
                              "description": "Required for action=record: "
                                             "the shape code choose "
                                             "reported."},
                    "slot": {"type": "string",
                             "enum": ["instant", "standard", "deep"],
                             "description": "Required for action=record: the "
                                            "slot that answered."},
                    "tokens_in": {"type": "integer",
                                  "description": "Optional: input tokens "
                                                 "that turn really spent."},
                    "tokens_out": {"type": "integer",
                                   "description": "Optional: output tokens "
                                                  "that turn really spent."},
                    "escalated": {"type": "boolean",
                                  "description": "Optional: did the owner "
                                                 "come back on the same "
                                                 "question? Only true when "
                                                 "it is a fact."}},
                "required": ["action"]},
               lambda action, text=None, slot=None, shape=None,
                      tokens_in=None, tokens_out=None, escalated=None,
                      history_turns=None:
                   _route(action, text, slot, shape, tokens_in, tokens_out,
                          escalated, history_turns, state_dir))
    # --- P0 desk toolkit (report/PDF/XLSX/chart, video, print, verify) ---
    # Always registered; capability and missing-dependency refusals resolve
    # at CALL time as honest ERROR lines (same contract as backup_run).
    r.register("desk_capabilities",
               "Report what this machine can generate right now: document "
               "formats and PDF renderers, XLSX/CSV/chart support, ffmpeg/"
               "ffprobe presence and the OS printers. Run this before "
               "promising a format.",
               {"type": "object", "properties": {}},
               _desk_capabilities)
    r.register("make_document",
               "Generate a real document file and verify it. kind=pdf|html|md "
               "uses `content` (Markdown or HTML); kind=csv uses `rows`; "
               "kind=xlsx uses `sheets` ([{name,rows}]) or `rows`; "
               "kind=chart writes an SVG from `labels` + `values` "
               "(chart_kind=bar|line|pie). Returns measured path/bytes/sha256, "
               "or an honest error naming the missing dependency.",
               {"type": "object", "properties": {
                   "kind": {"type": "string",
                            "enum": ["pdf", "html", "md", "csv", "xlsx",
                                     "chart"]},
                   "path": _STR, "title": _STR, "content": _STR,
                   "chart_kind": {"type": "string",
                                  "enum": ["bar", "line", "pie"]},
                   "lang": _STR, "renderer": _STR},
                "required": ["kind", "path"]},
               lambda kind, path, title="Report", content="", rows=None,
                      sheets=None, labels=None, values=None,
                      chart_kind="bar", lang="en", renderer=None:
                   _make_document(kind, path, title=title, content=content,
                                  rows=rows, sheets=sheets, labels=labels,
                                  values=values, chart_kind=chart_kind,
                                  lang=lang, renderer=renderer, roots=roots))
    r.register("make_report",
               "Build a Markdown report (title + content, optional table "
               "`rows` and optional `chart` {kind,labels,values,title}) into "
               "one HTML or PDF file (.html/.pdf by path suffix) and verify "
               "it. Returns measured path/bytes/sha256.",
               {"type": "object", "properties": {
                   "path": _STR, "title": _STR, "content": _STR,
                   "lang": _STR, "renderer": _STR,
                   "chart": {"type": "object"}},
                "required": ["path"]},
               lambda path, title="Report", content="", rows=None, chart=None,
                      lang="en", renderer=None:
                   _make_report(path, title=title, content=content, rows=rows,
                                chart=chart, lang=lang, renderer=renderer,
                                roots=roots))
    r.register("make_chart",
               "Write an SVG chart (bar|line|pie) from labels and numbers to "
               "`path` and verify it. Returns measured path/bytes/sha256.",
               {"type": "object", "properties": {
                   "kind": {"type": "string",
                            "enum": ["bar", "line", "pie"]},
                   "labels": {"type": "array", "items": _STR},
                   "values": {"type": "array", "items": {"type": "number"}},
                   "path": _STR, "title": _STR},
                "required": ["kind", "labels", "values", "path"]},
               lambda kind, labels, values, path, title="":
                   _make_chart(kind, labels, values, path, title, roots=roots))
    r.register("make_video",
               "Compose local images + optional audio (or TTS narration_text) "
               "+ optional subtitles (.srt/.ass/.vtt) into a verified MP4 "
               "with ffmpeg. Returns measured duration/codec/bytes, or an "
               "honest error when ffmpeg/ffprobe is missing. Use send_file "
               "afterwards to deliver it.",
               {"type": "object", "properties": {
                   "images": {"type": "array", "items": _STR,
                              "description": "Local image paths in order."},
                   "path": _STR,
                   "audio": _STR, "subtitles": _STR, "narration_text": _STR,
                   "lang": _STR,
                   "seconds_per_image": {"type": "number",
                                         "minimum": 0.2, "maximum": 60},
                   "width": {"type": "integer"},
                   "height": {"type": "integer"}},
                "required": ["images", "path"]},
               lambda images, path, audio=None, subtitles=None,
                      narration_text=None, lang="en", seconds_per_image=3.0,
                      width=1280, height=720:
                   _make_video(images, path, audio=audio,
                               subtitles=subtitles,
                               narration_text=narration_text, lang=lang,
                               seconds_per_image=seconds_per_image,
                               width=width, height=height, roots=roots))
    r.register("print_doc",
               "Ask the owner to print a local file (pdf/txt/png/jpg) on an "
               "OS printer. This tool only FILES the request (owner approves "
               "in Settings, Desk); there is no approve verb. action=request "
               "needs path (+ optional printer, copies); status lists waiting "
               "requests; withdraw takes one back (needs id).",
               {"type": "object", "properties": {
                   "action": {"type": "string",
                              "enum": ["request", "status", "withdraw"]},
                   "path": _STR, "printer": _STR,
                   "copies": {"type": "integer", "minimum": 1,
                              "maximum": 20},
                   "id": _STR},
                "required": ["action"]},
               lambda action="status", path=None, printer=None, copies=1,
                      id=None:
                   _print_doc(action, path, printer, copies, id,
                              roots=roots))
    r.register("verify_result",
               "Verify a generated file is real: exists, non-empty, format "
               "measured from bytes, optional sha256 pin, duration window and "
               "audio/subtitle streams. Pass path (+ optional expect) or "
               "since=<epoch> to re-verify every file recorded since then.",
               {"type": "object", "properties": {
                   "path": _STR,
                   "expect": {"type": "object"},
                   "since": {"type": "number"}},
                "required": []},
               lambda path=None, expect=None, since=None:
                   _verify_result(path, expect, since))
    # --- car 4b: browser automation (capability-honest, like MCP fail-soft) ---
    # The six browser_* tools register ONLY when a browser binary is
    # discoverable (fast probe — discovery never launches anything). No
    # binary -> no fake capability: registry.browser_note carries the reason
    # instead, and runtime failures still surface as honest ERROR lines.
    r.browser_note: str | None = None
    try:
        from . import browser as browser_mod
        if browser_mod.available():
            r.register("browser_open",
                       "Open an http(s) URL in the local headless browser and wait for the page to load.",
                       {"type": "object", "properties": {"url": _STR},
                        "required": ["url"]},
                       browser_mod.open_url)
            r.register("browser_snapshot",
                       "Dump the current page text plus its interactive elements as @e1, @e2, ... refs. "
                       "Refs are positional: re-snapshot after any DOM change.",
                       {"type": "object", "properties": {}},
                       browser_mod.snapshot)
            r.register("browser_click",
                       "Click/right-click/double-click/hover/scroll on an @eN ref or page coordinates @x,y from the latest browser_snapshot.",
                       {"type": "object", "properties": {
                           "ref": _STR,
                           "button": {"type": "string", "enum": ["left", "right", "middle", "hover"]},
                           "double": {"type": "boolean"},
                           "scroll": {"type": "number"}},
                        "required": ["ref"]},
                       browser_mod.click)
            r.register("browser_type",
                       "Type text into the text field at an @eN ref; submit=true presses Enter afterwards.",
                       {"type": "object", "properties": {"ref": _STR, "text": _STR,
                                                          "submit": {"type": "boolean"}},
                        "required": ["ref", "text"]},
                       browser_mod.type_text)
            r.register("browser_screenshot",
                       "Save a PNG screenshot of the current page and return its file path.",
                       {"type": "object", "properties": {}},
                       browser_mod.screenshot)
            r.register("browser_close",
                       "Close the headless browser session and delete its temporary profile.",
                       {"type": "object", "properties": {}},
                       browser_mod.close)
            r.register("browser_download",
                       "Download a URL with the local headless browser into "
                       "the desk archive (data/.../desk/browser/downloads) "
                       "and return its path and size.",
                       {"type": "object", "properties": {
                           "url": _STR, "name": _STR,
                           "timeout": {"type": "integer"}},
                        "required": ["url"]},
                       lambda url, name=None, timeout=30:
                           _browser_download(url, name, timeout))
        else:
            r.browser_note = "browser binary not found"
    except Exception as e:  # noqa: BLE001 — probe must never break the registry
        r.browser_note = f"browser unavailable: {type(e).__name__}: {e}"
    # --- car 4c: media face (image generation + connectors, fail-soft) ---
    # generate_image registers ALWAYS: configuration is resolved at CALL
    # time, so an unconfigured endpoint surfaces as an honest ERROR line
    # instead of a missing capability (owner contract: no registration gate).
    r.register("generate_image",
               "Generate an image from a text prompt with the configured "
               "OpenAI-compatible image endpoint and return one 'saved: "
               "<path>' line per generated image.",
               {"type": "object", "properties": {
                   "prompt": _STR,
                   "size": {"type": "string",
                            "description": "WxH pixels, default 1024x1024"}},
                "required": ["prompt"]},
               lambda prompt, size="1024x1024": _generate_image(prompt, size))
    # --- in-app community car (0.5.54): GitHub Discussions writes ---
    # Registers ALWAYS (owner contract: no registration gate) — the read side
    # is tokenless and the write side answers an honest ERROR when the
    # AIDOG_COMMUNITY_PAT slot is empty, exactly like generate_image.
    r.register("community_post",
               "Post to the product's GitHub Discussions from inside the "
               "app: action=post starts a NEW discussion (title + body + "
               "category slug), action=reply answers an existing one "
               "(number + body). Writes are rate-limited to one per 30s and "
               "capped at 120/2000 chars; reads of the public list are "
               "tokenless and belong to http_fetch, not this tool.",
               {"type": "object", "properties": {
                   "action": {"type": "string",
                              "enum": ["post", "reply"]},
                   "body": {"type": "string",
                            "description": "Markdown body of the post or "
                                           "reply (required)."},
                   "title": {"type": "string",
                             "description": "Discussion title — required "
                                            "for action=post only."},
                   "number": {"type": "integer",
                              "description": "Discussion number to reply "
                                             "to — required for action=reply."},
                   "category": {"type": "string",
                                "description": "Category slug (e.g. "
                                               "ideas, general) — for "
                                               "action=post; defaults to "
                                               "the repository default."}},
                "required": ["action", "body"]},
               lambda action, body, title=None, number=None, category=None:
               _community_post(action, body, title, number, category))
    # connector_search registers ONLY when at least one credential slot
    # exists (capability-honest, same pattern as browser_note); with no
    # slots the registry carries connector_note instead of a dead tool.
    r.connector_note: str | None = None
    try:
        from . import connectors as conn_mod
        if any(conn_mod.status().values()):
            r.register("connector_search",
                       "Read-only search across the configured connector(s) "
                       "(Linear issues, Notion pages). Returns compact "
                       "'title · url' lines; source=auto queries every "
                       "configured connector.",
                       {"type": "object", "properties": {
                           "query": _STR,
                           "source": {"type": "string",
                                      "enum": ["auto", "linear", "notion"]},
                           "limit": {"type": "integer", "minimum": 1,
                                     "maximum": 20}},
                        "required": ["query"]},
                       lambda query, source="auto", limit=5:
                           _connector_search(query, source, limit))
        else:
            r.connector_note = ("connectors not configured "
                                "(LINEAR_API_KEY / NOTION_API_KEY)")
    except Exception as e:  # noqa: BLE001 — probe must never break the registry
        r.connector_note = f"connectors unavailable: {type(e).__name__}: {e}"
    # --- W1/W2 Web3 car: exchange face (markets + account reads + orders) ---
    # exchange_markets registers ALWAYS: public, keyless market data (same
    # always-register rationale as generate_image — configuration resolves
    # at CALL time, so an unknown venue or a dead upstream surfaces as an
    # honest ERROR line instead of a missing capability). exchange_portfolio,
    # exchange_orders and the three W2 order tools (prepare / execute / plans)
    # register ONLY when at least one CEX credential slot exists (exactly the
    # connector_search slot-gating pattern: capability-honest registration),
    # otherwise the registry carries r.exchange_note naming the unconfigured
    # venues and their missing slots instead of a dead tool. The W2 tools can
    # only PREPARE and execute an owner-approved plan — approve/reject live
    # solely in the console behind the WEB_TOKEN gate, and no withdrawal or
    # on-chain transfer exists anywhere in this face.
    r.exchange_note: str | None = None
    ex_rows: list[dict] = []
    try:
        from . import exchanges as ex_mod
        ex_rows = [row for row in ex_mod.catalog() if isinstance(row, dict)]
        ex_ready = any(ex_mod.status().values())
    except Exception as e:  # noqa: BLE001 — probe must never break the registry
        ex_mod = None
        ex_ready = False
        r.exchange_note = f"exchange unavailable: {type(e).__name__}: {e}"
    # venue enum comes from the live catalog; the literal tuple is only the
    # fail-soft fallback so exchange_markets still registers if the probe broke
    ex_keys = [row.get("key") for row in ex_rows if row.get("key")] or [
        "okx", "kraken", "jupiter", "velora", "hyperliquid", "dydx", "gmx",
        "rpc", "binance"]
    r.register("exchange_markets",
               "READ-ONLY public market data for one venue (9 venues: "
               "okx, kraken, jupiter, velora, hyperliquid, dydx, gmx, "
               "rpc, binance). Keyless — works with zero credentials; this "
               "tool never places an order (W2 orders run exchange_"
               "prepare_order -> console approval -> exchange_execute_"
               "order). `symbol` defaults to the venue's default pair.",
               {"type": "object", "properties": {
                   "venue": {"type": "string", "enum": ex_keys},
                   "symbol": {"type": "string",
                              "description": "Pair/ticker; defaults to "
                                             "the venue's default pair."}},
                "required": ["venue"]},
               lambda venue, symbol=None: _exchange_markets(venue, symbol))
    # --- Web3/finance skills Phase 1 (design doc §3, D1=B): chain_read —
    # READ-ONLY JSON-RPC on the three public CHAINS endpoints. Always
    # registers, same keyless rationale as exchange_markets: configuration
    # resolves at CALL time, so a closed-grammar mistake or a dead upstream
    # surfaces as an honest ERROR line, never a missing capability. The
    # enums come from mycore.exchanges.CHAIN_READ (reads only — the core
    # suite pins the no-send/no-sign absence against that source).
    if ex_mod is not None and getattr(ex_mod, "CHAIN_READ", None):
        cr_chains = list(ex_mod.CHAIN_READ)
        cr_methods = sorted({m for ms in ex_mod.CHAIN_READ.values()
                             for m in ms})
    else:
        cr_chains = ["base", "ethereum", "solana"]
        cr_methods = ["eth_blockNumber", "eth_call", "eth_getBalance",
                      "eth_getTransactionCount",
                      "eth_getTransactionReceipt", "getBalance", "getSlot",
                      "getTokenAccountsByOwner", "getSignaturesForAddress"]
    r.register("chain_read",
               "READ-ONLY JSON-RPC on public chain endpoints (base, "
               "ethereum, solana) — keyless, no credential. Reads chain "
               "heads, native balances, nonces, contract state (eth_call), "
               "transaction receipts and Solana signature history. Never "
               "signs and never broadcasts: the method whitelist admits "
               "reads only (orders stay behind exchange_prepare_order -> "
               "console approval -> exchange_execute_order).",
               {"type": "object",
                "properties": {
                    "chain": {"type": "string", "enum": cr_chains},
                    "method": {"type": "string", "enum": cr_methods},
                    "address": {"type": "string",
                                "description": "Account for balance, nonce "
                                               "and history reads: EVM "
                                               "0x + 40 hex, or Solana "
                                               "base58."},
                    "tx_hash": {"type": "string",
                                "description": "0x + 64 hex; required by "
                                               "eth_getTransactionReceipt."},
                    "contract": {"type": "string",
                                 "description": "0x + 40 hex contract; "
                                                "required by eth_call."},
                    "data": {"type": "string",
                             "description": "0x even-length calldata; "
                                            "required by eth_call."}},
                "required": ["chain", "method"]},
               lambda chain, method, address=None, tx_hash=None,
               contract=None, data=None:
               _chain_read(chain, method, address, tx_hash, contract, data))
    if r.exchange_note is None:  # probe healthy: gate the account reads on slots
        try:
            if ex_ready:
                ex_cex = list(ex_mod.CEX_VENUES)   # okx, kraken, binance
                r.register("exchange_portfolio",
                           "READ-ONLY account balances for one CEX venue "
                           f"({', '.join(ex_cex)}). Slots are read at call "
                           "time; this tool never places an order.",
                           {"type": "object", "properties": {
                               "venue": {"type": "string",
                                         "enum": ex_cex}},
                            "required": ["venue"]},
                           lambda venue: _exchange_portfolio(venue))
                r.register("exchange_orders",
                           "READ-ONLY list of open orders for one CEX venue "
                           f"({', '.join(ex_cex)}). Listing only — orders go "
                           "exchange_prepare_order -> console approval -> "
                           "exchange_execute_order.",
                           {"type": "object", "properties": {
                               "venue": {"type": "string",
                                         "enum": ex_cex}},
                            "required": ["venue"]},
                           lambda venue: _exchange_orders(venue))
                # --- W2: the approval gate. prepare is a DRY RUN; execute
                # takes a plan_id and NOTHING else; plans lists or cancels.
                # No tool here can approve — that is console-only.
                r.register(
                    "exchange_prepare_order",
                    "W2 DRY RUN: validate an order, quote the live book and "
                    "store a PLAN for owner approval. Nothing is sent to a "
                    "venue from this call. `qty` is a positive base-asset "
                    "quantity; `price` is REQUIRED for limit and must be "
                    "absent for market orders. Fail-closed: default "
                    "thresholds are 0, so every plan waits for a human "
                    "(market orders never auto-approve whatever the caps). "
                    "Approval only happens in the console behind the "
                    "WEB_TOKEN gate — the model has no approve/reject "
                    "path. W2 ships no withdrawals and no on-chain "
                    "transfers.",
                    {"type": "object", "properties": {
                        "venue": {"type": "string", "enum": ex_keys},
                        "side": {"type": "string", "enum": ["buy", "sell"]},
                        "symbol": {"type": "string",
                                   "description": "Pair/ticker; defaults to "
                                                  "the venue's default pair."},
                        "order_type": {"type": "string",
                                       "enum": ["limit", "market"]},
                        "qty": {"type": "number", "exclusiveMinimum": 0,
                                "description": "Base-asset quantity (> 0)."},
                        "price": {"type": "number", "exclusiveMinimum": 0,
                                  "description": "Required for limit orders; "
                                                 "must be absent for market "
                                                 "orders."}},
                     "required": ["venue", "side", "order_type", "qty"]},
                    lambda venue, side, symbol=None, order_type=None,
                    qty=None, price=None:
                    _exchange_prepare_order(venue, side, symbol, order_type,
                                            qty, price, state_dir))
                r.register(
                    "exchange_execute_order",
                    "Send ONE stored plan to its venue. Takes ONLY "
                    "`plan_id` — every other order parameter (venue, side, "
                    "symbol, type, qty, price) is read back from the stored "
                    "plan, so nothing can be rewritten between approval and "
                    "execution. Fail-closed: the plan must be status="
                    "approved — approved by the OWNER in the console behind "
                    "the WEB_TOKEN gate (default thresholds 0 = every plan "
                    "waits for a human; market orders never auto-approve), "
                    "or auto-approved under positive thresholds that are "
                    "re-checked at execution. W2 ships no withdrawals and "
                    "no on-chain transfers.",
                    {"type": "object", "properties": {
                        "plan_id": {"type": "string",
                                    "description": "Stored plan id from "
                                                   "exchange_prepare_order."}},
                     "required": ["plan_id"]},
                    lambda plan_id: _exchange_execute_order(plan_id,
                                                             state_dir))
                r.register(
                    "exchange_plans",
                    "List the stored order plans (compact lines, capped at "
                    "40) or cancel one of them. `action=list` needs nothing "
                    "else; `action=cancel` needs `plan_id` and marks that "
                    "plan cancelled. approve and reject do NOT exist here: "
                    "approval only happens in the console behind the "
                    "WEB_TOKEN gate, and with the default thresholds of 0 "
                    "every plan waits for a human (market orders never "
                    "auto-approve). W2 ships no withdrawals and no "
                    "on-chain transfers.",
                    {"type": "object", "properties": {
                        "action": {"type": "string",
                                   "enum": ["list", "cancel"]},
                        "plan_id": {"type": "string",
                                    "description": "Required for "
                                                   "action=cancel."}},
                     "required": ["action"]},
                    lambda action="list", plan_id=None:
                    _exchange_plans(action, plan_id, state_dir))
            else:
                # Honest note naming ONLY the unconfigured venues + missing
                # slots (catalog rows carry `reason` only for key venues
                # without a full slot set).
                parts = [f"{row.get('key')} {row.get('reason')}"
                         for row in ex_rows
                         if row.get("configured") is False and row.get("reason")]
                r.exchange_note = ("exchange account tools not configured: "
                                   + "; ".join(parts))
        except Exception as e:  # noqa: BLE001 — probe must never break the registry
            r.exchange_note = f"exchange unavailable: {type(e).__name__}: {e}"
    # --- car 2-D5: MCP servers (fail-soft: notes, never a startup crash) ---
    r.mcp_notes: list[str] = []
    r.mcp_sessions: list = []
    try:
        from . import mcp as mcp_mod          # local: optional dependency path
        raw = mcp_mod.raw_config() if mcp_raw is None else mcp_raw
        if raw and raw.strip():
            from .mcp import attach
            attach(r, raw)
    except ValueError as e:                   # config problem: honest note
        r.mcp_notes = [f"mcp config invalid: {e}"]
    # Phase-2 opt-in official mounts (closed registry — see mcp.py). Off by
    # default: raw_official_config() reads env/settings, and an empty list
    # never reaches connect(). Notes APPEND so the free-form lane keeps its
    # own lines; a ValueError (unknown id = the community-MCP ban) becomes
    # its own honest note instead of a crash.
    try:
        from . import mcp as mcp_mod
        raw_off = (mcp_mod.raw_official_config()
                   if mcp_official_raw is None else mcp_official_raw)
        if raw_off and raw_off.strip():
            from .mcp import attach_official
            attach_official(r, raw_off)
    except ValueError as e:
        r.mcp_notes = list(r.mcp_notes) + [f"mcp_official config invalid: {e}"]
    # Per-tool kill switch: drop disabled names LAST so the decision covers
    # every registrant (core, browser, connectors, MCP) in exactly one place.
    # Registration side effects (probes, MCP sessions) are unchanged — only
    # model-visible capability is withheld.
    if disabled:
        for _name in disabled:
            r._tools.pop(_name, None)
    return r
