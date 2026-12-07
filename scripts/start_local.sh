#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

SKIP_PIPELINE=false
for arg in "$@"; do
  case "$arg" in
    --skip-pipeline)
      SKIP_PIPELINE=true
      ;;
    -h|--help)
      echo "Usage: ./scripts/start_local.sh [--skip-pipeline]"
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      echo "Usage: ./scripts/start_local.sh [--skip-pipeline]" >&2
      exit 1
      ;;
  esac
done

VENV_PYTHON="$ROOT_DIR/.venv/bin/python"
VENV_UVICORN="$ROOT_DIR/.venv/bin/uvicorn"

if [[ ! -x "$VENV_PYTHON" || ! -x "$VENV_UVICORN" ]]; then
  echo "Error: Python virtual environment (.venv) with uvicorn is missing." >&2
  echo "Run: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2
  exit 1
fi

if [[ ! -d "$ROOT_DIR/frontend/node_modules" ]]; then
  echo "Installing frontend npm dependencies..."
  npm --prefix "$ROOT_DIR/frontend" install
fi

PGHOST="${PGHOST:-localhost}"
PGPORT="${PGPORT:-5432}"
PGUSER="${PGUSER:-$(whoami)}"
PGDATABASE="${PGDATABASE:-ledgerflow}"

if command -v pg_isready >/dev/null 2>&1; then
  if ! pg_isready -h "$PGHOST" -p "$PGPORT" >/dev/null 2>&1; then
    echo "Error: PostgreSQL is not accepting connections on ${PGHOST}:${PGPORT}." >&2
    echo "Start PostgreSQL first, then retry." >&2
    exit 1
  fi
else
  if ! "$VENV_PYTHON" -c "import psycopg; psycopg.connect(host='$PGHOST', port='$PGPORT', user='$PGUSER', dbname='postgres').close()" >/dev/null 2>&1; then
    echo "Error: Cannot connect to PostgreSQL on ${PGHOST}:${PGPORT}." >&2
    exit 1
  fi
fi

if ! psql -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='${PGDATABASE}'" | grep -q 1; then
  echo "Creating PostgreSQL database '${PGDATABASE}'..."
  createdb -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" "$PGDATABASE"
fi

check_port_free() {
  local port="$1"
  if command -v lsof >/dev/null 2>&1; then
    if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
      echo "Error: Port ${port} is already in use. Stop the process using port ${port} and retry." >&2
      exit 1
    fi
  elif ! "$VENV_PYTHON" -c "import socket, sys; s=socket.socket(); rc=s.connect_ex(('127.0.0.1', $port)); s.close(); sys.exit(0 if rc != 0 else 1)"; then
    echo "Error: Port ${port} is already in use." >&2
    exit 1
  fi
}

check_port_free 8000
check_port_free 5173

export PATH="$ROOT_DIR/.venv/bin:$PATH"

if [[ "$SKIP_PIPELINE" == false ]]; then
  echo "Running ingestion + dbt pipeline..."
  ./scripts/run_pipeline.sh
else
  echo "Skipping pipeline run (--skip-pipeline)."
fi

mkdir -p "$ROOT_DIR/logs"

BACKEND_PID=""
FRONTEND_PID=""

cleanup() {
  echo ""
  echo "Shutting down LedgerFlow servers..."
  if [[ -n "$FRONTEND_PID" ]]; then
    kill "$FRONTEND_PID" 2>/dev/null || true
    wait "$FRONTEND_PID" 2>/dev/null || true
  fi
  if [[ -n "$BACKEND_PID" ]]; then
    kill "$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" 2>/dev/null || true
  fi
}

trap cleanup EXIT INT TERM

"$VENV_UVICORN" backend.main:app --reload --port 8000 > "$ROOT_DIR/logs/backend.log" 2>&1 &
BACKEND_PID=$!

npm --prefix "$ROOT_DIR/frontend" run dev -- --port 5173 > "$ROOT_DIR/logs/frontend.log" 2>&1 &
FRONTEND_PID=$!

sleep 1
if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
  echo "Error: FastAPI failed to start. Check logs/backend.log." >&2
  exit 1
fi
if ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
  echo "Error: Vite frontend failed to start. Check logs/frontend.log." >&2
  exit 1
fi

echo ""
echo "LedgerFlow is running:"
echo "  Control Tower UI : http://localhost:5173"
echo "  FastAPI Swagger  : http://127.0.0.1:8000/docs"
echo "  Logs             : logs/ledgerflow.log, logs/backend.log, logs/frontend.log"
echo "Press Ctrl+C to stop both servers."

wait
