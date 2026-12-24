#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."

uv run --directory apps/server --locked python ../../scripts/check-sandbox-skills.py
for scenario in \
  sandbox_recovery.py sandbox_delivery.py report_recovery.py \
  restore.py
do
  uv run --directory apps/server --locked python "../../scripts/acceptance/$scenario"
done
