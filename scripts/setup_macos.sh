#!/usr/bin/env bash
# One-command macOS environment bootstrap for Photography Wrapped 2026 (Phase 9)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# Find Python 3.11+
PYTHON_BIN=""
for candidate in /opt/homebrew/bin/python3 /usr/local/bin/python3 "$(command -v python3 || true)"; do
  if [ -n "$candidate" ] && [ -x "$candidate" ]; then
    if "$candidate" -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" 2>/dev/null; then
      PYTHON_BIN="$candidate"
      break
    fi
  fi
done

if [ -z "$PYTHON_BIN" ]; then
  echo "Error: Python 3.11+ is required. Install via 'brew install python@3.12' or python.org." >&2
  exit 1
fi

echo "Using Python: $("$PYTHON_BIN" --version) ($PYTHON_BIN)"
if [ ! -d ".venv" ]; then
  "$PYTHON_BIN" -m venv .venv
fi

.venv/bin/python -m pip install --disable-pip-version-check -e ".[test,gui,packaging]"

echo "Running environment doctor..."
.venv/bin/photo-wrapped doctor

echo "Setup complete. Launch Desktop GUI with: .venv/bin/photo-wrapped-gui"
echo "Or build macOS .app bundle with: ./scripts/build_macos_app.sh"
