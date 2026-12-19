# Agent platform migration acceptance

> 这是 V1 的历史记录。当前运行方式见 [V2 架构](../architecture/agent-platform-v2.md)和[切换与验收](../development/task-runtime-v2.md)。旧源码和实验请对照 [2c05332](https://github.com/ABClize/OrchMesh/tree/2c05332)。

Runtime protection follow-up (2026-11-04): the selected official timeout/context/spill/file-observation/repeat policies are now composed, with platform cancellation and bounded local execution cleanup. Full checks passed (203 backend, 298 frontend); labeled real-model SSH and browser evidence, exclusions and limits are recorded in [runtime safeguards](runtime-safeguards.md). This does not expand the original deployment-readiness claim.

Updated: 2026-10-27. Core migration is implemented and running locally on port 8000. No commit, push, or release was performed. This report separates the implemented migration from the broader product design and public-release readiness.

## Implementation and reuse

- PostgreSQL business schema and explicit read-only SQLite import; existing JWT/password hashes and directory references retained.
- Agent drafts, immutable versions, matching-version trial requirement, explicit publication, marketplace and comments. Owner/admin edit authorization is enforced server-side.
- DBOS Python 3.3.0 transactionally admits workflows, recovers execution and provides durable waits/messages. No custom scheduler or replay queue.
- DSH 0.2.1-rc.3 public Agent/Session, JSONL/checkpoint, user-question, LLM retry, SSH filesystem/subprocess/search/present, web fetch and HTTP proxy interfaces. Normal chat does not allocate Docker.
- Official A2A SDK 1.2.3 routes/client/task store/event stream. Root/work-key identity deduplicates assignments; ancestor checks and persistent dependency edges reject circular waits.
- Root recovery restores dependencies using `DBOS.get_result_async`, then obtains results through A2A before continuing DSH. A model's final reply cannot close a root while its known dependencies remain active.
- Task-only Docker mounts; disposable containers, persisted work and immutable delivery snapshots. Input uploads use FastAPI UploadFile and the existing owner-checked file response.
- PostgreSQL text retrieval with literal substring fallback for Chinese phrases; text/Markdown knowledge import, frozen publication knowledge, owner-scoped memory and global disable.
- Existing assistant-ui chat runtime and shadcn layout retained. Affect UI buttons and tool cards are reused; child deliverables share the existing file-card renderer.

Search is **disabled by user choice**. Optional official search configuration is documented, but no search credentials were supplied or tested.

## Preserved data

A private backup was taken under `.data/backups/platform-migration-20261027-062811` before switching storage. A post-migration comparison against its SQLite snapshot verified every original field in:

| Records | Unchanged original count |
| --- | ---: |
| Accounts | 1 |
| Conversations | 14 |
| Directory/project bindings | 12 |
| Legacy runs | 32 |

All 108 original user files matched SHA-256; JWT secret bytes matched. The SQLite source and legacy user directories remain in place. New acceptance conversations/agents live in PostgreSQL and are explicitly labeled. One temporary second-user acceptance account was disabled after the isolation test.

## Evidence

`make check` passed: Ruff, formatting, Pyright, ESLint, TypeScript and generated OpenAPI drift checks. `make test` passed: **37 backend tests, 29 frontend tests**, and production build. Tests cover ownership, immutable publication, answer validation, uploads, artifacts/Range, legacy forks, wait cycles and restoring admitted children before their wait edge exists.

Real-model acceptance used the configured administrator and model:

| Scenario | Result / evidence |
| --- | --- |
| Draft trial → explicit publish → A2A invocation | Passed; conversation `1b9e42b8-e996-4b8e-bd8f-be5e150e687e` |
| Code/file task interrupted with API SIGKILL | Same task resumed; effect file contained one `ONCE`; report retained. Task `8ac0a011-a3ec-4304-a0b7-176088db8f20` |
| Pending question → API SIGKILL → duplicate answer submission | Completed and saved an unpublished draft. Task `5159d050-8b78-4ce0-be04-50d0e535dde2` |
| Parent/child A2A task interrupted during child Shell execution | Parent and original child completed; one child and one file effect. Root `817fdee8-8562-4512-9af1-8296f47bfe6d`, child `071ebbcc-21e0-4f4d-8ba5-5127e7f449ff`; final parent response contained `A2A_RESTART_OK` |
| Two users invoke one published version concurrently | Separate task IDs; cross-owner conversation and file reads returned 404 |
| Upload → private knowledge retrieval → real file read | Passed; task `762c72f7-a936-4f93-b8cd-1a4ff00a3903` |
| Official web_fetch without Shell or container | Passed; task `72d4461e-9324-44b3-b184-a8162c67f67e` |
| Markdown/HTML delivery and authenticated download | Two files downloaded; conversation `3c52ba07-c008-4dd6-92fc-426608b05415` |
| Stop during sleep | Stopped; task container removed; post-sleep file absent. Task `ec7f8b57-7b5a-436c-b2f1-4fffbedd2fa1` |

Codex's built-in browser verified administrator access, retained history, marketplace, draft editing/capabilities, upload entry, child delivery cards and HTML preview. No Playwright dependency was added.

Two findings changed implementation during acceptance:

1. A repeated crash test exposed a parent that replied “I will wait” and finished before its child. Persistent dependency restoration and DBOS waits now own this boundary; the repository acceptance script passed after that correction.
2. The first webpage report used a Shell fallback, so it was not valid proof of official web_fetch. Installed rc.3 rejects synthetic/non-public DNS addresses. The official DSH HTTP proxy interface now reuses this machine's configured desktop proxy through `.env`; a separate no-Shell test verified actual successful web_fetch. URL protections remain enabled. Installed package behavior takes precedence over older research-checkout documentation.

## Repeating the destructive recovery check

Only run against an idle local API started with the project's Uvicorn executable. The script creates labeled real-model data, verifies there are no unrelated active workflows, identifies the API executable, sends SIGKILL during a child effect, and restarts it. It does not delete test data.

```bash
uv run --directory apps/server python ../../scripts/acceptance/collaboration_restart.py --allow-restart
```

The opt-in flag is required. The result is written to `.data/acceptance-collaboration-restart.json`; service diagnostics remain local. Normal `make test` never uses personal credentials, kills a server, or invokes a model.

## Explicit boundaries

- Recovery resumes committed progress, not a process instruction pointer. The one-effect test used a verifiable file marker; arbitrary external writes are not guaranteed exactly once. External write tools remain outside this release scope.
- PostgreSQL, DSH session files, inputs and artifact directories must all survive. Database-loss, disk-loss, multi-host failover and hostile multi-tenant deployment were not validated.
- Only one API process is supported. Deploy a service manager to restart a crashed API; DBOS takes over after the process starts.
- Legacy history is read-only; continuation creates a new conversation with original history/file references. New task tools do not receive unrestricted legacy account directories.
- Knowledge import currently handles text/Markdown; richer document parsing and automatic ingestion/versioning of URL knowledge remain unfinished product work. PostgreSQL simple tokenization is not semantic retrieval or sophisticated Chinese segmentation.
- App-level approval/input-queue features from the old workspace UI are not part of the new automatic-collaboration flow. Administration is currently API/CLI based; no full administrator dashboard was built.
- npm reports upstream dependency advisories in the pinned DSH graph. They have not been dismissed or force-upgraded away; dependency review and container network hardening remain gates before opening the service to untrusted users. Vite also reports a large-chunk warning.
- This is local migration acceptance, not a claim that every first-release product item or deployment/security gate is finished.

## Skill library acceptance (2026-10-28)

- Deterministic checks: `make check` passed; `make test` passed with 64 Python tests and 79 frontend tests. Added ownership/management permission, disabled-binding, immutable resource restoration, invalid archive, DSH invocation policy and official DSH tool-schema compilation coverage.
- Administrator browser: imported `web-design-guidelines` from `vercel-labs/agent-skills` through pinned skills CLI, uploaded the local `business-proof` ZIP, inspected files and saved an edited resource. Four default prompts were restored and saved through the settings page.
- Real Builder: task `6cf90923-d94c-4025-9c4b-399dd5062a2b` queried the library, inspected the Skill, saved an unpublished draft with an explicit revision and confirmed it by reading drafts. Conversation `b1458882-8b3e-44ad-8b3f-d140edfdaf49`.
- Real execution: task `c3ff7c46-c35e-4123-bd29-f3184a3ab3eb`, conversation `7ec749c2-c886-4dc1-88a1-2a4f58599f7f`, completed with null error. DSH loaded `business-proof`, waited for an answer, executed its script and delivered `skill-report.md`.
- During that wait the administrator changed the library resource to V2. The resumed task retained revision `095dd34b25cc` and delivered `SKILL_RESOURCE_V1` plus `READ_ONLY_OK`; current library revision is `b4d3b43ff126`. Browser file preview confirmed the actual artifact, not only the model's answer. Reload/reopen retained completed tool history and the delivery card.
- Final prompt inspector showed the frozen Skill identity, official `skill-catalog` message and actual `skill` tool result. Screenshot evidence is local under `.data/acceptance/skills-20261028/`.
- The first Builder attempt failed before model execution because a nested tool parameter used JSON Schema instead of DSH's DSL. Fixed required-field placement and explicit object policy, and added compilation of every platform tool with official `defineTool`. Also registered WorkingDirectory before the Skill consumer so loading works before a remote execution environment is attached.

Boundaries: nonadministrator/forged management requests were covered by deterministic tests, not a separate browser login. This run exercised DBOS question waiting/resumption, not an additional process-kill recovery drill. Import does not install dependencies or emulate another harness's execution hooks. Builder saves drafts; trial and publication remain explicit UI actions. Existing custom prompt overrides are preserved unless the administrator chooses restore-default.

## Native conversation Session alignment (2026-11-02)

New main conversations use one persistent DSH Session across follow-up Tasks. SQL messages remain presentation snapshots; completed/stopped/failed projections are no longer serialized into the model's system prompt. Platform child Tasks retain separate Sessions. Each Task freezes its native `[start,end)` range; question/execution/dependency continuations stay inside that range, so a Task may span several DSH Turns/Steps.

The worker must receive acknowledgement of a committed range start before delivering input. Stable original-input identities are reconciled against the official inbox and `user/message`; final end positions are read from physical persistence after the worker exits. An attached writer or unsealed stopped range prevents premature next-Task admission. Official read handles and `buildForkSeed` provide immutable forks, with source identity and prefix boundary frozen before execution. Previously delivered artifacts and uploads become owner-checked immutable input references for later Tasks.

Migration `g20261102_sessions` was applied locally. Old NULL Task bindings keep their original task-local storage and are never backfilled or moved. Existing nonempty conversations become read-only. A split-history continuation forks one selected root Task's native prefix (latest by default), with a visible inheritance notice. SQL-only history is retained for reference with an explicit empty-context notice; it is never converted into native model history. That notice survives further native forks. No lossless multi-Session merge or automatic downgrade is claimed.

Validation:

- `make check` passed, including runtime syntax, Ruff/format, Pyright, ESLint, TypeScript, Prettier and OpenAPI drift. Final pytest: **126 passed**; frontend Vitest: **115 passed**. Production web build passed with the existing large-chunk warning.
- Official pinned DSH/fake-model tests cover native tool history, stopped/failed predecessors, five SIGKILL delivery windows, dependency and answer deduplication, stale inbox/questions, model changes, child isolation, immutable forks and physical range/cursor boundaries. Engine lifecycle tests separately cover post-result disposal events, failed stop sealing and retry, undispatched Task forks and display-only warning propagation.
- Actual Codex browser + configured model: conversation `2bf0c855-211c-4656-b70c-2a73002e9610` recalled a marker after an API service restart. Both Tasks used Session `f1d96638-df4b-47b6-9309-82b17730ef3b`, with ranges `[0,11)` and `[12,22)` and exactly one native original input each. The browser's native fork `5f2c46d4-1268-425e-aac8-9f4115da71bf` recalled the same marker in a different Session, excluded inherited messages from its own Task projection and left source file SHA-256 values unchanged. Evidence: `.data/acceptance/native-sessions-20261102/continuity.json` and `native-context.png`.
- Actual worker interruption + PostgreSQL/DBOS/model: the opt-in [native recovery script](https://github.com/ABClize/OrchMesh/blob/87c554f/scripts/acceptance/native_session_recovery.py) identified one exact worker through its Session file descriptor, process birth tick and pidfd. Immediately before SIGKILL, the only active Task/workflow was its labeled acceptance Task. DBOS recovered Task `75fac927-fc20-477e-bbcf-c5c0ccbf9664` in Session `ef10ca75-eef7-4eea-ae56-0cbb41535b83`; the original native input was admitted once, and one interrupted Turn remained in the log. Follow-up Task `f771da17-c1d6-4781-8478-b81fa543ee16` recalled the marker; ranges `[0,20)` and `[21,31)` remained isolated. The API was not killed in this drill. Report: `.data/acceptance/native-sessions-20261102/recovery.json`.

The application remains running locally at `http://127.0.0.1:5173/`; labeled acceptance data is retained. These checks do not establish arbitrary external-side-effect exactly-once behavior, multi-host recovery, or reaccept every prior real-model A2A/SSH scenario under the new Session mapping. No commit or push was performed for this change.

## Task grouping and chronology acceptance (2026-11-02)

The administrator Task page now lists Session groups, ordered by their latest known creation/completion activity. Expanding one group lazily loads its Tasks from oldest to newest. Task prompts, status, creation time, stable original ordinal and trace actions remain individually accessible. Native main Sessions, child Sessions and original task-local historical Sessions are distinguished; equal titles and mismatched owner/Conversation bindings never merge groups.

Filtering and pagination run on the server: fifty Session groups per outer page, fifty Tasks per expanded page. Search/status and other filters share one query definition. The displayed `session_order` is ranked before filtering and includes administratively hidden original Tasks, so filtering to the second Task or hiding an earlier Task does not renumber it. Moving between pages or filters clears selection; returning to a prior scope cannot revive an old expansion or checkbox selection. Single/bulk Task deletion retains its existing eligibility, cancellation and immutable-history semantics.

- Deterministic verification: **133 Python tests**, **123 frontend tests** (37 files), `make check` and production web build passed; the build retains its prior large-chunk warning. Seven API regressions cover grouping/pagination, owner/legacy/native isolation, filters, safe title fallbacks, busy-child deletion protection and stable order. Eight new frontend integration cases cover lazy expansion, chronology, stable filtered/deleted ordinals, scope resets, trace actions and both pagination levels, alongside eight adapted administrator regressions.
- Actual PostgreSQL read-only checks verified five groups/seven Tasks, correctly scoped chronological expansion and per-Session ordinal ranking.
- Actual Codex browser: opened administrator Tasks, expanded native Session `f1d96638-df4b-47b6-9309-82b17730ef3b` and verified Task 1 at 12:49 precedes Task 2 at 12:57. Filtering to the second prompt retained ordinal 2 and cleared the previous selection. Opened its trace and confirmed native Turn 2/Step 1; closing preserved the chosen group. Opened bulk-delete confirmation for exactly those two Tasks, canceled it, verified records/selection were retained, then cleared selection. No browser deletion was executed. Evidence: `.data/acceptance/session-task-grouping-20261102/grouped-tasks.png`.

The local page is left open on the grouped Task list. This change organizes existing Task traces; it does not implement a full native Session Trajectory or rerun model execution/recovery acceptance. Existing data and the running development service are retained; no commit or push was performed.

## Session trace navigation acceptance (2026-11-03)

The shared execution workspace now uses chronological user requests as its primary navigation, native DSH Turn/Step groups as the trajectory, and one adjacent readable record inspector. Administrator Session titles open it directly; management selection/deletion remains a separate action. The chat entry is named “执行过程”. Advanced timing/relationship views link back to the same precise native record, including child Sessions, without nesting another workspace. See the [navigation design](../design/session-trace-navigation.md).

`/api/tasks/{task_id}/session-history` reads one actual physical Session through official persistence and annotates Task ownership, inherited prefixes and maintenance gaps. Native numbering and physical cursors remain authoritative. Task metadata retains management-hidden identity/range placeholders; management lists still exclude them. Human question answers are public input records; private model/runtime context stays filtered. Missing/queued bindings do not invent native events, and interrupted/aborted/error endings no longer appear successful.

Validation:

- Final `make check && make test` exited 0: **141 Python tests**, **158 frontend tests in 40 files**. Runtime syntax, Ruff/format, Pyright, ESLint, TypeScript, Prettier, OpenAPI drift and production build passed. The existing large shared-chunk warning remains.
- Eight Session API tests cover exact owner/Conversation/physical namespace, old logs, inherited forks, undispatched Tasks, hidden placeholders, private-page cursors and the physical-read/range-query race. Ten hook regressions cover range admission, lifecycle transitions, abandoned responses, focus beyond the metadata page, explicit deep record targets, context caching and preserving a previously unread prefix when queued work acquires its final start. Nine native-record cases and eight workspace interactions cover Task/Turn distinction, stable IDs/order, readable details, child return, prior context, missing explicit selections and advanced navigation.
- Actual Codex browser + configured model: a newly labeled “执行轨迹交互验收 2026-11-03” conversation requested execution and ran only `sleep 5; printf 'TRACE_UI_OK\\n'`. Session `9269572c-3699-4b55-bc07-008f7028a273` recorded environment admission in Turn1, the tool and final reply in Turn2, then a tool-free follow-up in Turn3 that correctly recalled `TRACE_UI_OK`. Task `a117e497-66ed-40d6-940a-880d088ff229` owns `[32,44)` and output seq41. The process view updated from running to completed without a page refresh; the request rail preserved request1/request2 chronology.
- Actual browser rechecked existing historical independent Sessions, actual interrupted/recovered Turns from the earlier worker drill, request switching with retained tool selection, readable tool arguments/results, inherited-context inspection, precise advanced timing navigation, compact long prompts and direct administrator Session entry. No existing history was deleted or rewritten. Current before/after evidence and audit notes are local in `.data/design/session-trace-20261103/`.

Boundaries: this is a native Session-backed read model and a redesigned navigation flow, not a complete clone of the DSH client. Per-Step full assembled model-input snapshots are not saved here; the administrator inspector is explicitly the latest request snapshot for a Task. Child/parent navigation was covered deterministically, without a new real multi-agent delegation in this round. Desktop interaction was verified; mobile devices, screen-reader behavior and all prior A2A/SSH release gates were not reaccepted. The development service and labeled acceptance data remain available locally. No commit or push was performed.

## Scrolling and clipping acceptance (2026-11-03)

Fixed five browser-reproduced layout defects: TaskReview had no scroll owner below its fixed header; task output allocated a fixed-height block while its unbounded Thread overlapped the following files; short admin navigation clipped its last items; short chat sidebars collapsed the history/search region to zero height; centered confirmation dialogs could extend beyond the viewport while the underlying document was locked. Dialog and AlertDialog now share viewport bounds, TaskOutput supplies the bounded flex parent expected by assistant-ui, and the affected navigation/body containers own their scrolling. Chat and administrator execution regions are named and keyboard-focusable. Execution, persistence and existing history are unchanged.

Browser feedback checks ran against the existing local administrator data using actual wheel/key input and read-only DOM geometry. The trajectory check failed twice before the fix (last record bottom 1137px, viewport 1020px) and passed afterward (992px, body scrollTop 145px, header top 0). At 1280×600, the output slot/Thread now both measure 288px while the inner viewport can scroll through 914px; the following files and output end are independently reachable. At 1280×360, admin navigation reaches its final item and chat history retains 160px instead of 0px. At 1280×300, the confirmation dialog fits between y=16 and y=284 with its actions reachable. The 375×667 execution detail reaches its final control without horizontal overflow; this is a responsive browser check, not mobile-device acceptance.

Other browser checks covered ordinary chat to its actual scroll limit, output/files and advanced identity tabs, expanded raw events, sidebar search/focus, the existing long Skill editor, model-editor bottom actions and cancel, knowledge-editor open/cancel, settings/archive list, and the existing empty file directory. No record was saved or deleted. Current-run screenshots, audit notes, the repeatable CUA trajectory check and the full gate output are in `.data/design/scrolling-20261103/`.

Validation: `make check && make test` exited 0, including production build, **141 Python tests** and **158 frontend tests across 40 files**. The existing large-chunk warning remains. The focused TaskReview test checks its accessible scroll region and fixed-header separation; actual layout proof comes from the browser checks, not jsdom.

Limits: no real mobile device/screen reader was tested; no fresh agent draft was created solely for layout testing; populated attachment popovers and HTML/PDF file previews were not reaccepted because the inspected conversation had no files. No commit, push or deployment was performed; the development service remains running.

## Execution interface language cleanup (2026-11-03)

The execution workspace now uses plain labels such as “之前的记录”, “第 N 轮”, “第 N 步”, “用户消息”, “助手回复” and “分析”. It no longer displays Session/Task identifiers, native ranges, raw-event JSON or repeated explanations in request details. Ordinary messages omit the redundant “已记录” caption; failure, interruption and ongoing/incomplete states remain visible. Internal terminology in domain documents and persisted events is unchanged.

Chat cards, the trajectory and the timing chart reuse exact tool display labels such as “运行命令” and “准备运行环境”. Original tool names, arguments, results and callback objects remain intact; unknown tool names remain distinguishable. Tool grouping, card headings, expansion/copy controls and fallback status headers use Chinese labels. The prompt inspector removes source paths and raw envelope data while keeping useful content and its latest-request-only scope. Admin conversation rows omit short Session/parent identifiers; matching keys, ownership, expansion, deletion and ordering are unchanged.

Completed empty assistant messages, and messages containing only tool calls already represented by matching loaded tool records, no longer produce blank reply rows. The filter affects rendering only. Missing or mismatched call identities, partial pages, substantive text, unknown/image content, errors and interruptions are retained. Tests cover these distinctions and preserve original records and selection objects.

Actual browser checks covered a two-Turn request and its follow-up: request switching, collapsed prior records, inspection of an earlier command in the same detail panel, timing/prompt views, removal of the technical controls, and expanded real tool cards with their original command and `TRACE_UI_OK` result. Two duplicate empty reply rows disappeared while the actual reply and both tools remained visible. No model request or business-data write/delete was needed. Current screenshots and audit notes are under `.data/design/plain-language-20261103/`.

`make check && make test` passed with **141 Python tests** and **184 frontend tests in 43 files**, including production build. The final tool-card wording was also rechecked with the full check target, frontend build and frontend suite. The existing large-chunk warning remains. This is interface acceptance using existing records; fresh real-model execution, screen readers and real mobile devices were not reaccepted. No commit, push or deployment was performed.

## Task interface workflow redesign (2026-11-03)

The task interface now has one browsing layer and an explicit management mode. Session titles open an inline conversation workspace within the administrator page; “管理记录” replaces the list with a scoped task table. There is no nested table or fullscreen review overlay. Checkboxes appear after “多选”, with selection count, cancel and bulk deletion in one toolbar. Returning restores filters, page, scroll and logical focus even when table cells remount. Single-page pagination omits disabled navigation, while other pagination callers retain their defaults.

Each selected request is a readable document: request/status, latest assistant reply and actual deliveries, then expandable process and analysis. Completed requests emphasize the result; active, failed and stopped requests open the process. Native Turn/Step headings only control grouping, messages read inline and one tool expands its arguments/results at its own position. The permanent inspector and three equal primary tabs have been removed. The latest expanded Turn shows all its Steps; earlier completed Turns stay folded. Reply copying reuses the existing clipboard component and never reports success after a rejected write.

Execution ownership, graph scope and history identity are unchanged. Administrator management remains bound to the exact owner/Conversation/native-or-legacy/physical Session. Review navigation retains the surrounding Conversation, labels independent legacy history and separates child Sessions. Original task ordinals, native IDs and physical cursor handling are preserved. Deep analysis jumps open the process and all ancestors, locate the exact record and consume focus once, including repeated same-record jumps and targets loaded later; live history updates do not repeatedly move focus.

Validation:

- `make check && make test` exited 0 with **141 Python tests**, **203 frontend tests in 45 files**, API drift checks and production build. The existing large shared-chunk warning remains. Focused tests cover exact management binding, canonical chronology, page clamps, cancellation, return state/focus, latest-vs-progress reply selection, file-only/partial output, clipboard failures, child return, prior context, exact/repeated analysis navigation and native visibility rules.
- Actual Codex browser exercised searching, default result reading, request switching, inline tools, prior records, analysis-to-record navigation, explicit selection, deletion confirmation cancellation and exiting selection. A search narrowed to request 2 retained ordinal 2. Return from review retained the independent management filter/selection; return from management restored the outer filter and originating button focus. No business record was saved or deleted.
- Actual existing interrupted/recovered history retained “第 1 轮 执行中断” and “第 2 轮 已完成”; independent old Sessions retained their historical labels. The shared chat “执行过程” entry opened the same new document layout after a cold reload, with no new console errors.
- Responsive browser checks: at 1280×360 the body scroll reached the last control at y=340 while the return header stayed at y=52–133; at 375×667 the final control was at y=653, page width remained 375px and compact administrator navigation remained available. Viewport overrides were reset. Current before/after screenshots, audit and gate output are local under `.data/design/tasks-redesign-20261103/`. See the [updated navigation design](../design/session-trace-navigation.md) for the source-backed design rationale.

Boundaries: no new model run, real delegation, file delivery or recovery drill was required for this interface change. Those presentation states were tested deterministically; existing data supplied browser history and tool results. Responsive browser checks do not establish real mobile-device or screen-reader acceptance. The local application remains running. No commit, push or deployment was performed.

## Chat details panel acceptance (2026-11-03)

After the user reviewed a rough design and clarified the workflow, the chat page remains the single conversation browser. Its former file-workspace preview is replaced with a right-side “详情” panel, initially closed. The global button, each attributable assistant reply and each tool can open it. One request selector governs execution process, prompt snapshot, waterfall and collaboration views. The administrator Task page now uses a flat management table rather than another conversation browser. Deliveries retain downloads in chat.

Snapshot presentation messages now carry actual root `task_id` provenance, using the same owned-task snapshot path for GET and SSE. The Pi projector keeps its official message/step/tool identities; only confirmed same-origin projections gain `metadata.custom.orchmeshTaskId`. Inherited display messages and mixed-origin groups are never guessed into a Task. Persisted SQL/native history and execution ownership are unchanged.

Chat and details share one graph subscription. A stable details provider owns request, tab, selected native record and page cache across desktop/Sheet transitions. The chat runtime stays mounted while opening, enlarging or closing. Native process, question/error/dependency feedback, immutable history reads, prompt permissions, waterfall jumps and child return reuse existing components. The prompt inspector retains its latest-model-request-only scope.

- Final `make check && make test`: exit 0, **143 Python tests**, **229 frontend tests across 51 files**, API drift and production build passed. The existing large-chunk warning remains.
- Actual browser: default closed, historical reply/request navigation, exact tool selection, retained/cleared unsent draft, close focus return, all four tabs, real prompt content, enlarged waterfall and precise return to its tool, shared selected scope, administrator selection/deletion cancellation, and final cold reload without new console errors.
- Responsive browser: request 2 / collaboration tab survives 1626→375→1626 with its selected native tool retained. At 1280×360, the detail body reaches its physical scroll end while its title, selector and tabs remain available. Narrow page width equals viewport width. Temporary overrides were reset.
- Browser acceptance exposed and fixed premature Resizable imperative access, excess tool-action row spacing, infinite empty-graph geometry and responsive remount state loss. Regression tests and final recapture cover their responsible modules. Paired source/rendered evidence and final result are in [design QA](../../design-qa.md); local captures and check output are in `.data/design/chat-details-20261103/`.

These are deterministic and existing-record interface checks. No new real-model task, child delegation, file delivery or recovery interruption was run for this change; real mobile-device and screen-reader acceptance remain separate. Existing data is retained and the development application stays running. No commit, push or deployment was performed.

## Administrator Task page retirement (2026-11-03)

Following the user's review of the chat details panel, the administrator Task page and every task drilldown have been removed. Overview counts, status counts and the attached-worker count remain static statistics. User and agent management, user-to-agent filtering, model/prompt configuration and skills remain available. This supersedes the temporary management-table design described in the earlier chat details acceptance.

The retired TaskReview, SessionTaskList and ObservationWorkspace chain, including its private result/trace wrappers and layout rules, has been removed. Chat details retain their shared native Session history, prompt permissions, waterfall and collaboration components. No backend API, task record, persisted history or execution ownership changed in this retirement.

Actual Codex browser checks after a cold reload confirmed that the task navigation, overview/status/worker drilldowns and user task menu are absent. User-to-agent filtering still opens the correct owner scope. A real historical bash tool still opens request 2 in the chat details panel. No business data was saved or deleted; captured warning/error logs after reload were empty. Populated agent editing and deletion paths were covered by deterministic tests, because the inspected administrator list contained no agents. Before/after and chat screenshots are retained in `.data/design/remove-admin-tasks-20261103/`.

Final `make check`, production web build and all **200 frontend tests across 47 files** passed (exit 0). Thirteen administrator tests cover the removed navigation/queries and retained user filtering, agent editing, selection, deletion cancellation/failure/retry and final-page clamping. The lower suite count reflects deletion of tests for the retired interfaces. The existing large-chunk build warning remains. This frontend-only retirement did not rerun Python behavior or real-model execution tests; the preceding chat-details change had passed 143 Python tests. The development service stays running; no commit, push or deployment was performed.

The user's follow-up clarified that the remaining overview Task statistics should also disappear. The overview now contains only users, agents and skills; Task totals and status lists are removed. The runtime-status page consisted only of those statistics and a duplicate model-configuration shortcut, so its navigation and content are removed as well. Backend responses and business data remain unchanged. ESLint, TypeScript, all 13 administrator tests and the production build passed again. An actual browser confirmed the three overview cards and absence of Task statistics/runtime navigation, with empty warning/error logs. Current screenshot: `.data/design/remove-admin-tasks-20261103/overview-without-tasks.png`.

## Detail hierarchy, prompt density and shared colors (2026-11-03)

The execution process again uses Trace's own nested indentation and connector lines; the old turn-level CSS override that flattened its children has been removed. Prompt inspection defaults to compact metadata, a short latest-request scope note and at most three collapsed categories: prompts, tools and supporting context. Tool declarations and injected instructions share their actual tool identity; empty content produces no empty disclosure. Full saved text remains available on demand, with the same administrator permission and snapshot API.

Shared theme tokens now supply blue selection/information, green success, amber waiting and red failure, plus five chart colors. Navigation, active tabs, account/agent status badges and tool completion reuse those roles. The waterfall owns category colors independently of the retired workspace wrapper; its legend lists only supplied record categories. Collaboration nodes use stable real-agent identity colors, and edges/arrows match their actual receiving agent. Status remains independent of category/identity, with text and icons retained. No Session identity, chronology, graph edge, execution loop or persisted record changed.

- `make check`, production web build and **213 frontend tests across 48 files** passed, exit 0. Tests cover compact default prompt density with 40 tools, complete disclosure content, empty/error states, administrator mounting, source-backed waterfall categories and independent statuses, stable agent colors and exact selection/arrow identities. The existing large-chunk build warning remains. Python behavior tests were not rerun for this frontend-only change.
- Actual browser after cold reload: turn/step/tool positions changed from `1062.8 / 1062.8 / 1086.8` to `1062.8 / 1086.8 / 1110.8` pixels. Prompt defaults to four buttons (refresh plus three categories); a real tool's original descriptions/instructions remain readable. Waterfall task markers are blue and tool markers teal; enlarging the panel and clicking the command bar returns to the exact tool in execution process. Collaboration shows the actual agent color separately from its green completion status. Administrator selection and existing enabled-account badges also use the shared palette.
- At 375×667, collaboration and process page width remain 375px, process body scroll width equals client width, and the 24px indentation is retained at both nested levels. Keyboard scrolling reaches the final reply while the detail header remains at y=0. The viewport override was reset. Current dark-theme browser warning/error logs were empty. The local conversation contains one actual graph node; multi-agent colors/edges and non-completed statuses were checked deterministically, without creating fictional browser data. Light-theme token contrast was checked statically, not through a new live theme toggle.

Screenshots and final gate output are retained under `.data/design/details-refinement-20261103/`. Existing business data and the running development service are retained. No new model request, commit, push or deployment was performed.

The final static badge-contrast check caught insufficient light-theme text contrast on tinted semantic badges. The light information/success/warning text tokens were deepened; their 12% tinted badges now measure at least 5.56:1 against the text, with dark-theme equivalents at least 6.78:1. Palette results are retained in `palette-contrast.json`; formatting and the production build were rerun after this token-only adjustment.

## Ordered model-input snapshot acceptance (2026-11-03)

Prompt inspection now follows the complete message array at the official DSH `llm/stream` boundary, replacing presentation categories that reordered separately captured fragments. The observer no longer reads assembly sections: a complete prompt can supersede them after the assembly hook. New snapshots contain `boundary: "dsh-llm-stream"` and `input.system/messages/tools`, synchronously serialized before forwarding the unchanged request. Message order, duplicate entries, roles, tool calls/results and content-block order are preserved; request-level system text and tool definitions remain independent parameters. Existing administrator and ownership checks are unchanged. At the user's explicit direction, the frontend accepts only this new format; it neither reconstructs nor migrates old snapshots.

The boundary is model-adapter input, not a provider's final HTTP body. The pinned adapter can combine leading system messages and project/filter content or tool definitions; it does not expose the lower provider payload hook. No private adapter import, provider patch, alternate request builder or agent loop was added.

- Final `make check && make test` exited 0: **147 Python tests**, **215 frontend tests in 48 files**, API drift and production build passed. The existing large-chunk warning remains. Four new official-Context/fake-LlmAdapter probes verify exact frozen input/stream preservation, interleaved roles and blocks, repeats, separate system/tools, main-Session/purpose filtering, latest overwrite and non-fatal write failure. The API regression verifies exact new JSON passthrough and administrator restriction. Frontend regressions cover input/block/tool order, empty and structured content, unsupported formats, refresh and permission mounting.
- Actual browser + configured model: the labeled “提示词顺序验收 2026-11-03” conversation ran two short, tool-free requests. Both returned `PROMPT_ORDER_OK`. Session `1c8c2eda-f743-484f-9255-aa19b374cc97` retained the first user input and assistant reply in the follow-up. The second Task `ec47147d-3ef5-40ad-a1c0-9ee7861f1068` saved exactly `system → user → assistant → user`; the page displayed the same four numbered messages, with the original first reply and follow-up in positions 3 and 4. Its eleven tool definitions remained a separate ordered list, with actual parameter schemas readable.
- At 375×667 the selected second request and prompt tab remained selected, the four message positions stayed unchanged and the page width remained 375px; body scroll width equaled client width. Long content and the bottom tool-definition control were reachable. Viewport overrides were reset. After a cold reload, browser warning/error logs were empty. An initial development hot reload waited on existing SSE connections; refreshing the browser released them and the service returned 200 before final acceptance.

Screenshots, redacted order evidence and gate output are retained under `.data/design/prompt-order-20261103/`. The labeled acceptance conversation remains available; no old business data was deleted or rewritten. The development service remains running. Final provider-wire serialization, real image delivery, delegation and recovery behavior were not newly accepted by these two tool-free model requests. No commit, push or deployment was performed.

## Default Harness identity disabled (2026-11-03)

The worker now mounts the official SystemPrompt service with `includeHarnessIdentity: false`. This prevents registration of its fixed “You are an AI agent powered by DeepSeek Harness.” opener. The platform does not edit the dependency, replace prompt strings or hide text in the inspector. The flag affects subsequent model-input assembly; existing snapshots are retained unchanged.

`make check` and eight existing prompt-observation, prompt-permission and real-worker scope-admission regressions passed. A labeled tool-free request in the existing acceptance conversation returned `IDENTITY_OK`; Task `a211e723-8b20-40b9-be2d-59c2318fa23b` saved six ordered messages whose current system input contains no default opener. The actual platform identity and tool guidance remain present, and all eleven tool definitions exactly match the preceding acceptance request. Browser inspection of that actual system message also confirmed the removal. Evidence is retained under `.data/design/harness-identity-20261103/`. This small runtime configuration change did not rerun the unchanged frontend suite or broad recovery/delegation checks. The development service remains running; no history cleanup, commit, push or deployment was performed.


## Native model input, raw fields and bound Skill wiring (2026-11-03)

The model-input inspector retains raw protocol fields and identifiers: `messages`, `role`, `source.kind`, `tools`, content-block types and tool names. Process/timing views also preserve `turn`, `step`, event types, tool names and argument keys; navigation, actions and status explanations remain Chinese. Historical messages retain their roles and order. Official `runtime-context` and `skill-catalog` messages can themselves have `role: user`; that role does not imply another human question. No history was merged, relabeled or reconstructed to satisfy a presumed one-user-message rule. The platform's agent instructions, memory and collaboration context remain application-owned system sections; this change does not claim they are upstream DSH defaults.

A real runtime defect was reproduced independently of the UI: the original planning composition had no filesystem, so official WorkingDirectory/ToolSkill dependencies were unsatisfied even with a bound Skill. The official-plugin differential probe exposed neither catalog nor `skill` tool without a filesystem; adding that dependency exposed the catalog, actual tool call and `<skill_content>` result. The engine now prepares a task-owned SSH filesystem before the first request when Skills are bound. Execution remains separately admitted: filesystem-only composition omits subprocess, Shell, ToolBash and ToolFs, and defaults to no execution capability. Unbound chat still creates no container. No host filesystem, second loop or hand-built Skill prompt was added.

A labeled Skill was uploaded through the real library, then the existing Agent Builder created a draft with that exact frozen Skill revision and `tools: []`. The configured model's draft trial completed with `DSH_SKILL_WIRING_OK`; its persisted Session contains exactly one `skill` call, one Turn and two Steps. Task `bd064eac-18ad-4f4c-a13e-51c039f7b29e` remains `sandbox: false`, and the saved tool schemas include neither `request_execution`, `bash` nor `read`. Its latest model-input order is `system/system-prompt → user/user → user/runtime-context → user/skill-catalog → assistant/model → tool/tool`; the catalog summary and loaded body are distinct real messages. The task container was absent after completion. The labeled Skill, draft and authoring/trial conversations remain available; no existing business data was deleted or published.

Actual browser checks covered raw role/source headers, catalog/body expansion, raw `skill` and `arguments.name` in process details, the timing entry and its process navigation, and cold-reload persistence. At 375×667, the page remains 375px wide and the content scroll width equals its 359px client width; long source identifiers wrap. Viewport overrides were reset and post-reload browser warning/error logs were empty. Evidence is under `.data/design/dsh-input-audit-20261103/`, including the red-capable official-plugin diagnostic in its `debug/` subdirectory; temporary debug logging was removed.

The observation boundary remains official `llm/stream` adapter input, not final provider HTTP serialization. Additional Skill resource-file access, real multi-agent recovery, real mobile devices and screen readers were not newly accepted by this trial. Development remains running; no commit, push or deployment was performed.

Validation: full Python suite **152 passed**; final filesystem-capability/Skill/input regressions **14 passed** after defaulting omitted execution capability to false. Final `make check`, API drift and production build passed; after updating all translated test locators to the raw identifiers, the full frontend suite passed **216 tests across 48 files**, exit 0. The existing large-chunk build warning remains. Check output and the initial red regression evidence are retained in the evidence directory.


## Complete saved model-input JSON view (2026-11-03)

Prompt inspection now defaults to JSON, with the former disclosures under a separate structured-reading tab. JSON is generated directly from the untouched API snapshot, with indentation only; all saved top-level fields, unknown extensions, message metadata, repeated entries and tool schemas are preserved. Copy uses the identical string and the existing clipboard hook. The page explicitly labels the latest DSH `llm/stream` boundary and captured `system/messages/tools` scope. This does not introduce provider-wire capture or imply the application's custom platform/agent instructions are DSH defaults. The observer and request assembly were unchanged by this UI update.

After cold reload, the actual Skill-trial Task's displayed JSON parsed equal to its saved `effective-prompt.json`; the copied 11,869-character string matched the displayed text byte for byte. Structured reading remained available. At 375×667 the page was 375px wide, the scroll region clientWidth and scrollWidth were both 359px, and keyboard scrolling reached its exact bottom (9728px). Viewport overrides were reset; post-reload browser warning/error logs were empty. Evidence, screenshots and equality results are retained under `.data/design/raw-model-json-20261103/`. No new model request or business-data write was necessary.

Final `make check`, API drift, production build and **218 frontend tests in 48 files** passed. Two new regressions cover complete JSON preservation/copy (including unknown fields, duplicates, whitespace, false/zero/null values), refresh and Task/copy-state isolation. The four official-Context/adapter observation regressions passed again, verifying capture before dispatch, unchanged frozen input and stream, auxiliary request filtering, latest overwrite and non-fatal write failure. These deterministic tests verify the DSH adapter boundary; they do not certify final HTTP serialization. The existing large-chunk warning remains. The unchanged full Python suite was not rerun for this frontend-only view change. Development remains running; no commit, push or deployment was performed.


## Structured view follows the original JSON hierarchy (2026-11-03)

The structured prompt view now renders the exact saved snapshot as a collapsible JSON tree, replacing the hand-built message projection that separated role/content/source fields and moved the independent system value into the messages disclosure. A small shared JsonTree wrapper mounts pinned `react-json-view-lite` 2.5.0 (React 18/19 peer, no runtime dependencies) and supplies the existing semantic palette, indentation and shadcn bulk-action buttons. It keeps object field order, array order, duplicates, unknown extensions, quoted keys, scalar types and JSON string escaping. JSON encoded inside strings stays a string. No model-input, runtime or API code changed.

Deterministic tests parse the fully expanded tree back into JSON and compare it with both frozen original objects and the raw snapshot, including insertion order, repeated messages/blocks, false/zero/null/empty values, opaque fields and literal JSON strings. They also cover per-node keyboard folding, repeated bulk actions after manual collapse, refreshed data, raw JSON copy and administrator query boundaries. The retired message-disclosure tests were replaced by the direct full-object contract. Final `make check`, API drift, production build and **217 frontend tests in 49 files** passed, exit 0. The existing large-chunk warning remains; the unchanged backend behavior suite was not rerun.

In the real browser, the fully expanded tree parsed equal to the saved Task snapshot: six messages and six tools, identical top-level and per-message field order. Independent input/messages/message/source folding and ArrowRight navigation exposed the actual system-prompt source. At 375×667 the page stayed 375px wide, content clientWidth/scrollWidth were both 359px, and full expansion reached scrollTop 15013.5px against a 15014px maximum. Viewport overrides were reset. Screenshots, equality proof and gate output are retained under `.data/design/json-tree-20261103/`. No new model request or business-data write was needed. Development remains running; no commit, push or deployment was performed.

Cold reload also confirmed the structured tree mounts and remains usable; captured browser warning/error logs were empty. The final browser view is left on the structured prompt tab.


## Single collapsible JSON prompt view (2026-11-03)

The prompt pane now opens directly to the saved snapshot's JSON tree. The JSON/structured sub-tabs and separate plain-text rendering are removed. Copy belongs to the shared tree toolbar with expand/collapse controls; it serializes the complete source object regardless of collapsed branches. The tree remains keyed by Task, preserving copy-state isolation. Snapshot capture, request assembly and permissions are unchanged.

Final make check, API drift, production build and all **217 frontend tests in 49 files** passed. Existing regressions now assert one tree and no duplicate view controls, full-object copy from collapsed state, refresh and Task/copy-state isolation. The browser after cold reload confirmed one tree, zero format switchers/plain JSON blocks, and exact equality between the expanded tree, the prior raw JSON and the 11,869-character clipboard content copied while collapsed. Post-reload browser warning/error logs were empty. At 375px, content clientWidth and scrollWidth both remained 359px; viewport overrides were reset. Evidence is under `.data/design/single-json-20261103/`. The existing large-chunk warning remains. No backend behavior changed or new model request ran; no commit, push or deployment was performed.


## Execution timeline display name: 甘特图 (2026-11-03)

All product-facing 瀑布图 wording is now 甘特图: the detail tab, shared chart legend label and mobile detail description, with current design/API guidance and existing test expectations aligned. This names the existing recorded task/tool timeline; internal component/tab identities and recorded durations/relationships remain intact. No old wording remains in application source.

make check, API drift, production build and the 23 existing chart/details/workbench tests passed. The browser after cold reload confirmed the selected 甘特图 tab and 甘特图图例, absence of the old label, and a real skill bar navigating to the exact selected execution record. The mobile sheet description also uses 甘特图. Viewport overrides were reset and warning/error logs were empty. Evidence is under `.data/design/gantt-label-20261103/`. The existing large-chunk warning remains; this label-only change did not rerun the backend suite or create model requests. Development stays running, with no commit, push or deployment.


## Gantt disclosure diagnosis and empty/read-state correction (2026-11-03)

The user's original tool-bearing sample did not reproduce a persistent stall in 20 ordinary toggles, and a newly labeled conversation with two read-only tool calls also passed 36 rapid pre-fix clicks. Browser warning/error logs were empty and inspected history requests returned HTTP 200. A recorded Vite Fast Refresh invalidation was tested with a strictly no-op source comment; expansion and both tool rows survived, so it was ruled out as the demonstrated cause and the probe comment was removed.

A second labeled request in that same new conversation invoked no tools and reproduced a concrete flash-to-empty failure: the first expand displayed a loading placeholder, then successful nonempty history removed every child while aria-expanded stayed true. The model checked whether any execution span existed, although the chart only rendered tools/retries. Separate regression probes also proved that native English llm/retry events were discarded by Chinese-name matching, and that a terminal unavailable-log response's settled cache prevented explicit retry from issuing another read. Three tests failed before correction; a stale cancelled-response test already passed and was retained as a lifecycle guard.

The model now filters by actual tool kind/native retry event type and tests the resulting visible set for emptiness. UI-only notices render as inline feedback with explicit retry controls where appropriate; they no longer become fake timed rows or contribute unknown times, record-category legends or incomplete execution statuses. Manual reread bypasses settled read caches while retaining loaded events/cursors. Request cancellation and stale-response guards remain intact; no execution retry, provider, Session or backend ownership behavior changed.

Final make check, API drift, production build and **222 frontend tests in 50 files** passed. Actual browser follow-up covered 24 rapid tool-bearing clicks, 12 message-only toggles and exact tool-to-process navigation. A cold reload plus one click showed the explicit empty feedback, with a task-only legend and no warning/error logs. The real task evidence shows one completed Task with exactly collaboration_status/discover_agents and a second completed Task with no tool calls; both used the same native Session and neither admitted a sandbox. The two labeled requests and existing data remain available. Native retry events, unavailable-log recovery and ignored stale responses were verified deterministically, not by inducing a real provider failure.

Evidence, logs, original red regressions, before/after screenshots and the no-op HMR control are in `.data/design/gantt-disclosure-20261103/`. This confirms the reproduced message-only flash-to-empty path and two adjacent read/filter defects; the original tool-bearing intermittent stall was not independently reproduced. The existing large-chunk warning remains, the unchanged backend behavior suite was not rerun, and development stays running. No commit, push or deployment was performed.
