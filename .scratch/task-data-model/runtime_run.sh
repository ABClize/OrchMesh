#!/usr/bin/env bash
# Synthetic accounts, ephemeral PostgreSQL, loopback model. Docker is for
# PostgreSQL and building the optional local BoxLite image only.
set -euo pipefail
probes=$(cd -- "$(dirname -- "$0")" && pwd)
repo=$(cd "$probes/../.." && pwd)
py="$repo/apps/server/.venv/bin/python"
commit=b1f4b5f2c13c865261e9ebaed457e81fde42eecf
lab=$(mktemp -d)
trap 'rm -r --one-file-system --preserve-root=all -- "$lab"' EXIT
if (( $# == 0 )); then
    set -- base lean packed compact lifespan
fi
for mode in "$@"; do
    case "$mode" in
        base|negative|tools|harness|dbos) patches=() ;;
        lean) patches=(lean) ;;
        packed) patches=(lean packed) ;;
        compact|lifespan|vm|regression|acceptance) patches=(lean packed compact) ;;
        *) echo "Unknown mode $mode" >&2; exit 2 ;;
    esac
    dir=$(mktemp -d "$lab/$mode.XXXXXX")
    git -C "$repo" archive "$commit" apps/server scripts/acceptance tools deploy/sandbox.Dockerfile |
        tar -x -C "$dir"
    (
        cd "$dir"
        echo "Running $mode"
        for name in "${patches[@]}"; do
            git apply --whitespace=error "$probes/runtime-$name.diff"
        done
        export PYTHONPATH="$PWD/apps/server/src:$PWD/apps/server/tests:$PWD/scripts/acceptance"
        export ORCHMESH_DATA_DIR="$dir/data"
        export PYDANTIC_AI_NO_BANNER=1
        case "$mode" in
            tools|harness|dbos)
                # These scripts locate repository helpers relative to their own file.
                mkdir -p .scratch/task-data-model
                cp "$probes/runtime_$mode.py" .scratch/task-data-model/
                "$py" -Bu ".scratch/task-data-model/runtime_$mode.py"
                ;;
            lifespan|negative)
                # negative intentionally fails on the original code after the second start.
                "$py" -Bu "$probes/runtime_lifespan.py"
                ;;
            vm)
                "$py" -B -c 'from orchmesh.cli import build_image; from orchmesh.config import Settings; build_image(Settings(_env_file=None))'
                "$py" -Bu "$probes/runtime_workspace.py" "$ORCHMESH_DATA_DIR/images/current"
                "$py" -Bu scripts/acceptance/sandbox_recovery.py
                ;;
            regression)
                test -s "$repo/apps/web/dist/index.html" || { echo "Build apps/web/dist first" >&2; exit 1; }
                mkdir -p apps/web
                cp -a "$repo/apps/web/dist" apps/web/
                cd apps/server
                ln -s "$repo/apps/server/.venv" .venv
                .venv/bin/ruff check src tests
                .venv/bin/ruff format --check src tests
                .venv/bin/pyright --pythonpath "$py" src
                "$py" -B -m pytest -q tests
                ;;
            acceptance)
                for scenario in mcp_recovery collaboration history_cost task_failures database_recovery history_recovery platform_recovery; do
                    "$py" -Bu "scripts/acceptance/$scenario.py"
                done
                ;;
            *)
                "$py" -Bu "$probes/runtime_service.py" | tee "$dir/probe.txt"
                grep '^schemas ' "$dir/probe.txt" > "$dir/schemas"
                if test -e "$lab/schemas"; then
                    diff -u "$lab/schemas" "$dir/schemas"
                else
                    cp "$dir/schemas" "$lab/schemas"
                fi
                ;;
        esac
    )
done
