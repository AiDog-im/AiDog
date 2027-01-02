"""mycore.loop — the agent loop (design §14.3: model-agnostic function-calling).

One turn of work:

    user message -> [model] -> tool_calls? -> dispatch -> results -> [model] ...
    ... until the model returns final text (or max_iters stops it honestly)

Depends only on the README contracts: a `chat(messages, tools) -> dict` callable
(any provider adapter or test fake) and a ToolRegistry whose dispatch never
raises. No network, no credentials, no provider specifics live here.
English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Callable

from .tools import ToolRegistry

ChatFn = Callable[..., dict]          # same shape as ChatClient.chat
DEFAULT_MAX_ITERS = 25
# One tool-less wrap-up call after a segment is spent (2026-12-06): the model
# already did the work, so it gets one final chance to ANSWER instead of the
# user being shown the guardrail notice. No tools key on that call means no
# tool_calls can come back — the loop cannot re-enter, so this is bounded to
# exactly one extra call.
#
# 2026-12-07 (owner report: the bot kept telling users "tool budget exhausted"): the old
# prompt opened with "the tool-call budget for this turn is exhausted", and
# models dutifully relayed that framing to the user as an apology instead of
# an answer. The prompt now speaks about finishing the WORK and never about a
# budget or a limit, and it forbids narrating internals.
WRAPUP_PROMPT = (
    "Stop using tools and finish this task now with what you already have. "
    "Answer the user directly and completely: what you found, what you did, "
    "and — only if something is genuinely unfinished — one short sentence "
    "saying where it stands and what you would do next. Never mention tool "
    "budgets, iteration limits or internal guardrails; the user asked a "
    "question, not for a status report on the machinery.")

# A long task can outgrow one segment: the loop hands control back to
# `run_turn_bounded`, which continues on the SAME message list for another
# segment. Three segments (75 model calls at the default 25) keeps a genuinely
# long job alive while the turn wall clock (mycore.run_deadline, 30 min) and
# the operator's STOP stay the hard bounds.
SEGMENTS_PER_TURN = 3

# Tool-failure circuit breaker (owner report 2027-01-02): a weak model can
# keep retrying the same failing upstream call until the whole turn budget
# is spent, leaving the user with typing... and no reply. Stop repeating a
# failing call and force the tool-less wrap-up answer instead.
MAX_IDENTICAL_TOOL_FAILS = 4
MAX_CONSECUTIVE_TOOL_FAILS = 10


@dataclass
class TurnResult:
    """Outcome of one user turn, honestly reporting how it ended."""
    text: str                         # final assistant text (may be "" on hard stop)
    iterations: int                   # model calls made
    tool_calls: int                   # tool dispatches performed
    stop: str                         # "final" | "max_iters" | "model_error" | "aborted"
    tool_log: list[dict] = field(default_factory=list)   # {name, ok, preview}
    in_tok: int | None = None
    out_tok: int | None = None
    usage_complete: bool = False


def _tool_result_message(call_id: str, name: str, result: str) -> dict:
    return {"role": "tool", "tool_call_id": call_id or name,
            "name": name, "content": result}


# Car 5-D7 item 4 (recall before re-send): the marker rebuilt after every fold.
# Its prefix must stay distinct from compact's "[compacted " markers.
RECALL_MARKER = "[recalled "


def _latest_task(messages: list[dict]) -> str:
    """The live task line = the NEWEST user message (never folded: it lives in
    the kept tail). Bounded, plain text — the recall query, never re-sent."""
    for m in reversed(messages):
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        c = m.get("content")
        if isinstance(c, str) and c.strip():
            return c[:600]
        if isinstance(c, list):                    # multimodal-ish content blocks
            parts = [str(b.get("text", "")) for b in c
                     if isinstance(b, dict) and b.get("type") == "text"]
            if parts and "".join(parts).strip():
                return " ".join(parts)[:600]
    return ""


def _upsert_recall(messages: list[dict], content: str | None) -> None:
    """Install / refresh / drop the single `[recalled ...]` system marker.
    Never stacked (one marker maximum), placed right after the stable system
    block so the stable prefix keeps its byte order, system role so `compact`
    never folds it and every caller's `role != "system"` save/load filter never
    persists it (recall is re-derived per fold, not accumulated state)."""
    idx = None
    for i, m in enumerate(messages):
        if (isinstance(m, dict) and m.get("role") == "system"
                and isinstance(m.get("content"), str)
                and m["content"].startswith(RECALL_MARKER)):
            idx = i
            break
    if content is None:
        if idx is not None:
            del messages[idx]
        return
    if idx is not None:
        messages[idx] = {"role": "system", "content": content}
        return
    pos = next((i for i, m in enumerate(messages)
                if isinstance(m, dict) and m.get("role") != "system"),
               len(messages))
    messages.insert(pos, {"role": "system", "content": content})


def _recall_into(messages: list[dict], dropped: list[dict]) -> None:
    """Car 5-D7 item 4: after a fold, re-inject ONLY the FTS5-hit snippets of
    the just-folded turns that match the live task (plus where each came from),
    instead of re-sending the whole old dialogue. Nothing to recall -> the
    marker is removed, so an empty turn carries no extra token at all."""
    from .session import RECALL_LIMIT, recall_snippets
    task = _latest_task(messages)
    if not dropped or not task:
        _upsert_recall(messages, None)
        return
    doc = recall_snippets(dropped, task, limit=RECALL_LIMIT)
    hits = [h for h in (doc.get("hits") or [])
            if isinstance(h, dict) and str(h.get("text") or "").strip()]
    if not hits:
        _upsert_recall(messages, None)
        return
    lines = [f"[recalled {len(hits)} snippet(s) from folded history — method: "
             f"{doc.get('method', 'none')}, matched {doc.get('probes', 0)} "
             f"task term(s)]"]
    for h in hits:
        text = " ".join(str(h.get("text") or "").split())
        lines.append(f"- ({h.get('role') or '?'}) {text}")
    _upsert_recall(messages, "\n".join(lines))


class StopRequested(Exception):
    """Car 7 (D11 STOP): raised from the delta path when the operator's stop
    landed mid-stream. Caught in run_turn BEFORE the generic failure handler
    (which would mislabel it a model error) — model.py only catches
    ModelError, so it propagates cleanly through chat()."""


def run_turn(messages: list[dict], chat: ChatFn, registry: ToolRegistry,
             max_iters: int = DEFAULT_MAX_ITERS,
             on_event: Callable[[str, dict], None] | None = None,
             budget_chars: int | None = None,
             on_delta: Callable[[str], None] | None = None,
             on_failover: Callable[[dict], None] | None = None,
             budget_tokens: int | None = None,
             should_stop: Callable[[], bool] | None = None,
             run_deadline: float | None = None,
             steer: Callable[[], list] | None = None,
             wrap_up: bool = True,
             state_key: str | None = None,
             prior_state: dict | None = None,
             rate_limit_wait: Callable[[dict], bool] | None = None) -> TurnResult:
    """Drive one user turn to completion. Mutates `messages` in place (the
    caller owns session state); never raises for model/tool failures.

    `chat(**kwargs)` receives messages= and tools= and returns an OpenAI-style
    completion dict. `on_event(kind, data)` is an optional observer for
    logging/UI (kinds: model_call, tool_call, tool_result, compact, stop).
    `budget_chars`, when set, compacts `messages` in place before every model
    call (system constitution and newest turns survive — compact.py contract).
    `budget_tokens` (car 5-D7) adds a SECOND, token-denominated trigger: None
    derives it as `budget_chars // 4` (the "~6k tokens" intent the char budget
    always documented), 0 disables it. It only fires on a REAL chars->tokens
    ratio observed from this turn's own `usage.prompt_tokens` — before any
    observation the token rule is mathematically identical to the char rule,
    so an uncalibrated turn behaves exactly as it did before this car.
    `on_delta(text)`, when set, is forwarded to chat() as a live text preview
    per model call — it is attached ONLY when set, so a chat callable that
    does not know about streaming keeps working unchanged (and the final
    authoritative text always comes back through TurnResult).
    `on_failover(facts)`, when set, is forwarded to chat() so a dead primary
    endpoint is ANNOUNCED rather than silently retried (car B-5, D-04). The
    facts carry hosts and an error class only — never a key, a path or a
    query. Attached ONLY when set (test stubs see the same kwargs as before).
    `should_stop` (car 7, D11 STOP), when set, is polled at three points:
    the top of every iteration, between a tool-call answer and its dispatch,
    and on every streamed delta. Any hit aborts the turn with
    stop="aborted" and an honest assistant note (never a fake failure):
    "[mycore: turn stopped by the operator (STOP) ...]". None (default)
    keeps today's behavior byte-for-byte.
    `steer` (batch 4-2, queueing steering), when set, is called ONCE per
    iteration at the top — right after the STOP/deadline checks and before
    the model call — and returns the follow-up instructions that were
    queued while this run worked (each a plain string). They are appended
    as user messages, so the model reads them at its NEXT call: never in
    the middle of a tool-call exchange (the tool results above stay
    contiguous) and never into an aborted run. A callable that raises, or
    that returns nothing (empty / suppressed / ledger unavailable / paused),
    injects NOTHING — fail-closed is the queue's contract, not this loop's.
    None (default) keeps today's behavior byte-for-byte: no call, no
    message, no event.
    """
    # L3 (owner2026-11-07): turn wall-clock ceiling — prior art's separate
    # run deadline. None -> resolve from settings (default1800s,0 = off);
    # an explicit value (tests pass tiny ones) is used as given.
    if run_deadline is None:
        try:
            from . import cli as _cli          # local import: cli imports loop
            run_deadline = _cli.resolve_run_deadline()
        except Exception:                      # noqa: BLE001 — never break a turn
            run_deadline = None
    t_start = time.monotonic() if run_deadline else None
    deadline_remaining = (lambda: max(0.0, float(run_deadline) -
                                      (time.monotonic() - t_start))
                          if run_deadline and t_start is not None else None)
    emit = on_event or (lambda kind, data: None)
    tool_log: list[dict] = []
    _streamed_parts: list[str] = []     # P2-1: partial reply before a limit
    # Car A-5: the schema list is rebuilt per iteration (below) so a lazy
    # turn's `tool_search` expands what the NEXT call advertises. With lazy
    # schemas off the payload is byte-identical to one built once here.
    iters = 0
    total_calls = 0
    total_in = 0
    total_out = 0
    usage_calls = 0
    usage_complete = True
    from .compact import (chars_for_tokens, compact,  # local import: optional path
                          measure)
    # Car 5-D7 item 2: token-denominated fold trigger + its calibration.
    if budget_tokens is None:
        token_budget = budget_chars // 4 if budget_chars else None
    else:
        token_budget = budget_tokens if budget_tokens > 0 else None
    # P1-1: structured task state (goal/decisions/open items/artifacts) on
    # board — never folded, deterministically rebuilt from the live list.
    try:
        from . import taskstate
        state_cfg = taskstate.settings()
        state_enabled = bool(state_cfg.get("enabled"))
    except Exception:                      # noqa: BLE001 — module unavailable
        taskstate = None
        state_cfg = {"enabled": False, "state_max_chars": 1200,
                     "artifacts_max": 20, "preflight": False}
        state_enabled = False
    if state_enabled and prior_state is None and state_key:
        prior_state = taskstate.load(state_key)
    state_armed = False                  # becomes True at the first preflight
    ratio: float | None = None           # observed chars->tokens for THIS turn
    obs: tuple[int, int] | None = None   # (chars, prompt_tokens) of last call
    # Car 2-D6: expose this turn's chat + budget to meta-tools (delegate)
    # through the registry — the sub-agent reuses the SAME model connection,
    # never a credential of its own. Written before the first model call so
    # a tool dispatched in iteration 1 already sees a bound turn.
    bind = getattr(registry, "bind_turn", None)
    if callable(bind):
        bind(chat, budget_chars, should_stop, deadline_remaining,
             lambda: {"in_tok": total_in if usage_complete else None,
                     "out_tok": total_out if usage_complete else None,
                     "usage_complete": usage_complete and usage_calls > 0})

    def stop(reason: str, text: str) -> TurnResult:
        emit("stop", {"reason": reason, "iterations": iters})
        if state_enabled and taskstate is not None:
            try:
                final_state = taskstate.extract_state(
                    messages, prior_state,
                    artifacts_max=state_cfg["artifacts_max"])
                if state_key:
                    taskstate.save(state_key, final_state)
            except Exception:          # noqa: BLE001 — persistence is best-effort
                pass
        return TurnResult(text=text, iterations=iters, tool_calls=total_calls,
                          stop=reason, tool_log=tool_log,
                          in_tok=total_in if usage_complete else None,
                          out_tok=total_out if usage_complete else None,
                          usage_complete=usage_complete and usage_calls > 0)

    fail_sig = None
    fail_sig_count = 0
    consecutive_fails = 0
    guard_reason = ""

    for it in range(1, max_iters + 1):
        iters = it
        # Car 7 (D11): STOP checked at the iteration top — a hit means the
        # model was never called for this iteration.
        if should_stop is not None and should_stop():
            note = (f"[mycore: turn stopped by the operator (STOP) after "
                    f"{max(0, it - 1)} completed iteration(s)]")
            messages.append({"role": "assistant", "content": note})
            return stop("aborted", note)
        if run_deadline and t_start is not None and \
                (time.monotonic() - t_start) > run_deadline:
            note = (f"[mycore: turn stopped by the run deadline "
                    f"({int(run_deadline)}s) after "
                    f"{max(0, it - 1)} completed iteration(s)]")
            messages.append({"role": "assistant", "content": note})
            return stop("aborted", note)
        # Queueing steering (batch 4-2): merge what was queued while this
        # run worked. AFTER the STOP/deadline checks on purpose — an
        # aborted run takes no new instruction — and BEFORE measure/compact
        # so the fold budget already counts the merged rows.
        if steer is not None:
            try:
                queued = steer()
            except Exception:                  # noqa: BLE001 — a broken queue
                queued = None                  # never breaks the turn
            merged = [q for q in (queued or [])
                      if isinstance(q, str) and q.strip()]
            if merged:
                for q in merged:
                    messages.append({"role": "user", "content": q})
                emit("steer", {"count": len(merged)})
        chars_before = measure(messages)
        # P1-1: as the payload approaches the budget, prepare the structured
        # task-state marker (preflight snapshot) and keep it installed while
        # the session remains near/over budget. Below the ratio a normal turn
        # carries no extra system row (zero change for small sessions).
        near = (state_enabled and bool(state_cfg.get("preflight"))
                and bool(budget_chars)
                and chars_before >= int(budget_chars
                                        * float(state_cfg.get("prepare_ratio", 0.8))))
        if not near and budget_chars:
            try:
                from . import cachelife
                hint = cachelife.preflight_hint(chars_before, budget_chars)
                if hint.get("recommend"):
                    near = True
                    emit("cache_life", {"state": hint.get("reason"),
                                        "used_ratio": hint.get("used_ratio")})
            except Exception:  # noqa: BLE001
                pass
        if state_enabled and (near or state_armed):
            try:
                state = taskstate.extract_state(
                    messages, prior_state, artifacts_max=state_cfg["artifacts_max"])
                taskstate.install(messages, state,
                                  int(state_cfg["state_max_chars"]))
                if state_key:
                    taskstate.save(state_key, state)
                if near and not state_armed:
                    emit("compact_preflight", {
                        "used_chars": chars_before,
                        "budget_chars": budget_chars,
                        "task_state": taskstate.summary(state)})
                state_armed = True
                chars_before = measure(messages)
            except Exception:              # noqa: BLE001 — never break a turn
                state = None
        if budget_chars:
            eff_budget = budget_chars
            by = "chars"
            est: int | None = None
            if token_budget and ratio is not None:
                est = int(chars_before * ratio + 0.5)
                if est > token_budget:
                    # the token rule is stricter than the char rule here (a
                    # denser language/model) — fold to its char equivalent
                    by = "tokens"
                    eff_budget = min(budget_chars,
                                     chars_for_tokens(token_budget, ratio))
            if by == "tokens" or chars_before > budget_chars:
                pre = [m for m in messages if m.get("role") != "system"]
                before = len(messages)
                messages[:], folded = compact(messages, eff_budget)
                if folded:
                    now_ids = {id(m) for m in messages}
                    dropped = [m for m in pre if id(m) not in now_ids]
                    emit("compact", {"folded": folded, "from": before,
                                     "to": len(messages), "by": by,
                                     "budget_chars": eff_budget,
                                     "est_tokens": est,
                                     "ratio": (None if ratio is None
                                               else round(ratio, 4))})
                    # item 4: re-inject only what matches the live task
                    _recall_into(messages, dropped)
        emit("model_call", {"iteration": it})
        tools = registry.schema()
        chat_kw: dict = {"messages": messages, "tools": tools}
        if on_failover:
            # Car B-5 (D-04): a failover is never silent. Attached ONLY
            # when set, so a chat callable that knows nothing about it
            # (every test stub) keeps working byte-for-byte.
            chat_kw["on_failover"] = on_failover
        if on_delta:
            if should_stop is not None:
                # Mid-stream abort: every delta re-polls the flag (the caller
                # throttles the underlying state read); StopRequested is
                # caught immediately around chat() below.
                def _guarded_delta(piece: str) -> None:
                    if should_stop():
                        raise StopRequested()
                    _streamed_parts.append(str(piece))
                    on_delta(piece)
                chat_kw["on_delta"] = _guarded_delta
            else:
                def _captured_delta(piece: str) -> None:
                    _streamed_parts.append(str(piece))
                    on_delta(piece)
                chat_kw["on_delta"] = _captured_delta
        try:
            _streamed_parts.clear()
            doc = chat(**chat_kw)
        except StopRequested:
            usage_complete = False
            note = ("[mycore: turn stopped by the operator (STOP) "
                    "mid-stream]")
            messages.append({"role": "assistant", "content": note})
            return stop("aborted", note)
        except Exception as e:  # noqa: BLE001 — contract: honest stop, no raise
            # Internal budget signal used by sub-agent spend ceilings: let it
            # reach the caller (subagent._one maps it to stop="spend_ceiling").
            if type(e).__name__ == "_SpendCeiling":
                raise
            usage_complete = False
            from .model import ModelError as _ModelError
            # ModelError text is vetted (status codes / class names / endpoint
            # urls — never keys), and the failover chain annotates its final
            # failure with what was tried, so surfacing it is both safe and
            # necessary; any other exception keeps to the class name so
            # arbitrary text never reaches a reply.
            detail = f" — {e}" if isinstance(e, _ModelError) and str(e) else ""
            # P2-1: a provider usage-limit (HTTP 429 / quota message) is not
            # a dead end. Parse the reset window, keep the partial reply that
            # was already streamed, and schedule ONE continuation through the
            # caller's hook. No tool is re-executed: the same message list
            # resumes on the next turn (tool results already appended).
            if isinstance(e, _ModelError) and rate_limit_wait is not None:
                try:
                    from . import ratelimit as _rl
                    if _rl.is_limit_error(str(e)):
                        info = _rl.parse_limit(str(e))
                        partial = ""
                        try:
                            texts = [d for d in _streamed_parts]
                            partial = "".join(str(x) for x in texts)
                        except Exception:  # noqa: BLE001
                            partial = ""
                        handled = rate_limit_wait({
                            "error": str(e)[:200],
                            "wait_sec": info["wait_sec"],
                            "until": info["until"],
                            "source": info["source"],
                            "partial": partial[:4000],
                            "partial_chars": len(partial)})
                        if handled:
                            note = (f"[mycore: provider usage limit reached — "
                                    f"continuing after about "
                                    f"{int(info['wait_sec'])}s]")
                            emit("rate_limit", {"wait_sec": info["wait_sec"],
                                                "until": info["until"],
                                                "source": info["source"]})
                            return stop("rate_limited", note)
                except Exception:          # noqa: BLE001 — hook never breaks a turn
                    pass
            note = (f"[mycore: model call failed ({type(e).__name__}){detail}; "
                    f"turn stopped after {it - 1} iteration(s)]")
            messages.append({"role": "assistant", "content": note})
            return stop("model_error", note)

        from .model import first_choice_text, tool_calls as extract_calls
        # Car 5-D7 item 2 calibration: the provider's OWN prompt_tokens for the
        # payload we just sent. Two observations give the real chars->tokens
        # slope of this turn's messages (the tool schema is constant within a
        # turn, so it cancels out); one observation is not a slope, so the
        # ratio stays None and the fold rule stays exactly as it was.
        usage = doc.get("usage") if isinstance(doc, dict) else None
        usage_calls += 1
        if isinstance(usage, dict):
            in_value = next((usage[k] for k in ("prompt_tokens", "input_tokens")
                             if type(usage.get(k)) is int), None)
            out_value = next((usage[k] for k in ("completion_tokens", "output_tokens")
                              if type(usage.get(k)) is int), None)
            if in_value is None or out_value is None:
                usage_complete = False
            else:
                total_in += max(0, in_value)
                total_out += max(0, out_value)
            if in_value is not None:
                if obs is not None:
                    dc = chars_before - obs[0]
                    dt = in_value - obs[1]
                    if dc >= 400 and dt > 0:
                        ratio = max(0.05, min(3.0, dt / dc))
                obs = (chars_before, in_value)
        else:
            usage_complete = False
        calls = extract_calls(doc)
        text = first_choice_text(doc)

        if not calls:
            final = text or ""
            messages.append({"role": "assistant", "content": final})
            return stop("final", final)

        # Car 7 (D11): STOP between the model's tool-call answer and the
        # dispatch — the tools never run and no dangling tool_calls message
        # is persisted; the note says exactly that.
        if should_stop is not None and should_stop():
            note = ("[mycore: turn stopped by the operator (STOP) before "
                    f"tool dispatch ({len(calls)} call(s) skipped)]")
            messages.append({"role": "assistant", "content": note})
            return stop("aborted", note)

        # Model asked for tools: record its message (content may accompany calls),
        # dispatch each call (dispatch never raises), feed results back.
        messages.append(doc["choices"][0]["message"])
        for call in calls:
            total_calls += 1
            emit("tool_call", {"name": call["name"], "args": call["arguments"]})
            # Car HUB-4: the result frame carries the three facts a window can
            # draw without ever seeing the result text — how long the tool ran
            # (measured here, around the dispatch), how much came back, and how
            # many lines it was. Shapes, never content: the answer may contain
            # a secret, a machine path or a customer record.
            started = time.monotonic()
            result = registry.dispatch(call["name"], call["arguments"])
            ms = int((time.monotonic() - started) * 1000)
            ok = not result.startswith("ERROR:")
            if ok:
                consecutive_fails = 0
                fail_sig = None
                fail_sig_count = 0
            else:
                consecutive_fails += 1
                try:
                    raw_args = call.get("arguments")
                    if isinstance(raw_args, str):
                        raw_args = json.loads(raw_args)
                    canon = json.dumps(raw_args, sort_keys=True,
                                       ensure_ascii=False, default=str)
                except Exception:          # noqa: BLE001
                    canon = str(call.get("arguments"))
                sig = (call["name"], canon)
                if sig == fail_sig:
                    fail_sig_count += 1
                else:
                    fail_sig = sig
                    fail_sig_count = 1
                if (fail_sig_count >= MAX_IDENTICAL_TOOL_FAILS
                        or consecutive_fails >= MAX_CONSECUTIVE_TOOL_FAILS):
                    guard_reason = (f"{call['name']} failed repeatedly "
                                    f"({fail_sig_count} identical / "
                                    f"{consecutive_fails} consecutive)")
            chars = len(result)
            lines = result.count("\n") + 1 if chars else 0
            preview = result if len(result) <= 160 else result[:160] + "…"
            tool_log.append({"name": call["name"], "ok": ok, "preview": preview,
                             "ms": ms, "chars": chars, "lines": lines})
            emit("tool_result", {"name": call["name"], "ok": ok, "ms": ms,
                                 "chars": chars, "lines": lines})
            messages.append(_tool_result_message(call["id"], call["name"], result))
        if guard_reason:
            emit("tool_guard", {"reason": guard_reason})
            break

    # ---- segment spent: either continue, or wrap up once ------------------
    # `wrap_up=False` is the continuation contract used by run_turn_bounded:
    # a segment that ran out of iterations hands the turn back WITHOUT a
    # wrap-up call and WITHOUT an assistant note, because the next segment
    # continues from the same messages. Nothing is shown to the user.
    if not wrap_up and not guard_reason:
        emit("segment_end", {"iters": iters, "tools": total_calls})
        return stop("max_iters", "")
    # ---- budget exhausted: one tool-less wrap-up call ---------------------
    # (owner report 2026-12-06: TG users were shown the raw guardrail
    # notice). The model has already done the work in the iterations above;
    # one final call WITHOUT the tools key answers from that context and the
    # user gets the answer instead of "[mycore: stopped after ...]". The
    # call cannot re-enter the loop (no tool_calls can come back), so the
    # bound is exactly one extra call. STOP and the run deadline still win:
    # no wrap-up for an operator who pressed STOP or a turn that already
    # blew its wall clock. Best-effort by design — if the wrap call fails
    # or yields no text, today's honest notice is returned unchanged.
    from .model import first_choice_text as _wrap_text
    stopped_now = should_stop is not None and should_stop()
    expired_now = bool(run_deadline and t_start is not None and
                       (time.monotonic() - t_start) > run_deadline)
    if not stopped_now and not expired_now:
        messages.append({"role": "user", "content": WRAPUP_PROMPT})
        emit("model_call", {"iteration": iters + 1, "wrap_up": True})
        wrap_kw: dict = {"messages": messages}   # deliberately NO tools
        if on_failover:
            wrap_kw["on_failover"] = on_failover
        if on_delta:
            if should_stop is not None:
                def _wrap_delta(piece: str) -> None:
                    if should_stop():
                        raise StopRequested()
                    on_delta(piece)
                wrap_kw["on_delta"] = _wrap_delta
            else:
                wrap_kw["on_delta"] = on_delta
        wrap_doc: dict | None = None
        try:
            wrap_doc = chat(**wrap_kw)
        except StopRequested:
            usage_complete = False
            note = ("[mycore: turn stopped by the operator (STOP) "
                    "mid-stream]")
            messages.append({"role": "assistant", "content": note})
            return stop("aborted", note)
        except Exception:                      # noqa: BLE001 — wrap is best-effort
            usage_complete = False             # honest: this turn's usage is partial
        if wrap_doc is not None:
            # Totals only here: the chars->tokens ratio was already
            # calibrated from the loop's own observations, and one wrap
            # call must not skew it.
            usage_calls += 1
            wu = wrap_doc.get("usage") if isinstance(wrap_doc, dict) else None
            if isinstance(wu, dict):
                wi = next((wu[k] for k in ("prompt_tokens", "input_tokens")
                           if type(wu.get(k)) is int), None)
                wo = next((wu[k] for k in ("completion_tokens", "output_tokens")
                           if type(wu.get(k)) is int), None)
                if wi is None or wo is None:
                    usage_complete = False
                else:
                    total_in += max(0, wi)
                    total_out += max(0, wo)
            else:
                usage_complete = False
            answer = (_wrap_text(wrap_doc) or "").strip()
            if answer:
                # Any text the model produced IS the answer — even if it also
                # emitted tool calls (they are never dispatched at budget).
                # Nothing is fabricated: an empty reply falls through to the
                # honest notice below.
                messages.append({"role": "assistant", "content": answer})
                return stop("final", answer)
    if stopped_now:
        note = (f"[mycore: turn stopped by the operator (STOP) after "
                f"{max_iters} completed iteration(s)]")
        messages.append({"role": "assistant", "content": note})
        return stop("aborted", note)
    if expired_now:
        note = (f"[mycore: turn stopped by the run deadline "
                f"({int(run_deadline)}s) after {max_iters} "
                f"completed iteration(s)]")
        messages.append({"role": "assistant", "content": note})
        return stop("aborted", note)
    note = (f"[mycore: stopped after {max_iters} iterations without a final "
            f"answer; {total_calls} tool call(s) executed]")
    messages.append({"role": "assistant", "content": note})
    return stop("max_iters", note)


def run_turn_bounded(messages: list[dict], chat: ChatFn, registry: ToolRegistry,
                     max_iters: int = DEFAULT_MAX_ITERS,
                     max_segments: int = SEGMENTS_PER_TURN,
                     **kwargs) -> TurnResult:
    """Drive one user turn across several tool-budget segments.

    Why this exists (owner report 2026-12-07): a single segment capped at 25
    model calls ended long jobs with "tool calls for this turn are used up" — the user saw an
    apology instead of the work. pi-style behaviour is to keep going: as long
    as the model is still using tools, open another segment on the SAME
    message list (run_turn appends in place, so context carries over) and let
    the loop's own budget fold the context between segments.

    Bounds stay honest and unchanged: the caller's STOP, the turn wall clock
    (`run_deadline`, resolved inside run_turn) and `max_segments` all end the
    turn exactly as before; only the last segment runs the tool-less wrap-up
    call, so a user-visible answer can never be a mid-way summary. `max_iters`
    keeps a single segment's meaning; the total is `max_iters * max_segments`.
    """
    segs = max(1, int(max_segments or 1))
    total_iters = 0
    total_calls = 0
    total_in = 0
    total_out = 0
    complete = True
    tool_log: list[dict] = []
    result: TurnResult | None = None
    for seg in range(1, segs + 1):
        last = seg >= segs
        result = run_turn(messages, chat, registry, max_iters=max_iters,
                          wrap_up=last, **kwargs)
        total_iters += result.iterations
        total_calls += result.tool_calls
        tool_log.extend(result.tool_log or [])
        if result.in_tok is not None:
            total_in += result.in_tok
        else:
            complete = False
        if result.out_tok is not None:
            total_out += result.out_tok
        else:
            complete = False
        complete = complete and bool(result.usage_complete)
        # Any verdict other than a spent segment ends the turn now.
        if result.stop != "max_iters" or last:
            break
        emit = kwargs.get("on_event")
        if callable(emit):
            emit("segment", {"n": seg + 1, "iters": total_iters,
                             "tools": total_calls})
    assert result is not None
    return TurnResult(text=result.text,
                      iterations=total_iters,
                      tool_calls=total_calls,
                      stop=result.stop,
                      tool_log=tool_log,
                      in_tok=total_in if complete else None,
                      out_tok=total_out if complete else None,
                      usage_complete=complete)
