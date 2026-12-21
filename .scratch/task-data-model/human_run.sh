#!/usr/bin/env bash
# Service probes use a local model protocol stub, loopback MCP and disposable PG.
set -euo pipefail
probes=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(cd "$probes/../.." && pwd)
py="$repo/apps/server/.venv/bin/python"
commit=b1f4b5f2c13c865261e9ebaed457e81fde42eecf
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
if (( $# == 0 )); then
    set -- base boundary mixed notice cancel variant
fi
for mode in "$@"; do
    case "$mode" in
        base|boundary|mixed|regression) patches=() ;;
        notice|cancel) patches=(human-notice.diff) ;;
        variant) patches=(human-notice.diff human-approval.diff) ;;
        *) echo "Unknown mode $mode" >&2; exit 2 ;;
    esac
    echo "Running $mode"
    dir=$(mktemp -d "$scratch/$mode.XXXXXX")
    git -C "$repo" archive "$commit" apps/server scripts/acceptance | tar -x -C "$dir"
    (
        cd "$dir"
        for patch in "${patches[@]}"; do
            git apply --whitespace=error "$probes/$patch"
        done
        export PYTHONPATH="$PWD/apps/server/src"
        if [[ $mode == regression ]]; then
            cd apps/server
            ln -s "$repo/apps/server/.venv" .venv
            "$py" -B -m pytest -q tests/test_{chat_questions,task_coordination,async_collaboration,platform,runtime_policies,task_admission,mcp_runtime,agent_authoring,history_branches}.py
        else
            "$py" -Bu "$probes/human_service.py" "$mode"
        fi
    )
done
