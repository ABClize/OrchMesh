# Repository Guidelines

## Scope & Architecture

OrchMesh creates, publishes, and runs reusable agents. Read `docs/architecture/agent-platform-v2.md` and `docs/development/task-runtime-v2.md` before changing execution ownership. The acceptance report distinguishes implemented behavior from remaining release gates.

FastAPI owns authentication, versions, task ownership, delegation, answers, and file grants. DBOS owns durable scheduling, waiting and replay. Pydantic AI owns the agent loop and tool execution. Harness provides the PostgreSQL conversation store and Docker workspace adapter. Never introduce a second agent loop or recovery queue.

## Project Structure

- `apps/server/src/orchmesh/platform/` contains the catalog, task transactions, durable execution, projections, sandbox lifecycle and artifacts.
- `apps/server/migrations/platform_versions/` owns the PostgreSQL business schema. Use `apps/server/tests/` for deterministic tests and `scripts/acceptance/` for service-level acceptance.
- `tools/skill-import/` contains the administrator-only importer. `tools/legacy-import/` is only for offline historical imports.
- `apps/web/src/`: React UI, assistant-ui chat runtime, and generated API types.
- `deploy/sandbox.Dockerfile` builds the gVisor task image. `compose.yaml` starts local PostgreSQL. See `deploy/README.md` for the isolated runner deployment.
- `.agents/skills/`: upstream project skills managed through `npx skills`.

## Build & Development

Run `make setup` to install locked dependencies and prepare PostgreSQL and the sandbox image. Configure `.env`, then use `make dev` for hot reload or `make run` for a built single-service application. Ctrl+C stops the application; PostgreSQL remains running. `docker compose stop db` stops it without deleting data.

Run `./scripts/check.sh` for static checks and API drift, then `./scripts/test.sh` for builds and deterministic tests. After API changes run `./scripts/generate-api.sh`. Use `./scripts/acceptance/recovery.sh` for disposable PostgreSQL and DBOS recovery or `./scripts/acceptance/sandbox.sh` for gVisor and restore. For other scenarios see `scripts/acceptance/README.md`. Live model checks incur provider charges.

## Coding & Testing

Use typed Python with four spaces and snake_case; use two-space TypeScript and PascalCase components. Follow Ruff, Pyright, ESLint, and Prettier. Prefer existing Affect UI components, shadcn for gaps, and assistant-ui for chat state.

Name tests `test_*.py` or `*.test.ts(x)`. Test ownership, immutable versions, duplicate admission, cancellation, recovery, and file access. Report deterministic tests separately from real administrator/model and Codex browser acceptance. Label acceptance conversations; preserve existing data.

## Data & Contributions

Never commit `.env`, credentials, logs, databases, or `.data/`. Existing history is read-only; continuing forks its history and file binding. Each Task can own at most one active gVisor sandbox. Only the sandbox runner controls Docker during task execution. Keep the Docker socket out of the application container. Never fall back to ordinary containers or the host shell. Database foreign keys are intentionally omitted. Enforce ownership explicitly.

Use Conventional Commits. PRs describe behavior, validation, limitations, and relevant design decisions; include screenshots for UI changes. Do not push without authorization.
