#!/bin/bash
# Run a private Postgres for this project on macOS, without Homebrew, sudo or Docker.
#
#   db/local.sh setup    build pgvector for the installed Postgres, then create the cluster (safe to repeat)
#   db/local.sh start | stop | status
#
# Everything it creates is in .local/, which git ignores. The Postgres install itself is only read.
# On another machine, skip this script and point DATABASE_URL at any Postgres 18 that has pgvector.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PG_BIN="${PG_BIN:-$HOME/.local/lib/pgsql/bin}"
PORT="${PG_LOCAL_PORT:-54329}"
LOCAL="$ROOT/.local"
DATA="$LOCAL/postgres"
VECTOR="$LOCAL/pgvector"

PGVECTOR_TAG=v1.0.0
PGVECTOR_COMMIT=5ffa949c3f286ec8fe3b37ec4c17dd24d2522afc

build_pgvector() {
  if [ -f "$VECTOR/lib/vector.dylib" ]; then echo "pgvector is already built"; return; fi
  local version work
  version="$("$PG_BIN/postgres" --version | awk '{print $3}')"
  work="$(mktemp -d)"
  # The path is expanded now on purpose, because the variable is gone when the trap runs.
  # shellcheck disable=SC2064
  trap "rm -rf '$work'" EXIT
  mkdir "$work/postgres" "$work/dev"

  # The installed Postgres has no headers, so take them from the source of exactly the same version.
  echo "Fetching PostgreSQL $version source for its headers"
  local archive="postgresql-$version.tar.bz2" url="https://ftp.postgresql.org/pub/source/v$version"
  curl -fsSL -o "$work/$archive" "$url/$archive"
  curl -fsSL -o "$work/$archive.sha256" "$url/$archive.sha256"
  (cd "$work" && shasum -a 256 -c "$archive.sha256")
  tar -xjf "$work/$archive" -C "$work/postgres" --strip-components 1
  (
    cd "$work/postgres"
    ./configure --prefix="$work/dev" --without-icu --without-readline --without-zlib
    make -C src/backend generated-headers
    make -C src/include install
    make -C src/makefiles install
    make -C src/port install
    make -C src/common install
    make -C src/bin/pg_config install
    make -C config install
    make -C src install-local
  ) >"$LOCAL/pgvector-build.log" 2>&1

  echo "Building pgvector $PGVECTOR_TAG"
  git clone --quiet --depth 1 --branch "$PGVECTOR_TAG" -c advice.detachedHead=false \
    https://github.com/pgvector/pgvector.git "$work/pgvector"
  local commit
  commit="$(git -C "$work/pgvector" rev-parse HEAD)"
  if [ "$commit" != "$PGVECTOR_COMMIT" ]; then
    echo "pgvector $PGVECTOR_TAG is at $commit, expected $PGVECTOR_COMMIT" >&2
    exit 1
  fi
  # bindir makes the linker check every symbol against the server that will load the extension.
  make -C "$work/pgvector" PG_CONFIG="$work/dev/bin/pg_config" bindir="$PG_BIN" >>"$LOCAL/pgvector-build.log" 2>&1
  mkdir -p "$VECTOR/lib" "$VECTOR/share/extension"
  cp "$work/pgvector/vector.control" "$work"/pgvector/sql/vector--*.sql "$VECTOR/share/extension/"
  cp "$work/pgvector/vector.dylib" "$VECTOR/lib/"
}

create_cluster() {
  if [ -f "$DATA/PG_VERSION" ]; then echo "the cluster already exists"; return; fi
  "$PG_BIN/initdb" -D "$DATA" -U postgres --auth=trust --encoding=UTF8 --locale=C >"$LOCAL/initdb.log"
  cat >>"$DATA/postgresql.conf" <<CONF

# Added by db/local.sh. Local connections only, and no password, so keep nothing real in here.
listen_addresses = '127.0.0.1'
port = $PORT
unix_socket_directories = ''
timezone = 'UTC'
extension_control_path = '\$system:$VECTOR/share'
dynamic_library_path = '\$libdir:$VECTOR/lib'
CONF
}

running() { "$PG_BIN/pg_ctl" -D "$DATA" status >/dev/null 2>&1; }

start() {
  if running; then echo "already running on port $PORT"; return; fi
  "$PG_BIN/pg_ctl" -D "$DATA" -l "$LOCAL/postgres.log" -w start >/dev/null
  echo "Postgres is running on 127.0.0.1:$PORT"
}

create_database() {
  if "$PG_BIN/createdb" -h 127.0.0.1 -p "$PORT" -U postgres knowledge 2>/dev/null; then echo "created the database knowledge"; fi
}

case "${1:-}" in
  setup) mkdir -p "$LOCAL"; build_pgvector; create_cluster; start; create_database ;;
  start) start ;;
  stop) "$PG_BIN/pg_ctl" -D "$DATA" -m fast -w stop ;;
  status) "$PG_BIN/pg_ctl" -D "$DATA" status ;;
  *) sed -n '2,9p' "$0" | cut -c3-; exit 2 ;;
esac
