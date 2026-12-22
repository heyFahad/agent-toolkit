#!/usr/bin/env bash
# CI runs every *.test.sh; this one hands over to the Python tests.
set -euo pipefail
exec python3 -m unittest discover -s "$(cd "$(dirname "$0")" && pwd)"
