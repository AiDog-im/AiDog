#!/usr/bin/env bash
# install.sh — one-command fresh install for I'm AiDog (idempotent; safe to re-run).
#
# What it does, in order:
#   1. preflight  — python3 (>=3.10) and tmux present, web port not hijacked
#   2. provision  — create machine-local files from sanitized templates,
#                   ONLY when missing (never overwrites existing values)
#   3. cli        — put `aidog` on PATH (deploy/install_cli.sh, idempotent)
#   4. boot       — start console + mycore service + watchdog
#                   (the chat service is fail-closed by design until the
#                    bot token + allowlist slots are provisioned — that is
#                    reported as "pending", not as a failure)
#   5. verify     — console health, run_service readiness, model endpoint,
#                   empty credential slot NAMES (values are never printed),
#                   doctor summary (bare exit code — no pipes)
#   6. next steps — the honest closing card (console URL from the SAME port
#                   logic as step 1, the one thing to do first, where a bot
#                   is configured, how to check status). A real run on an
#                   interactive TTY also OFFERS to open the console in the
#                   browser; --check, a pipe and AIDOG_NONINTERACTIVE
#                   (aidog setup --yes) print the card only — the install
#                   never blocks and never fails because a browser could
#                   not open.
#
# Exit codes:
#   0 = fully ready (doctor clean, service provisioned, console healthy)
#   2 = installed, but credentials and/or model backend still pending
#       (fail-closed by design — see the report below)
#   1 = hard failure (missing prerequisite, port conflict, boot failure)
#
# Usage:
#   bash deploy/install.sh     # from a clone of the product repository
#   bash deploy/install.sh --check
#                               # REPORT ONLY: same status logic below, zero
#                               # writes (no provisioning, no CLI install, no
#                               # boot, no logs). EXIT CONTRACT (car A, made
#                               # explicit for automation callers):
#                               #   --check exits 0 = fully ready (all
#                               #     preflight checks pass, doctor clean)
#                               #   --check exits 2 = installed but pending
#                               #     (credential slots and/or model backend
#                               #     still empty — fail-closed by design)
#                               #   --check exits 1 = hard prerequisite failure
#                               #     (python3/tmux missing, port hijacked, …)
#                               # Identical semantics to `aidog setup --check`.
#   aidog setup                # interactive wizard (fill slots, then boot +
#                              # verify); --check status, --yes = this script
#
# English output per repo i18n policy (all docs/source are English).
set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO" || exit 1

# Car A2 (port standard 2026-11-01): env override > web/port.local > 19167.
WEB_PORT="${AIDOG_WEB_PORT:-}"
if [ -z "$WEB_PORT" ] && [ -f "$REPO/web/port.local" ]; then
  WEB_PORT="$(tr -cd '0-9' < "$REPO/web/port.local")"
fi
WEB_PORT="${WEB_PORT:-19167}"
PENDING=0

# --check: report-only mode (T-3 delivery gap). Only this flag is parsed;
# every other argv (notably --yes) keeps the exact pre-existing behavior.
CHECK_ONLY=0
for arg in "$@"; do
  [ "$arg" = "--check" ] && CHECK_ONLY=1
done

# Novice onboarding car (A): the console URL for the closing card — the
# SAME port logic as the top of this file (env > web/port.local > 19167),
# never a hardcoded number.
console_url() { printf 'http://127.0.0.1:%s' "$WEB_PORT"; }

say()  { printf '[install] %s\n' "$*"; }
step() { printf '\n[install] == %s\n' "$*"; }
note() { printf '[install]   %s\n' "$*"; }

# ------------------------------------------------------------- preflight ---
step "preflight"
if ! command -v python3 >/dev/null 2>&1; then
  echo "[install] FAIL: python3 not found (install Python 3.10+ first)" >&2; exit 1
fi
python3 - <<'PY' || { echo "[install] FAIL: python3 >= 3.10 required" >&2; exit 1; }
import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)
PY
note "python3 $(python3 -c 'import sys; print(".".join(map(str, sys.version_info[:3])))')"
if ! command -v tmux >/dev/null 2>&1; then
  # aibox difficulty car (0.5.91): tmux used to demand `sudo apt-get install`
  # — the #1 install-difficulty driver. Bootstrap a user-space tmux instead
  # (no admin rights; ~/.local/share/aidog/tmux + ~/.local/bin/tmux wrapper).
  # --check never writes: report-only keeps the historical hard failure.
  if [ "$CHECK_ONLY" = 1 ]; then
    echo "[install] FAIL: tmux not found (run without --check to bootstrap it, no admin rights needed)" >&2
    exit 1
  fi
  note "tmux not found — bootstrapping a user-space copy (no admin rights)"
  if bash deploy/bootstrap_tmux.sh; then
    # same shell: make the wrapper visible to every step below (boot/verify)
    PATH="$HOME/.local/bin:$PATH"; export PATH
    note "tmux ready: $(command -v tmux) ($(tmux -V 2>/dev/null | tr -d '\n'))"
  else
    echo "[install] FAIL: tmux not found and bootstrap failed (fallback: sudo apt-get install tmux)" >&2
    exit 1
  fi
fi
if ! command -v tmux >/dev/null 2>&1; then
  echo "[install] FAIL: tmux not found even after bootstrap (is $HOME/.local/bin on PATH?)" >&2
  exit 1
fi
command -v git >/dev/null 2>&1 || note "WARN: git not found — version updates (aidog update) need it"
if [ ! -d "$REPO/.git" ]; then
  note "WARN: not a git checkout — updates unavailable (fine for archives)"
fi

# Port 19167 must be free, our own console, or a hard conflict.
code="$(curl -s -o /dev/null -m 2 -w '%{http_code}' "http://127.0.0.1:$WEB_PORT/api/health" 2>/dev/null || true)"
if [ "$code" = "200" ]; then
  note "web console :$WEB_PORT already healthy (reusing it)"
elif [ -n "$code" ] && [ "$code" != "000" ]; then
  echo "[install] FAIL: port $WEB_PORT is used by another service (HTTP $code)" >&2
  exit 1
fi

# ----------------------------------------------------------- provision ----
if [ "$CHECK_ONLY" = 1 ]; then
  step "machine-local files (report only — --check never writes)"
else
  step "machine-local files (created only when missing)"
fi
# Copies a template to a machine-local (gitignored) path if absent.
provision() {
  local dst="$1" src="$2"
  if [ -e "$dst" ]; then
    note "kept existing: $dst"
  elif [ ! -f "$src" ]; then
    note "FAIL: template missing: $src" >&2; PENDING=1
  else
    cp "$src" "$dst" && note "created: $dst"
  fi
}
if [ "$CHECK_ONLY" = 1 ]; then
  # report only: never cp/chmod — an absent machine-local file is pending.
  for dst in secrets.env deploy/watchdog.local deploy/watchdog.mycore.local \
             web/settings.json; do
    if [ -e "$dst" ]; then
      note "present: $dst"
    else
      note "absent: $dst (--check never creates it; run without --check)"
      PENDING=1
    fi
  done
else
  provision secrets.env                secrets.env.example
  provision deploy/watchdog.local      deploy/watchdog.local.example
  provision deploy/watchdog.mycore.local deploy/watchdog.mycore.example.json
  provision web/settings.json          web/settings.example.json
fi
# deploy/memory_sources.local is deliberately NOT created: its template ships
# placeholder paths (/path/to/...) which would break the memory chain — the
# chain falls back to its documented defaults when the file is absent.
if [ "$CHECK_ONLY" = 0 ] && [ -f secrets.env ]; then
  chmod 600 secrets.env 2>/dev/null || true   # 9p/CIFS mounts reject chmod (harmless there)
fi
# credentials whose value a human must supply (names only — never values).
# Presence rule mirrors doctor's env_line_value: the value must be the only
# content on its own `KEY=value` line (inline comments are NOT a value).
#   required   — the product refuses full operation without them (doctor's
#                mycore.secrets.slots + run_service --check)
#   recommended — features degrade without them (never block READY):
#                 MODEL_API_KEY only matters when the model endpoint needs a
#                 key; AIDOG_GH_PAT authenticates GitHub reads for aidog update
#                 (optional on the public repo; anonymous reads are rate-limited)
SLOTS_REQUIRED="WEB_TOKEN MYCORE_TG_TOKEN AIDOG_TG_ALLOWED_USERS"
SLOTS_RECOMMENDED="MODEL_API_KEY AIDOG_GH_PAT"
# E2: ciphertext is not greppable — a store that starts with the SAFE
# magic is read through the store helper instead (one python cost for the
# whole list). A locked store reports EVERY name: presence is unknowable,
# so fail-closed pending is the honest answer. Plain stores keep the exact
# historical grep below (default-off byte-identical rule).
SECRETS_STATE=""
if [ -f secrets.env ] && [ "$(head -c 4 secrets.env)" = "SAFE" ]; then
  SECRETS_STATE="$(python3 deploy/aidog_secrets.py status --state 2>/dev/null)" || SECRETS_STATE="unknown"
  note "secrets.env: E2 encrypted (state: $SECRETS_STATE) — presence via store reader"
fi
slot_empty() { ! grep -Eq "^$1=[^[:space:]]+$" secrets.env 2>/dev/null; }
empty_required="" empty_recommended=""
if [ -n "$SECRETS_STATE" ]; then
  empty_required="$(python3 deploy/aidog_secrets.py empty-slots $SLOTS_REQUIRED 2>/dev/null)" || empty_required="$SLOTS_REQUIRED"
  [ -n "$empty_required" ] && empty_required=" $empty_required"
  empty_recommended="$(python3 deploy/aidog_secrets.py empty-slots $SLOTS_RECOMMENDED 2>/dev/null)" || empty_recommended="$SLOTS_RECOMMENDED"
  [ -n "$empty_recommended" ] && empty_recommended=" $empty_recommended"
else
  for k in $SLOTS_REQUIRED; do
    slot_empty "$k" && empty_required="$empty_required $k"
  done
  for k in $SLOTS_RECOMMENDED; do
    slot_empty "$k" && empty_recommended="$empty_recommended $k"
  done
fi
if [ -n "$empty_required" ]; then
  note "secrets.env REQUIRED slots still empty:$empty_required"
  note "  -> edit secrets.env (values live only there; never paste them anywhere else)"
  PENDING=1
else
  note "secrets.env: required slots filled (values not shown)"
fi
if [ -n "$empty_recommended" ]; then
  note "recommended slots empty (fine unless you need them):$empty_recommended"
fi

# ----------------------------------------------------------------- cli ----
step "CLI"
if [ "$CHECK_ONLY" = 1 ]; then
  # report only: never installs (no writes), and a PATH miss is NOT pending —
  # a fresh shell may simply need its PATH refreshed after a real install.
  if command -v aidog >/dev/null 2>&1; then
    note "aidog command installed ($(command -v aidog))"
  else
    note "aidog command not on PATH (--check never installs: bash deploy/install_cli.sh)"
  fi
elif bash deploy/install_cli.sh; then
  note "aidog command installed ($(command -v aidog 2>/dev/null || echo 'path refreshed — open a new shell'))"
else
  echo "[install] FAIL: CLI install failed" >&2; exit 1
fi

# ----------------------------------------------------------------- boot ----
if [ "$CHECK_ONLY" = 1 ]; then
  step "boot runtime (report only — --check never starts anything)"
else
  step "boot runtime (console + chat service + watchdog)"
fi
if [ "$CHECK_ONLY" = 1 ]; then
  note "--check: boot skipped (report only — nothing is started or written)"
elif ! bash deploy/boot_services.sh start; then
  echo "[install] FAIL: boot_services start failed — see its output above" >&2
  exit 1
fi

# --------------------------------------------------------------- verify ----
step "verify"
CONSOLE_OK=0
# 1) web console
if [ "$(curl -s -o /dev/null -m 3 -w '%{http_code}' "http://127.0.0.1:$WEB_PORT/api/health" || true)" = "200" ]; then
  note "web console http://127.0.0.1:$WEB_PORT/api/health -> ok"
  CONSOLE_OK=1
else
  if [ "$CHECK_ONLY" = 1 ]; then
    note "web console not running (--check does not boot; bash deploy/boot_services.sh start)"
  else
    note "FAIL: web console not healthy"
  fi
  PENDING=1
fi
# 2) chat service readiness (rc: 0 ready / 3 no allowlist / 4 no token / 2 wiring)
bash deploy/run_service.sh --check; rc=$?
case "$rc" in
  0) note "chat service: ready (allowlist + token provisioned)";;
  3) note "chat service: PENDING — AIDOG_TG_ALLOWED_USERS not set (fail-closed)"; PENDING=1;;
  4) note "chat service: PENDING — MYCORE_TG_TOKEN not set (fail-closed)"; PENDING=1;;
  *) note "chat service: PENDING — wiring error (rc=$rc)"; PENDING=1;;
esac
# 3) model endpoint (same source of truth as doctor: web/settings.json mycore.base_url)
model_base="$(python3 - <<'PY'
import json
try:
    mc = json.load(open("web/settings.json")).get("mycore") or {}
    print(mc.get("base_url") or "http://127.0.0.1:3460/v1")
except Exception:
    print("http://127.0.0.1:3460/v1")
PY
)"
mcode="$(curl -s -o /dev/null -m 3 -w '%{http_code}' "$model_base/models" 2>/dev/null || true)"
if [ "$mcode" = "200" ]; then
  note "model endpoint $model_base -> ok"
elif [ -n "$mcode" ] && [ "$mcode" != "000" ]; then
  note "model endpoint $model_base -> HTTP $mcode (check MODEL_API_KEY / backend config)"
  PENDING=1
else
  note "model endpoint $model_base unreachable — point web/settings.json mycore.base_url"
  note "  at any OpenAI-compatible endpoint you have (see docs/installation.md)"
  PENDING=1
fi
# 4) doctor — run bare, capture the rc directly (never through a pipe).
# The watchdog persists supervision state at the end of its first cycle;
# wait briefly so a fresh install's doctor run does not race that write.
# --check never waits (no boot was run) and never writes the log file.
if [ "$CHECK_ONLY" = 0 ]; then
  for _i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
    [ -f deploy/watchdog.mycore.local.state.json ] && break
    sleep 1
  done
fi
if [ "$CHECK_ONLY" = 1 ]; then
  doctor_out="$(python3 deploy/aidog_doctor.py 2>&1)"; doctor_rc=$?
  note "doctor exit=$doctor_rc (--check: full report not written to disk)"
  printf '%s\n' "$doctor_out" | tail -n 1 | sed 's/^/[install]   /'
else
  mkdir -p data
  python3 deploy/aidog_doctor.py > data/install_doctor.log 2>&1; doctor_rc=$?
  note "doctor exit=$doctor_rc — full report: data/install_doctor.log"
  tail -n 1 data/install_doctor.log 2>/dev/null | sed 's/^/[install]   /'
fi

# ------------------------------------------------------------ next steps --
# Novice onboarding car (A): EVERY install path ends with the same honest
# card — the exact console URL (the port logic above, never hardcoded), the
# ONE thing to do first, where a bot is configured and how to check status.
# `state` = ready | pending, so the first line never promises a console that
# is not up yet. --check prints the card too (report-only: print, never
# prompt — its contract is zero interaction).
next_steps() {
  local state="$1"
  step "next steps"
  say "console:   $(console_url)"
  if [ "$state" = "ready" ]; then
    say "first:     open the console and send one message in Chat"
  else
    say "first:     resolve the items above, then open the console and send one message in Chat"
  fi
  say "bot:       Settings -> Telegram (token + allowlist) — or run:  aidog setup"
  say "status:    aidog setup --check"
}

# Interactive ONLY, and only for a real run whose console answered /api/health.
# Never on a pipe, never under --check (report-only), never under
# AIDOG_NONINTERACTIVE (aidog setup --yes keeps its non-interactive contract).
# A declined prompt, a missing opener or a failing opener prints one line and
# changes NOTHING: the exit code below is decided before this runs.
offer_browser() {
  [ "$CHECK_ONLY" = 0 ] || return 0
  [ -z "${AIDOG_NONINTERACTIVE:-}" ] || return 0
  [ -t 0 ] || return 0
  [ "$CONSOLE_OK" = 1 ] || return 0
  local url ans=""
  url="$(console_url)"
  printf '[install] open %s in your browser now? [y/N] ' "$url"
  read -r ans || ans=""
  case "$ans" in
    y|Y|yes|YES)
      if command -v xdg-open >/dev/null 2>&1; then
        xdg-open "$url" >/dev/null 2>&1 || say "could not open a browser — visit $url yourself"
      elif command -v open >/dev/null 2>&1; then
        open "$url" >/dev/null 2>&1 || say "could not open a browser — visit $url yourself"
      else
        say "no browser opener found — visit $url yourself"
      fi ;;
    *) say "not opening a browser — visit $url any time" ;;
  esac
}

# ----------------------------------------------------------------- done ----
step "result"
if [ "$doctor_rc" -eq 0 ] && [ "$PENDING" -eq 0 ]; then
  say "READY — everything provisioned and green."
  [ "$CHECK_ONLY" = 1 ] && say "--check: report only — nothing was written, installed or booted."
  next_steps ready
  offer_browser
  exit 0
else
  if [ "$CHECK_ONLY" = 1 ]; then
    say "PENDING — items above are missing/incomplete (fail-closed; --check wrote nothing)."
    say "fill the listed slots in secrets.env / settings, then run:  aidog setup"
  else
    say "INSTALLED — pending items above (fail-closed by design, nothing broken)."
    say "fill the listed slots in secrets.env / settings, then re-run:  aidog setup"
  fi
  next_steps pending
  offer_browser
  exit 2
fi
