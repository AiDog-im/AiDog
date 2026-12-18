#!/usr/bin/env bash
# Launcher for the mycore production chat service (P5-2).
# Credentials NEVER touch argv: the allowlist derives operator env
# AIDOG_TG_ALLOWED_USERS > own-line slot in secrets.env (P5-5: the profile
# .env indirection retired with the upstream shim); the token derives
# secrets.env MYCORE_TG_TOKEN (absent until the owner provisions the
# dedicated second bot -> fail-closed).
#
# Usage:
#   run_service.sh            # exec the service (from repo root)
#   run_service.sh --check    # readiness only: 0 ready / 3 no allowlist /
#                             # 4 no token / 2 wiring error (no output)
#                             # (car F: invalid AIDOG_PROFILE = 5, fail-closed)
#                             # (0.5.85: a channel-only install — no TG token
#                             #  + >=1 enabled non-TG channel — is ready too,
#                             #  judged by mycore.service --channel-only-check)
#
# Car F (§13.1) profile seam — AIDOG_PROFILE unset = byte-identical legacy
# behavior; set = this profile's own secrets.env + own state root:
#   AIDOG_PROFILE=<name>   profile dir under <repo>/profiles/<name>
#   AIDOG_MC_STATE         defaults to profiles/<name>/state (explicit env wins)
#
# English comments per repo i18n policy.
set -u
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
PY="${AIDOG_PYTHON:-$(command -v python3)}"

SECRETS="$REPO/secrets.env"
if [ -n "${AIDOG_PROFILE:-}" ]; then
  # Fail-closed name gate: a typo must never fall through to another
  # profile's brain (same whitelist as lib/profile_paths.py).
  if [[ ! "$AIDOG_PROFILE" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ ]]; then
    echo "run_service: invalid AIDOG_PROFILE='$AIDOG_PROFILE' (expected [a-z0-9][a-z0-9_-]{0,31})" >&2
    exit 5
  fi
  SECRETS="$REPO/profiles/$AIDOG_PROFILE/secrets.env"
  export AIDOG_MC_STATE="${AIDOG_MC_STATE:-$REPO/profiles/$AIDOG_PROFILE/state}"
fi

if [ -f "$SECRETS" ] && [ "$(head -c 4 "$SECRETS")" = "SAFE" ]; then
  # E2: ciphertext is not sed-able — pull exactly the two readiness slots
  # through the store helper (stdout captured into these vars; values never
  # in argv, never printed). Fail-closed: an unreadable store exits like an
  # absent slot would (--check 3 / launch refuse).
  _aidog_slots="$("$PY" "$REPO/deploy/aidog_secrets.py" shell-env \
    AIDOG_TG_ALLOWED_USERS MYCORE_TG_TOKEN)" || exit 3
  eval "$_aidog_slots"
  unset _aidog_slots
else
  if [ -z "${AIDOG_TG_ALLOWED_USERS:-}" ]; then
    AIDOG_TG_ALLOWED_USERS=$(sed -n 's/^AIDOG_TG_ALLOWED_USERS=\([^[:space:]]*\).*/\1/p' \
      "$SECRETS" 2>/dev/null | head -1)
  fi
  if [ -z "${MYCORE_TG_TOKEN:-}" ]; then
    MYCORE_TG_TOKEN=$(sed -n 's/^MYCORE_TG_TOKEN=\([^[:space:]]*\).*/\1/p' \
      "$SECRETS" 2>/dev/null | head -1)
  fi
fi
export AIDOG_TG_ALLOWED_USERS MYCORE_TG_TOKEN

if [ "${1:-}" = "--check" ]; then
  # Readiness: TG slots complete -> ready (historical behaviour). Incomplete
  # TG slots -> only a channel-only install may be ready (0.5.85, user report
  # #4): mycore.service --channel-only-check is the SAME judgment Gate 1
  # uses (no TG token + >=1 enabled non-TG channel), so the launcher and
  # the service can never disagree. No enabled channel -> the historical
  # exit 3/4 fail-closed refusal stands.
  if [ -n "${AIDOG_TG_ALLOWED_USERS:-}" ] && [ -n "${MYCORE_TG_TOKEN:-}" ]; then
    exit 0
  fi
  if (cd "$REPO" && "$PY" -m mycore.service --channel-only-check >/dev/null 2>&1); then
    exit 0
  fi
  [ -z "${AIDOG_TG_ALLOWED_USERS:-}" ] && exit 3
  [ -z "${MYCORE_TG_TOKEN:-}" ] && exit 4
fi
cd "$REPO" || exit 2
# Profile state root must exist before the service opens its pidfile/log
# (default profile: unchanged — boot_services.sh owns that mkdir).
if [ -n "${AIDOG_PROFILE:-}" ] && [ -n "${AIDOG_MC_STATE:-}" ]; then
  mkdir -p "$AIDOG_MC_STATE" || exit 2
fi
exec "$PY" -m mycore.service
