import asyncio
import time
import uuid
from collections.abc import AsyncIterable
from contextlib import asynccontextmanager
from datetime import datetime
from importlib.metadata import version
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import defer

from .accounts import UserRead
from .auth import Auth, bearer
from .config import Settings
from .logging import failure, logger
from .platform.activity import ActivityItem, activity, read_report
from .platform.capabilities import MAX_EXPLICIT_SKILLS, ExplicitSkill
from .platform.chat import Snapshot, TaskStatus, search_conversations_for, snapshot_for
from .platform.interactions import ActionAnswer
from .platform.publication import Revision, active_agent, check_revision, live_version
from .projects import ProjectRead
from .storage import Conversation, Database, User, utc
from .workspace import router as workspace_router


class APIError(BaseModel):
    detail: str


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    reasoning: str
    model_id: str | None = None
    project_id: uuid.UUID | None
    directory_id: uuid.UUID | None
    pinned: bool
    is_branch: bool = False
    archived: bool
    agent_id: str | None
    agent_version: str | None
    trial_revision: int | None
    trial_card_id: uuid.UUID | None = None
    trial_name: str | None = None
    trial_status: TaskStatus | None = None
    read_only: bool = False
    history_notice: str | None = None
    created_at: str


class VersionConsent(BaseModel, extra="forbid"):
    expected_published_version: str = Field(min_length=1, max_length=64)


class ConversationCreate(BaseModel, extra="forbid"):
    memory_enabled: bool | None = Field(default=None, strict=True)
    agent_id: str | None = Field(default=None, min_length=1, max_length=64)
    trial_revision: Revision | None = None
    expected_published_version: str | None = Field(
        default=None, min_length=1, max_length=64
    )
    project_id: uuid.UUID | None = None


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=120, pattern=r"\S")
    pinned: bool | None = None
    archived: bool | None = None


class ConversationSearch(BaseModel, extra="forbid"):
    query: str = Field(min_length=1, max_length=256, pattern=r"\S")
    archived: bool = False
    include_snippets: bool = False


class ConversationFork(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_task_id: str | None = Field(default=None, max_length=64)


class ReasoningPreference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reasoning: str | None = Field(default=None, max_length=32)
    model_id: str | None = Field(default=None, min_length=1, max_length=128)


class StopTask(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)


class Prompt(BaseModel, extra="forbid"):
    expected_published_version: str | None = Field(
        default=None, min_length=1, max_length=64
    )
    request_id: str = Field(default_factory=lambda: str(uuid.uuid4()), max_length=128)
    text: str = Field(min_length=1, max_length=32000)
    quote: str | None = Field(default=None, min_length=1, max_length=32000)
    delegable_file_ids: list[
        Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]
    ] = Field(default_factory=list, max_length=100)
    skills: list[ExplicitSkill] = Field(
        default_factory=list, max_length=MAX_EXPLICIT_SKILLS
    )


class RunRead(BaseModel):
    id: uuid.UUID


def create_app(settings: Settings | None = None) -> FastAPI:
    from .model_settings import router as model_settings_router
    from .platform.catalog import router as catalog_router
    from .platform.tasks import Tasks
    from .prompt_settings import router as prompt_settings_router
    from .storage import ACTIVE, Project, Task, TaskInput

    settings = settings or Settings()
    settings.secret()
    db = Database(settings)
    manager = Tasks(db, settings)
    auth = Auth(db, settings)

    @asynccontextmanager
    async def lifespan(app):
        from .platform.worker import worker

        async with worker(manager):
            yield

    app = FastAPI(
        title="OrchMesh",
        version=version("orchmesh-server"),
        lifespan=lifespan,
        openapi_url="/api/openapi.json",
    )
    from fastapi.exceptions import RequestValidationError
    from fastapi.responses import JSONResponse

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, error):
        return JSONResponse(
            status_code=422,
            content={
                "detail": [
                    {key: item[key] for key in ("loc", "msg", "type")}
                    for item in error.errors()
                ]
            },
        )

    app.state.db, app.state.manager, app.state.auth = db, manager, auth
    app.include_router(model_settings_router(settings, auth, db))
    app.include_router(prompt_settings_router(settings, auth))
    from .platform.skills import router as skills_router

    app.include_router(skills_router(auth, manager))
    from .platform.skill_authoring import router as authoring_router

    app.include_router(authoring_router(settings, auth, db))
    from .platform.skill_installations import router as installations_router

    app.include_router(installations_router(auth, db))
    from .platform.capabilities import router as capabilities_router
    from .platform.mcp import router as mcp_router

    app.include_router(mcp_router(auth, manager))
    app.include_router(capabilities_router(auth, db))
    app.include_router(auth.router)
    app.include_router(workspace_router(settings, auth, db))
    app.include_router(catalog_router(auth, manager))
    from .platform.workflow_catalog import router as workflow_router

    app.include_router(workflow_router(auth, manager))
    from .platform.workflow_studio import router as workflow_studio_router

    app.include_router(workflow_studio_router(auth, manager))
    from .platform.inputs import router as inputs_router

    app.include_router(inputs_router(auth, db, settings))
    from .platform.observation import router as observation_router

    app.include_router(observation_router(auth, manager))
    from .admin import router as admin_router

    app.include_router(admin_router(auth, db, manager))

    @app.middleware("http")
    async def request_log(request: Request, call_next):
        started = time.monotonic()
        request_id = uuid.uuid4().hex
        try:
            response = await call_next(request)
        except Exception as exc:
            # Before response headers are sent, return one complete error.
            # Re-raising here would log raw exceptions in Uvicorn and close
            # the socket after Starlette already sent its 500 response.
            failure("http.failure", exc, request_id=request_id)
            response = JSONResponse(
                status_code=500,
                content={"detail": "请求处理失败，请先核对操作结果，避免重复提交。"},
            )
        # Route templates exclude query strings, credentials and user-supplied paths.
        route = getattr(request.scope.get("route"), "path", "unmatched")
        logger.info(
            "http.response request_id=%s method=%s route=%s status=%s headers_ms=%.1f",
            request_id,
            request.method,
            route,
            response.status_code,
            (time.monotonic() - started) * 1000,
        )
        response.headers["X-Request-ID"] = request_id
        return response

    def read(conversation):
        return {
            "id": conversation.id,
            "title": conversation.title,
            "reasoning": conversation.reasoning,
            "model_id": conversation.model_id,
            "project_id": conversation.directory_id,
            "directory_id": conversation.directory_id,
            "pinned": conversation.pinned,
            "is_branch": conversation.session_fork is not None,
            "archived": conversation.archived,
            "agent_id": conversation.agent_id,
            "agent_version": conversation.agent_version,
            "trial_revision": conversation.trial_revision,
            "trial_card_id": conversation.trial_card_id,
            "read_only": conversation.legacy,
            "history_notice": conversation.history_notice,
            "created_at": conversation.created_at,
        }

    async def owned(identifier, user):
        async with db.sessions() as session:
            value = await session.get(Conversation, identifier)
            if not value or value.user_id != user.id:
                raise HTTPException(404, "Conversation not found")
            return value

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/ready", responses={503: {"model": APIError}})
    async def ready() -> dict[str, str]:
        try:
            async with asyncio.timeout(2), db.engine.connect() as connection:
                await connection.execute(select(1))
        except Exception:
            # Driver failures can include credentials or hostnames.
            raise HTTPException(503, "数据库暂不可用") from None
        return {"status": "ok"}

    @app.get("/api/me", response_model=UserRead)
    async def me(user: Annotated[User, Depends(auth.current_user)]):
        return user

    @app.get("/api/projects", response_model=list[ProjectRead])
    async def projects(user: Annotated[User, Depends(auth.current_user)]) -> list[dict]:
        async with db.sessions() as session:
            rows = (
                await session.scalars(select(Project).where(Project.user_id == user.id))
            ).all()
        return [
            {"id": str(row.id), "name": row.name, "created_at": row.created_at}
            for row in rows
        ]

    @app.get("/api/conversations", response_model=list[ConversationRead])
    async def conversations(user: Annotated[User, Depends(auth.current_user)]):
        # Rank owned roots before joining frozen inputs. An agent may have
        # been renamed since the trial, and its current draft may be archived.
        latest = (
            select(
                Task.conversation_id,
                Task.id,
                Task.version_id,
                Task.status.label("status"),
                Task.created_at.label("requested"),
                func.row_number()
                .over(
                    partition_by=Task.conversation_id,
                    order_by=(Task.created_at.desc(), Task.id.desc()),
                )
                .label("position"),
            )
            .where(Task.owner_id == user.id, Task.foreground)
            .subquery()
        )
        spec = TaskInput.execution_spec
        async with db.sessions() as session:
            rows = await session.execute(
                select(
                    Conversation,
                    latest.c.requested,
                    spec["agent_name"].as_string(),
                    latest.c.status,
                )
                .options(defer(Conversation.legacy_messages))
                .outerjoin(
                    latest,
                    (latest.c.conversation_id == Conversation.id)
                    & (latest.c.position == 1),
                )
                .outerjoin(
                    TaskInput,
                    (TaskInput.task_id == latest.c.id)
                    & Conversation.trial_revision.is_not(None)
                    & (latest.c.version_id == Conversation.agent_version)
                    & (spec["agent_id"].as_string() == Conversation.agent_id)
                    & spec["trial"].as_boolean().is_(True),
                )
                .where(
                    Conversation.user_id == user.id,
                    Conversation.workflow_draft_id.is_(None),
                )
            )

        # Empty conversations and newly forked histories have no request yet.
        def recency(row):
            chat, requested, _, _ = row
            try:
                stamp = utc(requested or datetime.fromisoformat(chat.created_at))
            except ValueError:
                stamp = utc(datetime.min)
            return stamp, chat.id

        return [
            {**read(chat), "trial_name": name, "trial_status": status if name else None}
            for chat, _, name, status in sorted(rows, key=recency, reverse=True)
        ]

    @app.post("/api/conversations/search")
    async def search_conversations(
        body: ConversationSearch,
        user: Annotated[User, Depends(auth.current_user)],
        request: Request,
    ) -> list[str] | dict[str, str | None]:
        matches = await search_conversations_for(
            manager,
            user.id,
            body.query,
            body.archived,
            request.is_disconnected,
            include_snippets=body.include_snippets,
        )
        return matches if body.include_snippets else sorted(matches)

    @app.post("/api/conversations", response_model=ConversationRead, status_code=201)
    async def create_conversation(
        user: Annotated[User, Depends(auth.current_user)],
        body: ConversationCreate | None = None,
    ):
        value = Conversation(
            id=str(uuid.uuid4()),
            user_id=user.id,
            agent_id=body.agent_id if body else None,
            trial_revision=body.trial_revision if body else None,
            memory_enabled=not body or body.memory_enabled is not False,
        )
        async with db.sessions.begin() as session:
            expected = body.expected_published_version if body else None
            if value.trial_revision is not None:
                if not value.agent_id or expected is not None:
                    raise HTTPException(
                        422, "试运行需要指定草稿，请勿同时指定线上版本。"
                    )
                agent = await active_agent(session, value.agent_id, trial_owner=user.id)
                check_revision(agent, value.trial_revision)
            elif value.agent_id:
                agent = await active_agent(session, value.agent_id)
                version = await live_version(
                    session, agent, expected or agent.published_version
                )
                value.agent_version = version.id
            elif expected:
                raise HTTPException(422, "请指定智能体。")
            session.add(value)
        return read(value)

    @app.post(
        "/api/conversations/{conversation_id}/upgrade", response_model=ConversationRead
    )
    async def upgrade_conversation(
        conversation_id: str,
        body: VersionConsent,
        user: Annotated[User, Depends(auth.current_user)],
    ):
        from .platform.admission import owned_conversation

        async with db.sessions.begin() as session:
            chat = await owned_conversation(session, user.id, conversation_id)
            if not chat.agent_id or chat.trial_revision is not None:
                raise HTTPException(409, "只有线上智能体对话可以升级。")
            agent = await active_agent(session, chat.agent_id)
            version = await live_version(
                session, agent, body.expected_published_version
            )
            chat.agent_version = version.id
        return read(chat)

    @app.patch("/api/conversations/{conversation_id}", response_model=ConversationRead)
    async def update(
        conversation_id: str,
        body: ConversationUpdate,
        user: Annotated[User, Depends(auth.current_user)],
    ):
        async with db.sessions.begin() as session:
            value = await session.scalar(
                select(Conversation)
                .where(
                    Conversation.id == conversation_id, Conversation.user_id == user.id
                )
                .with_for_update()
            )
            if value is None:
                raise HTTPException(404, "Conversation not found")
            if body.archived and await session.scalar(
                select(Task.id)
                .where(Task.conversation_id == conversation_id, Task.unfinished())
                .limit(1)
            ):
                raise HTTPException(409, "Stop active tasks before archiving")
            for key, item in body.model_dump(exclude_none=True).items():
                setattr(value, key, item.strip() if isinstance(item, str) else item)
        return read(value)

    @app.delete("/api/conversations/{conversation_id}")
    async def delete_conversation(
        conversation_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict[str, str]:
        async with db.sessions.begin() as session:
            value = await session.scalar(
                select(Conversation)
                .where(
                    Conversation.id == conversation_id, Conversation.user_id == user.id
                )
                .with_for_update()
            )
            if value is None:
                raise HTTPException(404, "Conversation not found")
            if not value.archived:
                raise HTTPException(409, "Archive conversation before deleting")
            if await session.scalar(
                select(Task.id)
                .where(Task.conversation_id == conversation_id, Task.unfinished())
                .limit(1)
            ):
                raise HTTPException(409, "Stop active tasks before deleting")
            # Execution audit and delivered files have independent ownership.
            await session.delete(value)
        return {"status": "deleted"}

    @app.post(
        "/api/conversations/{conversation_id}/fork",
        response_model=ConversationRead,
        status_code=201,
    )
    async def fork(
        conversation_id: str,
        user: Annotated[User, Depends(auth.current_user)],
        body: ConversationFork | None = None,
    ):
        from .platform.session_forks import freeze_fork

        async with db.sessions.begin() as session:
            source = await session.scalar(
                select(Conversation)
                .where(
                    Conversation.id == conversation_id, Conversation.user_id == user.id
                )
                .with_for_update()
            )
            if source is None or source.workflow_draft_id:
                raise HTTPException(404, "Conversation not found")
            if await session.scalar(
                select(Task.id)
                .where(
                    Task.conversation_id == source.id,
                    Task.owner_id == source.user_id,
                    Task.unfinished(),
                )
                .limit(1)
            ):
                raise HTTPException(409, "Stop active tasks before creating a branch")
            binding, messages, notice = await freeze_fork(
                settings, session, source, body.source_task_id if body else None
            )
            value = Conversation(
                id=str(uuid.uuid4()),
                session_id=str(uuid.uuid4()),
                session_fork=binding,
                history_notice=notice,
                user_id=user.id,
                title=source.title + " · 继续",
                directory_id=source.directory_id,
                reasoning=source.reasoning,
                model_id=source.model_id,
                legacy_messages=messages,
                agent_id=source.agent_id,
                agent_version=source.agent_version,
                trial_revision=source.trial_revision,
                memory_enabled=source.memory_enabled,
                skill_trial=source.skill_trial,
            )
            session.add(value)
        return read(value)

    @app.get("/api/model")
    async def model(user: Annotated[User, Depends(auth.current_user)]) -> dict:
        profiles, default, _ = settings.model_catalog()
        return {
            "default_model": default if profiles else None,
            "models": [
                {
                    "id": p.key,
                    "name": p.name,
                    "efforts": [{"id": key, "label": key} for key in p.effort_ids],
                }
                for p in profiles
            ],
        }

    @app.put(
        "/api/conversations/{conversation_id}/reasoning",
        response_model=ConversationRead,
    )
    async def reasoning(
        conversation_id: str,
        body: ReasoningPreference,
        user: Annotated[User, Depends(auth.current_user)],
    ):
        await owned(conversation_id, user)
        async with db.sessions.begin() as session:
            value = await session.scalar(
                select(Conversation)
                .where(
                    Conversation.id == conversation_id, Conversation.user_id == user.id
                )
                .with_for_update()
            )
            if value is None:
                raise HTTPException(404, "Conversation not found")
            if (
                value.archived
                or value.legacy
                or await session.scalar(
                    select(Task.id)
                    .where(
                        Task.conversation_id == conversation_id,
                        Task.foreground,
                        Task.status.in_(ACTIVE),
                    )
                    .limit(1)
                )
            ):
                raise HTTPException(409, "Conversation settings are read-only")
            try:
                selected = settings.resolve_model(body.model_id or value.model_id)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            effort = body.reasoning if body.reasoning is not None else value.reasoning
            if effort != "default" and effort not in selected.effort_ids:
                if body.reasoning is not None:
                    raise HTTPException(
                        422, "Unsupported reasoning level for selected model"
                    )
                effort = "default"
            value.model_id = selected.key
            value.reasoning = effort
        return read(value)

    @app.get("/api/conversations/{conversation_id}", response_model=Snapshot)
    async def snapshot(
        conversation_id: str, user: Annotated[User, Depends(auth.current_user)]
    ):
        return await snapshot_for(manager, await owned(conversation_id, user))

    @app.post("/api/conversations/{conversation_id}/runs", status_code=202)
    async def send(
        conversation_id: str,
        body: Prompt,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> RunRead:
        conversation = await owned(conversation_id, user)
        if conversation.legacy or conversation.archived:
            raise HTTPException(
                409, "Continue this historical conversation in a new task"
            )
        if not body.text.strip():
            raise HTTPException(422, "Message must not be blank")
        identifier = await manager.admit(
            user.id,
            conversation_id,
            body.text,
            body.request_id,
            skills=[item.model_dump() for item in body.skills],
            delegable_file_ids=body.delegable_file_ids,
            quote=body.quote,
            expected_published_version=body.expected_published_version,
        )
        return RunRead(id=uuid.UUID(identifier))

    @app.post("/api/conversations/{conversation_id}/stop")
    async def stop(
        conversation_id: str,
        body: StopTask,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict[str, str]:
        from .platform.lifecycle import stop as request_stop

        await owned(conversation_id, user)
        return {
            "status": await request_stop(
                manager, user.id, conversation_id, body.task_id
            )
        }

    @app.get("/api/activity")
    async def user_activity(
        user: Annotated[User, Depends(auth.current_user)],
    ) -> list[ActivityItem]:
        return await activity(db, user.id)

    @app.post("/api/tasks/{task_id}/report-read")
    async def mark_report_read(
        task_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        await read_report(db, user.id, task_id)
        return {"status": "read"}

    @app.get("/api/conversations/{conversation_id}/tasks")
    async def tasks(
        conversation_id: str, user: Annotated[User, Depends(auth.current_user)]
    ) -> list[dict]:
        await owned(conversation_id, user)
        from .platform.views import task_listing

        return await task_listing(db, conversation_id, user.id)

    @app.post("/api/tasks/{task_id}/answers")
    async def answer(
        task_id: str,
        body: ActionAnswer,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        from .platform.pauses import answer_action

        await answer_action(
            manager, user.id, task_id, body.pause_id, body.call_id, body.answer
        )
        return {"status": "accepted"}

    async def event_owner(
        conversation_id: str, user: Annotated[User, Depends(auth.stream_user)]
    ) -> Conversation:
        return await owned(conversation_id, user)

    @app.get(
        "/api/conversations/{conversation_id}/events",
        response_class=EventSourceResponse,
    )
    async def events(
        request: Request,
        token: Annotated[str, Depends(bearer)],
        conversation: Annotated[Conversation, Depends(event_owner)],
    ) -> AsyncIterable[ServerSentEvent]:
        state = await snapshot_for(manager, conversation)
        yield ServerSentEvent(
            event="update", data={"type": "snapshot", **state.model_dump()}
        )
        task_id = state.task_id
        if not task_id or state.status not in ACTIVE:
            return
        # The immutable prefix never travels again on this connection.
        state.messages = [m for m in state.messages if m.task_id == task_id]
        # A preview is replaced, never mutated, by the Pydantic AI stream.
        # Refresh durable state even when the model is quiet or on another worker.
        preview = manager.live.get(task_id)
        checked = time.monotonic()
        while not await request.is_disconnected():
            await asyncio.sleep(1 if state.pending_actions else 0.25)
            latest = manager.live.get(task_id)
            if latest is preview and time.monotonic() - checked < 1:
                continue
            preview, checked = latest, time.monotonic()
            if not await auth.valid_token(token):
                yield ServerSentEvent(event="unauthorized", data={})
                return
            current = await snapshot_for(manager, conversation, task_id)
            if current.task_id != task_id:
                return
            # Only the full history knows which uploads first appeared here.
            # Keep the fresh task outcome even when no reply was produced.
            if (
                current.messages
                and state.messages
                and current.messages[0].role == "user"
                and state.messages[0].role == "user"
                and current.messages[0].id == state.messages[0].id
            ):
                current.messages[0].uploads = state.messages[0].uploads
            if current != state:
                yield ServerSentEvent(
                    event="update", data={"type": "task", **current.model_dump()}
                )
                state = current
            if current.status not in ACTIVE:
                return

    @app.api_route(
        "/api/{path:path}",
        methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
        include_in_schema=False,
    )
    async def unknown(path: str):
        raise HTTPException(404, "Not found")

    if settings.web_dir.is_dir():
        app.frontend("/", directory=str(settings.web_dir))
    return app


app = create_app()
