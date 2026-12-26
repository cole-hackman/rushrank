#!/usr/bin/env bash
# Every pre-PR check. CI runs the same script.
#
#   bash scripts/check.sh            backend and frontend
#   bash scripts/check.sh backend    backend only
#   bash scripts/check.sh frontend   frontend only
#   bash scripts/check.sh --full     also the read-only e2e suites, against a
#                                    local stack already started and seeded
#                                    as described in e2e/RUNBOOK.md
#
# Integration tests use TEST_DATABASE_URL if set (local hosts only). Otherwise
# a throwaway Postgres is started when initdb is installed, else they are
# skipped. Nothing here reads .env or talks to a hosted service.
cd "$(dirname "$0")/.." || exit 1

backend=1 frontend=1 full=0
for arg in "$@"; do
  case "$arg" in
    backend) frontend=0 ;;
    frontend) backend=0 ;;
    --full) full=1 ;;
    *) echo "usage: check.sh [backend|frontend] [--full]" >&2; exit 2 ;;
  esac
done

fail=()
skipped=()
pg_dir=""
pg_bin=""

# The backend loads a root .env for any variable not already set. Set these to
# empty so a developer's real values never reach a test run.
export DATABASE_URL="" SUPABASE_URL="" SUPABASE_ANON_KEY="" \
  SUPABASE_SERVICE_ROLE_KEY="" SUPABASE_JWT_SECRET="" SUPABASE_JWKS_URL="" \
  SENTRY_DSN=""

run() {
  local name="$1"
  shift
  echo "==> $name"
  "$@" || fail+=("$name")
}

stop_postgres() {
  [ -n "$pg_dir" ] || return 0
  "$pg_bin/pg_ctl" -D "$pg_dir/data" -m immediate stop >/dev/null 2>&1
  rm -rf "$pg_dir"
}
trap stop_postgres EXIT

start_postgres() {
  local d port
  for d in "$(dirname "$(command -v initdb 2>/dev/null || echo /nonexistent/x)")" \
    /usr/lib/postgresql/*/bin /opt/homebrew/opt/postgresql@*/bin; do
    [ -x "$d/initdb" ] && [ -x "$d/pg_ctl" ] && pg_bin="$d"
  done
  # initdb refuses to run as root.
  [ -n "$pg_bin" ] && [ "$(id -u)" != 0 ] || return 1
  pg_dir=$(mktemp -d /tmp/rushrank-pg.XXXXXX) || return 1
  port=$((20000 + RANDOM % 20000))
  # LC_ALL=C: without it the server can refuse to start on macOS.
  if ! { LC_ALL=C "$pg_bin/initdb" -D "$pg_dir/data" -U postgres --auth=trust -E UTF8 >/dev/null &&
    LC_ALL=C "$pg_bin/pg_ctl" -D "$pg_dir/data" -l "$pg_dir/log" -w \
      -o "-p $port -h 127.0.0.1 -k $pg_dir" start >/dev/null; }; then
    cat "$pg_dir/log" >&2 2>/dev/null
    return 1
  fi
  export PATH="$pg_bin:$PATH"
  TEST_DATABASE_URL="postgresql://postgres@127.0.0.1:$port/postgres"
  export TEST_DATABASE_URL
}

replay_migrations() {
  local f
  local -x PGOPTIONS="-c client_min_messages=warning"
  psql "$TEST_DATABASE_URL" -q -v ON_ERROR_STOP=1 \
    -c 'DROP DATABASE IF EXISTS migration_check;' \
    -c 'CREATE DATABASE migration_check;' || return 1
  for f in supabase/migrations/*.sql; do
    psql "${TEST_DATABASE_URL%/*}/migration_check" -v ON_ERROR_STOP=1 -q -f "$f" ||
      { echo "migration failed: $f"; return 1; }
  done
}

migrations_append_only() {
  local base changed
  base=$(git merge-base origin/main HEAD 2>/dev/null) || {
    echo "origin/main not available, cannot compare"
    return 0
  }
  changed=$(git diff --name-status --no-renames "$base" -- supabase/migrations | grep -E '^[MD]')
  [ -z "$changed" ] && return 0
  echo "existing migrations were edited or deleted; add a new numbered file instead:"
  echo "$changed"
  return 1
}

check_backend() {
  local py stamp
  if [ ! -x .venv-check/bin/python ]; then
    py=$(command -v python3.11 || command -v python3)
    "$py" -m venv .venv-check || { fail+=("create venv"); return; }
  fi
  stamp=$(cat python_server/requirements.txt python_server/requirements-dev.txt | cksum)
  if [ "$(cat .venv-check/.stamp 2>/dev/null)" != "$stamp" ]; then
    .venv-check/bin/python -m pip install -q -r python_server/requirements.txt \
      -r python_server/requirements-dev.txt || { fail+=("pip install"); return; }
    echo "$stamp" >.venv-check/.stamp
  fi

  run "migrations are append-only" migrations_append_only
  run "backend unit tests" env -C python_server ../.venv-check/bin/python -m pytest -q -m "not integration"

  if [ -n "$TEST_DATABASE_URL" ]; then
    # The integration tests create and drop databases.
    if ! [[ "$TEST_DATABASE_URL" =~ ^postgres(ql)?://([^@/?]*@)?(localhost|127\.0\.0\.1)(:[0-9]+)?/[A-Za-z0-9_]+$ ]]; then
      fail+=("TEST_DATABASE_URL is not a plain local URL, database tests not run")
      return
    fi
  elif ! start_postgres; then
    skipped+=("migration replay and integration tests (no local Postgres, set TEST_DATABASE_URL)")
    return
  fi
  run "migrations apply to an empty database" replay_migrations
  run "backend integration tests" env -C python_server ../.venv-check/bin/python -m pytest -q -m integration
}

check_frontend() {
  if [ ! -f frontend/node_modules/.package-lock.json ] ||
    [ frontend/package-lock.json -nt frontend/node_modules/.package-lock.json ]; then
    (cd frontend && npm ci --no-audit --no-fund) || { fail+=("npm ci"); return; }
  fi
  run "frontend lint" npm --prefix frontend run lint
  run "frontend typecheck" npm --prefix frontend run typecheck
  run "frontend unit tests" npm --prefix frontend run test
  run "frontend build" npm --prefix frontend run build
}

# Read-only suites only: nothing here seeds or writes to a database.
e2e_suites() {
  (
    set -a
    . ./e2e/env.sh
    set +a
    . .venv-check/bin/activate 2>/dev/null
    cd e2e || exit 1
    [ -d node_modules ] || npm ci --no-audit --no-fund || exit 1
    node guard.mjs --api && node smoke.mjs && node roles.mjs && node visual.mjs
  )
}

[ "$backend" = 1 ] && check_backend
[ "$frontend" = 1 ] && check_frontend
[ "$full" = 1 ] && run "e2e read-only suites" e2e_suites

if [ "${#skipped[@]}" -gt 0 ]; then
  printf 'SKIPPED: %s\n' "${skipped[@]}"
fi
if [ "${#fail[@]}" -gt 0 ]; then
  echo "FAILED:" >&2
  printf '  %s\n' "${fail[@]}" >&2
  exit 1
fi
echo "check.sh: all checks that ran passed"
