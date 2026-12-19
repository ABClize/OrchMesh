import asyncio
import fcntl
import time
import uuid
from collections.abc import AsyncIterable
from contextlib import asynccontextmanager
from copy import deepcopy
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.sse import EventSourceResponse, ServerSentEvent
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from .accounts import UserRead
from .auth import Auth, bearer
from .bootstrap import bootstrap
from .config import Settings
from .logging import application_logging, failure, logger
from .platform.capabilities import ExplicitSkill
from .projects import ProjectRead
from .storage import Conversation, Database, User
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
    archived: bool
    read_only: bool = False
    history_notice: str | None = None
    created_at: str


class ConversationCreate(BaseModel):
    agent_id: str | None = None
    creator: bool = False
    project_id: uuid.UUID | None = None


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=120, pattern=r"\S")
    pinned: bool | None = None
    archived: bool | None = None


class ConversationFork(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_task_id: str | None = Field(default=None, max_length=64)


class ReasoningPreference(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reasoning: str | None = Field(default=None, max_length=32)
    model_id: str | None = Field(default=None, min_length=1, max_length=128)


class StopTask(BaseModel):
    task_id: str = Field(min_length=1, max_length=64)


class QuestionAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pause_id: str = Field(min_length=1, max_length=64)
    call_id: str = Field(min_length=1, max_length=256)
    answer: dict


class Prompt(BaseModel):
    request_id: str = Field(default_factory=lambda: str(uuid.uuid4()), max_length=128)
    text: str = Field(min_length=1, max_length=32000)
    quote: str | None = Field(default=None, min_length=1, max_length=32000)
    skills: list[ExplicitSkill] = Field(default_factory=list, max_length=30)


class RunRead(BaseModel):
    id: uuid.UUID


class PendingTaskQuestions(BaseModel):
    task_id: str
    parent_id: str | None
    name: str
    questions: list[dict]


class Snapshot(BaseModel):
    messages: list[dict]
    status: str
    run_id: str | None
    cursor: int
    pending_questions: list[PendingTaskQuestions] = Field(default_factory=list)
    read_only: bool = False
    history_notice: str | None = None
    activity: dict | None = None
    error: str | None = None


def create_app(settings: Settings | None = None) -> FastAPI:
    from .model_settings import router as model_settings_router
    from .platform.catalog import router as catalog_router
    from .platform.tasks import Tasks
    from .prompt_settings import router as prompt_settings_router
    from .storage import ACTIVE, Project, Task

    settings = settings or Settings()
    settings.secret()
    db = Database(settings)
    manager = Tasks(db, settings)
    auth = Auth(db, settings)

    @asynccontextmanager
    async def lifespan(app):
        with (settings.data_dir / "runtime.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with application_logging(settings):
                try:
                    from .platform.builtin_skills import ensure_builtins

                    async with db.sessions.begin() as session:
                        await ensure_builtins(session)
                    await bootstrap(db, settings)
                    await manager.start()
                    yield
                finally:
                    await manager.close()
                    await db.engine.dispose()

    app = FastAPI(title="OrchMesh", lifespan=lifespan, openapi_url="/api/openapi.json")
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

    app.include_router(skills_router(settings, auth, db))
    from .platform.skill_authoring import router as authoring_router

    app.include_router(authoring_router(settings, auth, db))
    from .platform.skill_installations import router as installations_router

    app.include_router(installations_router(auth, db))
    from .platform.capabilities import router as capabilities_router
    from .platform.mcp import router as mcp_router

    app.include_router(mcp_router(settings, auth, db))
    app.include_router(capabilities_router(auth, db))
    app.include_router(auth.router)
    app.include_router(workspace_router(settings, auth, db))
    app.include_router(catalog_router(auth, db))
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
            "archived": conversation.archived,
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
        async with db.sessions() as session:
            rows = (
                await session.scalars(
                    select(Conversation)
                    .where(Conversation.user_id == user.id)
                    .order_by(Conversation.created_at.desc())
                )
            ).all()
        return [read(row) for row in rows]

    @app.post("/api/conversations", response_model=ConversationRead, status_code=201)
    async def create_conversation(
        user: Annotated[User, Depends(auth.current_user)],
        body: ConversationCreate | None = None,
    ):
        value = Conversation(
            id=str(uuid.uuid4()),
            user_id=user.id,
            agent_id=body.agent_id if body else None,
            creator=body.creator if body else False,
        )
        async with db.sessions.begin() as session:
            session.add(value)
        return read(value)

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
                .where(Task.conversation_id == conversation_id, Task.status.in_(ACTIVE))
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
                .where(Task.conversation_id == conversation_id, Task.status.in_(ACTIVE))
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
            if source is None:
                raise HTTPException(404, "Conversation not found")
            if await session.scalar(
                select(Task.id)
                .where(
                    Task.conversation_id == source.id,
                    Task.owner_id == source.user_id,
                    Task.outcome.is_(None),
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
                creator=source.creator,
                skill_trial=source.skill_trial,
            )
            session.add(value)
        return read(value)

    @app.get("/api/model")
    async def model(user: Annotated[User, Depends(auth.current_user)]) -> dict:
        profiles = settings.model_profiles()
        default = settings.resolve_model().key if profiles else None
        return {
            "default_model": default,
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
                        Task.conversation_id == conversation_id, Task.status.in_(ACTIVE)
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

    async def snapshot_for(
        conversation, *, run_id: str | None = None, replace_from: int = 0
    ):
        from .platform.transcript import display
        from .platform.views import open_actions, questions

        messages = [] if run_id else deepcopy(conversation.legacy_messages)
        for message in messages:
            message.pop("task_id", None)
        async with db.sessions() as session:
            query = (
                select(Task)
                .where(
                    Task.conversation_id == conversation.id,
                    Task.owner_id == conversation.user_id,
                )
                .order_by(Task.created_at, Task.id)
            )
            if run_id:
                query = query.where(Task.root_id == run_id)
            tasks = list(await session.scalars(query.where(Task.parent_id.is_(None))))
            last = tasks[-1] if tasks else None
            pending = []
            if last and last.status in ACTIVE:
                tree = list(
                    await session.scalars(
                        query.where(Task.root_id == last.id, Task.pause_id.is_not(None))
                    )
                )
                actions = await open_actions(session, tree)
                pending = [
                    {
                        "task_id": t.id,
                        "parent_id": t.parent_id,
                        "name": t.inputs.execution_spec["agent_name"],
                        "questions": items,
                    }
                    for t in tree
                    if (items := questions(actions[t.id]))
                ]
            for task in tasks:
                projected = await display(session, task, manager.live)
                messages.extend(
                    {**message, "task_id": task.id} for message in projected
                )
        return {
            "messages": messages,
            "cursor": replace_from + len(messages),
            "status": ("running" if last.status in ACTIVE else last.status)
            if last
            else "idle",
            "run_id": last.id if last else None,
            "pending_questions": pending,
            "read_only": conversation.legacy,
            "history_notice": conversation.history_notice,
            "error": last.error if last else None,
        }

    @app.get("/api/conversations/{conversation_id}", response_model=Snapshot)
    async def snapshot(
        conversation_id: str, user: Annotated[User, Depends(auth.current_user)]
    ):
        return await snapshot_for(await owned(conversation_id, user))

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
            quote=body.quote,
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
        body: QuestionAnswer,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        from .platform.pauses import answer_action

        await answer_action(
            manager, user.id, task_id, body.pause_id, body.call_id, body.answer
        )
        return {"status": "accepted"}

    async def event_owner(
        conversation_id: str, user: Annotated[User, Depends(auth.current_user)]
    ):
        await owned(conversation_id, user)

    @app.get(
        "/api/conversations/{conversation_id}/events",
        response_class=EventSourceResponse,
        dependencies=[Depends(event_owner)],
    )
    async def events(
        conversation_id: str,
        request: Request,
        token: Annotated[str, Depends(bearer)],
        user: Annotated[User, Depends(auth.current_user)],
    ) -> AsyncIterable[ServerSentEvent]:
        conversation = await owned(conversation_id, user)
        state = await snapshot_for(conversation)
        yield ServerSentEvent(event="update", data={"type": "snapshot", **state})
        run_id = state["run_id"]
        if not run_id or state["status"] != "running":
            return
        # A run can only change its own suffix. A reconnect always starts with
        # a full snapshot. Never send an unanchored delta or retain a DB session.
        start = next(
            i for i, m in enumerate(state["messages"]) if m.get("task_id") == run_id
        )
        state["messages"] = state["messages"][start:]
        while not await request.is_disconnected():
            await asyncio.sleep(0.3 if not state["pending_questions"] else 1)
            if not await auth.valid_token(token):
                yield ServerSentEvent(event="unauthorized", data={})
                return
            current = await snapshot_for(
                conversation, run_id=run_id, replace_from=start
            )
            if current["run_id"] != run_id:
                return
            if current != state:
                yield ServerSentEvent(
                    event="update",
                    data={"type": "task", "replace_from": start, **current},
                )
                state = current
            if current["status"] != "running":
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
