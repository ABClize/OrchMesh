#!/usr/bin/env bash
# All databases, model calls and code changes here are disposable fixtures.
set -euo pipefail
probes=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(cd "$probes/../.." && pwd)
py="$repo/apps/server/.venv/bin/python"
commit=b1f4b5f2c13c865261e9ebaed457e81fde42eecf
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
if (( $# == 0 )); then
    set -- base truncate spill page view guard
fi
for mode in "$@"; do
    case "$mode" in
        base) patches=() ;;
        truncate|spill|page) patches=("$mode") ;;
        view) patches=(page view) ;;
        guard) patches=(page view guard) ;;
        regression) patches=(page view guard tests) ;;
        *) echo "Unknown mode $mode" >&2; exit 2 ;;
    esac
    dir=$(mktemp -d "$scratch/$mode.XXXXXX")
    git -C "$repo" archive "$commit" apps/server scripts/acceptance | tar -x -C "$dir"
    (
        cd "$dir"
        for name in "${patches[@]}"; do
            git apply --whitespace=error "$probes/window-$name.diff"
        done
        export PYTHONPATH="$PWD/apps/server/src"
        if [[ "$mode" == regression ]]; then
            cd apps/server
            ln -s "$repo/apps/server/.venv" .venv
            "$py" -B -m pytest -q tests/test_{history_branches,task_coordination,prompt_observation,prompt_settings,async_collaboration,platform,tool_usability,task_admission,agent_authoring,runtime_policies,capabilities}.py
        else
            "$py" -Bu "$probes/window_service.py" "$mode"
        fi
    )
done
