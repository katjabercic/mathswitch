#!/usr/bin/env bash
# PostToolUse hook: format a Python file Claude just wrote/edited with black + isort.
# Reads the hook payload (JSON) on stdin. Skips files CI excludes from formatting.
set -euo pipefail

f=$(jq -r '.tool_input.file_path // .tool_response.filePath // empty')

case "$f" in
  *.py) ;;
  *) exit 0 ;;
esac

case "$f" in
  */migrations/* | */experiments/* | */venv/* | */web/web/settings.py) exit 0 ;;
esac

[ -f "$f" ] || exit 0

# Prefer the project's venv; fall back to whatever is on PATH.
cd "${CLAUDE_PROJECT_DIR:-$(dirname "$0")/../..}"
export PATH="$PWD/venv/bin:$PATH"

black -q "$f"
isort -q "$f"
