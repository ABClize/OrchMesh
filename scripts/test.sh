#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
export ORCHMESH_DATA_DIR="$scratch/data"

npm --prefix apps/web run build
uv run --directory apps/server --locked pytest -q
uv run --directory apps/server --locked python -m pytest -q ../../scripts/acceptance
npm --prefix apps/web test
