#!/usr/bin/env bash
# Starts Vidora from this folder (Linux). Any links you pass are downloaded right away:
#   ./run.sh "https://www.youtube.com/watch?v=..."
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${PYTHON:-python3}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "Python 3 was not found. Install Python 3 and try again." >&2
  exit 1
fi
if ! "$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
  echo "Vidora needs Python 3.9 or newer." >&2
  exit 1
fi
if ! "$PYTHON" -c 'import tkinter' >/dev/null 2>&1; then
  echo "Tkinter is missing. On Debian, Ubuntu, Mint or Zorin run: sudo apt install python3-tk" >&2
  exit 1
fi
exec "$PYTHON" "$ROOT/vidora.py" "$@"
