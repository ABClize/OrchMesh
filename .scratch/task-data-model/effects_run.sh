#!/usr/bin/env bash
# Run from the research checkout. No migration or patch is applied to that checkout.
set -euo pipefail
probes=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(cd "$probes/../.." && pwd)
py="$repo/apps/server/.venv/bin/python"
commit=b1f4b5f2c13c865261e9ebaed457e81fde42eecf
lab=$(mktemp -d)
trap 'rm -rf -- "$lab"' EXIT
if (( $# == 0 )); then
    set -- base guard LOST DELAY UNSAFE REVOKED EXPIRED MISMATCH LATE
fi
for mode in "$@"; do
    case "$mode" in
        base|vm|regression|acceptance) patches=() ;;
        guard) patches=(guard) ;;
        LOST|DELAY|UNSAFE|REVOKED|EXPIRED|MISMATCH) patches=(partner) ;;
        LATE) patches=(partner late) ;;
        *) echo "Unknown mode $mode" >&2; exit 2 ;;
    esac
    echo "Running $mode"
    dir=$(mktemp -d "$lab/$mode.XXXXXX")
    git -C "$repo" archive "$commit" apps/server scripts/acceptance deploy/sandbox.Dockerfile | tar -x -C "$dir"
    (
        cd "$dir"
        for name in "${patches[@]}"; do
            git apply --whitespace=error "$probes/effects-$name.diff"
        done
        export PYTHONPATH="$PWD/apps/server/src"
        export ORCHMESH_DATA_DIR="$lab/data"
        case "$mode" in
            vm)
                "$py" -B -c 'from orchmesh.cli import build_image; from orchmesh.config import Settings; build_image(Settings(_env_file=None))'
                "$py" -Bu "$probes/effects_service.py" vm "$ORCHMESH_DATA_DIR/images/current"
                "$py" -Bu scripts/acceptance/sandbox_recovery.py
                ;;
            regression)
                cd apps/server
                ln -s "$repo/apps/server/.venv" .venv
                "$py" -B -m pytest -q tests/test_{session_lifecycle,agent_mcp,mcp_observation,mcp_runtime,runtime_policies,async_collaboration,task_coordination,task_workspace,agent_authoring,skill_authoring,tool_usability,web_tools,history_branches,task_admission}.py
                ;;
            acceptance)
                for scenario in mcp_recovery task_failures collaboration; do
                    "$py" -Bu "scripts/acceptance/$scenario.py"
                done
                ;;
            *) "$py" -Bu "$probes/effects_service.py" "$mode" ;;
        esac
    )
done
