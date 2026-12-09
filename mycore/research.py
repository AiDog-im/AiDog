"""mycore.research — bounded multi-round deep research behind the ONE egress
switch (gap G5, car P4).

The honest, bounded version of a "deep research" mode: a question goes in, a
cited Markdown report comes out, and every line of that report can be checked
against this machine's own activity. There is NO model in this module —
extraction and the report are rules — so nothing can be invented: every
finding is a VERBATIM excerpt from a page this run actually fetched, carrying
that page's URL and the access date; anything not fetched or not extractable
is listed under "Not verified / could not be checked" with its reason.

Contracts enforced here (asserted by `mycore/tests/run.py::test_research`):

* SAME GATE AS THE SEARCH LEG — settings `mycore.search.enabled` (ships
  false, D3 ruling). Disabled -> `run()` returns status `disabled` with ZERO
  network calls (and zero state writes); `run_tool()` turns that into an
  honest ERROR line. A bad settings block -> status `config`, also zero calls.
* SAME ENGINE, SAME PROXY POLICY, SAME LEDGER — search is `prosearch.search`
  (keyless RSS), page reads are `prosearch.http_get` (the owner's outbound
  proxy policy + anti-bot detection, never re-implemented here). The run
  reads and updates the shared day ledger (`day`, `day_count`,
  `blocked_until_day`) so ONE engine has ONE day budget, and it NEVER touches
  `searched` or `last_run` — those belong to the profiling leg's keyword
  ledger and interval.
* HARD BOUNDS per run: rounds <= MAX_ROUNDS, searches <= rounds, pages <=
  MAX_FETCHES (<= FETCHES_PER_ROUND per round), <= MAX_PAGE_BYTES per page
  and <= MAX_TOTAL_BYTES across the run (each read is capped at the REMAINING
  budget, so wire bytes can never exceed the total), wall clock <=
  WALL_CLOCK_S checked between operations with each request's timeout clamped
  to the time that remains, findings <= MAX_FINDINGS, excerpts <= MAX_EXCERPT,
  report <= MAX_REPORT_CHARS, model tokens: 0 — no model client exists in
  this module (source-asserted by the suite: no urllib, no requests, no
  `.model` import).
* HONEST REPORT — every finding line carries its source URL and access date;
  unfetched search results, failed fetches, a blocked engine, exhausted
  budgets and skipped rounds all appear under "Not verified / could not be
  checked" with their reason; the report states plainly that excerpts are
  verbatim, that nothing was summarized or generated, and that items it
  could not check must not be cited from it.

Deliberately NOT built (documented in `docs/features/deep_research.md`):
no model synthesis (an LLM summary could invent a source — excerpts cannot),
no paid API, no scraper / JS rendering, no persisted or resumable report
(the report IS the tool result), no console panel, no new settings partition
(the run rides the existing `mycore.search` switch), no default-on anything.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import re
import time
from datetime import datetime

from . import prosearch as ps

# ----------------------------------------------------------------- bounds ---
MAX_ROUNDS = 4                    # hard cap on search rounds per run
DEFAULT_ROUNDS = 3                # default rounds parameter
MAX_FOLLOWUPS = 3                 # caller-supplied follow-up queries (<= MAX_ROUNDS - 1)
MAX_SEEDS = 4                     # caller-supplied URLs fetched without a search
FETCHES_PER_ROUND = 4             # new pages fetched per round
MAX_FETCHES = 12                  # pages fetched across the whole run
MAX_PAGE_BYTES = ps.MAX_FETCH_BYTES   # 400_000 per page (wire cap)
MAX_TOTAL_BYTES = 1_600_000       # whole run (each read capped at the remainder)
WALL_CLOCK_S = 90.0               # checked between operations
HTTP_TIMEOUT_S = ps.HTTP_TIMEOUT_S    # 12.0 default per request
MAX_FINDINGS = 12                 # report entries
MAX_EXCERPT = ps.MAX_EXCERPT      # 400 chars per finding
MAX_REPORT_CHARS = 9_500          # report self-bound (tool cap sits above it)
MAX_QUESTION = 500                # question chars
MAX_FOLLOWUP_CHARS = 120          # one follow-up query chars (engine cap too)
MAX_SEED_CHARS = 2000             # one seed URL chars
MAX_UNCHECKED_LINES = 24          # bullets in the "not checked" section
ERR_SNIPPET = 160                 # chat-safe error snippet cap

_BJ_OFFSET = "+08:00"             # owner timezone, same day-roll as prosearch

# Words never worth a follow-up query (kept small and ASCII on purpose).
_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "have", "has", "had", "not", "but", "you", "your", "all", "can", "its",
    "into", "than", "then", "them", "they", "their", "there", "which", "what",
    "when", "who", "how", "why", "about", "after", "before", "over", "under",
    "more", "most", "some", "such", "only", "also", "may", "will", "would",
    "could", "should", "shall", "must", "been", "being", "each", "other",
    "same", "very", "just", "like", "well", "back", "even", "still", "while",
    "where", "these", "those", "here", "does", "did", "done", "get", "got",
})

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z'-]{3,}")


class ResearchError(ValueError):
    """Chat-safe validation/configuration failure: field names and limits
    only, never a value (a question or a URL is user content and never
    appears in an error)."""


# ------------------------------------------------------------- seams -------
def settings_block() -> dict:
    """Settings seam (tests patch this): the existing `mycore.search` block."""
    return ps.settings_block()


def load_state() -> dict:
    """Search-state read seam (tests patch this): the shared day ledger."""
    return ps.load_search_state()


def save_state(st: dict) -> None:
    """Search-state write seam (tests patch this): fail-soft at the call site."""
    ps.save_search_state(st)


def _search(query: str, timeout: float) -> dict:
    """Search seam -> prosearch's keyless RSS leg (same engine, same proxy)."""
    return ps.search(query, timeout=timeout)


def _fetch(url: str, max_bytes: int, timeout: float) -> tuple[str, str]:
    """Fetch seam -> prosearch's GET (owner proxy policy + anti-bot check)."""
    return ps.http_get(url, timeout=timeout, max_bytes=max_bytes)


# ------------------------------------------------------------ validation ----
def _validate(question: object, rounds: object, queries: object,
              seeds: object) -> tuple[str, int, list[str], list[str]]:
    """Normalize the tool arguments or raise ResearchError (field + limit
    only — never echo the question or a seed URL back in the message)."""
    if not isinstance(question, str) or not question.strip():
        raise ResearchError(
            f"question must be a non-empty string of at most {MAX_QUESTION} "
            "characters")
    q = " ".join(question.split())
    if len(q) > MAX_QUESTION:
        raise ResearchError(
            f"question must be a non-empty string of at most {MAX_QUESTION} "
            "characters")
    if isinstance(rounds, bool) or not isinstance(rounds, int) \
            or not 1 <= rounds <= MAX_ROUNDS:
        raise ResearchError(
            f"rounds must be an integer 1..{MAX_ROUNDS}")
    if queries is None:
        queries = []
    if not isinstance(queries, (list, tuple)) or len(queries) > MAX_FOLLOWUPS:
        raise ResearchError(
            f"queries must be a list of at most {MAX_FOLLOWUPS} strings")
    qs: list[str] = []
    for i, item in enumerate(queries):
        if not isinstance(item, str) or not item.strip():
            raise ResearchError(
                f"queries[{i}] must be a non-empty string of at most "
                f"{MAX_FOLLOWUP_CHARS} characters")
        s = " ".join(item.split())
        if len(s) > MAX_FOLLOWUP_CHARS:
            raise ResearchError(
                f"queries[{i}] must be a non-empty string of at most "
                f"{MAX_FOLLOWUP_CHARS} characters")
        qs.append(s)
    if seeds is None:
        seeds = []
    if not isinstance(seeds, (list, tuple)) or len(seeds) > MAX_SEEDS:
        raise ResearchError(f"seeds must be a list of at most {MAX_SEEDS} URLs")
    sd: list[str] = []
    for i, item in enumerate(seeds):
        if not isinstance(item, str) or not item.strip() \
                or len(item) > MAX_SEED_CHARS \
                or not item.strip().startswith(("http://", "https://")):
            # the URL itself is never echoed: it may carry user content
            raise ResearchError(f"seeds[{i}] must be an http(s) URL")
        sd.append(item.strip())
    return q, rounds, qs, sd


def derive_query(question: str, texts: list[str], used: set[str]) -> str | None:
    """Deterministic follow-up query (zero model tokens): the most frequent
    non-stopword word (>= 4 chars) in the accumulated page texts that is not
    already part of the question or a query we ran. None = nothing worth
    asking — the caller stops the run and says so instead of guessing."""
    freq: dict[str, int] = {}
    q_low = question.casefold()
    for text in texts:
        for word in _WORD_RE.findall(text):
            w = word.casefold()
            if len(w) < 4 or w in _STOPWORDS or w in q_low or w in used:
                continue
            freq[w] = freq.get(w, 0) + 1
    if not freq:
        return None
    top = sorted(freq.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    return f"{question} {top}"


# ----------------------------------------------------------------- run ------
def run(question: object, *, rounds: object = DEFAULT_ROUNDS,
         queries: object = None, seeds: object = None,
         now: float | None = None, block: dict | None = None,
         state: dict | None = None, searcher=None, fetcher=None,
         clock=None) -> dict:
    """One bounded research run -> {status, report, counters}.

    status: `disabled` | `config` (zero network) or `ok` (a report is always
    produced, even when every leg was skipped — the report says why).
    `now` fixes the date/day-ledger clock, `clock` the monotonic wall clock,
    `block` the settings block, `state` the search-state dict and
    `searcher`/`fetcher` the network seams — all injectable so the suite runs
    hermetically (prosearch.tick's pattern). `state=None` means "own state":
    load the real file, mutate, persist fail-soft; an injected dict is
    mutated in place and never written to disk.
    """
    q, n_rounds, followups, seed_urls = _validate(question, rounds, queries,
                                                   seeds)
    t = float(time.time() if now is None else now)
    day = ps._today(t)

    # ---- gate: the ONE switch, before any state read or network call -----
    raw = settings_block() if block is None else block
    try:
        cfg = ps.parse_config(raw)
    except ps.SearchError as e:
        return {"status": "config", "error": str(e)[:ERR_SNIPPET],
                "report": "", "searches": 0, "fetched": 0, "findings": 0,
                "bytes": 0, "rounds": 0}
    if not cfg["enabled"]:
        return {"status": "disabled", "error": "", "report": "",
                "searches": 0, "fetched": 0, "findings": 0, "bytes": 0,
                "rounds": 0}

    # ---- shared day ledger (ONE engine, ONE day budget) -------------------
    own_state = state is None
    st = load_state() if state is None else state
    if not isinstance(st, dict):
        st = {}
    st_changed = False
    if st.get("day") != day:
        st["day"], st["day_count"] = day, 0
        st_changed = True
    day_count = int(st.get("day_count") or 0)
    blocked_today = str(st.get("blocked_until_day") or "") == day
    cap = cfg["daily_cap"]

    tick = clock if callable(clock) else time.monotonic
    t0 = tick()
    # Network seams: injected fakes in tests, the prosearch legs in production.
    search_fn = searcher if callable(searcher) else _search
    fetch_fn = fetcher if callable(fetcher) else _fetch
    notes: list[str] = []            # skips, stops, failures (report bullets)
    findings: list[dict] = []        # {round, url, title, excerpt, accessed}
    unverified: list[dict] = []      # discovered search results never read
    not_read: list[dict] = []        # attempted but not usable {url, reason}
    page_texts: list[str] = []       # extraction feed for the derived query
    seen: set[str] = set()
    searches = 0
    fetched = 0
    bytes_used = 0
    rounds_run = 0
    queries_run: list[str] = []
    stopped = ""

    def remaining_wall() -> float:
        return WALL_CLOCK_S - (tick() - t0)

    def do_fetch(url: str, round_no: int) -> str:
        """Fetch+extract one page into findings. Returns '' (continue) or a
        stop reason for the WHOLE run (engine blocked on this page)."""
        nonlocal fetched, bytes_used, st_changed
        allow = min(MAX_PAGE_BYTES, MAX_TOTAL_BYTES - bytes_used)
        if allow <= 0:
            return f"byte budget reached ({MAX_TOTAL_BYTES} bytes)"
        wall_left = remaining_wall()
        if wall_left <= 0:
            return f"wall-clock budget reached ({WALL_CLOCK_S:g}s)"
        timeout = max(1.0, min(HTTP_TIMEOUT_S, wall_left))
        text, fstatus = fetch_fn(url, allow, timeout)
        if fstatus == ps.ST_PRIVATE:
            # audit P2: the target (a seed or a search hit) points at a
            # non-public address — the fetch layer refused it before any
            # socket. Per-URL refusal, NOT an engine block: the day budget
            # and the other URLs stay untouched. Nothing was fetched, so it
            # is never counted as a page (no wire bytes, no finding); the
            # round/page caps still bound how many attempts a run may make.
            not_read.append({"url": url, "reason": "blocked: private address"})
            return ""
        fetched += 1
        # charged = UTF-8 size of what came back; for a valid UTF-8 response
        # this IS the wire size, for an invalid one it over-counts, which
        # only stops the run earlier — `allow` was the remaining budget, so
        # wire bytes can never exceed MAX_TOTAL_BYTES.
        bytes_used += len(text.encode("utf-8", "replace"))
        if fstatus == "blocked":
            st["blocked_until_day"] = day
            st_changed = True
            not_read.append({"url": url, "reason": "anti-bot page (blocked)"})
            return "engine blocked (anti-bot page)"
        if fstatus != "ok":
            not_read.append({"url": url, "reason": f"fetch failed ({fstatus})"})
            return ""
        page = ps.extract_page(text)
        excerpt = (page.get("text") or "")[:MAX_EXCERPT] \
            or (page.get("description") or "")[:MAX_EXCERPT]
        if not excerpt:
            not_read.append({"url": url, "reason": "no extractable text"})
            return ""
        page_texts.append(page.get("text") or "")
        findings.append({
            "round": round_no, "url": url,
            "title": page.get("title") or "", "excerpt": excerpt,
            "accessed": day,
        })
        return ""

    # ---- seeds: direct fetches, no search engine involved ----------------
    for url in seed_urls:
        if url in seen:
            continue
        if fetched >= MAX_FETCHES:
            notes.append(f"page budget reached ({MAX_FETCHES} pages): "
                         "remaining seed URLs not fetched")
            break
        seen.add(url)
        reason = do_fetch(url, 0)
        if reason:
            stopped = reason
            break

    # ---- rounds: one query each, bounded search + fetch ------------------
    plan = [q] + followups
    used_queries = {q}
    allowed_to_search = not blocked_today
    if blocked_today:
        notes.append("search skipped: the engine is blocked today "
                     "(anti-bot answer earlier today); seed pages above, "
                     "if any, were still fetched")
    elif day_count >= cap:
        notes.append(f"search skipped: mycore.search daily cap reached "
                     f"({day_count} of {cap})")

    r = 0
    while not stopped and allowed_to_search and r < n_rounds:
        if day_count >= cap:
            notes.append(f"search skipped from round {r + 1}: daily cap "
                         f"reached ({day_count} of {cap})")
            break
        wall_left = remaining_wall()
        if wall_left <= 0:
            stopped = f"wall-clock budget reached ({WALL_CLOCK_S:g}s)"
            break
        if r < len(plan):
            query = plan[r]
        else:
            query = derive_query(q, page_texts, used_queries)
            if query is None:
                stopped = ("no follow-up query could be derived from the "
                           "pages read so far")
                break
        if query in used_queries and r > 0:
            stopped = "no unused follow-up query left"
            break
        timeout = max(1.0, min(HTTP_TIMEOUT_S, remaining_wall()))
        answer = search_fn(query, timeout)
        searches += 1
        day_count += 1
        st["day_count"] = day_count
        st_changed = True
        sent = str(answer.get("query") or query)
        queries_run.append(sent)
        used_queries.add(sent)
        rounds_run = r + 1
        status = str(answer.get("status") or "error")
        if status == ps.ST_BLOCKED:
            st["blocked_until_day"] = day
            st_changed = True
            stopped = "engine blocked (anti-bot answer to the search)"
            notes.append(f"round {r + 1}: search got an anti-bot answer; "
                         "no further search this run")
            break
        if status != ps.ST_REACHABLE:
            notes.append(f"round {r + 1}: search {status} — no results")
            r += 1
            continue
        got = 0
        results = list(answer.get("results") or [])
        for res in results:
            url = str(res.get("url") or "")
            if not url.startswith(("http://", "https://")):
                continue
            if url in seen:
                continue
            if got >= FETCHES_PER_ROUND or fetched >= MAX_FETCHES:
                unverified.append({"url": url,
                                   "title": str(res.get("title") or "")})
                continue
            seen.add(url)
            got += 1
            reason = do_fetch(url, r + 1)
            if reason:
                stopped = reason
                break
        r += 1

    if stopped:
        notes.append(f"stopped early: {stopped}")
    if own_state and st_changed:
        try:
            save_state(st)
        except OSError as e:  # noqa: BLE001 — a full disk is not a crash
            notes.append(f"state persist failed ({type(e).__name__})")
    elif not own_state:
        pass  # injected state: mutated in place for the test, never written

    report = build_report(
        question=q, day=day, rounds_run=rounds_run, n_rounds=n_rounds,
        searches=searches, fetched=fetched, bytes_used=bytes_used,
        wall_s=(tick() - t0), findings=findings, not_read=not_read,
        unverified=unverified, notes=notes, queries_run=queries_run,
        cap=cap, day_count=day_count)
    return {"status": "ok", "error": "", "report": report,
            "searches": searches, "fetched": fetched,
            "findings": len(findings), "bytes": bytes_used,
            "rounds": rounds_run}


# --------------------------------------------------------------- report -----
def build_report(*, question: str, day: str, rounds_run: int, n_rounds: int,
                 searches: int, fetched: int, bytes_used: int, wall_s: float,
                 findings: list[dict], not_read: list[dict],
                 unverified: list[dict], notes: list[str],
                 queries_run: list[str], cap: int, day_count: int) -> str:
    """Markdown report. Every finding line = verbatim excerpt + source URL +
    access date; everything else lands under the honest 'not checked'
    section; bounded to MAX_REPORT_CHARS by dropping trailing findings with
    an explicit omission note (never a silent cut mid-sentence)."""
    lines: list[str] = []
    lines.append(f"# Deep Research: {question}")
    lines.append("")
    lines.append(
        f"Generated {day} (Asia/Shanghai) · rounds {rounds_run} of {n_rounds} "
        f"· searches {searches} · pages fetched {fetched} · bytes "
        f"{bytes_used} · wall {wall_s:.1f}s · model tokens 0")
    lines.append("")
    lines.append("## Findings")
    if not findings:
        lines.append("(none — this run extracted no page text; see below)")
    omitted = 0
    shown: list[str] = []
    for i, f in enumerate(findings, 1):
        src = f["title"].strip() or "(no title)"
        shown.append(f'{i}. "{f["excerpt"]}" — {f["url"]} '
                     f"(accessed {f['accessed']})")
        shown.append(f"   source: {src}")
    # self-bound: drop trailing findings (with an explicit note) before any
    # hard truncation, so a citation is never cut in half.
    body = "\n".join(shown)
    if len("\n".join(lines)) + len(body) + 2 > MAX_REPORT_CHARS:
        keep = len(shown)
        while keep > 0 and (
                len("\n".join(lines)) + len("\n".join(shown[:keep])) + 2
                > MAX_REPORT_CHARS):
            keep -= 2  # pairs of (numbered line, source line)
        omitted = len(findings) - keep // 2
        body = "\n".join(shown[:keep])
        if omitted > 0:
            body += (f"\n… {omitted} further finding(s) omitted (report "
                     f"character bound {MAX_REPORT_CHARS})")
    lines.append(body)
    lines.append("")
    lines.append("## Not verified / could not be checked")
    unchecked: list[str] = []
    for item in unverified:
        title = item.get("title") or "(no title)"
        unchecked.append(f"{item['url']} — search result NOT fetched "
                         f"(budget/round limit); snippet only, unverified: "
                         f"{title}")
    for item in not_read:
        unchecked.append(f"{item['url']} — {item['reason']}; not cited above")
    unchecked.extend(notes)
    if day_count >= cap:
        unchecked.append(f"day ledger: {day_count} of {cap} searches used today "
                         "(shared with the profiling search leg)")
    if not unchecked:
        unchecked.append("nothing — every page this run reached was read and "
                         "is cited above")
    lines.extend(f"- {bullet}" for bullet in unchecked[:MAX_UNCHECKED_LINES])
    if len(unchecked) > MAX_UNCHECKED_LINES:
        lines.append(f"- … {len(unchecked) - MAX_UNCHECKED_LINES} more item(s) "
                     "suppressed (line bound)")
    lines.append("")
    lines.append("## Method & bounds")
    lines.append(f"- Queries run: {' | '.join(queries_run) if queries_run else '(none)'}")
    lines.append(f"- Keyless RSS search (engine `{ps.SEARCH_ENGINE}`) + GET "
                 "page reads through the owner's outbound proxy policy; "
                 "gate `mycore.search.enabled`; no credentials, no paid "
                 "service, no model calls (0 tokens), no JS rendering.")
    lines.append(f"- Bounds: rounds ≤{MAX_ROUNDS} · pages ≤{MAX_FETCHES} "
                 f"({FETCHES_PER_ROUND}/round) · {MAX_PAGE_BYTES} B/page · "
                 f"{MAX_TOTAL_BYTES} B total · {WALL_CLOCK_S:g}s wall · "
                 f"findings ≤{MAX_FINDINGS} · excerpt ≤{MAX_EXCERPT} chars · "
                 f"report ≤{MAX_REPORT_CHARS} chars.")
    lines.append("- Every line under Findings is a VERBATIM excerpt from the "
                 "page at its URL on the access date shown — nothing was "
                 "summarized, paraphrased or generated. Anything under "
                 "\"Not verified / could not be checked\" was NOT read and "
                 "must not be cited from this report.")
    report = "\n".join(lines) + "\n"
    if len(report) > MAX_REPORT_CHARS:  # last-resort safety (pairs above)
        report = report[:MAX_REPORT_CHARS] + "\n… [report character bound]\n"
    return report


# ------------------------------------------------------------- tool face ----
def run_tool(question: object, *, rounds: object = DEFAULT_ROUNDS,
             queries: object = None, seeds: object = None) -> str:
    """The `deep_research` tool body: report string, or ResearchError ->
    the registry renders an honest `ERROR:` line. Disabled/config refuse
    BEFORE any network call (see module contracts)."""
    out = run(question, rounds=rounds, queries=queries, seeds=seeds)
    if out["status"] == "disabled":
        raise ResearchError(
            "deep research disabled: settings mycore.search.enabled is off "
            "(no network call was made)")
    if out["status"] == "config":
        raise ResearchError(
            "bad mycore.search settings: "
            + str(out.get("error") or "")[:ERR_SNIPPET])
    return out["report"]
