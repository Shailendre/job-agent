#!/bin/bash
set -e

# Load nvm so npm/node are available
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && \. "$NVM_DIR/nvm.sh"

REPO_ROOT="$(cd "$(dirname "$0")" && pwd)"

echo "Starting Job Agent..."

# Backend
cd "$REPO_ROOT/backend"
if [ ! -d ".venv" ]; then
  echo "Creating Python virtual environment (uv + Python 3.12)..."
  uv venv .venv --python 3.12
  uv pip install -r requirements.txt --python .venv/bin/python
  .venv/bin/playwright install chromium
fi

echo "Starting backend on http://localhost:8000"
.venv/bin/uvicorn main:app --reload --port 8000 &
BACKEND_PID=$!

# Frontend
cd "$REPO_ROOT/frontend"
if [ ! -d "node_modules" ]; then
  echo "Installing frontend dependencies..."
  nvm use 22
  npm install
fi

echo "Starting frontend on http://localhost:3000"
npm run dev &
FRONTEND_PID=$!

echo ""
echo "Job Agent running at http://localhost:3000"
echo "  Backend API: http://localhost:8000"
echo ""
echo "Press Ctrl+C to stop both services."

cleanup() {
  echo "Stopping..."
  kill $BACKEND_PID $FRONTEND_PID 2>/dev/null
  exit 0
}
trap cleanup INT TERM
wait
