#!/usr/bin/env bash
# Build double-clickable macOS `.app` bundle for Photography Wrapped 2026 and run launch smoke test.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

PYTHON_BIN="${REPO_ROOT}/.venv/bin/python"
if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "Error: ${PYTHON_BIN} not found. Run scripts/setup_macos.sh first." >&2
  exit 1
fi

echo "==> Building macOS .app bundle via PyInstaller..."
"$PYTHON_BIN" -m PyInstaller \
  --clean \
  --noconfirm \
  packaging/PhotographyWrapped.spec

APP_BUNDLE="${REPO_ROOT}/dist/Photography Wrapped 2026.app"
APP_EXEC="${APP_BUNDLE}/Contents/MacOS/Photography Wrapped 2026"

if [[ ! -x "$APP_EXEC" ]]; then
  echo "Error: Built executable missing at ${APP_EXEC}" >&2
  exit 1
fi

echo "==> Running offscreen launch smoke test on built .app bundle..."
SMOKE_HOME="$(mktemp -d "${TMPDIR:-/tmp}/pw2026-smoke.XXXXXX")"
trap 'rm -rf "$SMOKE_HOME"' EXIT

QT_QPA_PLATFORM=offscreen "$APP_EXEC" --home "$SMOKE_HOME" --smoke-test

echo "==> Success! Built and verified:"
echo "    ${APP_BUNDLE}"
du -sh "$APP_BUNDLE"
