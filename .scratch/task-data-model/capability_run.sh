#!/usr/bin/env bash
# Run only in disposable exports. Uses the project's acceptance Docker fixture.
set -euo pipefail
probes=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(cd "$probes/../.." && pwd)
py="$repo/apps/server/.venv/bin/python"
commit=b1f4b5f2c13c865261e9ebaed457e81fde42eecf
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
if (( $# == 0 )); then
    set -- base page groups search linked native snapshot combined
fi
for mode in "$@"; do
    case "$mode" in
        base) patches=() ;;
        page) patches=(page) ;;
        groups|search) patches=(page "$mode") ;;
        linked) patches=(page groups linked) ;;
        snapshot|native) patches=(page groups linked "$mode") ;;
        combined|regression) patches=(page groups linked native snapshot combined) ;;
        *) echo "Unknown mode $mode" >&2; exit 2 ;;
    esac
    dir=$(mktemp -d "$scratch/$mode.XXXXXX")
    git -C "$repo" archive "$commit" apps/server scripts/acceptance | tar -x -C "$dir"
    (
        cd "$dir"
        for name in "${patches[@]}"; do
            git apply --whitespace=error "$probes/capability-$name.diff"
        done
        export PYTHONPATH="$PWD/apps/server/src"
        if [[ "$mode" == regression ]]; then
            git apply --whitespace=error "$probes/capability-tests.diff"
            cd apps/server
            ln -s "$repo/apps/server/.venv" .venv
            "$py" -B -m pytest -q tests/test_{agent_authoring,agent_discovery,agent_mcp,assistant_skills,builtin_skills,capabilities,mcp_observation,mcp_runtime,prompt_observation,runtime_policies,skill_runtime,tool_usability,web_tools,task_admission,platform}.py
        else
            "$py" -Bu "$probes/capability_service.py" "$mode"
        fi
    )
done
