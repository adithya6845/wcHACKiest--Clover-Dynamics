#!/bin/sh
set -e

echo "=== Starting Katha AI Services for Render ==="

# Set default ports
PORT="${PORT:-8080}"
APP_PORT="${APP_PORT:-8081}"
NODE_PORT="${NODE_PORT:-3000}"
export PORT
export APP_PORT
export NODE_PORT

echo "[1/3] Launching Node.js Collections & Excel Engine on port ${NODE_PORT}..."
node server.js &
NODE_PID=$!

# Wait briefly for Node server to initialize
sleep 2

echo "[2/3] Launching Python FastAPI / Uvicorn Server on port ${APP_PORT}..."
python3 -m uvicorn api:app --host 127.0.0.1 --port "${APP_PORT}" &
PY_PID=$!

sleep 2

echo "[3/3] Launching Observability Proxy on port ${PORT} -> FastAPI :${APP_PORT}..."
trap "kill $NODE_PID $PY_PID 2>/dev/null || true" EXIT INT TERM

exec node observability/proxy.js "${APP_PORT}" "${PORT}"

# Updated: 2026-11-22
