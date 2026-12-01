#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
PY="${PYTHON:-.venv/bin/python}"
exec "$PY" -m unittest discover -s backup/tests -p 'test_*.py' -v
