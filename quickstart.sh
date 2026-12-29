#!/usr/bin/env bash
# Run The Team on your laptop with fictional demo data.
# No server, no API keys, no model calls.
set -euo pipefail
cd "$(dirname "$0")"

API_PORT="${API_PORT:-8799}"
UI_PORT="${UI_PORT:-3012}"

for tool in python3 node npm; do
  command -v "$tool" >/dev/null 2>&1 || { echo "Missing required tool: $tool" >&2; exit 1; }
done
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || { echo "Python 3.11 or newer is required." >&2; exit 1; }
node -e 'const [a,b]=process.versions.node.split(".").map(Number); process.exit(a>22||(a===22&&b>=18)?0:1)' \
  || { echo "Node 22.18 or newer is required." >&2; exit 1; }

if [ ! -d surface/ui/node_modules ]; then
  echo "Installing dashboard dependencies (first run only)..."
  (cd surface/ui && npm ci)
fi

python3 demo/run_demo.py --port "$API_PORT" &
API_PID=$!
trap 'kill "$API_PID" 2>/dev/null || true' EXIT

for _ in $(seq 1 40); do
  kill -0 "$API_PID" 2>/dev/null || { echo "The demo API failed to start (is port $API_PORT in use?)." >&2; exit 1; }
  python3 -c 'import socket,sys; socket.create_connection(("127.0.0.1", int(sys.argv[1])), 0.3)' "$API_PORT" 2>/dev/null && break
  sleep 0.25
done

echo
echo "  The Team (demo data) -> http://localhost:$UI_PORT"
echo "  Press Ctrl-C to stop."
echo
cd surface/ui
TEAM_API_URL="http://127.0.0.1:$API_PORT" npm run dev -- --port "$UI_PORT" --strictPort
