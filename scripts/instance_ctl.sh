#!/usr/bin/env bash
#
# instance_ctl.sh — spin up / tear down a named flowpad instance from THIS checkout.
#
# A named instance (e.g. "dev-1") is a second, fully-isolated backend+frontend
# pair running out of the same repo the script lives in. It gets its own
# ~/.flow/instances/<name>/ data dir (DB, sodot, singleton lock), its own ports,
# and its own hub user <name>@local.test — so it can stand in for the separate
# "bob"/app checkout in conversation/collaboration testing.
#
# Port scheme (per the spec): frontend 500X, backend 600X, where X is the
# trailing number in the instance name (dev-1 -> 5001 / 6001). If the preferred
# port is busy the launcher scans upward within the band and warns. Backend
# never uses 6000 (Chrome/Firefox block it as ERR_UNSAFE_PORT); frontend never
# uses 5000 (macOS AirPlay).
#
# Usage:
#   scripts/instance_ctl.sh launch <name> [--email E] [--password P] [--hub URL] [--no-signup] [--keep] [--prod-ui]
#   scripts/instance_ctl.sh kill   <name> [--keep-env | --purge]
#   scripts/instance_ctl.sh status [<name>]
#   scripts/instance_ctl.sh list
#   scripts/instance_ctl.sh gc     [--yes] [--age DAYS]
#
# The launch writes FLOW_INSTANCE=<name> into .env.<name>.local, so `flow`
# commands run against that instance target it: `FLOW_INSTANCE=<name> flow ...`
# (reads ~/.flow/instances/<name>/server.json). Spawned agentic workers inherit
# FLOW_INSTANCE from the backend automatically.
#
# An instance that a Flowpad session launches ends itself once that session is over and nobody used
# it for hours (flow_sdk/instances/unused.py); its data stays, and `launch` brings it back. One that
# a person launches, or any with --keep, runs until `kill`: use --keep for an instance you hand over.
#
# --prod-ui serves a production build of the UI on the frontend port instead of the Vite dev server: for browser
# suites that time out on the dev server's page loads. Launch builds it first (minutes), and builds again only when
# the UI's source or its environment changed. A UI edit shows after the next `launch`; dev-only code
# (import.meta.env.DEV) is not in it. The instance keeps this UI over a relaunch, until `kill`.
#
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FLOW_HOME="${FLOW_HOME:-$HOME/.flow}"
HUB_URL_DEFAULT="${FLOWPAD_HUB_URL:-http://localhost:8093}"

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
log()  { printf '\033[36m[instance_ctl]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[instance_ctl] WARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[31m[instance_ctl] ERROR:\033[0m %s\n' "$*" >&2; exit 1; }

instance_dir() { echo "$FLOW_HOME/instances/$1"; }
registry()     { echo "$(instance_dir "$1")/launcher.json"; }
env_file()     { echo "$REPO_ROOT/.env.$1.local"; }   # vite reads this via --mode <name>

port_in_use() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }

# in_list <item> <space-separated-list>
in_list() {
  local x
  for x in $2; do [ "$x" = "$1" ] && return 0; done
  return 1
}

# Ports we must never hand out even if nothing is currently listening on them,
# because another well-known service owns them on this machine:
#   5001 -> neo4j
RESERVED_PORTS="5001"
port_reserved() { in_list "$1" "$RESERVED_PORTS"; }

# port_claimed_by_other <port> <self-name> -> true when ANOTHER instance's
# launcher registry records <port>. A sibling that is still booting is not
# listening yet, so the listener check alone hands its port out twice — and a
# later `kill` of either one then takes down both.
port_claimed_by_other() {
  local port="$1" self="$2" reg own
  own="$(registry "$self")"
  for reg in "$FLOW_HOME"/instances/*/launcher.json; do
    [ -f "$reg" ] || continue
    [ "$reg" = "$own" ] && continue
    grep -qE "\"(backend|frontend)_port\": *$port[^0-9]" "$reg" && return 0
  done
  return 1
}

# port_free_for <port> <self-name> -> true when <self-name> may take <port>
port_free_for() {
  ! port_reserved "$1" && ! port_claimed_by_other "$1" "$2" && ! port_in_use "$1"
}

# registry_port <name> <frontend|backend> -> the port <name>'s launcher registry records, or nothing
registry_port() {
  grep -oE "\"$2_port\": *[0-9]+" "$(registry "$1")" 2>/dev/null | grep -oE '[0-9]+$' || true
}

# find_free_port <band_base> <preferred> <self-name> -> echoes a free port in [preferred, band_base+99]
find_free_port() {
  local base="$1" pref="$2" self="${3:-}" p
  for (( p=pref; p<=base+99; p++ )); do
    port_free_for "$p" "$self" && { echo "$p"; return 0; }
  done
  return 1
}

# derive the numeric index from a name's trailing digits ("dev-1" -> 1)
name_index() {
  local n="$1" idx
  idx="$(echo "$n" | grep -oE '[0-9]+$' || true)"
  [ -n "$idx" ] && echo $((10#$idx)) || echo 1
}

require_uv()  { command -v uv  >/dev/null 2>&1 || die "uv not found on PATH"; }
require_npm() { command -v npm >/dev/null 2>&1 || die "npm not found on PATH"; }

# Detached background spawn, in a session of its own: `setsid`, or Perl's where there is none (macOS). A caller
# that ends its command's whole process group (Codex does; `nohup` does not help) then leaves the
# instance alone. With MINIHUB_RELOAD=False the backend is a single process (no uvicorn reloader fork), so
# PID + port-based kill is enough. Echoes the child PID.
# What it starts is no worker of the session that launches it, nor is anyone in a terminal there.
spawn_detached() {
  local logfile="$1"; shift
  local own_session=(setsid)
  command -v setsid >/dev/null 2>&1 || own_session=(perl -MPOSIX -e 'POSIX::setsid(); exec @ARGV')
  "${own_session[@]}" env -u FLOWPAD_WORKER -u FLOWPAD_WORKER_OF "$@" >"$logfile" 2>&1 < /dev/null &
  echo $!
}

# ---------------------------------------------------------------------------
# gc — remove data dirs (and env files) of dead, abandoned instances.
#
# An instance is garbage when ALL of:
#   * it is not on the protected list (long-lived instances),
#   * no live process carries FLOW_INSTANCE=<name> in its environment
#     (ownership check — port checks lie once the 500X/600X band is recycled),
#   * no file under its data dir was touched within the age window (1 day; 7 for
#     one that ended itself: nobody said it was finished),
#   * no git repo in its workspace has uncommitted changes (kept, and said so).
# The instance dir holds everything: DB, records, its projects (workspace/),
# workspaces/ and user-scope assets (home/). Pre-move instances also left
# ~/Flowpad workspaces/{<name>,.home/<name>,.workspaces/<name>}; gc sweeps those too.
# Runs automatically (with --yes) at the start of every launch, so leftovers
# from abandoned scratch instances can't accumulate again.
# ---------------------------------------------------------------------------
PROTECTED_INSTANCES="${PROTECTED_INSTANCES:-prod oss dev-1 dev-2}"

cmd_gc() {
  local yes=0 age_days=1 ended_days=7
  while [ $# -gt 0 ]; do
    case "$1" in
      --yes) yes=1; shift;;
      --age) age_days="$2"; ended_days="$2"; shift 2;;
      *) die "unknown gc flag: $1";;
    esac
  done

  local root="$FLOW_HOME/instances"
  [ -d "$root" ] || { log "gc: no instances dir — nothing to do"; return 0; }

  # One env-visible process dump for all liveness checks (own processes only,
  # which is exactly who launches instances).
  local ps_env_dump
  ps_env_dump="$(ps eww -ax -o command= 2>/dev/null || true)"

  # An ARRAY, not a whitespace-joined string. The previous accumulation assumed
  # "names are plain tokens" and word-split on read, which destroyed a live
  # instance on 2026-08-18: a mis-quoted launch had left a directory literally
  # named `prod TESTING=true SQLITE_DATABASE_PATH=/tmp/flowpad_test.db`. It
  # passed the protection check (that full string is not in the list), then the
  # delete loop split it on spaces and `rm -rf`'d the FIRST word — the real
  # `prod` instance, database included. `launch` runs `cmd_gc --yes`, so it
  # happened with no prompt.
  local candidates=() count=0 d name days
  for d in "$root"/*/; do
    [ -d "$d" ] || continue
    name="$(basename "$d")"
    # A well-formed instance name is one plain token. Anything else is residue
    # from a mis-quoted launch and is NEVER a gc candidate: it cannot be deleted
    # by name safely, and its words may name real instances.
    case "$name" in
      *[[:space:]]*|*/*) log "gc: skipping malformed instance dir: $name"; continue;;
    esac
    in_list "$name" "$PROTECTED_INSTANCES" && continue
    [[ "$ps_env_dump" =~ (^|[[:space:]])FLOW_INSTANCE=$name([[:space:]]|$) ]] && continue
    days="$age_days"
    grep -q '"ended_at": *"' "$(registry "$name")" 2>/dev/null && days="$ended_days"
    [ -n "$(find "$d" -type f -mtime "-$days" -print -quit 2>/dev/null)" ] && continue
    if has_dirty_repo "$d/workspace" || has_dirty_repo "$(legacy_workspace "$name")"; then
      log "gc: keeping '$name' — a repo in its workspace has uncommitted changes"
      continue
    fi
    candidates[${#candidates[@]}]="$name"; count=$((count + 1))
  done

  if [ "$count" = 0 ]; then
    log "gc: nothing to clean (dead + idle >${age_days}d; protected: $PROTECTED_INSTANCES)"
    gc_legacy_workspaces "$ps_env_dump" "$age_days"
    return 0
  fi

  log "gc: dead instances idle >${age_days}d:"
  local n
  for n in "${candidates[@]}"; do echo "    $n"; done

  if [ "$yes" != 1 ]; then
    printf 'Delete these %d instance dir(s)? [y/N] ' "$count"
    local reply; read -r reply
    case "$reply" in y|Y|yes) ;; *) log "gc: aborted"; return 0;; esac
  fi

  for n in "${candidates[@]}"; do
    # Re-checked at the point of deletion, not only at selection. This is the
    # last gate before an irreversible `rm -rf`, so it must not rely on the
    # selection loop having been right.
    if in_list "$n" "$PROTECTED_INSTANCES"; then
      log "gc: refusing to delete protected instance '$n'"
      continue
    fi
    purge_instance_files "$n" || true
  done
  log "gc: removed $count instance dir(s)"
  gc_legacy_workspaces "$ps_env_dump" "$age_days"
}

# The pre-move home of a non-prod instance's projects (now <instance_dir>/workspace).
LEGACY_WORKSPACES="$HOME/Flowpad workspaces"
legacy_workspace() { echo "$LEGACY_WORKSPACES/$1"; }

# Whether any git repo up to 3 levels under $1 has uncommitted changes.
has_dirty_repo() {
  local root="$1" g
  [ -d "$root" ] || return 1
  while IFS= read -r g; do
    [ -n "$(git -C "$(dirname "$g")" status --porcelain 2>/dev/null | head -1)" ] && return 0
  done < <(find "$root" -maxdepth 4 -name .git -type d 2>/dev/null)
  return 1
}

# Everything one instance owns on disk: its dir (DB, records, workspace, home) and env file,
# plus its pre-move folders under ~/Flowpad workspaces.
purge_instance_files() {
  local n="$1"
  in_list "$n" "$PROTECTED_INSTANCES" && { warn "refusing to purge protected instance '$n'"; return 1; }
  rm -rf "$(instance_dir "$n")"
  rm -f "$(env_file "$n")"
  rm -rf "$(legacy_workspace "$n")" "$LEGACY_WORKSPACES/.home/$n" "$LEGACY_WORKSPACES/.workspaces/$n"
}

# Leftovers under ~/Flowpad workspaces whose instance is dead and has no dir any more
# (the sweep above only sees names that still have an instance dir).
gc_legacy_workspaces() {
  local ps_env_dump="$1" age_days="${2:-1}" d name
  [ -d "$LEGACY_WORKSPACES" ] || return 0
  for d in "$LEGACY_WORKSPACES"/*/ "$LEGACY_WORKSPACES"/.home/*/ "$LEGACY_WORKSPACES"/.workspaces/*/; do
    [ -d "$d" ] || continue
    name="$(basename "$d")"
    case "$name" in *[[:space:]]*|*/*) continue;; esac
    in_list "$name" "$PROTECTED_INSTANCES" && continue
    [ -d "$(instance_dir "$name")" ] && continue
    [[ "$ps_env_dump" =~ (^|[[:space:]])FLOW_INSTANCE=$name([[:space:]]|$) ]] && continue
    [ -n "$(find "$d" -mtime "-$age_days" -print -quit 2>/dev/null)" ] && continue
    if has_dirty_repo "$d"; then log "gc: keeping $d — uncommitted changes"; continue; fi
    rm -rf "$d"
  done
  rmdir "$LEGACY_WORKSPACES/.home" "$LEGACY_WORKSPACES/.workspaces" "$LEGACY_WORKSPACES" 2>/dev/null || true
}

# ---------------------------------------------------------------------------
# production UI (launch --prod-ui)
# ---------------------------------------------------------------------------
# ui_build_key <name> -> a hash of all that goes into its UI build: source files by content, installed packages,
# env files and build variables (the backend address is one, where Vite keeps its cache is not).
# Prints nothing when a source file cannot be read.
ui_build_key() {
  local ef files hashes; ef="$(env_file "$1")"
  files="$(git -C "$REPO_ROOT" ls-files -co --exclude-standard -- ':(glob)ui/*' ui/src ui/public ts_sdk/src \
    flow_sdk/_version.py flow_sdk/server/icons/brands/assets \
    flow_sdk/system_projects/flowpad_assistant/agentic-assets/webapp ':!ui/node_modules' 2>/dev/null)" || return 0
  hashes="$(cd "$REPO_ROOT" && git hash-object --stdin-paths <<<"$files" 2>/dev/null)" || return 0
  {
    printf '%s\n' "$files" "$hashes"
    cat "$REPO_ROOT/.env" "$REPO_ROOT/.env.local" "$REPO_ROOT/.env.$1" \
      "$REPO_ROOT/ui/node_modules/.package-lock.json" 2>/dev/null || true
    bash -c "set -a; source '$ef'; env" | grep -E '^(VITE_|AUTH_PROVIDER=|DEPLOY_ENV=|IS_PACKAGE=)' | grep -v '^VITE_CACHE_DIR=' | sort
  } | git hash-object --stdin
}

# build_prod_ui <name> <out-dir> <log> -> false when the build fails. Keeps a build whose key still matches.
# `_bundle` keeps the bundle clear of the `/assets` API proxy; a test runner's NODE_ENV would make it a dev build.
build_prod_ui() {
  local name="$1" out="$2" build_log="$3" ef key; ef="$(env_file "$name")"
  key="$(ui_build_key "$name")"
  if [ -n "$key" ] && [ "$(cat "$out/.build-key" 2>/dev/null)" = "$key" ]; then
    log "production UI is up to date -> $out"
    return 0
  fi
  log "building the production UI (minutes) -> $build_log"
  bash -c "
    set -a; source '$ef'; set +a
    export NODE_ENV=production
    cd '$REPO_ROOT/ui' || exit 1
    exec node --max-old-space-size=8192 ./node_modules/vite/bin/vite.js build --mode '$name' --outDir '$out' --emptyOutDir --assetsDir _bundle
  " >"$build_log" 2>&1 < /dev/null || return 1
  printf '%s\n' "$key" > "$out/.build-key"
}

# ---------------------------------------------------------------------------
# launch
# ---------------------------------------------------------------------------
cmd_launch() {
  local name="${1:-}"; shift || true
  [ -n "$name" ] || die "launch needs an instance name, e.g. 'launch dev-1'"

  local email="" password="" hub="$HUB_URL_DEFAULT" own_signin=0 keep=0 prod_ui=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --email)    email="$2"; shift 2;;
      --password) password="$2"; shift 2;;
      --hub)      hub="$2"; shift 2;;
      --no-signup) own_signin=1; shift;;
      --keep)     keep=1; shift;;
      --prod-ui)  prod_ui=1; shift;;
      *) die "unknown flag: $1";;
    esac
  done
  email="${email:-$name@local.test}"
  password="${password:-$name-pw-1234}"
  # A relaunch stays on the hub the instance was launched against, not the caller's env hub.
  if [ "$hub" = "$HUB_URL_DEFAULT" ] && [ -f "$(env_file "$name")" ]; then
    local kept; kept="$(sed -n 's/^FLOWPAD_HUB_URL=//p' "$(env_file "$name")" | tail -1)"
    [ -n "$kept" ] && hub="$kept"
  fi
  # ... and on the UI it was launched with.
  if grep -qx 'FLOWPAD_INSTANCE_UI=prod' "$(env_file "$name")" 2>/dev/null; then prod_ui=1; fi

  require_uv; require_npm

  # Sweep dead, abandoned instances before allocating a new one.
  if [ "${FLOWPAD_INSTANCE_SKIP_GC:-0}" != 1 ]; then
    cmd_gc --yes || true
  fi
  # The browser rig reuses this lifecycle with a test-only external worker/model
  # boundary. Keep the accepted module set explicit; never execute shell input.
  local backend_module="${FLOWPAD_INSTANCE_BACKEND_MODULE:-flow_sdk.server.run}"
  case "$backend_module" in
    flow_sdk.server.run|tests.e2e.mock_worker_backend) ;;
    *) die "unsupported backend module: $backend_module";;
  esac

  # If already running, tear it down first (idempotent relaunch) — and remember its ports: a
  # relaunch is the same instance, and whatever holds its address (a test tier's env, an open
  # tab) must still reach it. Scanning from the name's preferred port again moved a relaunched
  # instance down to any lower port a sibling had freed in the meantime.
  local prev_fe="" prev_be=""
  # The session whose end lets this instance end itself; "" = none, it runs until `kill`. An agent that
  # relaunches such an instance does not take it over.
  local owner=""
  if [ "$keep" = 0 ] && [ "${FLOWPAD_WORKER:-}" = 1 ] && ! in_list "$name" "$PROTECTED_INSTANCES" \
    && ! grep -q '"owner_session": *""' "$(registry "$name")" 2>/dev/null; then
    owner="${FLOWPAD_WORKER_OF:-}"
  fi
  if [ -f "$(registry "$name")" ]; then
    prev_fe="$(registry_port "$name" frontend)"
    prev_be="$(registry_port "$name" backend)"
    warn "instance '$name' already has a registry — killing it first"
    cmd_kill "$name" --keep-env || true
  fi

  local idx; idx="$(name_index "$name")"
  local pref_fe=$((5000 + idx)) pref_be=$((6000 + idx))
  local fe_port="" be_port=""
  if [ -n "$prev_fe" ] && port_free_for "$prev_fe" "$name"; then fe_port="$prev_fe"; fi
  if [ -n "$prev_be" ] && port_free_for "$prev_be" "$name"; then be_port="$prev_be"; fi
  [ -n "$fe_port" ] || fe_port="$(find_free_port 5000 "$pref_fe" "$name")" || die "no free frontend port in 50xx band"
  [ -n "$be_port" ] || be_port="$(find_free_port 6000 "$pref_be" "$name")" || die "no free backend port in 60xx band"
  [ "$fe_port" = "$pref_fe" ] || warn "frontend pref $pref_fe busy -> using $fe_port"
  [ "$be_port" = "$pref_be" ] || warn "backend  pref $pref_be busy -> using $be_port"

  local dir; dir="$(instance_dir "$name")"; mkdir -p "$dir"
  local ef; ef="$(env_file "$name")"

  log "instance   : $name"
  log "frontend   : http://localhost:$fe_port"
  log "backend    : http://localhost:$be_port"
  log "hub        : $hub"
  log "user       : $email"
  log "data dir   : $dir"
  log "env file   : $ef"

  # ---- 1. create the hub user (idempotent: 'Email already exists' is fine) ----
  if [ "$own_signin" = 1 ]; then
    # A hub where the person signs in themselves (staging): no test user is created there, and no
    # password login is tried -- the instance opens signed out and they sign in on its page.
    log "no sign-up on $hub: sign in on the instance's own page"
    email=""; password=""
  else
  log "creating hub user on $hub ..."
  local signup
  signup="$(curl -s -m 8 -X POST "$hub/api/v1/signup" \
    -H 'content-type: application/json' \
    -d "{\"name\":\"$name\",\"email\":\"$email\",\"password\":\"$password\"}" || true)"
  if echo "$signup" | grep -qi 'already exists'; then
    log "hub user already exists — reusing"
  elif echo "$signup" | grep -qi '"SUCCESS"'; then
    log "hub user created"
  else
    warn "signup response was unexpected (continuing): ${signup:0:160}"
  fi
  fi

  # ---- 2. write the single per-instance env file (vite + backend both read it) ----
  # FLOWPAD_SKIP_DOTENV=true is load-bearing: run.py does load_dotenv(override=True)
  # on .env.local, which would otherwise clobber the values we inject here.
  # FLOWPAD_SKIP_FIRST_RUN_SETUP=true: every launch/reset is a fresh install, so the
  # fire-once llm-setup popup would open over the first tab and block every click.
  # A relaunch REWRITES this file, so read back any credential the instance
  # already had BEFORE truncating it. `launch` is how a running instance is
  # restarted (the terminal matrix does exactly that mid-suite, via execFileSync),
  # and that caller's environment has no E2B_KEY — so the rewrite silently dropped
  # the key and every sandbox test after it timed out at 60s with no sandbox ever
  # booted. A restart must not cost an instance a capability it already had.
  local prior_e2b=""
  if [ -f "$ef" ]; then
    prior_e2b=$(grep -m1 '^E2B_KEY=' "$ef" 2>/dev/null | cut -d= -f2- || true)
  fi

  cat > "$ef" <<EOF
# Auto-generated by instance_ctl.sh for instance '$name'. Safe to delete.
FLOW_INSTANCE=$name
FLOWPAD_INSTANCE_BACKEND_MODULE=$backend_module
LOCAL_SERVER_PORT=$be_port
VITE_PORT=$fe_port
VITE_API_URL=http://localhost:$be_port
FLOWPAD_HUB_URL=$hub
FLOWPAD_CLOUD_USER_EMAIL=$email
FLOWPAD_CLOUD_USER_PASSWORD=$password
MINIHUB_RELOAD=False
FLOWPAD_SKIP_DOTENV=true
FLOWPAD_SKIP_FIRST_RUN_SETUP=${FLOWPAD_SKIP_FIRST_RUN_SETUP:-true}
# The UI is a Vite server on another port: no local cookie-gate token (docs/cookie-gate.md).
FLOWPAD_COOKIE_GATE=off
EOF
  # The isolated backend intentionally skips the repo dotenv so its injected
  # ports/identity cannot be clobbered. Carry the explicitly exported E2B
  # credential through that boundary so provider-backed QA instances retain
  # the same sandbox capability as the source checkout. Never print it.
  # Prefer an explicitly exported key (a fresh launch from the source checkout);
  # otherwise carry forward what this instance was already using.
  local e2b_key="${E2B_KEY:-$prior_e2b}"
  if [ -n "$e2b_key" ]; then
    printf 'E2B_KEY=%s\n' "$e2b_key" >> "$ef"
  fi

  # The production UI is built before anything starts, so a failed build leaves nothing running. The registry
  # claims the ports meanwhile: nothing listens on them for the minutes a build takes.
  local ui_build="$dir/ui-build"
  if [ "$prod_ui" = 1 ]; then
    echo 'FLOWPAD_INSTANCE_UI=prod' >> "$ef"
    cat > "$(registry "$name")" <<EOF
{
  "name": "$name",
  "owner_session": "$owner",
  "frontend_port": $fe_port,
  "backend_port": $be_port,
  "env_file": "$ef"
}
EOF
    if ! build_prod_ui "$name" "$ui_build" "$dir/launcher-ui-build.log"; then
      rm -f "$(registry "$name")"
      die "the production UI build failed, '$name' was not started — see $dir/launcher-ui-build.log"
    fi
  fi

  # ---- 3. launch backend (detached) ----
  local be_log="$dir/launcher-backend.log" fe_log="$dir/launcher-frontend.log"
  log "starting backend -> $be_log"
  local be_pid
  be_pid=$(spawn_detached "$be_log" bash -c "
    set -a; source '$ef'; set +a
    cd '$REPO_ROOT'
    exec uv run -m '$backend_module'
  ")

  # ---- 4. launch frontend (vite), detached ----
  if [ "$prod_ui" = 1 ]; then
    log "starting frontend (production build) -> $fe_log"
    local fe_pid
    fe_pid=$(spawn_detached "$fe_log" bash -c "
      set -a; source '$ef'; set +a
      cd '$REPO_ROOT/ui'
      exec node --max-old-space-size=768 ./node_modules/vite/bin/vite.js preview --mode '$name' --outDir '$ui_build' --port $fe_port --strictPort
    ")
  else
  # --mode '$name' makes vite loadEnv pick up .env.$name.local with HIGHER
  # precedence than the repo's .env.local, so our VITE_PORT/VITE_API_URL win.
  # Its live heap is about 400 MB. With no limit node lets the garbage of days pile up to 3 GB before it collects.
  # Not through npm, which would stay above it.
  log "starting frontend -> $fe_log"
  local fe_pid
  fe_pid=$(spawn_detached "$fe_log" bash -c "
    set -a; source '$ef'; set +a
    cd '$REPO_ROOT/ui'
    exec node --max-old-space-size=768 ./node_modules/vite/bin/vite.js --mode '$name' --port $fe_port
  ")
  fi

  # ---- 5. record registry ----
  cat > "$(registry "$name")" <<EOF
{
  "name": "$name",
  "owner_session": "$owner",
  "frontend_port": $fe_port,
  "backend_port": $be_port,
  "hub_url": "$hub",
  "email": "$email",
  "env_file": "$ef",
  "backend_pid": $be_pid,
  "frontend_pid": $fe_pid,
  "backend_log": "$be_log",
  "frontend_log": "$fe_log"
}
EOF

  # ---- 6. wait for backend health, then fire env-mode cloud login ----
  log "waiting for backend to come up ..."
  local up=0 i
  for i in $(seq 1 40); do
    if curl -s -m 2 "http://localhost:$be_port/api/v1/graph/bootstrap" >/dev/null 2>&1; then
      up=1; break
    fi
    sleep 1
  done
  if [ "$up" = 1 ] && [ "$own_signin" = 1 ]; then
    log "backend is up — signed out; sign in at http://localhost:$fe_port"
  elif [ "$up" = 1 ]; then
    log "backend is up — triggering cloud login"
    # No body: the backend logs in with FLOWPAD_CLOUD_USER_EMAIL/PASSWORD from the env file above
    # (env mode). A body is the browser-mode {browser, profile} choice -- credentials there are a 422.
    curl -s -m 10 -X POST "http://localhost:$be_port/api/v1/cloud/login" >/dev/null 2>&1 || \
      warn "cloud login call failed (check $be_log)"
    local st
    st="$(curl -s -m 5 "http://localhost:$be_port/api/v1/cloud/status" || true)"
    log "cloud status: ${st:0:200}"
  else
    warn "backend did not respond within 40s — see $be_log"
  fi

  echo
  log "DONE. '$name' is up:"
  echo "    Frontend : http://localhost:$fe_port"
  echo "    Backend  : http://localhost:$be_port  (instance=$name, user=$email)"
  echo "    Stop with: scripts/instance_ctl.sh kill $name"
  [ -z "$owner" ] || echo "    Ends itself when this session is over and nobody used it for hours (launch --keep: never)"
}

# ---------------------------------------------------------------------------
# kill
# ---------------------------------------------------------------------------
cmd_kill() {
  local name="${1:-}"; shift || true
  [ -n "$name" ] || die "kill needs an instance name"
  local keep_env=0 purge=0
  [ "${1:-}" = "--keep-env" ] && keep_env=1
  [ "${1:-}" = "--purge" ] && purge=1

  local reg; reg="$(registry "$name")"
  local fe_port="" be_port="" be_pid="" fe_pid="" ef=""
  if [ -f "$reg" ]; then
    fe_port=$(grep -oE '"frontend_port": *[0-9]+' "$reg" | grep -oE '[0-9]+' || true)
    be_port=$(grep -oE '"backend_port": *[0-9]+'  "$reg" | grep -oE '[0-9]+' || true)
    be_pid=$( grep -oE '"backend_pid": *[0-9]+'   "$reg" | grep -oE '[0-9]+' || true)
    fe_pid=$( grep -oE '"frontend_pid": *[0-9]+'  "$reg" | grep -oE '[0-9]+' || true)
    ef=$(     grep -oE '"env_file": *"[^"]+"'      "$reg" | sed -E 's/.*"env_file": *"([^"]+)".*/\1/' || true)
  else
    warn "no registry for '$name' — will fall back to port-based kill"
  fi

  # Kill the recorded child PIDs. If setsid was used at launch, the child is a
  # group leader and a negative PID reaps the whole group (vite's esbuild helper
  # etc.); fall back to a plain PID kill where group-kill isn't available. With
  # MINIHUB_RELOAD=False the backend is a single process, so the port-based
  # fallback below covers any stray regardless.
  _pid_alive() {
    local pid="$1"
    kill -0 "$pid" 2>/dev/null || return 1
    if [ -r "/proc/$pid/stat" ]; then
      local st; st=$(sed -nE 's/.*\) ([A-Za-z]).*/\1/p' "/proc/$pid/stat" 2>/dev/null || true)
      [ "$st" = "Z" ] && return 1
    fi
    return 0
  }

  # The lock holder: on macOS backend_pid is only the `uv` wrapper, so killing it misses this child.
  # Trusted only while it has server.lock open, so a stale server.pid never KILLs a reused pid.
  local inst_dir; inst_dir="$(instance_dir "$name")"
  local lock_pid; lock_pid=$(grep -xE '[0-9]+' "$inst_dir/server.pid" 2>/dev/null || true)
  if [ -n "$lock_pid" ]; then
    local holders; holders=$(lsof -t "$inst_dir/server.lock" 2>/dev/null || true)
    grep -qx "$lock_pid" <<<"$holders" || lock_pid=""
  fi

  local wait_pids=()
  local p
  for p in "$be_pid" "$fe_pid" "$lock_pid"; do
    [ -n "$p" ] || continue
    kill -TERM -- "-$p" 2>/dev/null || kill -TERM "$p" 2>/dev/null || true
    log "sent TERM to pid $p"
    wait_pids+=("$p")
  done
  sleep 1
  # Port-based fallback (handles re-parented strays not under the recorded PIDs).
  for p in "$be_port" "$fe_port"; do
    [ -n "$p" ] || continue
    # The listener on a port another instance's registry records is THAT
    # instance — never ours to kill.
    if port_claimed_by_other "$p" "$name"; then
      warn "port $p belongs to another instance's registry — not killing its listener"
      continue
    fi
    local pids; pids=$(lsof -nP -tiTCP:"$p" -sTCP:LISTEN 2>/dev/null || true)
    if [ -n "$pids" ]; then
      log "killing leftover PIDs on port $p: $pids"
      # shellcheck disable=SC2086
      kill -TERM $pids 2>/dev/null || true
      local lp
      for lp in $pids; do wait_pids+=("$lp"); done
    fi
  done

  # Wait up to 4s for every targeted pid to exit, then KILL survivors: a live old
  # backend keeps the singleton lock and the relaunch exits "already running".
  if [ "${#wait_pids[@]}" -gt 0 ]; then
    local tick alive_any
    for tick in $(seq 1 40); do
      alive_any=0
      for p in "${wait_pids[@]}"; do
        if _pid_alive "$p"; then alive_any=1; break; fi
      done
      [ "$alive_any" = 0 ] && break
      sleep 0.1
    done
    local killed_any=0
    for p in "${wait_pids[@]}"; do
      if _pid_alive "$p"; then
        warn "pid $p still alive after TERM — sending KILL"
        kill -KILL -- "-$p" 2>/dev/null || kill -KILL "$p" 2>/dev/null || true
        killed_any=1
      fi
    done
    if [ "$killed_any" = 1 ]; then
      for tick in $(seq 1 20); do
        alive_any=0
        for p in "${wait_pids[@]}"; do
          if _pid_alive "$p"; then alive_any=1; break; fi
        done
        [ "$alive_any" = 0 ] && break
        sleep 0.1
      done
    fi
  fi

  rm -f "$reg"
  # The backend deletes its own server.json on graceful shutdown, but the
  # TERM→port-kill sequence above doesn't guarantee one. A leftover
  # server.json is poison: hook broadcasts (flow hooks report) POST to every
  # file, and once the port band is recycled the stale entries all hit
  # whatever live server owns the port now.
  rm -f "$(instance_dir "$name")/server.json"
  if [ "$keep_env" = 0 ] && [ -n "$ef" ] && [ -f "$ef" ]; then
    rm -f "$ef"; log "removed env file $ef"
  fi
  if [ "$purge" = 1 ]; then
    if has_dirty_repo "$(instance_dir "$name")/workspace" || has_dirty_repo "$(legacy_workspace "$name")"; then
      warn "not purging '$name': a repo in its workspace has uncommitted changes"
    else
      purge_instance_files "$name" && log "purged '$name' (data, workspace, assets)"
    fi
  fi
  log "instance '$name' stopped"
}

# ---------------------------------------------------------------------------
# status / list
# ---------------------------------------------------------------------------
# status / list are served by `flow instance ctl`, which decides liveness by
# process OWNERSHIP rather than port occupancy. The bash implementation these
# replace reported "[UP]" whenever anything listened on a recorded port, so on
# a machine where four stale registries all claimed :5007 it printed four UPs
# for one unrelated vite.
#
# The text output is NOT a contract. Callers that need a value must use
# `flow instance ctl status --json`, `... port <name>` or `... is-up <name>`.
_ctl_py() {
  if command -v flow >/dev/null 2>&1; then
    flow instance ctl "$@"
  else
    (cd "$REPO_ROOT" && uv run flow instance ctl "$@")
  fi
}

cmd_status() { _ctl_py status "$@"; }
cmd_list()   { _ctl_py list "$@"; }

# ---------------------------------------------------------------------------
# restart-backend — kill <name>'s backend and start it again with the SAME env
# file and data dir (no DB wipe), then wait for bootstrap. The frontend keeps
# running. Used by the webapp-lifecycle e2e suite (S3: backend restart).
# ---------------------------------------------------------------------------
cmd_restart_backend() {
  local name="${1:-}"
  [ -n "$name" ] || die "restart-backend needs an instance name"
  local reg; reg="$(registry "$name")"
  [ -f "$reg" ] || die "no registry for '$name' — launch it first"
  local be_pid be_port ef dir
  be_pid=$(grep -oE '"backend_pid": *[0-9]+' "$reg" | grep -oE '[0-9]+' || true)
  be_port=$(registry_port "$name" backend)
  ef=$(grep -oE '"env_file": *"[^"]+"' "$reg" | sed -E 's/.*"env_file": *"([^"]+)".*/\1/' || true)
  [ -n "$be_port" ] && [ -f "$ef" ] || die "registry for '$name' lacks backend_port/env_file"
  dir="$(instance_dir "$name")"
  # The registry pid is the launcher's wrapper; the server is whoever listens on the port. Wait for
  # BOTH to exit: a new backend started while the old one still holds the singleton lock is refused.
  local pids; pids=$(lsof -nP -tiTCP:"$be_port" -sTCP:LISTEN 2>/dev/null || true)
  [ -n "$be_pid" ] && { kill -TERM -- "-$be_pid" 2>/dev/null || kill -TERM "$be_pid" 2>/dev/null || true; }
  # shellcheck disable=SC2086
  [ -n "$pids" ] && kill -TERM $pids 2>/dev/null || true
  local i p alive
  for i in $(seq 1 30); do
    alive=0
    for p in $be_pid $pids; do kill -0 "$p" 2>/dev/null && alive=1; done
    [ "$alive" = 0 ] && break
    sleep 1
  done
  local be_log="$dir/launcher-backend.log" new_pid
  new_pid=$(spawn_detached "$be_log" bash -c "
    set -a; source '$ef'; set +a
    export FLOWPAD_COOKIE_GATE=\"\${FLOWPAD_COOKIE_GATE:-off}\"
    cd '$REPO_ROOT'
    exec uv run -m flow_sdk.server.run
  ")
  sed -i.bak -E "s/\"backend_pid\": *[0-9]+/\"backend_pid\": $new_pid/" "$reg" && rm -f "$reg.bak"
  local up=0 i
  for i in $(seq 1 60); do   # seconds — do not raise; a slower boot is a bug to fix
    if curl -fsS -m 2 "http://localhost:$be_port/api/v1/graph/bootstrap" 2>/dev/null | grep -q '"types"'; then
      up=1; break
    fi
    sleep 1
  done
  [ "$up" = 1 ] || die "backend for '$name' did not come back within 60s — see $be_log"
  log "backend for '$name' restarted (pid $new_pid, port $be_port)"
}

# ---------------------------------------------------------------------------
main() {
  local cmd="${1:-}"; shift || true
  case "$cmd" in
    launch) cmd_launch "$@";;
    kill)   cmd_kill   "$@";;
    restart-backend) cmd_restart_backend "$@";;
    status) cmd_status "$@";;
    list)   cmd_list   "$@";;
    gc)     cmd_gc     "$@";;
    *) cat >&2 <<EOF
usage:
  scripts/instance_ctl.sh launch <name> [--email E] [--password P] [--hub URL] [--no-signup] [--keep] [--prod-ui]
  scripts/instance_ctl.sh kill   <name> [--keep-env | --purge]
  scripts/instance_ctl.sh restart-backend <name>
  scripts/instance_ctl.sh status [<name>]
  scripts/instance_ctl.sh list
  scripts/instance_ctl.sh gc     [--yes] [--age DAYS]
EOF
       exit 2;;
  esac
}
main "$@"
