"""Disposable integration probe. Add --internal to block the A2A SDK and use local tasks.

The catalog, account lookup, admission, A2A round trips and DBOS queue are real.
Replace the workflow target at admission, use a scripted model, and seed synthetic
accounts and MCP data. Add --pg-crash to restart the test DB after each crash.
"""

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
sys.path.append(str(ROOT / "apps/server/.venv/lib/python3.12/site-packages"))

import httpx
import psycopg
import uvicorn
from dbos import DBOS, DBOSClient
from fastapi import FastAPI
from orchmesh.auth import Auth, create_access_token
from orchmesh.config import Settings
from orchmesh.platform import catalog, mcp
from orchmesh.platform.engine import Engine
from orchmesh.platform.tool_errors import PlatformToolError
from orchmesh.storage import Answer, Base, Conversation, Database, McpServer, Task, User
from platform_recovery import connect, database, docker
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults, RunContext
from pydantic_ai.capabilities import PrepareTools, ResolveModelId, ToolSearch
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.mcp import MCPToolset
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset
from pydantic_ai_harness import AskUser
from pydantic_ai_harness.ask_user import (
    AskUserAnswer,
    AskUserRequest,
    AskUserResponse,
    ask_user_result,
)

INTERNAL = "--internal" in sys.argv
OWNER = uuid.UUID(int=33)
OTHER = uuid.UUID(int=44)
COLLAB = {"discover_agents", "start_agent_task", "wait_for_tasks", "get_task_result"}


class TestClient(DBOSClient):
    def enqueue_in_transaction(self, conn_or_session, options, *args, **kwargs):
        assert options["workflow_name"] == "execute_task"
        return super().enqueue_in_transaction(
            conn_or_session, {**options, "workflow_name": "pa_task"}, *args, **kwargs
        )


def audit(key, value=""):
    with psycopg.connect(os.environ["PROBE_URL"]) as conn:
        conn.execute(
            "INSERT INTO trial_log VALUES (%s,%s,%s)", (os.environ["STAGE"], key, value)
        )


async def row(tid):
    async with db.sessions() as session:
        t = await session.get(Task, tid)
        assert t is not None
        return t


@DBOS.step()
async def snapshot(tid):
    t = await row(tid)
    return {
        "tid": tid,
        "version": t.version_id,
        "rules": t.definition["instructions"],
        "tools": t.definition["tools"],
        "mcps": t.definition["mcps"],
        "model": t.model["key"],
        "prompt": t.prompt,
    }


async def bound_mcp(ctx):
    if not ctx.deps["mcps"]:
        return FunctionToolset()
    t = await row(ctx.deps["tid"])
    assert t.version_id == ctx.deps["version"] and t.status in (
        "queued",
        "running",
        "waiting",
    )
    async with db.sessions() as session:
        profiles = await mcp.agent_task_mcps(session, settings, t)
    assert len(profiles) == 1 and profiles[0]["url"] == os.environ["CATALOG"]
    return MCPToolset(profiles[0]["url"], id="lookup", include_instructions=False)


def choose(ctx, model_id):
    assert model_id in ("probe:blue", "probe:green")

    def reply(messages, info):
        return simulate(messages, info, model_id)

    return FunctionModel(reply, model_name=model_id)


async def visible(ctx, tools):
    return [
        t for t in tools if t.name not in COLLAB or "collaboration" in ctx.deps["tools"]
    ]


def build():
    def unused(messages, info):
        raise AssertionError("fallback model must not be used")

    return Agent(
        model=FunctionModel(unused),
        name="orchmesh_published",
        deps_type=dict,
        capabilities=[
            ResolveModelId(choose),
            DBOSDurability(parallel_execution_mode="sequential"),
            PrepareTools(visible),
            AskUser(answerer=None),
            ToolSearch(
                strategy="keywords", tools=lambda ctx, t: t.name.startswith("lookup_")
            ),
        ],
        tools=[discover_agents, start_agent_task, wait_for_tasks, get_task_result],
        toolsets=[DynamicToolset(bound_mcp, per_run_step=False, id="mcp_by_version")],
        output_type=[str, DeferredToolRequests],
    )


@DBOS.step()
async def discover(tid):
    t = await row(tid)
    assert "collaboration" in t.definition["tools"]
    async with db.sessions() as session:
        return await catalog.published_agent_catalog(session)


@DBOS.step()
async def delegate(tid, target, job, key):
    t = await row(tid)
    assert "collaboration" in t.definition["tools"]
    args = {"agent_id": target, "task": job, "work_key": key}
    if INTERNAL and key == "Stock":
        from pa_internal import concurrent_start

        result = await concurrent_start(protocol, t, args)
    else:
        result = await protocol.start(t, args)
    if INTERNAL and key == "Price":
        # Cut power after the child has delivered but before this step returns its ID.
        pair = [tid, result["task_id"]]
        if os.environ["STAGE"] == "seed":
            await asyncio.wait_for(child_settled(result["task_id"]), timeout=25)
            Path("unacknowledged").write_text(json.dumps(pair))
            os._exit(75)
        assert json.loads(Path("unacknowledged").read_text()) == pair
    audit("delegated", key)
    return result["task_id"]


@DBOS.step()
async def track(tid, ids, mode):
    t = await row(tid)
    await protocol.attach_waits(t, ids, mode)
    audit("wait", mode)


@DBOS.step()
async def statuses(tid, ids):
    if INTERNAL:
        return await protocol.finish_wait(await row(tid), ids)
    return await protocol.statuses(await row(tid), ids)


@DBOS.step()
async def read_result(tid, identifier):
    return await protocol.read_result(await row(tid), identifier)


async def discover_agents(ctx: RunContext[dict]):
    return await discover(ctx.deps["tid"])


async def start_agent_task(ctx: RunContext[dict], target: str, job: str, work_key: str):
    return await delegate(ctx.deps["tid"], target, job, work_key)


async def wait_for_tasks(ctx: RunContext[dict], ids: list[str], mode: str):
    tid = ctx.deps["tid"]
    await track(tid, ids, mode)
    if mode == "any":
        await DBOS.wait_first_async(
            [await DBOS.retrieve_workflow_async(uid) for uid in ids]
        )
    else:
        for uid in ids:
            await DBOS.get_result_async(uid)
    return await statuses(tid, ids)


async def get_task_result(ctx: RunContext[dict], identifier: str):
    return await read_result(ctx.deps["tid"], identifier)


def simulate(messages, info, model_id):
    parts = [p for m in messages for p in m.parts]
    prompt = next(p.content for p in parts if isinstance(p, UserPromptPart))
    seen = {p.tool_call_id: p.content for p in parts if isinstance(p, ToolReturnPart)}
    names = {t.name for t in info.function_tools}
    rules = info.instructions or ""

    def answer(txt):
        return ModelResponse(parts=[TextPart(txt)])

    def ask(tool, call, **args):
        assert tool in names, (tool, names)
        return ModelResponse(parts=[ToolCallPart(tool, args, tool_call_id=call)])

    if prompt.startswith("trial"):
        assert prompt.split()[1] in rules
        return answer("trial ok")
    if prompt in ("cancel_parent", "cancel_probe", "expire_probe"):
        if prompt == "cancel_parent":
            if "list" not in seen:
                return ask("discover_agents", "list")
            if "child" not in seen:
                stock = next(v for v in seen["list"] if v["name"] == "Stock")
                return ask(
                    "start_agent_task",
                    "child",
                    target=stock["id"],
                    job="cancel_probe",
                    work_key="stoptest",
                )
            if "pick" in seen:
                assert "North" in str(seen["pick"])
                return answer("parent still usable")
        else:
            assert "replacement" in rules and not seen
        return ask(
            "ask_user_question",
            "pick",
            questions=[
                {
                    "header": "Region",
                    "question": "Where?",
                    "options": [{"label": "North"}, {"label": "South"}],
                }
            ],
        )
    if prompt == "choose":
        assert "planner" in rules and COLLAB <= names and "lookup_shipment" not in names
        if "list" not in seen:
            return ask("discover_agents", "list")
        by_name = {v["name"]: v["id"] for v in seen["list"]}
        for key, name in [("a", "Price"), ("b", "Stock"), ("dup", "Stock")]:
            if key not in seen:
                return ask(
                    "start_agent_task",
                    key,
                    target=by_name[name],
                    job=name,
                    work_key=name,
                )
        assert seen["dup"] == seen["b"]
        for mode in ("any", "all"):
            if mode not in seen:
                return ask(
                    "wait_for_tasks", mode, ids=[seen["a"], seen["b"]], mode=mode
                )
        assert sum(r["status"] == "completed" for r in seen["any"]) == 1
        assert all(r["status"] == "completed" for r in seen["all"])
        for key in ("a", "b"):
            if "read" + key not in seen:
                return ask("get_task_result", "read" + key, identifier=seen[key])
        assert seen["reada"]["result"] == ["12"] and seen["readb"]["result"] == [
            "original North"
        ]
        audit("summary", "both")
        return answer("done")
    assert not COLLAB.intersection(names)
    if prompt == "Price":
        assert "rate" in rules
        audit("price", "done")
        return answer("12")
    if prompt == "new":
        assert "replacement" in rules and model_id == "probe:green"
        assert not any(n.startswith("lookup_") or n == "search_tools" for n in names)
        audit("new", model_id)
        return answer("new")
    assert (
        prompt == "Stock"
        and "original" in rules
        and "replacement" not in rules
        and model_id == "probe:blue"
    )
    if "search" not in seen:
        assert "lookup_shipment" not in names
        audit("discoverMCP")
        return ask("search_tools", "search", queries=["shipment"])
    if "receipt" not in seen:
        return ask("lookup_shipment", "receipt", reference="SHIP-4287")
    receipt = re.search("[a-f0-9]{16}", str(seen["receipt"]))
    assert receipt
    if "pick" not in seen:
        audit("ask", model_id)
        return ask(
            "ask_user_question",
            "pick",
            questions=[
                {
                    "header": "Region",
                    "question": "Where?",
                    "options": [{"label": "North"}, {"label": "South"}],
                }
            ],
        )
    assert "North" in str(seen["pick"])
    audit("answered", receipt[0])
    return answer("original North")


@DBOS.step()
async def pending(tid, call):
    async with db.sessions.begin() as s:
        t = await s.get(Task, tid, with_for_update=True)
        t.status = "waiting"
        t.questions = [{"callId": call}]
    return f"wait:{tid}:{call}"


@DBOS.step()
async def read_answer(tid, call):
    async with db.sessions() as s:
        t = await s.get(Task, tid)
        assert t.status == "waiting" and t.questions == [{"callId": call}]
        a = await s.get(Answer, f"{tid}:{call}")
        return a.answer if a else None


@DBOS.step()
async def finalize(tid, text):
    async with db.sessions.begin() as s:
        t = await s.get(Task, tid, with_for_update=True)
        assert t.status in ("queued", "running", "waiting")
        t.status = "completed"
        t.questions = []
        t.messages = [
            {"role": "assistant", "content": [{"type": "text", "text": text}]}
        ]
        t.finished_at = datetime.now(UTC).isoformat()
    return text


async def close_wait(tid, status):
    # Test only. No outstanding I/O in either of these two scenarios.
    async with db.sessions.begin() as s:
        t = await s.get(Task, tid, with_for_update=True)
        assert t.status == "waiting"
        assert not await s.get(Answer, tid + ":" + t.questions[0]["callId"])
        t.status = status
        t.questions = []
        t.finished_at = datetime.now(UTC).isoformat()


@DBOS.step()
async def expire(tid):
    await close_wait(tid, "waiting_message")


@DBOS.workflow()
async def pa_task(tid):
    spec = await snapshot(tid)
    args = {
        "deps": spec,
        "instructions": spec["rules"],
        "model": "probe:" + spec["model"],
    }
    r = await runtime.run(spec["prompt"], **args)
    if isinstance(r.output, DeferredToolRequests):
        (call,) = r.output.calls
        wait = await pending(tid, call.tool_call_id)
        short = spec["prompt"] == "expire_probe"
        wake = await DBOS.recv_async(topic=wait, timeout_seconds=1 if short else 120)
        if wake is None and short:
            await expire(tid)
            return "expired"
        assert wake == call.tool_call_id
        result = await read_answer(tid, call.tool_call_id)
        req = AskUserRequest.from_tool_call(call)
        response = AskUserResponse(
            answers=(AskUserAnswer(header="Region", selected=(result["label"],)),)
        )
        d = DeferredToolResults(
            calls={call.tool_call_id: ask_user_result(req, response)}
        )
        r = await runtime.run(
            message_history=r.all_messages(), deferred_tool_results=d, **args
        )
    assert isinstance(r.output, str)
    return await finalize(tid, r.output)


async def task(agent, uid, prompt, model="blue", trial=False):
    cid = str(uuid.uuid4())
    async with db.sessions.begin() as s:
        s.add(
            Conversation(
                id=cid,
                user_id=uid,
                agent_id=("draft:" if trial else "") + agent,
                model_id=model,
            )
        )
    return await engine.admit(uid, cid, prompt, cid)


async def publish(http, name, rules, agent=None, tools=None, lookup=False):
    data = {
        "name": name,
        "instructions": rules,
        "tools": tools or [],
        "mcps": [{"id": "server"}] if lookup else [],
    }
    if not agent:
        res = await http.post("/api/agents", json=data)
        agent = res.raise_for_status().json()["id"]
    else:
        (await http.put("/api/agents/" + agent, json=data)).raise_for_status()
    url = f"/api/agents/{agent}/publish"
    assert (await http.post(url, json={"confirm": True})).status_code == 409
    run = await task(agent, OWNER, "trial " + rules, trial=True)
    assert await DBOS.get_result_async(run) == "trial ok"
    res = await http.post(url, json={"confirm": True})
    return agent, res.raise_for_status().json()["published_version"]


async def signal(tid, owner, rollback=False):
    async with db.sessions.begin() as s:
        t = await s.get(Task, tid, with_for_update=True)
        if t.owner_id != owner or t.status != "waiting":
            return False
        call = t.questions[0]["callId"]
        key = tid + ":" + call
        s.add(Answer(id=key, task_id=tid, call_id=call, answer={"label": "North"}))
        await s.flush()
        c = await s.connection()
        await c.run_sync(
            lambda conn: engine.client.send_in_transaction(
                conn, tid, call, topic="wait:" + key, idempotency_key=key
            )
        )
        if rollback:
            raise InterruptedError
        return True


def read(query, *values):
    with psycopg.connect(os.environ["PROBE_URL"]) as conn:
        return conn.execute(query, values).fetchall()


async def child_settled(tid):
    while (await row(tid)).status != "completed":
        await asyncio.sleep(0.1)


async def seed_accounts():
    async with db.sessions.begin() as s:
        for uid in (OWNER, OTHER):
            s.add(User(id=uid, email=f"u{uid.int}@unused.test", hashed_password="test"))
        s.add(
            McpServer(
                id="server",
                owner_id=OWNER,
                name="catalog",
                encrypted_config=mcp.encrypt(settings, {"url": os.environ["CATALOG"]}),
            )
        )


async def first():
    recovering = INTERNAL and os.environ["STAGE"] == "first"
    if not recovering:
        await seed_accounts()
    token = create_access_token(OWNER, auth.secret, 10)
    async with httpx.AsyncClient(
        base_url=f"http://127.0.0.1:{settings.port}",
        headers={"Authorization": "Bearer " + token},
        timeout=12,
    ) as http:
        if recovering:
            stock, v1 = json.loads(Path("binding").read_text())
            root, price = json.loads(Path("unacknowledged").read_text())
            assert (await row(price)).status == "completed"
        else:
            boss, _ = await publish(http, "Planner", "planner", tools=["collaboration"])
            await publish(http, "Price", "rate")
            stock, v1 = await publish(http, "Stock", "original", lookup=True)
            if INTERNAL:
                Path("binding").write_text(json.dumps([stock, v1]))
            root = await task(boss, OTHER, "choose")
            if INTERNAL:
                await asyncio.Event().wait()
        waiting_child = "SELECT id FROM task WHERE parent_id=%s AND status='waiting'"
        while not read(
            "SELECT val FROM trial_log WHERE tag='wait' AND val='all'"
        ) or not read(waiting_child, root):
            await asyncio.sleep(0.12)
        ((b,),) = read(waiting_child, root)
        assert (await row(b)).version_id == v1
        _, v2 = await publish(http, "Stock", "replacement", stock)
        fresh = await task(stock, OTHER, "new", model="green")
        assert await DBOS.get_result_async(fresh) == "new"
        assert (await row(fresh)).version_id == v2 != v1
        assert (await row(b)).version_id == v1
        args = {"agent_id": stock, "task": "Stock", "work_key": "Stock"}
        parent = await row(root)
        assert (await protocol.start(parent, args))["task_id"] == b
        try:
            await protocol.start(parent, {**args, "task": "unrelated"})
        except PlatformToolError as exc:
            assert exc.code == "WORK_KEY_CONFLICT"
        else:
            raise AssertionError("Conflicting work accepted")
        assert (await row(b)).version_id == v1
        assert len(read("SELECT id FROM task WHERE parent_id=%s", root)) == 2
        if INTERNAL:
            from pa_internal import negative_tests

            await negative_tests(protocol, parent, await row(b), await row(fresh), args)
        assert not await signal(b, OWNER)
        try:
            await signal(b, OTHER, True)
        except InterruptedError:
            pass
        assert read("SELECT count(*) FROM task_answer") == [(0,)]
        assert read(
            "SELECT count(*) FROM dbos.notifications WHERE destination_uuid=%s", b
        ) == [(0,)]
        if INTERNAL:
            from pa_internal import checkpoint

            await checkpoint(read, engine, root, b, OWNER)
        Path("ready").write_text(json.dumps([root, b, v1]))
        await asyncio.Event().wait()


async def waiting_pair(planner):
    parent = await task(planner, OTHER, "cancel_parent")
    while (await row(parent)).status != "waiting":
        await asyncio.sleep(0.1)
    ((child,),) = read(
        "SELECT id FROM task WHERE parent_id=%s AND (a2a_id IS NULL)=%s",
        parent,
        INTERNAL,
    )
    while (await row(child)).status != "waiting":
        await asyncio.sleep(0.1)
    assert (await DBOS.get_workflow_status_async(child)).parent_workflow_id is None
    return parent, child


async def restart():
    root, b, v1 = json.loads(Path("ready").read_text())
    if INTERNAL:
        from pa_internal import checkpoint

        await checkpoint(read, engine, root, b, OWNER)
    assert (await row(b)).version_id == v1
    assert await signal(b, OTHER)
    assert await DBOS.get_result_async(root) == "done"
    assert not await signal(b, OTHER)
    assert read("SELECT count(*) FROM task_answer") == [(1,)]
    assert read(
        "SELECT count(*) FROM task WHERE parent_id=%s AND (a2a_id IS NULL)=%s AND status='completed'",
        root,
        INTERNAL,
    ) == [(2,)]
    assert len(read("SELECT DISTINCT session_id FROM task WHERE root_id=%s", root)) == 3
    exp = await task((await row(b)).agent_id, OTHER, "expire_probe")
    assert await DBOS.get_result_async(exp) == "expired"
    assert (await row(exp)).status == "waiting_message"
    assert not await signal(exp, OTHER)
    audit("expired", "late reply denied")
    planner = (await row(root)).agent_id
    parent, child = await waiting_pair(planner)
    await DBOS.cancel_workflow_async(child)
    assert (await DBOS.get_workflow_status_async(child)).status == "CANCELLED"
    assert (await row(child)).status == "waiting"
    await close_wait(child, "stopped")
    assert not await signal(child, OTHER)
    assert await signal(parent, OTHER)
    assert await DBOS.get_result_async(parent) == "parent still usable"
    audit("cancelled", "child only")
    parent, child = await waiting_pair(planner)
    await DBOS.cancel_workflow_async(parent, cancel_children=True)
    assert (await DBOS.get_workflow_status_async(parent)).status == "CANCELLED"
    assert (await DBOS.get_workflow_status_async(child)).status == "PENDING"
    await DBOS.cancel_workflows_async([parent, child])
    for tid in (parent, child):
        assert (await DBOS.get_workflow_status_async(tid)).status == "CANCELLED"
        await close_wait(tid, "stopped")
    audit("cascade", "explicit ids required")


async def worker():
    global db, engine, protocol, runtime, settings, auth
    dsn = os.environ["PROBE_URL"]
    url = dsn.replace("postgresql://", "postgresql+psycopg://")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    settings = Settings(
        _env_file=None,
        data_dir=Path.cwd(),
        port=sock.getsockname()[1],
        ORCHMESH_DATABASE_URL=url,
        models=[
            {
                "key": k,
                "id": k,
                "name": k,
                "api_key": "test-only",
                "base_url": "http://127.0.0.1",
            }
            for k in ("blue", "green")
        ],
    )
    assert settings.database_url == url
    db = Database(settings)
    async with db.engine.begin() as c:
        await c.run_sync(Base.metadata.create_all)
    app = FastAPI()
    auth = Auth(db, settings)
    app.include_router(catalog.router(auth, db))
    engine = Engine(db, settings)
    if INTERNAL:
        from pa_internal import InternalCollaboration

        protocol = InternalCollaboration(engine)
        assert engine.protocol is None and "/a2a" not in app.openapi()["paths"]
    else:
        from orchmesh.platform.protocol import Protocol

        engine.protocol = protocol = Protocol(engine, auth, app)
        await protocol.initialize()
    server = uvicorn.Server(
        uvicorn.Config(app, log_level="error", access_log=False, lifespan="off")
    )
    serving = asyncio.create_task(server.serve(sockets=[sock]))
    while not server.started:
        if serving.done():
            await serving
        await asyncio.sleep(0.05)
    DBOS(
        config={
            "name": "pa-catalog",
            "system_database_url": url,
            "application_version": "pa-1",
            "enable_otlp": False,
        }
    )
    runtime = build()
    DBOS.launch()
    await DBOS.register_queue_async("agent-tasks", polling_interval_sec=0.1)
    engine.client = TestClient(system_database_url=url, application_name="pa-catalog")
    try:
        async with asyncio.timeout(65):
            await (restart() if os.environ["STAGE"] == "restart" else first())
            if INTERNAL:
                assert read(
                    "SELECT count(*) FROM task WHERE a2a_id IS NOT NULL OR a2a_context IS NOT NULL"
                ) == [(0,)]
                assert read("SELECT count(*) FROM task_wait") == [(0,)]
                assert not any(k.startswith("a2a.") for k in sys.modules)
    finally:
        server.should_exit = True
        await serving
        await engine.close()
        await db.engine.dispose()


def run(home, info, box, password):
    dsn, c = connect(box, password)
    c.execute("CREATE TABLE trial_log(stage text,tag text,val text)")
    for stage in ("seed", "first", "restart") if INTERNAL else ("first", "restart"):
        log = home / f"{stage}.log"
        with log.open("wb") as out:
            p = subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).resolve()),
                    "worker",
                    *sys.argv[1:],
                ],
                cwd=home,
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": str(home),
                    "STAGE": stage,
                    "CATALOG": info["url"],
                    "PROBE_URL": dsn,
                    "DBOS__VMID": "pa-test",
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
                stdout=out,
                stderr=out,
            )
        try:
            end = time.monotonic() + 84
            while p.poll() is None and time.monotonic() < end:
                if stage == "first" and (home / "ready").exists():
                    p.kill()
                    p.wait(timeout=8)
                    break
                if log.exists() and any(
                    x in log.read_bytes()
                    for x in [b"Traceback (most recent call last)", b"ERROR:"]
                ):
                    time.sleep(1)
                    if p.poll() is None:
                        break
                time.sleep(0.15)
            if p.returncode != {"seed": 75, "first": -9, "restart": 0}[stage]:
                raise RuntimeError(log.read_text().replace(password, "***")[-2900:])
            rows = c.execute(
                "SELECT tag,val FROM trial_log WHERE stage=%s ORDER BY tag,val",
                (stage,),
            ).fetchall()
            print(
                stage,
                [
                    (
                        r["tag"],
                        r["val"]
                        if r["tag"] != "answered"
                        else "receipt correct"
                        if r["val"] == info["receipt"]
                        else "bad",
                    )
                    for r in rows
                ],
                flush=True,
            )
            if stage == "seed":
                assert rows == [{"tag": "price", "val": "done"}]
            elif stage == "first":
                assert [r["tag"] for r in rows] == [
                    "ask",
                    "delegated",
                    "delegated",
                    "delegated",
                    "discoverMCP",
                    "new",
                    *([] if INTERNAL else ["price"]),
                    "wait",
                    "wait",
                ]
            else:
                assert rows == [
                    {"tag": "answered", "val": info["receipt"]},
                    {"tag": "cancelled", "val": "child only"},
                    {"tag": "cascade", "val": "explicit ids required"},
                    {"tag": "delegated", "val": "stoptest"},
                    {"tag": "delegated", "val": "stoptest"},
                    {"tag": "expired", "val": "late reply denied"},
                    {"tag": "summary", "val": "both"},
                ]
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=8)
        if "--pg-crash" in sys.argv and stage != "restart":
            c.close()
            docker("kill", box)
            docker("start", box)
            dsn, c = connect(box, password)
            restored = c.execute(
                "SELECT tag,val FROM trial_log WHERE stage=%s ORDER BY tag,val",
                (stage,),
            ).fetchall()
            assert restored == rows
            print(f"{stage}: PostgreSQL restarted, audit rows intact", flush=True)
    c.close()


def main():
    print(
        {
            p: version(p)
            for p in (
                "pydantic-ai-slim",
                "pydantic-ai-harness",
                "dbos",
                *([] if INTERNAL else ["a2a-sdk"]),
                "fastapi",
            )
        }
    )
    with (
        tempfile.TemporaryDirectory(prefix="om-catalog-") as folder,
        database() as (box, password),
        subprocess.Popen(
            [
                "node",
                str(ROOT / "scripts/acceptance/mcp-catalog.mjs"),
                str(ROOT / "apps/runtime"),
                "30",
            ],
            cwd=folder,
            env={"PATH": os.environ["PATH"], "HOME": folder},
            stdout=subprocess.PIPE,
            text=True,
        ) as svc,
    ):
        try:
            info = json.loads(svc.stdout.readline())
            run(Path(folder), info, box, password)
        finally:
            svc.terminate()
            output, _ = svc.communicate(timeout=5)
        assert [json.loads(x) for x in output.splitlines()] == [{"correct": True}]
        print(
            "catalog, MCP, DBOS restart passed",
            "without A2A" if INTERNAL else "with A2A",
        )


if __name__ == "__main__":
    if INTERNAL:
        assert "a2a" not in sys.modules
        sys.modules["a2a"] = None
    if sys.argv[1:2] == ["worker"]:
        asyncio.run(worker())
    else:
        main()
