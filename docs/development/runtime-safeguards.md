# Runtime safeguards

Implemented 2026-11-04 against official DSH `0.2.1-rc.3`. This closes the necessary protection gaps found in [the composition audit](../research/dsh-composition-audit-20261104.md). FastAPI, DBOS and DSH retain their existing ownership; there is no additional agent loop or recovery queue.

## Production composition

| Protection | Integration and effective behavior |
| --- | --- |
| Tool deadlines | Official `dsh-tool-call-timeout-policy`; ordinary platform tools default to 60 seconds. Agent-scoped copies give official read/write/edit/glob/grep/present/skill tools 60-second deadlines while preserving their original implementations. Web tools use their declared budgets; MCP retains its own SDK deadline. |
| Cancellation | Platform RPC forwards `exec.signal` and sends a call-correlated cancellation packet to its Python handler. Late replies do not revive the Node request. Timeout does not prove a write was rolled back; tools retain receipts and state must be checked before retrying unknown effects. |
| Long context | Official token-meter, compaction-basic, tool-result-pruner and compaction-image-offload. Compaction headroom and summary cap are sized from the selected adapter model's input/output reservation, rather than assuming the upstream 65K headroom fits every model. Native log history remains intact. |
| Model capacities | Optional administrator `context_window` and `max_output_tokens` fields reach the shared model route and immutable Task model snapshot. Output cap must be smaller than the declared window. Unconfigured models retain the official catalog/adapter defaults; custom gateways should declare their actual capacities. Existing saved configuration is not rewritten. |
| Large output | Official spill-policy at 12,500 estimated inline tokens, official LocalSpillStore for private persistent bytes, and a narrow `read_tool_output` adapter. The model receives an opaque handle and bounded UTF-8 pages (default 8 KiB, maximum 16 KiB), never a host path. Question protocol JSON is preserved whole so a long answer cannot corrupt the official recovery projection. |
| Output ownership | Trusted, ignorable native `plugin:orchmesh/tool-output` records grant access to specific stored files. Grants survive resume and official frozen-prefix forks. User/MCP text cannot grant access; unrelated Sessions and files outside a fork boundary are denied. No execution container is needed to read an authorized output. |
| File correctness | Official fs-observation-policy rejects unread overwrites and stale observed versions; re-reading permits a fresh guarded mutation. Sandbox/path authorization remains a separate check. This policy covers the official file tools; Bash writes are not routed through it. |
| Repeated calls | Official repeat-tool-reminder at 3/5/8 identical calls. This is an advisory reminder and deliberately does not block legitimate repetitions. |
| Process supervision | `ORCHMESH_RUN_TIMEOUT` (default 1,800 seconds) now bounds an active worker segment, including setup, model/tools and disposal. The Python supervisor can kill a blocked Node loop. Timeout is a failure, not the replayable worker-crash exception. |
| Setup/cleanup | Sandbox subprocess commands default to 30 seconds; Docker removal uses 10 seconds. Deadline or cancellation kills and reaps the subprocess group. Worker teardown cancels platform handlers with a bounded wait; an uncooperative Python handler retains admission ownership until it actually ends, preventing a second Session writer. |

Bash keeps its own executor deadline (default 120 seconds, maximum 600 seconds), and the dedicated question flow keeps its existing forced 300-second policy. Generic timers do not override these lifecycles. `wait_for_tasks` has no generic 60-second timer; an in-worker wait still falls under the active worker segment budget. DBOS waits after a segment has exited do not consume that worker budget. A restart begins a new segment; this is not a cumulative usage quota.

## Explicit exclusions and limits

- Host filesystem/process tools, arbitrary plugin loading, a second public delegation path and upstream scheduling are not enabled. Task execution stays in Docker through official SSH providers; public delegation stays on A2A/DBOS.
- In-process jobs are not needed for these protections. Bash background execution and timeout promotion are explicitly disabled: enabling them requires Task-owned collection/completion/recovery behavior before disposable workers can release resources safely. Long commands currently return their executor timeout result instead of silently surviving a completed Task.
- Cooperative deadlines cannot undo a remote side effect or force an external MCP server to stop. The local process supervisor and task sandbox provide the local cleanup boundary. Unconfirmed platform cancellation keeps the admission lock and is reported explicitly.
- Output bytes intentionally have no automatic age purge while retained history/forks can reference them. They live in trusted `.data/dsh/tool-outputs`, outside model-writable task mounts. A future DSH upgrade must revalidate ignorable plugin-record persistence and fork behavior.
- Image offload is mounted for applicable routes; the current acceptance does not establish the entire attachment/multimodal product flow.

## Validation

Deterministic tests use the actual production worker with a local fake HTTP model, plus the pinned official loop/policies/persistence. `tests/test_runtime_policies.py` covers declared timeout and RPC cancellation, large output on the model request, pressure compaction, provider overflow recovery, result pruning, advisory repeat reminders, unread/stale writes, private output isolation/resume/frozen forks, bounded subprocess cancellation, a synchronously blocked Node loop, uncooperative Python cleanup ownership, and explicit model capacity forwarding. Injected deadlines are 40 ms/1 s; they are not claims of a real 30-minute wait. Existing native Session/recovery/Skill suites remain part of the full check.

Validation results: `make check` passed; `make test` passed with **203 backend tests, 298 frontend tests**, and the production build. After the final question-protocol preservation change, the runtime/native Session regression subset passed **44 tests** and `make check` passed again. The build retains its existing >500 KiB chunk notice. No commit, push or deployment was performed; local development services remain running.

Real model + PostgreSQL/SSH acceptance used the labeled conversation `8393506f-33b6-4f3b-8efe-a87d9602c59a`, native Session `5455f797-b96b-472b-bf2a-abdcef179957`:

- Task `ea473451-b5a6-4bb4-9b9c-79b43e1791fd`, range `[0,54)`: write → read → edit → read produced `POLICY_AFTER` in its task file.
- Task `51352d51-5a1f-4a7f-b520-40fe984aef1e`, range `[55,117)`: Bash created the test file, official write actually rejected an unread overwrite, content remained `ORIGINAL`, and read → write → read produced `VERIFIED`. Both Tasks completed in the same Session with separate retained ranges.

Codex browser acceptance observed the actual refused tool call and recovery, and confirmed the administrator capacity fields. The model editor was cancelled without saving existing settings. The browser console had no errors; both acceptance containers were absent from `docker ps` after completion and `/api/health` returned OK. Evidence: `.data/acceptance/runtime-safeguards-20261104/real-model.json`, `ssh-file-guard.png` and `model-capacity-settings.png` in that directory. Real-model tests did not force long-context overflow or a 30-minute hang; those failure modes were deterministically injected.
