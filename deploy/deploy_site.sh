#!/usr/bin/env bash
# deploy_site.sh — publish site/ to Cloudflare Pages and keep aidog.im pointed
# at it. Idempotent maintainer op; safe to re-run any time.
#
#   bash deploy/deploy_site.sh          # deploy + ensure domains/DNS + verify
#   bash deploy/deploy_site.sh --check  # verify only (no deploy, no writes)
#
# Also idempotently keeps the visit counter alive (docs/features/site_visibility.md)
# and provisions the D2 usage ledger: ensures KV namespace "aidog-site-visits"
# + VISITS binding (legacy, kept for rollback) AND the D1 database
# "aidog-site-ledger" + LEDGER binding + schema migration + one-time visits
# seed from KV, so site/functions/api/{ledger,stats,visits}.js can serve the
# public charts and counters. See docs/design/usage_ledger_design.md.
#
# Credential slots (secrets.env, values never echoed):
#   AIDOG_CF_API_TOKEN   Pages edit + zone read + Cache Purge
#                        (wrangler + Pages domains API + post-deploy purge)
#   AIDOG_CF_DNS_TOKEN   zone DNS read/write (record ensure)
#   AIDOG_CF_ACCOUNT_ID / AIDOG_CF_ZONE_ID
set -euo pipefail

# wrangler's update-check calls registry.npmjs.org directly (bypassing this
# machine's proxy) and hangs before the banner on a slow egress path: two
# site deploys died at 30 minutes with nothing printed after the D1 binding.
# Only 'true'/'false' are accepted by wrangler -- a bare 1 is an error.
export WRANGLER_HIDE_BANNER=true
cd "$(dirname "$0")/.."

PROJECT=aidog-site
TARGET=aidog-site.pages.dev
DOMAINS=("aidog.im" "www.aidog.im")
CHECK_ONLY=0
case "$#:${1:-}" in
  0:) ;;
  1:--check) CHECK_ONLY=1 ;;
  *) echo 'Usage: deploy_site.sh [--check]' >&2; exit 2 ;;
esac

die() { echo "DEPLOY_SITE: $*" >&2; exit 1; }

cfjson() { # cfjson METHOD URL [token] [body]
  local method=$1 url=$2 token=${3:-$AIDOG_CF_API_TOKEN} body=${4:-}
  if [ -n "$body" ]; then
    curl -s --noproxy '*' --max-time 20 -X "$method" \
      -H "Authorization: Bearer $token" -H "Content-Type: application/json" \
      -d "$body" "$url"
  else
    curl -s --noproxy '*' --max-time 20 -X "$method" \
      -H "Authorization: Bearer $token" "$url"
  fi
}

# Purge after upload/domain setup, before public verification. Keep credentials
# in the child environment and never print API response bodies or exceptions.
# HTTP 200 alone is insufficient: Cloudflare can return success:false in JSON.
cf_purge_cache() {
  python3 - <<'PYPURGE'
import json, os, sys, time, urllib.error, urllib.request

url = "https://api.cloudflare.com/client/v4/zones/" + os.environ["AIDOG_CF_ZONE_ID"] + "/purge_cache"
request = urllib.request.Request(
    url, data=b'{"purge_everything":true}', method="POST",
    headers={"Authorization": "Bearer " + os.environ["AIDOG_CF_API_TOKEN"],
             "Content-Type": "application/json"})
# Match the direct connection used by the other Cloudflare operations.
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
for attempt in range(3):
    retryable = False
    try:
        with opener.open(request, timeout=20) as response:
            status = response.status
            raw = response.read()
        if not 200 <= status < 300:
            retryable = status == 429 or status >= 500
        else:
            payload = json.loads(raw)
            result = payload.get("result") if isinstance(payload, dict) else None
            if (isinstance(payload, dict) and payload.get("success") is True
                    and payload.get("errors") == [] and isinstance(result, dict)
                    and isinstance(result.get("id"), str) and result["id"].strip()):
                print("DEPLOY_SITE: Cloudflare zone cache purge confirmed")
                sys.exit(0)
    except urllib.error.HTTPError as error:
        retryable = error.code == 429 or error.code >= 500
    except (urllib.error.URLError, OSError):
        retryable = True
    except (ValueError, TypeError):
        pass
    if not retryable or attempt == 2:
        print("DEPLOY_SITE: cache purge failed or was not confirmed; check token Cache Purge permission and Cloudflare status", file=sys.stderr)
        sys.exit(1)
    time.sleep(attempt + 1)
PYPURGE
}

if [ "$CHECK_ONLY" -eq 0 ]; then
  # ---- credentials (subshell load; never print values) -----------------------
  [ -f secrets.env ] || die "secrets.env missing"
  if [ "$(head -c 4 secrets.env)" = "SAFE" ]; then
    # E2: the store is encrypted — decrypt into THIS shell's memory only
    # (stdout is captured by $(...), never echoed; the passphrase travels
    # only inside the helper's child env, never in argv).
    _aidog_env="$(python3 deploy/aidog_secrets.py shell-env)" \
      || die "secrets.env locked/unreadable (E2) — run: aidog secrets status"
    eval "$_aidog_env"
    unset _aidog_env
  else
    set -a; . ./secrets.env; set +a
  fi
  : "${AIDOG_CF_API_TOKEN:?AIDOG_CF_API_TOKEN missing}"
  : "${AIDOG_CF_DNS_TOKEN:?AIDOG_CF_DNS_TOKEN missing}"
  : "${AIDOG_CF_ACCOUNT_ID:?AIDOG_CF_ACCOUNT_ID missing}"
  : "${AIDOG_CF_ZONE_ID:?AIDOG_CF_ZONE_ID missing}"
  export CLOUDFLARE_API_TOKEN="$AIDOG_CF_API_TOKEN"
  export CLOUDFLARE_ACCOUNT_ID="$AIDOG_CF_ACCOUNT_ID"
  API="https://api.cloudflare.com/client/v4"

  # ---- 0) ensure KV counter namespace + Pages binding (idempotent) ---------
  # Namespace title fixed; binding = VISITS on both environments so the
  # rollback configuration sees env.VISITS. The live counter uses D1.
  KV_TITLE=aidog-site-visits
  kvid=$(cfjson GET "$API/accounts/$AIDOG_CF_ACCOUNT_ID/storage/kv/namespaces" \
    | python3 -c 'import json,sys
for ns in (json.load(sys.stdin).get("result") or []):
    if ns.get("title")=="aidog-site-visits": print(ns["id"]); break' 2>/dev/null || true)
  if [ -z "$kvid" ]; then
    resp=$(cfjson POST "$API/accounts/$AIDOG_CF_ACCOUNT_ID/storage/kv/namespaces" \
      "$AIDOG_CF_API_TOKEN" "{\"title\":\"$KV_TITLE\"}")
    kvid=$(printf '%s' "$resp" | python3 -c 'import json,sys
d=json.load(sys.stdin); print(d["result"]["id"] if d.get("success") else "")' 2>/dev/null || true)
    [ -n "$kvid" ] && echo "DEPLOY_SITE: KV namespace created ($KV_TITLE)"
  else
    echo "DEPLOY_SITE: KV namespace reused ($KV_TITLE)"
  fi
  if [ -z "$kvid" ]; then
    echo "DEPLOY_SITE: WARN KV namespace ensure failed — token likely lacks Workers KV Storage:Edit; KV rollback unavailable" >&2
  else
    proj=$(cfjson GET "$API/accounts/$AIDOG_CF_ACCOUNT_ID/pages/projects/$PROJECT")
    need=$(printf '%s' "$proj" | python3 -c 'import json,sys
d=json.load(sys.stdin); kvid=sys.argv[1]
dc=(d.get("result") or {}).get("deployment_configs") or {}
ok=all((((dc.get(e) or {}).get("kv_namespaces") or {}).get("VISITS") or {}).get("namespace_id")==kvid for e in ("production","preview"))
print("no" if ok else "yes")' "$kvid" 2>/dev/null || echo unknown)
    if [ "$need" = "yes" ]; then
      body=$(printf '%s' "$proj" | python3 -c 'import json,sys
d=json.load(sys.stdin); kvid=sys.argv[1]
dc=(d.get("result") or {}).get("deployment_configs") or {}
for e in ("production","preview"):
    cfg=dc.setdefault(e, {})
    cfg["kv_namespaces"]={**(cfg.get("kv_namespaces") or {}), "VISITS": {"namespace_id": kvid}}
print(json.dumps({"deployment_configs": dc}))' "$kvid")
      out=$(cfjson PATCH "$API/accounts/$AIDOG_CF_ACCOUNT_ID/pages/projects/$PROJECT" \
        "$AIDOG_CF_API_TOKEN" "$body")
      ok=$(printf '%s' "$out" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("success"))' 2>/dev/null || echo parse_error)
      echo "DEPLOY_SITE: KV binding VISITS -> $kvid ensure ($ok)"
      [ "$ok" = "True" ] || echo "DEPLOY_SITE: WARN binding patch result=$ok — KV rollback may be unavailable" >&2
    else
      echo "DEPLOY_SITE: KV binding VISITS already -> $kvid"
    fi
  fi

  # ---- 0b) ensure D1 ledger database + Pages binding (idempotent) -------
  # D2 car: ONE D1 database backs /api/ledger (reports), /api/stats (public
  # aggregates) and the migrated /api/visits counter. Missing permission =>
  # WARN during provisioning; verification fails if required storage is unavailable.
  D1_NAME=aidog-site-ledger
  dbid=$(cfjson GET "$API/accounts/$AIDOG_CF_ACCOUNT_ID/d1/database" \
    | python3 -c 'import json,sys
for db in (json.load(sys.stdin).get("result") or []):
    if db.get("name")=="aidog-site-ledger": print(db["uuid"]); break' 2>/dev/null || true)
  if [ -z "$dbid" ]; then
    resp=$(cfjson POST "$API/accounts/$AIDOG_CF_ACCOUNT_ID/d1/database" \
      "$AIDOG_CF_API_TOKEN" "{\"name\":\"$D1_NAME\"}")
    # D1 create answers {result:{uuid:...}} — D1 never returns a key "id".
    dbid=$(printf '%s' "$resp" | python3 -c 'import json,sys
d=json.load(sys.stdin); print(d["result"]["uuid"] if d.get("success") else "")' 2>/dev/null || true)
    [ -n "$dbid" ] && echo "DEPLOY_SITE: D1 database created ($D1_NAME)"
  else
    echo "DEPLOY_SITE: D1 database reused ($D1_NAME)"
  fi
  if [ -z "$dbid" ]; then
    echo "DEPLOY_SITE: WARN D1 ensure failed — token likely lacks D1 Edit; required D1-backed endpoints may fail verification" >&2
  else
    proj=$(cfjson GET "$API/accounts/$AIDOG_CF_ACCOUNT_ID/pages/projects/$PROJECT")
    # Pages API quirk (measured): the d1_databases entry key is `id`, NOT
    # `database_id` (wrangler.toml naming) — with database_id the PATCH is
    # rejected as "Invalid database UUID ()".
    need=$(printf '%s' "$proj" | python3 -c 'import json,sys
d=json.load(sys.stdin); dbid=sys.argv[1]
dc=(d.get("result") or {}).get("deployment_configs") or {}
ok=all((((dc.get(e) or {}).get("d1_databases") or {}).get("LEDGER") or {}).get("id")==dbid for e in ("production","preview"))
print("no" if ok else "yes")' "$dbid" 2>/dev/null || echo unknown)
    if [ "$need" = "yes" ]; then
      body=$(printf '%s' "$proj" | python3 -c 'import json,sys
d=json.load(sys.stdin); dbid=sys.argv[1]
dc=(d.get("result") or {}).get("deployment_configs") or {}
for e in ("production","preview"):
    cfg=dc.setdefault(e, {})
    cfg["d1_databases"]={**(cfg.get("d1_databases") or {}), "LEDGER": {"id": dbid, "database_name": "aidog-site-ledger"}}
print(json.dumps({"deployment_configs": dc}))' "$dbid")
      out=$(cfjson PATCH "$API/accounts/$AIDOG_CF_ACCOUNT_ID/pages/projects/$PROJECT" \
        "$AIDOG_CF_API_TOKEN" "$body")
      ok=$(printf '%s' "$out" | python3 -c 'import json,sys; print(json.load(sys.stdin).get("success"))' 2>/dev/null || echo parse_error)
      echo "DEPLOY_SITE: D1 binding LEDGER -> $dbid ensure ($ok)"
      [ "$ok" = "True" ] || echo "DEPLOY_SITE: WARN d1 binding patch result=$ok — required D1-backed endpoints may fail verification" >&2
    else
      echo "DEPLOY_SITE: D1 binding LEDGER already -> $dbid"
    fi
    # schema migration (idempotent: CREATE IF NOT EXISTS). The known wrangler
    # flake is `fetch failed` — one silent retry, then an honest WARN.
    d1_migrate() {
      ( cd site && wrangler d1 execute "$D1_NAME" --remote \
          --file ../deploy/d1_migrations/0001_init.sql >/dev/null 2>&1 )
    }
    if d1_migrate || d1_migrate; then
      echo "DEPLOY_SITE: D1 migration applied ($D1_NAME)"
    else
      echo "DEPLOY_SITE: WARN D1 migration failed — endpoints will 503 until it lands" >&2
    fi
    # one-time visits migration: max-seed site_visits with the historical KV
    # count so the public number continues instead of restarting at zero.
    if [ -n "${kvid:-}" ]; then
      kvcount=$(curl -s --noproxy '*' --max-time 20 \
        -H "Authorization: Bearer $AIDOG_CF_API_TOKEN" \
        "$API/accounts/$AIDOG_CF_ACCOUNT_ID/storage/kv/namespaces/$kvid/values/count" 2>/dev/null || true)
      if printf '%s' "$kvcount" | grep -Eq '^[0-9]+$'; then
        if ( cd site && wrangler d1 execute "$D1_NAME" --remote --command \
            "INSERT INTO site_visits(name,count) VALUES('count',$kvcount) ON CONFLICT(name) DO UPDATE SET count=MAX(count,$kvcount)" \
            >/dev/null 2>&1 ); then
          echo "DEPLOY_SITE: visits counter seeded from KV (count >= $kvcount)"
        else
          echo "DEPLOY_SITE: WARN visits seed from KV failed — counter continues from live writes" >&2
        fi
      else
        echo "DEPLOY_SITE: visits seed skipped (KV count absent/zero)"
      fi
    fi
  fi

  # ---- 0) GitHub pulse snapshot (car G #7) ---------------------------------
  # Writes site/data/gh.json from the GitHub API. Token comes from the
  # environment ONLY (never argv), zero CF cost: the page reads this static
  # dated file. If the API is unreachable the previous snapshot is KEPT
  # (stale-but-honest — it carries its own fetched_at) and nothing fake is
  # ever produced. The python below never returns non-zero (set -e safe).
  snapshot_github() {
    python3 - <<'PYSNAP' || { echo "DEPLOY_SITE: WARN gh snapshot failed — keeping previous site/data/gh.json" >&2; return 0; }
import datetime, json, os, urllib.error, urllib.request

API = "https://api.github.com"
OWNER, NAME = "AiDog-im", "AiDog"
token = os.environ.get("AIDOG_COMMUNITY_PAT") or os.environ.get("AIDOG_GH_PAT") or ""

def req(url, payload=None):
    headers = {"Accept": "application/vnd.github+json",
               "User-Agent": "aidog-deploy-site"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(payload).encode() if payload is not None else None
    if data is not None:
        headers["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.urlopen(r, timeout=25) as resp:
        return json.loads(resp.read().decode() or "{}")

# repo totals (required — any failure keeps the previous snapshot)
repo = req(f"{API}/repos/{OWNER}/{NAME}")
# Missing/invalid counters must NOT become dated zeros: keep the previous
# snapshot instead (astra audit 2026-12-06, finding 3 — the page would
# otherwise redistribute a fabricated 0 as a fresh, dated number).
counts = {}
for _key, _src in (("stars", "stargazers_count"),
                   ("forks", "forks_count"),
                   ("watchers", "subscribers_count")):
    _v = repo.get(_src)
    if isinstance(_v, bool) or not isinstance(_v, int) or _v < 0:
        print("DEPLOY_SITE: gh snapshot: missing/invalid %s from GitHub — "
              "keeping the previous snapshot" % _src)
        raise SystemExit(0)
    counts[_key] = _v
# latest release (404 = none published yet -> honest null, other errors keep previous)
version = teaser = None
try:
    rel = req(f"{API}/repos/{OWNER}/{NAME}/releases/latest")
    version = (rel.get("tag_name") or "").lstrip("v") or None
    body = (rel.get("body") or "").strip()
    for line in body.splitlines():
        line = line.strip().lstrip("#").lstrip("*").strip()
        if line:
            teaser = line if len(line) <= 181 else line[:180] + "…"
            break
except urllib.error.HTTPError as e:
    if e.code != 404:
        raise
# discussions count (best-effort — GraphQL needs the token; null when absent)
discussions = None
if token:
    try:
        gql = req(f"{API}/graphql",
                  {"query": f'{{repository(owner:"{OWNER}",name:"{NAME}"){{discussions(first:1){{totalCount}}}}}}'})
        discussions = gql["data"]["repository"]["discussions"]["totalCount"]
    except Exception:
        discussions = None

snap = {
    "fetched_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    "repo": f"{OWNER}/{NAME}",
    "url": f"https://github.com/{OWNER}/{NAME}",
    "version": version,
    "notes_teaser": teaser,
    "stars": counts["stars"],
    "forks": counts["forks"],
    "watchers": counts["watchers"],
    "discussions": discussions,
}
os.makedirs("site/data", exist_ok=True)
with open("site/data/gh.json", "w", encoding="utf-8") as f:
    json.dump(snap, f, ensure_ascii=False, indent=2)
    f.write("\n")
print("DEPLOY_SITE: gh snapshot v%s stars=%d forks=%d watchers=%d discussions=%s"
      % (snap["version"] or "-", snap["stars"], snap["forks"],
         snap["watchers"], snap["discussions"]))
PYSNAP
  }
  snapshot_github

  # ---- 1) upload site/ -----------------------------------------------------
  command -v wrangler >/dev/null || die "wrangler not installed"
  # Pages Functions are resolved as <cwd>/functions by `wrangler pages deploy`,
  # so run it from site/ where functions/api/visits.js lives (site/functions is
  # on wrangler's static-asset IGNORE_LIST, so the code is not uploaded twice).
  ( cd site && wrangler pages deploy . --project-name "$PROJECT" --branch main )
  echo "DEPLOY_SITE: site/ uploaded"

  # ---- 2) ensure Pages custom domains (idempotent) -------------------------
  for d in "${DOMAINS[@]}"; do
    out=$(cfjson POST "$API/accounts/$AIDOG_CF_ACCOUNT_ID/pages/projects/$PROJECT/domains" \
      "$AIDOG_CF_API_TOKEN" "{\"name\":\"$d\"}")
    ok=$(printf '%s' "$out" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("success"))' 2>/dev/null || echo parse_error)
    echo "DEPLOY_SITE: domain ensure $d -> $ok (exists/created both fine)"
  done

  # ---- 3) ensure DNS CNAMEs (idempotent; only AIDOG_CF_DNS_TOKEN) ----------
  list=$(cfjson GET "$API/zones/$AIDOG_CF_ZONE_ID/dns_records?per_page=100" "$AIDOG_CF_DNS_TOKEN")
  printf '%s' "$list" | python3 -c 'import json,sys; d=json.load(sys.stdin); sys.exit(0 if d.get("success") else 1)' \
    || die "DNS read with AIDOG_CF_DNS_TOKEN failed"
  for d in "${DOMAINS[@]}"; do
    python3 - "$d" "$TARGET" <<'PY' || exit 1
import json, sys, subprocess, os
name, target = sys.argv[1], sys.argv[2]
zone = os.environ["AIDOG_CF_ZONE_ID"]; tok = os.environ["AIDOG_CF_DNS_TOKEN"]
def req(method, url, body=None):
    cmd = ["curl", "-s", "--noproxy", "*", "--max-time", "20", "-X", method,
           "-H", f"Authorization: Bearer {tok}", "-H", "Content-Type: application/json"]
    if body is not None:
        cmd += ["-d", json.dumps(body)]
    out = subprocess.run(cmd + [url], capture_output=True, text=True).stdout
    return json.loads(out)
base = f"https://api.cloudflare.com/client/v4/zones/{zone}/dns_records"
recs = req("GET", base + "?per_page=100")["result"]
same = [r for r in recs if r["name"] == name and r["type"] == "CNAME"
        and r["content"] == target and r.get("proxied")]
if same:
    print(f"DEPLOY_SITE: dns {name} already -> {target}")
    sys.exit(0)
for r in recs:
    if r["name"] == name and r["type"] in ("A", "AAAA", "CNAME"):
        d = req("DELETE", base + "/" + r["id"])
        print(f"DEPLOY_SITE: dns removed stale {r['type']} {name} -> {d.get('success')}")
d = req("POST", base, {"type": "CNAME", "name": name, "content": target,
                       "proxied": True, "ttl": 1})
print(f"DEPLOY_SITE: dns created {name} -> {target} -> {d.get('success')}")
sys.exit(0 if d.get("success") else 1)
PY
  done

  # ---- 3b) invalidate cached content after a successful deployment --------
  cf_purge_cache || die "post-deploy cache purge failed"
fi

# ---- 4) verify public endpoints -------------------------------------------
verify_dir=$(mktemp -d)
trap 'rm -rf -- "$verify_dir"' EXIT
# pget URL OUTFILE -> http status (always via direct connection, no proxy)
pget() { curl -q -s --noproxy '*' --max-time 25 -o "$2" -w '%{http_code}' "$1" 2>/dev/null || echo failed; }
fail=0
for url in https://aidog.im/ https://www.aidog.im/; do
  code=$(pget "$url" "$verify_dir/check.html")
  if [ "$code" = "200" ] && grep -q "<title>I'm AiDog" "$verify_dir/check.html"; then
    echo "DEPLOY_SITE: VERIFY OK $url (200, title I'm AiDog)"
  else
    echo "DEPLOY_SITE: VERIFY FAIL $url (http $code)" >&2
    fail=1
  fi
done
# assets reachable over the real domain
for a in assets/style.css assets/main.js i18n/en.json i18n/zh.json; do
  code=$(pget "https://aidog.im/$a" "$verify_dir/asset")
  [ "$code" = "200" ] || { echo "DEPLOY_SITE: asset FAIL /$a (http $code)" >&2; fail=1; }
done

# --- site-pack parity: en/zh key sets must be identical (mirrors tmp/shoot_site.js)
code_en=$(pget https://aidog.im/i18n/en.json "$verify_dir/en.json")
code_zh=$(pget https://aidog.im/i18n/zh.json "$verify_dir/zh.json")
if [ "$code_en" = "200" ] && [ "$code_zh" = "200" ] && python3 - "$verify_dir/en.json" "$verify_dir/zh.json" <<'PYPAR'
import json,sys
en = json.load(open(sys.argv[1]))
zh = json.load(open(sys.argv[2]))
only_en = sorted(set(en) - set(zh))
only_zh = sorted(set(zh) - set(en))
assert len(en) == len(zh) and not only_en and not only_zh, (only_en, only_zh)
print(len(en))
PYPAR
then
  echo "DEPLOY_SITE: VERIFY OK i18n parity (en/zh key sets identical)"
else
  echo "DEPLOY_SITE: VERIFY FAIL i18n parity (http en=$code_en zh=$code_zh or key-set drift)" >&2
  fail=1
fi

# --- the site's LOC fact must match the measured core LOC (a number that
# appears in two places needs a comparison, not a habit) ---
_site_loc="$(grep -o '≈[0-9.]*k</b>' site/index.html | head -n1 | tr -cd '0-9.')"
_measured_loc="$(LC_ALL=C awk 'END { tenths = int((NR + 50) / 100); printf "%d.%d", int(tenths / 10), tenths % 10 }' mycore/*.py)"
if [ -n "$_site_loc" ] && [ "$_site_loc" = "$_measured_loc" ]; then
  echo "DEPLOY_SITE: VERIFY OK site LOC fact matches the measured core LOC (≈${_measured_loc}k)"
else
  echo "DEPLOY_SITE: VERIFY FAIL site LOC fact is '$_site_loc' but the core measures ≈${_measured_loc}k" >&2
  fail=1
fi

# --- the narrative numbers must equal the measured ones in EVERY copy and
# every locale. The2026-12-01 teardown found "57" in the fact strip and
# "40 modules, ~24k LOC" in the architecture band of the SAME page: the probe
# above only reads the first fact-strip match, so a second copy of a number
# could drift without any gate noticing. Scan every copy explicitly, and fail
# on a missing copy too — a deleted number is a failed claim, not a pass. ---
_measured_modules="$(find mycore -maxdepth 1 -name '*.py' ! -name '__init__.py' | wc -l)"
_measured_docs="$(find docs/features -maxdepth 1 -name '*.md' | wc -l)"
narrative_bad=0
narrative_check() { # $1=file $2=regex $3=expected $4=label
  _vals="$(grep -oE "$2" "$1" 2>/dev/null | grep -oE '[0-9][0-9.]*' || true)"
  if [ -z "$_vals" ]; then
    echo "DEPLOY_SITE: VERIFY FAIL narrative '$4' absent from $1" >&2
    narrative_bad=1
    return
  fi
  for _v in $_vals; do
    if [ "$_v" != "$3" ]; then
      echo "DEPLOY_SITE: VERIFY FAIL $1 $4 is '$_v' but the tree measures '$3'" >&2
      narrative_bad=1
    fi
  done
}
narrative_check site/index.html   '[0-9]+ modules'     "$_measured_modules" 'arch modules'
narrative_check site/i18n/en.json '[0-9]+ modules'     "$_measured_modules" 'arch modules'
narrative_check site/index.html   'docs, [0-9]+ of them' "$_measured_docs"   'capability docs'
narrative_check site/i18n/en.json 'docs, [0-9]+ of them' "$_measured_docs"   'capability docs'
narrative_check site/index.html   '~[0-9.]+k LOC'      "$_measured_loc"     'arch LOC'
narrative_check site/i18n/en.json '~[0-9.]+k LOC'      "$_measured_loc"     'arch LOC'
# The zh pack is keyed, not label-matched: a shell regex would have to spell
# the Chinese label inside this script, and this tree keeps CJK out of source.
# Read the value by JSON key and take its leading number instead — that also
# survives a rewording of the sentence as long as the claim stays first.
if python3 - "$_measured_modules" "$_measured_docs" <<'PY'
import json
import re
import sys

mods, docs = sys.argv[1], sys.argv[2]
bad = []


def leading_number(text):
    m = re.search(r"[0-9][0-9.]*", text or "")
    return m.group(0) if m else None


try:
    pack = json.load(open("site/i18n/zh.json", encoding="utf-8"))
except Exception as exc:  # an unreadable pack must not read as a pass
    print("DEPLOY_SITE: VERIFY FAIL site/i18n/zh.json unreadable: %s" % exc,
          file=sys.stderr)
    sys.exit(1)

for key, want, label in (("arch.kB", mods, "arch modules"),
                         ("caps.sub", docs, "capability docs")):
    got = leading_number(pack.get(key, ""))
    if got is None:
        print("DEPLOY_SITE: VERIFY FAIL site/i18n/zh.json %s: "
              "no number in %s" % (label, key), file=sys.stderr)
        bad.append(key)
    elif got.rstrip(".") != want:
        print("DEPLOY_SITE: VERIFY FAIL site/i18n/zh.json %s is '%s' "
              "but the tree measures '%s'" % (label, got, want),
              file=sys.stderr)
        bad.append(key)

sys.exit(1 if bad else 0)
PY
then
  echo "DEPLOY_SITE: VERIFY OK zh narrative numbers match the tree (modules=$_measured_modules docs=$_measured_docs)"
else
  fail=1
fi
if [ "$narrative_bad" -eq 0 ]; then
  echo "DEPLOY_SITE: VERIFY OK narrative numbers match the tree in en+zh (modules=$_measured_modules docs=$_measured_docs loc≈${_measured_loc}k)"
else
  fail=1
fi

# --- the locale-key fact is a count, not prose: it changes every time a
# string is added, and it drifted 1981 -> 1987 with no gate watching it.
# It counts the CONSOLE packs (overlay/locales), which is what the strip's
# "en + zh each" has always meant; site/i18n is the website's own, smaller
# pack and is gated separately by the parity probe above. ---
site_keys_fact="$(grep -o '<b>[0-9][0-9]*</b> <span data-i18n="facts.i18n"' \
  site/index.html | grep -o '[0-9][0-9]*' | head -n1)"
measured_keys="$(python3 -c "import json;print(len(json.load(open('overlay/locales/en.json', encoding='utf-8'))))")"
if [ -n "$site_keys_fact" ] && [ "$site_keys_fact" = "$measured_keys" ]; then
  echo "DEPLOY_SITE: VERIFY OK site locale-key fact matches the pack (${measured_keys})"
else
  echo "DEPLOY_SITE: VERIFY FAIL site locale-key fact is '$site_keys_fact' but the pack holds '$measured_keys'" >&2
  fail=1
fi

# --- AI-readable surface: llms.txt / robots.txt / sitemap / manifest / icons
llms_code=$(pget https://aidog.im/llms.txt "$verify_dir/llms.txt")
if [ "$llms_code" = "200" ] && head -n 1 "$verify_dir/llms.txt" | grep -qx "# I'm AiDog"; then
  echo "DEPLOY_SITE: VERIFY OK /llms.txt (200, H1 '# I'm AiDog')"
else
  echo "DEPLOY_SITE: VERIFY FAIL /llms.txt (http $llms_code, H1 mismatch or missing)" >&2
  fail=1
fi
# --- the llms release line must name the release we are deploying (two pins:
# the evidence line AND the release line — one alone ships a stale fact) ---
_llms_release="$(grep -m1 'Current release:' "$verify_dir/llms.txt" | sed 's/.*Current release: \([0-9.]*\).*/\1/' | sed 's/\.$//')"
_tree_version="$(tr -cd '0-9.' < VERSION)"
if [ -n "$_llms_release" ] && [ "$_llms_release" = "$_tree_version" ]; then
  echo "DEPLOY_SITE: VERIFY OK /llms.txt release line matches VERSION ($_tree_version)"
else
  echo "DEPLOY_SITE: VERIFY FAIL /llms.txt release line is '$_llms_release' but the tree ships '$_tree_version'" >&2
  fail=1
fi

# --- llms.txt must carry the new capability/Web3/gate facts (capability car M1-M5)
if grep -q "## Product" "$verify_dir/llms.txt" \
   && grep -q "nine venues" "$verify_dir/llms.txt" \
   && grep -q "prepare → human console approval → execute" "$verify_dir/llms.txt" \
   && grep -q "ACTIVATION card" "$verify_dir/llms.txt" \
   && grep -q "5836/5836" "$verify_dir/llms.txt" \
   && grep -q "aidog.im/#capabilities" "$verify_dir/llms.txt"; then
  echo "DEPLOY_SITE: VERIFY OK /llms.txt facts (capabilities, web3 gate, activation, gates)"
else
  echo "DEPLOY_SITE: VERIFY FAIL /llms.txt facts (capability/Web3/gate lines missing)" >&2
  fail=1
fi
for a in robots.txt sitemap.xml manifest.webmanifest assets/icons/icon-512.png assets/icons/apple-touch-icon.png; do
  code=$(pget "https://aidog.im/$a" "$verify_dir/asset")
  if [ "$code" = "200" ]; then
    echo "DEPLOY_SITE: VERIFY OK /$a (200)"
  else
    echo "DEPLOY_SITE: VERIFY FAIL /$a (http $code)" >&2
    fail=1
  fi
done
# manifest must parse as JSON
code=$(pget https://aidog.im/manifest.webmanifest "$verify_dir/manifest.json")
if [ "$code" = "200" ]; then
  python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["name"] and d["icons"]' "$verify_dir/manifest.json" \
    || { echo "DEPLOY_SITE: VERIFY FAIL /manifest.webmanifest (invalid JSON)" >&2; fail=1; }
fi

# --- car HUB-14: /download is a real page, and it names the shipped files ---
# It used to 404 while the desktop window's "open the download page" button
# pointed at it -- a dead end for exactly the person whose one-click install
# had just failed. Every asset name here must match what the release ships
# (deploy/portable/build.py + desktop/fetch.js assetFor).
code=$(pget https://aidog.im/download "$verify_dir/download.html")
dl_bad=""
for a in aidog-portable-macos.zip aidog-portable-macos-x64.zip aidog-portable-windows.zip aidog-portable-linux.zip; do
  grep -q "releases/latest/download/$a" "$verify_dir/download.html" || dl_bad="$dl_bad $a"
done
# Car SITE-16: the three window rows named the files `aidog-desktop-VERSION-…`
# — a placeholder that reads as a real filename and matches no asset on the
# releases page. The live page must name the CURRENT release, so the person
# who was told "pick the row with your machine" copies a name that exists.
win_bad=""
for a in "mac-arm64.zip" "mac-x64.zip" "win-x64.exe"; do
  grep -q "<code>aidog-desktop-$_tree_version-$a</code>" "$verify_dir/download.html" \
    || win_bad="$win_bad $a"
done
if [ "$code" = "200" ] && [ -z "$dl_bad" ] && [ -z "$win_bad" ]; then
  echo "DEPLOY_SITE: VERIFY OK /download (200, all four portable assets linked)"
else
  echo "DEPLOY_SITE: VERIFY FAIL /download (http $code, missing:$dl_bad, window names:$_win_bad)" >&2
  fail=1
fi
if [ -n "$win_bad" ]; then
  echo "DEPLOY_SITE: VERIFY FAIL /download window filenames do not carry $_tree_version" >&2
fi

# --- car G: /models statistics page (200 + markers) ------------------------
code=$(pget https://aidog.im/models "$verify_dir/models.html")
if [ "$code" = "200" ] && grep -q 'id="daily"' "$verify_dir/models.html" \
   && grep -q 'data-i18n="md.pageTitle"' "$verify_dir/models.html"; then
  echo "DEPLOY_SITE: VERIFY OK /models (200, statistics markers)"
else
  echo "DEPLOY_SITE: VERIFY FAIL /models (http $code or markers missing)" >&2
  fail=1
fi

# --- car G: dated GitHub pulse snapshot (must exist after a deploy) --------
code=$(pget https://aidog.im/data/gh.json "$verify_dir/gh.json")
if [ "$code" = "200" ] && python3 - "$verify_dir/gh.json" <<'PYV'
import json, sys
d = json.load(open(sys.argv[1]))
assert isinstance(d.get("fetched_at"), str) and "T" in d["fetched_at"], d
assert isinstance(d.get("stars"), int) and isinstance(d.get("forks"), int), d
assert isinstance(d.get("watchers"), int), d
assert "discussions" in d, d          # value may be null (honest miss)
assert "version" in d and "notes_teaser" in d, d
PYV
then
  echo "DEPLOY_SITE: VERIFY OK /data/gh.json (200, dated snapshot)"
else
  echo "DEPLOY_SITE: VERIFY FAIL /data/gh.json (http $code or shape)" >&2
  fail=1
fi

# --- live pulse /api/gh (auto-sync; owner report 2026-12-06) --------------
# The static snapshot above is the FALLBACK; the page loads /api/gh first
# (a Pages Function that refreshes from the GitHub API on an edge cache),
# so a new release shows without waiting for this deploy. Same shape, plus
# the x-pulse-source header (live|snapshot) captured for the log; a version
# mismatch is a WARN (edge cache / release race), never a fake pass.
gh_code=$(curl -q -s --noproxy '*' --max-time 25 -D "$verify_dir/gh_api.hdr" \
  -o "$verify_dir/gh_api.json" -w '%{http_code}' \
  https://aidog.im/api/gh 2>/dev/null || echo failed)
gh_src=$(tr -d '\r' < "$verify_dir/gh_api.hdr" 2>/dev/null \
  | awk -F': ' 'tolower($1)=="x-pulse-source"{print $2}')
if [ "$gh_code" = "200" ] && python3 - "$verify_dir/gh_api.json" "$_tree_version" <<'PYV'
import json, sys
d = json.load(open(sys.argv[1]))
tree = sys.argv[2]
def _int(v):
    # bool is an int subclass in Python — an explicit exclusion, so a
    # JSON true can never masquerade as a counter (astra finding 4).
    return isinstance(v, int) and not isinstance(v, bool) and v >= 0
assert isinstance(d.get("fetched_at"), str) and "T" in d["fetched_at"], d
assert _int(d.get("stars")) and _int(d.get("forks")) and _int(d.get("watchers")), d
assert d.get("discussions") is None or _int(d.get("discussions")), d
assert d.get("version") is None or (isinstance(d.get("version"), str) and d["version"]), d
assert d.get("notes_teaser") is None or isinstance(d.get("notes_teaser"), str), d
assert isinstance(d.get("repo"), str) and isinstance(d.get("url"), str), d
if d.get("version") and tree and d["version"] != tree:
    print("DEPLOY_SITE: WARN /api/gh serves %s, tree VERSION is %s (edge cache or release race)"
          % (d["version"], tree), file=sys.stderr)
PYV
then
  echo "DEPLOY_SITE: VERIFY OK /api/gh (200, pulse shape, source ${gh_src:-unknown})"
else
  echo "DEPLOY_SITE: VERIFY FAIL /api/gh (http $gh_code or shape)" >&2
  fail=1
fi

# --- usage ledger (D2): public aggregates must answer, never fabricate --
st_code=$(pget "https://aidog.im/api/stats" "$verify_dir/stats.json")
if [ "$st_code" = "200" ] && python3 - "$verify_dir/stats.json" <<'PYV'
import json, sys
d = json.load(open(sys.argv[1]))
assert isinstance(d.get("totals"), dict) and isinstance(d["totals"].get("requests"), int), d
assert isinstance(d.get("installs"), int) and isinstance(d.get("reports"), int), d
assert isinstance(d.get("daily"), list) and len(d["daily"]) <= 7, d
assert isinstance(d.get("by_model"), list), d
assert isinstance(d.get("by_scenario"), dict), d
assert isinstance(d.get("probe_reports"), int), d
PYV
then
  echo "DEPLOY_SITE: VERIFY OK /api/stats (200, aggregate shape)"
else
  echo "DEPLOY_SITE: VERIFY FAIL /api/stats (http $st_code or invalid aggregate)" >&2
  fail=1
fi

# The visits route increments on GET. Probe both storage schemas via SELECT.
code=$(pget https://aidog.im/api/health "$verify_dir/health.json")
if [ "$code" = "200" ] && python3 -c 'import json,sys; sys.exit(json.load(open(sys.argv[1])).get("ok") is not True)' "$verify_dir/health.json"; then
  echo "DEPLOY_SITE: VERIFY OK /api/health (ledger and visits readable)"
else
  echo "DEPLOY_SITE: VERIFY FAIL /api/health (http $code or unavailable)" >&2
  fail=1
fi

# A top-level 404.html is what switches OFF Cloudflare Pages' SPA fallback:
# without one, Pages assumes an SPA and every unknown path answers 200 + the
# homepage — the soft-404 a 2026-12-01 teardown called out. The file's
# existence proves nothing about routing, so assert the LIVE status code.
nf_code=$(pget https://aidog.im/no-such-page-aidog-probe "$verify_dir/nf.html")
if [ "$nf_code" = "404" ]; then
  echo "DEPLOY_SITE: VERIFY OK unknown path answers 404 (SPA fallback off, custom 404.html live)"
else
  echo "DEPLOY_SITE: VERIFY FAIL unknown path answered '$nf_code' (want 404) — 404.html is not taking effect" >&2
  fail=1
fi

[ "$fail" -eq 0 ] && echo "DEPLOY_SITE: ALL VERIFIED"
exit "$fail"
