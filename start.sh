#!/usr/bin/env sh
# Start StudBot on Linux or macOS.
set -e
cd "$(dirname "$0")"
[ -d .venv ] || python3 -m venv .venv
cmp -s requirements.txt .venv/installed.txt || {
  .venv/bin/python -m pip install --disable-pip-version-check -q -r requirements.txt
  cp requirements.txt .venv/installed.txt
}
exec .venv/bin/python run.py "$@"
