"""Exercise typed tool registration against OrchMesh and DBOS on disposable SQLite."""

import asyncio
import json
from dataclasses import dataclass, replace
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Any, Literal
from uuid import UUID

from dbos import DBOS, SetWorkflowID
from fastapi import HTTPException
from jsonschema import Draft202012Validator
from orchmesh.config import Settings
from orchmesh.platform import agent as platform
from orchmesh.platform import (
    history,
    lifecycle,
    pauses,
    runtime,
    skill_tools,
    transcript,
)
from orchmesh.platform.coordination import Claim, authorized
from orchmesh.platform.tasks import Tasks
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Base, Conversation, Database, Skill, User
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    ValidationError,
)
from pydantic_ai import (
    Agent,
    CallDeferred,
    DeferredToolRequests,
    DeferredToolResults,
    ModelRetry,
    RunContext,
    Tool,
    ToolFailed,
    models,
)
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset
from pytest import raises
from scenarios import task_row

FIND, WAIT = "find_skill", "wait_for_tasks"
MARKER = "probe_input_42"
entered: list[str] = []
offered: list[dict[str, dict]] = []
failures: list[str] = []


@dataclass(frozen=True)
class Access:
    token: Claim
    author: bool = True
    collaboration: bool = True


Query = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Limit = Annotated[int, Field(strict=True, ge=1, le=50)]
Offset = Annotated[int, Field(strict=True, ge=0)]
Scope = Literal["catalog", "mine", "current"]
Targets = Annotated[list[str], Field(min_length=1, max_length=128)]
Mode = Literal["any", "all"]


async def find_skill(
    ctx: RunContext[Access],
    query: Query = "",
    scope: Scope = "catalog",
    limit: Limit = 10,
    offset: Offset = 0,
) -> dict:
    """Search Skill metadata in the public catalog, personal or current task scope."""
    entered.append(FIND)
    args = dict(query=query, scope=scope, limit=limit, offset=offset)
    try:
        async with runtime.current().db.sessions.begin() as session:
            task = await authorized(session, ctx.deps.token)
            # Existing domain code still checks authoring rights and scopes.
            return await skill_tools.manage(session, task, FIND, args)
    except PlatformToolError as exc:
        raise ToolFailed(exc.public_message) from None


async def wait_for_tasks(
    ctx: RunContext[Access], task_ids: Targets, mode: Mode = "all"
) -> None:
    """Wait for any or all specified tasks. Return statuses only."""
    entered.append(WAIT)
    try:
        async with runtime.current().db.sessions.begin() as session:
            await authorized(session, ctx.deps.token, collaboration=True)
    except HTTPException as exc:
        if exc.status_code != 403:
            raise
        raise ToolFailed("协作权限不可用。") from None
    raise CallDeferred(metadata={"wait": {"task_ids": task_ids, "mode": mode}})


def wait_action(pending: DeferredToolRequests) -> pauses.Action:
    """Consume the typed function's normalized payload for this one-call probe."""
    (call,) = pending.calls
    assert call.tool_name == WAIT
    key = call.tool_call_id
    return pauses.Action(key, "wait", pending.metadata[key]["wait"])


class Wait(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    task_ids: Targets
    mode: Mode = "all"


async def wrapped_wait(ctx: RunContext[Access], request: Wait) -> None:
    await wait_for_tasks(ctx, request.task_ids, request.mode)


async def echo(ctx: RunContext[Access], **args: Any) -> dict:
    entered.append("echo")
    return args


async def vendor_strict(ctx: RunContext[Access], limit: int) -> dict:
    entered.append("vendor")
    return {"limit": limit}


def check_scope(ctx: RunContext[Access], /, *unused: Any, **args: Any) -> None:
    if args["scope"] == "mine":
        raise ModelRetry("测试范围只允许公开目录。")


class Feedback(AbstractCapability[Access]):
    """Redact only the retry result of these two read-only test tools."""

    async def on_tool_execute_error(self, ctx, *, call, tool_def, args, error):
        if isinstance(error, ValidationError):
            failures.append("execute")
            raise ModelRetry("请按参数定义修正输入。") from None
        raise error

    async def on_tool_validate_error(self, ctx, *, call, tool_def, args, error):
        if isinstance(error, ValidationError):
            failures.append("validate")
            raise ModelRetry("请按参数定义修正输入。") from None
        raise error


async def script(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    offered.append({d.name: d.parameters_json_schema for d in info.function_tools})
    assert all(d.sequential for d in info.function_tools)
    if any(isinstance(m, ModelResponse) for m in messages):
        return ModelResponse(parts=[TextPart("done")])
    prompt = messages[0].parts[0]
    assert isinstance(prompt, UserPromptPart) and isinstance(prompt.content, str)
    name, args = json.loads(prompt.content)
    return ModelResponse(parts=[ToolCallPart(name, args, tool_call_id="one")])


def build(kind: str, original: platform.Turn):
    def available(ctx: RunContext[Access]) -> FunctionToolset[Access]:
        group = FunctionToolset[Access](sequential=True)
        if kind == "original":
            for spec in original.catalog:
                if spec["name"] in (FIND, WAIT):
                    group.add_tool(platform.tool(spec))
            return group
        if kind in ("raw", "guarded"):
            schema = Tool(find_skill).tool_def.parameters_json_schema
            validator = Draft202012Validator(schema)

            def validate(ctx: RunContext[Access], **args: Any) -> None:
                if not validator.is_valid(args):
                    raise ModelRetry("请按参数定义修正输入。")

            group.add_tool(
                Tool.from_schema(
                    echo,
                    name=FIND,
                    description="probe",
                    takes_ctx=True,
                    json_schema=schema,
                    args_validator=validate if kind == "guarded" else None,
                )
            )
            return group
        if kind == "vendor":
            group.add_function(vendor_strict, name=FIND, strict=True)
            return group
        if ctx.deps.author:
            if kind == "checked":
                group.add_function(find_skill, args_validator=check_scope)
            else:
                group.add_function(find_skill)
        if ctx.deps.collaboration:
            if kind == "wrapped":
                group.add_function(wrapped_wait, name=WAIT)
            else:
                group.add_function(wait_for_tasks)
        return group

    caps: list[AbstractCapability[Access]] = [
        DBOSDurability(
            parallel_execution_mode="sequential",
            mcp_step_config={"retries_allowed": False},
        )
    ]
    if kind in ("safe", "checked"):
        caps.append(Feedback())
    return Agent(
        FunctionModel(script),
        name="runtime_tools_" + kind,
        deps_type=Access,
        capabilities=caps,
        toolsets=[DynamicToolset(available, id="catalog", per_run_step=False)],
        output_type=[str, DeferredToolRequests],
    )


async def seed(db: Database) -> tuple[platform.Turn, Claim]:
    async with db.engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    owner = UUID(int=1)
    task = task_row(owner, "room", tid="root", tools=["collaboration"])
    task.inputs.execution_spec["definition"]["agent_authoring"] = True
    other = task_row(owner, "other", tid="unprivileged")
    for active in (task, other):
        active.outcome = active.finished_at = active.resolution = None
    async with db.sessions.begin() as session:
        session.add_all(
            [
                User(id=owner, email="probe@example.invalid", hashed_password="unused"),
                Conversation(id="room", user_id=owner),
                Conversation(id="other", user_id=owner),
                task,
                other,
                task_row(owner, "room", tid="child", parent="root", root="root"),
                Skill(id="m", name="map", description="地图", source="x", revision="1"),
            ]
        )
    async with db.sessions.begin() as session:
        active = await authorized(session, Claim.current(task))
        return await platform.prepare(
            session, active, Claim.current(active)
        ), Claim.current(other)


def returned(packed: bytes) -> ToolReturnPart:
    (part,) = [
        p
        for msg in history.unpack(packed).messages
        for p in msg.parts
        if isinstance(p, ToolReturnPart)
    ]
    return part


async def compare(service: Tasks) -> None:
    original, unprivileged = await seed(service.db)
    access = Access(original.token)
    variants = (
        "original",
        "typed",
        "safe",
        "wrapped",
        "raw",
        "guarded",
        "vendor",
        "checked",
    )
    agents = {k: build(k, original) for k in variants}

    @DBOS.workflow()
    async def run(
        kind: str,
        grant: Access,
        prompt: str,
        packed: bytes | None,
        results: dict | None,
    ) -> bytes:
        result = await agents[kind].run(
            None if packed else prompt,
            deps=grant,
            conversation=history.unpack(packed) if packed else None,
            deferred_tool_results=DeferredToolResults(calls=results)
            if results
            else None,
        )
        assert result.output == "done" or isinstance(
            result.output, DeferredToolRequests
        )
        return history.pack(result.conversation)

    async def check(
        kind: str,
        case: str,
        name: str,
        args: dict,
        grant: Access = access,
        packed: bytes | None = None,
        results: dict | None = None,
    ) -> bytes:
        entered.clear()
        offered.clear()
        failures.clear()
        key = kind + "-" + case
        with SetWorkflowID(key):
            data = await run(kind, grant, json.dumps([name, args]), packed, results)
        steps = await DBOS.list_workflow_steps_async(key)
        names = [s["function_name"].split(".")[-1] for s in steps]
        if packed:
            assert names == ["get_tools", "get_tools", "request"]
        else:
            assert names[:2] == ["get_tools", "request"]
        if case.startswith("hidden_"):
            assert "call_tool" not in names
        if case == "wait":
            assert names == ["get_tools", "request", "call_tool"]
        print(key, names, entered, failures)
        return data

    DBOS.launch()
    try:
        answers = []
        for kind in ("original", "typed"):
            found = await check(kind, "found", FIND, {"query": " 地图 ", "limit": 1})
            answer = returned(found)
            assert isinstance(answer.content, dict)
            assert (
                answer.outcome == "success" and answer.content["skills"][0]["id"] == "m"
            )
            answers.append(answer.content)
            assert set(offered[0]) == {FIND, WAIT}
            assert all(t["additionalProperties"] is False for t in offered[0].values())
            fields = offered[0][FIND]["properties"]
            targets = offered[0][WAIT]["properties"]["task_ids"]
            if kind == "typed":
                assert (
                    fields["limit"]["maximum"] == 50
                    and fields["offset"]["minimum"] == 0
                )
                assert fields["query"]["maxLength"] == 200
                assert (targets["minItems"], targets["maxItems"]) == (1, 128)
            else:
                assert "maximum" not in fields["limit"] and "maxItems" not in targets
            for case, name, args in (
                ("bool", FIND, {"limit": True}),
                ("string", FIND, {"limit": "3"}),
                ("range", FIND, {"limit": 51}),
                ("offset", FIND, {"offset": -1}),
                ("length", FIND, {"query": "x" * 201}),
                ("scope", FIND, {"scope": "invalid"}),
                ("extra", FIND, {"unknown": MARKER}),
                ("missing", WAIT, {}),
                ("empty", WAIT, {"task_ids": []}),
                ("long", WAIT, {"task_ids": ["child"] * 129}),
                ("item", WAIT, {"task_ids": [1]}),
                ("mode", WAIT, {"task_ids": ["child"], "mode": "none"}),
            ):
                part = returned(await check(kind, case, name, args))
                assert not entered
                if kind == "original":
                    assert isinstance(part.content, dict)
                    assert part.outcome == "success" and part.content["error"]
                else:
                    assert part.outcome == "retried" and part.retry
                    assert part.retry.cause == "validation_error"
                assert transcript.result(part, None)["isError"] == (kind == "original")
                if case == "extra":
                    assert (MARKER in part.model_response_str()) == (kind == "typed")
            part = returned(await check(kind, "float", FIND, {"limit": 3.0}))
            if kind == "typed":
                assert part.outcome == "retried" and not entered
            else:
                assert isinstance(part.content, dict)
                assert part.content["limit"] == 3
            data = await check(kind, "wait", WAIT, {"task_ids": ["child"]})
            pending = history.unpack(data).deferred_tool_requests
            assert pending
            assert platform.actions(pending) == [
                pauses.Action("one", "wait", {"task_ids": ["child"], "mode": "all"})
            ]
            assert pending.validated_args == {"one": {"task_ids": ["child"]}}
            if kind == "typed":
                assert [wait_action(pending)] == platform.actions(pending)
        assert answers[0] == answers[1]

        for kind in ("safe", "checked"):
            part = returned(await check(kind, "redact", FIND, {"unknown": MARKER}))
            assert part.outcome == "retried" and MARKER not in part.model_response_str()
            assert failures == (["execute"] if kind == "safe" else ["validate"])
            step = (await DBOS.list_workflow_steps_async(kind + "-redact"))[2]
            assert MARKER in repr(step["output"])
        found = await check("checked", "found", FIND, {"query": "地图"})
        payload = returned(found).content
        assert isinstance(payload, dict) and payload["total"] == 1
        steps = await DBOS.list_workflow_steps_async("checked-found")
        assert len(steps) == 6 and steps[2]["function_name"].endswith("validate_args")
        part = returned(await check("checked", "scope", FIND, {"scope": "mine"}))
        assert part.outcome == "retried" and not entered

        for kind in ("original", "typed", "wrapped"):
            extra = {"request": {"task_ids": ["child"]}}
            data = await check(kind, "envelope", WAIT, extra)
            pending = history.unpack(data).deferred_tool_requests
            assert not Draft202012Validator(offered[0][WAIT]).is_valid(extra)
            if kind == "wrapped":
                assert pending and pending.validated_args == {"one": extra}
                with raises(KeyError, match="task_ids"):
                    platform.actions(pending)
                assert wait_action(pending).payload == {
                    "task_ids": ["child"],
                    "mode": "all",
                }
            else:
                assert not pending and not entered
        for kind in ("raw", "guarded"):
            part = returned(await check(kind, "string", FIND, {"limit": "3"}))
            if kind == "raw":
                assert entered == ["echo"] and part.content == {"limit": "3"}
            else:
                assert not entered and part.outcome == "retried"
        part = returned(await check("vendor", "string", FIND, {"limit": "3"}))
        assert entered == ["vendor"] and part.content == {"limit": 3}

        for name, args in ((FIND, {}), (WAIT, {"task_ids": ["child"]})):
            limited = replace(access, author=name != FIND, collaboration=name != WAIT)
            data = await check("typed", "hidden_" + name, name, args, limited)
            assert not entered and all(name not in req for req in offered)
            assert returned(data).outcome == "retried"
            data = await check(
                "typed", "denied_" + name, name, args, Access(unprivileged)
            )
            assert entered == [name] and name in offered[0]
            assert returned(data).outcome == "failed"

        # Reuse all recorded steps before the final model request.
        steps = await DBOS.list_workflow_steps_async("typed-found")
        assert len(steps) == 5 and steps[-1]["function_name"].endswith("model.request")
        entered.clear()
        offered.clear()
        fork = await DBOS.fork_workflow_async("typed-found", steps[-1]["function_id"])
        recovered = await asyncio.wait_for(fork.get_result(), 10)
        assert returned(recovered).content == answers[0]
        assert not entered and len(offered) == 1
        print("fork reused the completed search")

        packed = await check(
            "typed", "handoff", WAIT, {"task_ids": ["child"], "mode": "any"}
        )
        pending = history.unpack(packed).deferred_tool_requests
        assert pending and entered == [WAIT]
        async with service.db.sessions.begin() as session:
            assert [wait_action(pending)] == platform.actions(pending)
            pid = await pauses.pause(session, access.token, [wait_action(pending)])
        async with service.db.sessions.begin() as session:
            next_turn = await lifecycle.advance(session, service, "root", pid)
        assert next_turn and next_turn.token and next_turn.results
        assert next_turn.token.epoch == access.token.epoch + 1
        resumed = await check(
            "typed",
            "resume",
            WAIT,
            {},
            Access(next_turn.token),
            packed,
            next_turn.results,
        )
        part = returned(resumed)
        assert isinstance(part.content, dict)
        assert (
            part.tool_call_id == "one"
            and part.content["tasks"][0]["status"] == "succeeded"
        )
        assert not entered and not history.unpack(resumed).deferred_tool_requests
        print("PASS typed search, wait, visibility, validation and resumption")
    finally:
        DBOS.destroy()


async def main(root: Path) -> None:
    for pkg in ("pydantic-ai-slim", "pydantic", "dbos"):
        print(pkg, version(pkg))
    settings = Settings.model_construct(
        data_dir=root,
        database_dsn=SecretStr("sqlite+aiosqlite:///:memory:"),
    )
    db = Database(settings)
    service = Tasks(db, settings)
    runtime.bind(service)
    DBOS(
        config={
            "name": "runtime_tools",
            "system_database_url": f"sqlite:///{root / 'dbos.sqlite'}",
            "enable_otlp": False,
            "log_level": "ERROR",
        }
    )
    try:
        await compare(service)
    finally:
        runtime.bind(None)
        await db.engine.dispose()


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, models.override_allow_model_requests(False):
        asyncio.run(main(Path(tmp)))
