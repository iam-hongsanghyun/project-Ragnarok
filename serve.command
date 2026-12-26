#!/bin/bash
# Ragnarok — run the app as ONE process (API + web UI on a single port).
#
# Usage:  ./serve.command [server|local]
#   server (default) → binds 0.0.0.0   : any machine on your LAN (see warning)
#   local            → binds 127.0.0.1 : only this machine can open it
#
# This is the deployment / "just use it" launcher. Contrast with run.command,
# which is DEV mode (live-reload dev servers on :3000 + :8000). Here a single
# uvicorn worker serves the committed web build at ./build together with the API
# — no reload (a reload mid-solve kills the worker), single worker (the SQLite
# stores are single-writer). The web build is committed, so no Node.js is needed.
#
# Optional security environment variables:
#   RAGNAROK_AUTH_TOKEN           - require Bearer / X-Ragnarok-Token / cookie on /api/*
#                                   (strongly recommended in server mode on shared LANs)
#   RAGNAROK_ALLOW_PLUGIN_INSTALL - 1/true to allow remote plugin/module uploads,
#                                   0/false to disable all (default: loopback only)
#   RAGNAROK_CORS_ORIGINS         - comma-separated allowed CORS origins, or *
#                                   (default: loopback origins only; same-origin LAN works as-is)
cd "$(dirname "$0")" || exit 1
# A double-clicked .command gets a minimal PATH: no Homebrew, and no /sbin or /usr/sbin
# (md5, lsof and ipconfig live there). Put the usual locations back first.
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"
set -euo pipefail
ROOT="$PWD"
LOG_DIR="$ROOT/logs"
mkdir -p "$LOG_DIR"

# Keep the Terminal window open on every exit (error, Ctrl-C, or the server stopping),
# so the one line that says what went wrong stays on screen.
MCP_PID=""
on_exit() {
  local rc=$?
  [ -n "$MCP_PID" ] && kill "$MCP_PID" 2>/dev/null || true
  echo ""
  echo "Ragnarok has stopped (exit code $rc). Server log: $LOG_DIR/serve.log"
  read -r -p "Press Return to close this window. " _ 2>/dev/null < /dev/tty || true
}
trap on_exit EXIT
trap 'exit 130' INT TERM

MODE="${1:-server}"
case "$MODE" in
  local)  HOST="127.0.0.1" ;;
  server) HOST="0.0.0.0" ;;
  *) echo "Usage: $(basename "$0") [local|server]"; exit 2 ;;
esac

VENV="$ROOT/.venv-pypsa"
PY="$VENV/bin/python"
PORT="${RAGNAROK_PORT:-8000}"
FRONTEND="$ROOT/frontend/Ragnarok_default"

# Free a TCP port held by a stale previous run, so a restart doesn't fail to bind.
free_port() { local pids; pids=$(lsof -ti tcp:"$1" 2>/dev/null || true); [ -n "$pids" ] && kill $pids 2>/dev/null || true; }

# ── Python env ────────────────────────────────────────────────────────────────
# Rebuild a stale venv (broken interpreter, or Python < 3.11 left by an OS /
# Homebrew upgrade). Removing the venv also drops its .req_hash, so the
# dependency install below cannot be skipped against the old interpreter.
if [ -d "$VENV" ] && ! "$PY" -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" >/dev/null 2>&1; then
  echo "Rebuilding virtual environment (Python < 3.11 or broken)..."
  rm -rf "$VENV"
fi
if [ ! -x "$PY" ]; then
  echo "Creating Python virtual environment..."
  PYBIN=""
  for c in python3.13 python3.12 python3.11 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c "import sys; sys.exit(0 if sys.version_info>=(3,11) else 1)" 2>/dev/null; then
      PYBIN="$c"; break
    fi
  done
  [ -n "$PYBIN" ] || { echo "ERROR: Python 3.11+ required (https://www.python.org/downloads/)"; exit 1; }
  "$PYBIN" -m venv "$VENV"
fi
REQ="$ROOT/backend/requirements.txt"
REQ_HASH=$(md5 -q "$REQ" 2>/dev/null || md5sum "$REQ" | cut -d' ' -f1)
STORED=$(cat "$VENV/.req_hash" 2>/dev/null || true)
if [ "$REQ_HASH" != "$STORED" ]; then
  echo "Installing backend dependencies..."
  "$VENV/bin/pip" install --upgrade pip --quiet
  "$VENV/bin/pip" install -r "$REQ"
  echo "$REQ_HASH" > "$VENV/.req_hash"
fi

# ── Web build (committed at ./build; rebuilt on start when missing OR stale) ──
# Staleness: scripts/frontend_src_hash.sh hashes the frontend sources; the
# stamp inside the build (.src_hash, written by scripts/refresh_build.sh)
# records what the build was made from. A mismatch means the checkout moved
# past the committed build — rebuild so the served GUI matches the code.
DIST="${RAGNAROK_FRONTEND_DIST:-$ROOT/build}"
BUILD_STATE="ok"
if [ ! -d "$DIST" ]; then
  BUILD_STATE="missing"
elif [ -d "$FRONTEND/src" ]; then
  SRC_HASH="$("$ROOT/scripts/frontend_src_hash.sh" 2>/dev/null || true)"
  if [ -n "$SRC_HASH" ] && [ "$SRC_HASH" != "$(cat "$DIST/.src_hash" 2>/dev/null || true)" ]; then
    BUILD_STATE="stale"
  fi
fi
if [ "$BUILD_STATE" != "ok" ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "Web build at $DIST is $BUILD_STATE — building it now..."
    "$ROOT/scripts/refresh_build.sh"
    if [ "$DIST" != "$ROOT/build" ]; then rm -rf "$DIST"; cp -R "$ROOT/build" "$DIST"; fi
  elif [ "$BUILD_STATE" = "stale" ]; then
    echo "NOTE: web build at $DIST is stale but npm was not found — serving it as-is."
    echo "      Install Node.js, or refresh ./build on a machine that has npm and pull."
  else
    echo "NOTE: no web build at $DIST and npm not found — starting API-only."
    echo "      Install Node.js and re-run, or fetch a repo with ./build committed."
  fi
fi
export RAGNAROK_FRONTEND_DIST="$DIST"

# ── MCP server (Bifrost) — same-box HTTP bridge on its own port, so remote
# agents (LM Studio, Claude Desktop, …) connect by URL with NOTHING installed
# client-side. Set RAGNAROK_MCP=off to skip it. ───────────────────────────────
MCP_PORT="${RAGNAROK_MCP_PORT:-8765}"
MCP_PID=""
if [ "${RAGNAROK_MCP:-on}" != "off" ]; then
  if ! "$PY" -c "import mcp" >/dev/null 2>&1; then
    echo "Installing MCP server dependencies..."
    "$VENV/bin/pip" install -r "$ROOT/backend/mcp/requirements-mcp.txt" --quiet || true
  fi
  if "$PY" -c "import mcp" >/dev/null 2>&1; then
    free_port "$MCP_PORT"
    RAGNAROK_MCP_TRANSPORT=streamable-http RAGNAROK_MCP_HOST="$HOST" RAGNAROK_MCP_PORT="$MCP_PORT" \
      RAGNAROK_API_BASE="http://127.0.0.1:$PORT" PYTHONPATH="$ROOT" \
      "$PY" -m backend.mcp &
    MCP_PID=$!  # on_exit stops this child when the script exits (Ctrl+C / window closed)
  else
    echo "NOTE: MCP deps unavailable — starting the app without the agent bridge."
  fi
fi

# ── Announce URL(s) ───────────────────────────────────────────────────────────
PLUGIN_INSTALL_MODE="${RAGNAROK_ALLOW_PLUGIN_INSTALL:-loopback-only (default)}"
CORS_MODE="${RAGNAROK_CORS_ORIGINS:-loopback-only (default)}"
echo ""
if [ "$MODE" = "server" ]; then
  echo "Server mode — open from any machine on this network:"
  for IF in en0 en1 en2; do
    IP=$(ipconfig getifaddr "$IF" 2>/dev/null || true)
    [ -z "$IP" ] && continue
    echo "  app:  http://$IP:$PORT"
    [ -n "$MCP_PID" ] && echo "  mcp:  http://$IP:$MCP_PORT/mcp   (point LM Studio / agents here)"
  done
  echo "  app:  http://$(hostname -s).local:$PORT"
  echo ""
  if [ -n "${RAGNAROK_AUTH_TOKEN:-}" ]; then
    echo "Auth:     RAGNAROK_AUTH_TOKEN is ACTIVE (/api/* requires Bearer token)."
  else
    echo "WARNING:  Open LAN mode — RAGNAROK_AUTH_TOKEN is not set (trusted networks only)."
    echo "          Export RAGNAROK_AUTH_TOKEN=\"<secret>\" before launching to protect /api/*."
  fi
  echo "Security: plugin/module install = $PLUGIN_INSTALL_MODE | CORS = $CORS_MODE"
  echo "          (Override with RAGNAROK_ALLOW_PLUGIN_INSTALL=1|0 and RAGNAROK_CORS_ORIGINS)"
  echo "Notice:   Do not expose directly to the internet (the MCP port drives the model too)."
  echo "          Open TCP $PORT${MCP_PID:+ and $MCP_PORT} on the firewall."
else
  echo "Local mode — open on this machine:"
  echo "  app:  http://127.0.0.1:$PORT"
  [ -n "$MCP_PID" ] && echo "  mcp:  http://127.0.0.1:$MCP_PORT/mcp"
  [ -n "${RAGNAROK_AUTH_TOKEN:-}" ] && echo "  auth: RAGNAROK_AUTH_TOKEN is ACTIVE (/api/* requires Bearer token)."
fi
echo ""

# Foreground (not exec) so the trap can stop the MCP child on exit.
free_port "$PORT"
# Output also goes to logs/serve.log (tracebacks survive a closed window). pipefail keeps uvicorn's exit code.
export PYTHONUNBUFFERED=1
"$PY" -m uvicorn backend.app.main:app --host "$HOST" --port "$PORT" 2>&1 | tee -a "$LOG_DIR/serve.log"
