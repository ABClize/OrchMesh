"""Run against a clean archive from its root with apps/server/src on PYTHONPATH.

Exercises the V2 baseline with synthetic users, a loopback MCP journal, scripted
model requests and disposable PostgreSQL. No real user, model or remote service.
"""

import asyncio
import json
import secrets
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import httpx
from orchmesh.accounts import UserCreate, create_account
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

sys.path.insert(0, str(Path.cwd() / "scripts/acceptance"))

from harness import API, api, call, model_server
from mcp_recovery import MCPServer, journal, tool_names
from postgres import connect, database, docker, until

GUARDED = "--guarded" in sys.argv
ECHO = "--echo" in sys.argv
EMAIL = "reader@example.com"
PARENT = {"name": "Analyst", "instructions": "ANALYST_RULE", "tools": ["collaboration"]}
REMOTE = "mcp__journal__shipment_receipt"


def dump(data):
    return json.dumps(data, ensure_ascii=False)


async def register(dsn, password):
    engine = create_async_engine(dsn.replace("postgresql://", "postgresql+psycopg://"))
    try:
        async with AsyncSession(engine, expire_on_commit=False) as session:
            await create_account(session, UserCreate(email=EMAIL, password=password))
    finally:
        await engine.dispose()


@contextmanager
def sign_in(app, password):
    with httpx.Client(base_url=app.client.base_url, trust_env=False, timeout=10) as c:
        r = c.post("login/access-token", data={"username": EMAIL, "password": password})
        r.raise_for_status()
        c.headers["Authorization"] = "Bearer " + r.json()["access_token"]
        yield API(c, app.process)


def publish(app, key, definition, aid=None):
    if aid:
        app.client.put(f"agents/{aid}", json=definition).raise_for_status()
    else:
        aid = app("agents", **definition)["id"]
    assert (
        app.wait(*app.start("TRIAL", key, agent_id="draft:" + aid))["result"] == "READY"
    )
    app(f"agents/{aid}/publish", confirm=True)
    return aid


class Scenario:
    child: str
    shared: str

    def __call__(self, user, seen, body):
        if user == "TRIAL":
            return {"content": "READY"}
        if "UPGRADE_CHECK" in user:
            self.upgrade = body
            return {"content": "UPDATED"}
        if "FRESH_DIRECT" in user:
            self.direct = body
            return {"content": "DIRECT"}
        if "CHILD_BRIEF" in user:
            if "kb" not in seen:
                self.first = body
                return call("kb", "search_knowledge", query="quote")
            if "search" not in seen:
                return call("search", "search_tools", queries=["签收凭证"])
            if "lookup" not in seen:
                return call("lookup", REMOTE, order="SYNTHETIC")
            if "save" not in seen:
                return call(
                    "save", "remember_preference", content="NOTE_FROM_DELEGATION"
                )
            if "city" not in seen:
                self.pause = body
                return call(
                    "city",
                    "ask_user_question",
                    questions=[
                        {
                            "header": "city",
                            "question": "City?",
                            "options": [{"label": "East"}, {"label": "West"}],
                        }
                    ],
                )
            self.resume = body
            return {"content": "FINAL_SUMMARY" + (str(seen["lookup"]) if ECHO else "")}
        if "MAIN_REQUEST" in user:
            if "dispatch" not in seen:
                self.start = body
                return call(
                    "dispatch",
                    "start_agent_task",
                    agent_id=self.child,
                    task="CHILD_BRIEF",
                    work_key="quote",
                    input_ids=[self.shared],
                )
            target = json.loads(seen["dispatch"])["task_id"]
            if "wait" not in seen:
                return call("wait", "wait_for_tasks", task_ids=[target])
            if "result" not in seen:
                return call("result", "get_task_result", task_id=target)
            self.end = body
            return {"content": "DONE"}
        assert user == "HISTORY_ONLY"
        return {"content": "OLD_REPLY"}


def verify(body, yes=(), no=()):
    text = dump(body)
    assert all(x in text for x in yes), [x for x in yes if x not in text]
    assert all(x not in text for x in no), [x for x in no if x in text]


@contextmanager
def protected_journal(token):
    """This fixture only serves HTTP with the synthetic publisher credential."""
    factory = MCPServer.streamable_http_app

    def protected(server, *args, **kwargs):
        app = factory(server, *args, **kwargs)

        async def check(scope, receive, send):
            if (
                scope["type"] == "http"
                and dict(scope["headers"]).get(b"authorization")
                != ("Bearer " + token).encode()
            ):
                await send(
                    {"type": "http.response.start", "status": 403, "headers": []}
                )
                await send({"type": "http.response.body", "body": b"denied"})
                return
            await app(scope, receive, send)

        return check

    with (
        patch.object(MCPServer, "streamable_http_app", protected),
        journal(count=2) as fixture,
    ):
        yield fixture


async def check_dispatch(dsn):
    from orchmesh.platform.tool_errors import PlatformToolError
    from orchmesh.platform.tools import remember
    from orchmesh.storage import Task
    from sqlalchemy import select

    engine = create_async_engine(dsn.replace("postgresql://", "postgresql+psycopg://"))
    try:
        async with AsyncSession(engine) as session:
            task = await session.scalar(select(Task).where(Task.parent_id.is_not(None)))
            assert task
            try:
                await remember(
                    session, task, {"content": "Check a direct attempt"}, "direct-probe"
                )
            except PlatformToolError as error:
                assert GUARDED and error.code == "MEMORY_DISABLED"
            else:
                assert not GUARDED
            await session.rollback()
            print(
                "PASS direct remember() check while user's memory enabled. Blocked =",
                GUARDED,
            )
    finally:
        await engine.dispose()


def run(pg, folder, model, url, effects, marker, token):
    password, consumer = [secrets.token_urlsafe(24) for _ in range(2)]
    env = {"ORCHMESH_MCP_TRUSTED_ORIGINS": dump([url.rsplit("/", 1)[0]])}
    sc = model.scenario
    dsn, db = connect(*pg)
    with db, api(folder, model, password, dsn, overrides=env) as author:
        asyncio.run(register(dsn, consumer))
        mid = author(
            "mcp", name="journal", url=url, token=token, tool_loading="on-demand"
        )["id"]
        assert author(f"mcp/{mid}/probe", id=mid)["ok"]
        author.client.put(
            f"mcp/{mid}/state", json={"id": mid, "enabled": False}
        ).raise_for_status()
        aid = author(
            "context/knowledge", title="rates", content="quote PUBLISHED_FACT"
        )["id"]
        author("context/knowledge", title="draft", content="quote UNPUBLISHED_FACT")
        author("context/memory", content="AUTHOR_ONLY")
        bound = [{"id": mid}]
        sc.child = publish(
            author,
            "child",
            {
                "name": "Lookup",
                "instructions": "LOOKUP_RULE",
                "tools": [],
                "knowledge_ids": [aid],
                "mcps": bound,
            },
        )
        parent = publish(author, "parent", PARENT)
        with sign_in(author, consumer) as user:
            assert not user.get("mcp")
            gallery = dump(user.get("agents"))
            verify(
                gallery,
                ["PUBLISHED_FACT", "LOOKUP_RULE"],
                ["UNPUBLISHED_FACT", "AUTHOR_ONLY"],
            )
            assert token not in gallery
            print("PASS second account sees published instructions and knowledge")
            user("context/knowledge", title="personal", content="quote USER_PRIVATE")
            for agent, note in [
                (None, "GENERAL_MARK"),
                (parent, "PARENT_ONLY"),
                (sc.child, "CHILD_ONLY"),
            ]:
                user("context/memory", content=note, agent_id=agent)
            cid = user("conversations", agent_id=parent)["id"]
            for name in ["only-parent.txt", "shared.txt"]:
                r = user.client.post(
                    f"conversations/{cid}/inputs",
                    files={"file": (name, b"RAW_CONTENT", "text/plain")},
                )
                r.raise_for_status()
                sc.shared = r.json()["id"]
            _, past = user.start("HISTORY_ONLY", "past", cid)
            user.wait(cid, past)
            _, root = user.start("MAIN_REQUEST", "new", cid)
            user.wait(cid, root, "waiting")
            sub = until(
                lambda: next((t for t in user.tasks(cid) if t["questions"]), None),
                "paused child",
            )
            q = sub["questions"][0]
            user.wait(cid, sub["id"], "waiting")
            verify(
                sc.start,
                [
                    "HISTORY_ONLY",
                    "ANALYST_RULE",
                    "PARENT_ONLY",
                    "GENERAL_MARK",
                    "only-parent.txt",
                    "shared.txt",
                ],
                ["CHILD_ONLY", "AUTHOR_ONLY", "RAW_CONTENT"],
            )
            verify(
                sc.first,
                [
                    "CHILD_BRIEF",
                    "LOOKUP_RULE",
                    "shared.txt",
                ],
                [
                    "HISTORY_ONLY",
                    "MAIN_REQUEST",
                    "PARENT_ONLY",
                    "AUTHOR_ONLY",
                    "only-parent.txt",
                    "PUBLISHED_FACT",
                    "ANALYST_RULE",
                    "RAW_CONTENT",
                ],
            )
            assert "start_agent_task" in tool_names(
                sc.start
            ) and "search_tools" not in tool_names(sc.start)
            for label in ("GENERAL_MARK", "CHILD_ONLY"):
                assert (label in dump(sc.first)) != GUARDED
            assert "search_tools" in tool_names(sc.first)
            assert ("remember_preference" in tool_names(sc.first)) != GUARDED
            assert {"start_agent_task", REMOTE}.isdisjoint(tool_names(sc.first))
            print(
                "PASS selected file, distinct prompts, history and preferences",
                "guarded =",
                GUARDED,
            )
            verify(
                sc.pause,
                ["PUBLISHED_FACT", marker],
                ["USER_PRIVATE", "UNPUBLISHED_FACT"],
            )
            assert effects == ["SYNTHETIC"]
            saved = any(
                note["agent_id"] == sc.child
                and note["content"] == "NOTE_FROM_DELEGATION"
                for note in user.get("context/memory")
            )
            assert saved != GUARDED
            print(
                "PASS publisher MCP with default off. Child note saved =",
                saved,
            )
            asyncio.run(check_dispatch(dsn))
            user.client.put(
                "memory-settings", json={"enabled": False}
            ).raise_for_status()
    docker("kill", pg[0])
    docker("start", pg[0])
    dsn, db = connect(*pg)
    with (
        db,
        api(folder, model, password, dsn, overrides=env) as author,
        sign_in(author, consumer) as user,
    ):
        assert user.wait(cid, sub["id"], "waiting")["questions"] == [q]
        user(
            f"tasks/{sub['id']}/answers",
            pause_id=q["pauseId"],
            call_id="city",
            answer={"answers": [{"id": "city", "custom": "EAST_ONLY"}]},
        )
        assert user.wait(cid, root)["result"] == "DONE"
        verify(sc.resume, ["EAST_ONLY", marker])
        verify(
            sc.end,
            ["FINAL_SUMMARY"],
            [
                "EAST_ONLY",
                "CHILD_ONLY",
                "PUBLISHED_FACT",
                "NOTE_FROM_DELEGATION",
            ],
        )
        assert effects == ["SYNTHETIC"]
        for body in (sc.resume, sc.end):
            verify(body, no=["GENERAL_MARK", "PARENT_ONLY", "CHILD_ONLY"])
            assert "remember_preference" not in tool_names(body)
        assert "GENERAL_MARK" in dump(user.get(f"tasks/{past}/effective-prompt"))
        assert (marker in dump(sc.end)) == ECHO
        print(
            "PASS memory off, old prompt intact, one effect. Echoed receipt =",
            ECHO,
        )
        publish(author, "second", {**PARENT, "mcps": bound}, parent)
        assert (
            user.wait(*user.start("UPGRADE_CHECK", "upgraded", cid))["result"]
            == "UPDATED"
        )
        verify(
            sc.upgrade,
            ["HISTORY_ONLY", "only-parent.txt", "FINAL_SUMMARY"],
            ["GENERAL_MARK", "PARENT_ONLY", "CHILD_ONLY"],
        )
        assert "search_tools" in tool_names(sc.upgrade)
        assert (marker in dump(sc.upgrade)) == ECHO
        print("PASS same conversation, new connector and old history/files")
        user.client.put("memory-settings", json={"enabled": True}).raise_for_status()
        assert (
            user.wait(*user.start("FRESH_DIRECT", "direct", agent_id=sc.child))[
                "result"
            ]
            == "DIRECT"
        )
        verify(
            sc.direct,
            ["CHILD_ONLY", "GENERAL_MARK"],
            ["PARENT_ONLY", "AUTHOR_ONLY"],
        )
        assert ("NOTE_FROM_DELEGATION" in dump(sc.direct)) != GUARDED
        assert "remember_preference" in tool_names(sc.direct)
        assert token not in dump(model.requests)
        print(
            "PASS expected direct chat memory. Synthetic token absent from all",
            len(model.requests),
            "requests",
        )


if __name__ == "__main__":
    credential = secrets.token_urlsafe(24)
    with (
        database() as pg,
        tempfile.TemporaryDirectory() as folder,
        protected_journal(credential) as (url, effects, release, marker),
        model_server(Scenario()) as model,
    ):
        run(pg, Path(folder), model, url, effects, marker, credential)
