#!/usr/bin/env bash
# Only synthetic sessions and disposable storage.
set -euo pipefail
cd "$(dirname "$0")/../.."
baseline=9fe025b9ba8a07431666e2f33e38a45bd4899a10
fixture=apps/server/tests/fixtures/native_session_probe.mjs
if ! git cat-file -e "$baseline^{commit}" 2>/dev/null; then
  echo "Missing DSH baseline $baseline. Fetch the repository history before running this check." >&2
  exit 1
fi
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
scratch=$(realpath "$scratch")
old="$scratch/old"
mkdir "$old"
case "${1:-}" in
  "") files=("$fixture") ;;
  --platform) files=(apps/server) ;;
  *) echo "usage: $0 [--platform]" >&2; exit 2 ;;
esac
git archive "$baseline" apps/runtime "${files[@]}" | tar -x -C "$old"
npm --prefix "$old/apps/runtime" ci --ignore-scripts --no-audit --no-fund
version() {
  node -p "require(process.argv[1]).version" "$1/apps/runtime/node_modules/@deepseek-ai/dsh-agent/package.json"
}
before=$(version "$old")
after=$(version "$PWD")
echo "DSH $before -> $after"
if [[ "$before" == "$after" ]]; then
  echo "Expected distinct DSH versions. Install the current runtime lock first." >&2
  exit 1
fi
if [[ ${1:-} == --platform ]]; then
  uv run --directory apps/server --locked python ../../scripts/acceptance/platform_recovery.py "$old"
  exit 0
fi
for scenario in admitted-gap queued-gap claimed-gap consumed-gap completed-gap predecessor-inbox question-policy-recovery; do
  timeout 30 node "$fixture" "$PWD/apps/runtime" "$scratch/$scenario" "$scenario" --seed-from "$old"
  echo
done
history="$scratch/history"
timeout 30 node "$old/$fixture" "$old/apps/runtime" "$history" seed-api
echo
log="$history/--workspace--/conversation-session/session.v4.jsonl"
cp "$log" "$scratch/prefix"
timeout 30 node "$fixture" "$PWD/apps/runtime" "$history" upgraded-history
echo
cmp -n "$(stat -c %s "$scratch/prefix")" "$scratch/prefix" "$log"
