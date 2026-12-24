#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."

node --check tools/legacy-import/export-history.mjs
for script in deploy/compose scripts/*.sh scripts/acceptance/*.sh; do
  bash -n "$script"
done
paths=(src tests ../../scripts ../../deploy ../../deploy/backup)
uv run --directory apps/server --locked ruff check "${paths[@]}"
uv run --directory apps/server --locked ruff format --check "${paths[@]}"
uv run --directory apps/server --locked pyright src
npm --prefix apps/web run lint
npm --prefix apps/web run check
npm --prefix apps/web run prettier -- --check src
./scripts/check-api.sh
