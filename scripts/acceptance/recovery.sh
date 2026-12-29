#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."

for scenario in \
  migration.py dbos_upgrade.py runtime_recovery.py \
  runtime_diagnostics.py human_interaction.py toolsets.py \
  capabilities.py context_window.py preference_writes.py \
  local_effects.py agent_publication.py agent_authoring.py \
  platform_recovery.py database_recovery.py collaboration.py background_tasks.py workflows.py \
  workflow_tools.py \
  delivery_recovery.py history_recovery.py task_failures.py \
  mcp_recovery.py remote_receipts.py skill_review.py
do
  uv run --directory apps/server --locked python "../../scripts/acceptance/$scenario"
done
