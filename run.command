#!/bin/sh
# Starts Vidora on macOS (double-click it in Finder, or run it from a terminal).
set -eu
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null 2>&1; then
  echo "Python 3 was not found. Install it from python.org or with: brew install python-tk"
  printf "Press Enter to close..."; read -r _
  exit 1
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
  echo "Vidora needs Python 3.9 or newer."
  printf "Press Enter to close..."; read -r _
  exit 1
fi
if ! python3 -c 'import tkinter' >/dev/null 2>&1; then
  echo "Tkinter is not available in this Python. Install a Python with Tcl/Tk support, for example: brew install python-tk"
  printf "Press Enter to close..."; read -r _
  exit 1
fi
exec python3 ./vidora.py "$@"
