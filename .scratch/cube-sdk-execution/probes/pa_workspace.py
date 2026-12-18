"""Disposable DBOS + Pydantic AI workspace probe. No VM, host shell or real model."""

import asyncio
import logging
import os
import sys
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
sys.path.append(str(ROOT / "apps/server/.venv/lib/python3.12/site-packages"))
from dbos import DBOS
from platform_recovery import connect, database
from pydantic_ai import Agent
from pydantic_ai.capabilities.abstract import AbstractCapability
from pydantic_ai.durable_exec.dbos import DBOSDurability
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.workspaces import CommandResult, FileEntry, WorkspaceRef
from pydantic_ai_harness import FileSystem, Shell

events = []
disks = {}
names = ["write_file", "edit_file", "read_file", "find_files", "search_files"]


class Backend:
    """Only one directory and flat files. Allocation is counted, never performed."""

    def __init__(self, ref, logical):
        self.ref = ref
        self.logical = logical

    def acquire(self):
        if self.ref is None:
            self.ref = WorkspaceRef(provider="mock", id=f"vm-{len(disks)}")
        if self.ref.id not in disks:
            events.append("allocate:" + self.ref.id)
            disks[self.ref.id] = {}
        return disks[self.ref.id]

    async def working_dir(self):
        if os.getenv("WS_TRACE"):
            import traceback

            print(
                " > ".join(
                    f"{Path(f.filename).name}:{f.lineno} {f.name}"
                    for f in traceback.extract_stack()[-10:]
                )
            )
        events.append("working_dir")
        if not self.logical:
            self.acquire()
        return "/workspace"

    async def realpath(self, path):
        return path

    async def read_bytes(self, path):
        events.append("read")
        d = self.acquire()
        if path not in d:
            raise FileNotFoundError(path)
        return d[path]

    async def write_bytes(self, path, data):
        events.append("write")
        self.acquire()[path] = data

    async def exists(self, path):
        return path == "/workspace" or path in self.acquire()

    async def stat(self, path):
        if not await self.exists(path):
            raise FileNotFoundError(path)
        directory = path == "/workspace"
        return FileEntry(
            name=PurePosixPath(path).name,
            path=path,
            is_dir=directory,
            size=None if directory else len(self.acquire()[path]),
        )

    async def list_dir(self, path):
        assert path == "/workspace"
        return [await self.stat(f) for f in self.acquire()]

    async def make_dir(self, path):
        assert path == "/workspace"

    async def remove(self, path):
        del self.acquire()[path]


class CommandBackend(Backend):
    async def run(self, command, **kwargs):
        # Only simulate the backend boundary. Never forward commands to the host.
        assert "probe-command" in str(command)
        self.acquire()
        events.append("mock_command")
        return CommandResult(exit_code=0, stdout="mock-receipt", stderr="")


class Provider(AbstractCapability):
    def get_workspace(self, ctx, *, ref):
        key = ctx.deps
        logical = key.startswith("task")
        if logical:
            expected = WorkspaceRef(provider="mock", id=key)
            if ref is not None and ref != expected:
                raise ValueError("cross-task ref refused")
            ref = expected
        return (CommandBackend if key == "task-command" else Backend)(ref, logical)


def model(messages, info):
    parts = [p for m in messages for p in m.parts]
    prompt = next(p.content for p in reversed(parts) if isinstance(p, UserPromptPart))
    events.append("model")
    assert {t.name for t in info.function_tools} == (
        set()
        if prompt == "bare"
        else set(names) | ({"run_command"} if prompt == "cmd" else set())
    )

    def done():
        return ModelResponse(parts=[TextPart("ok")])

    if prompt in ("chat", "bare"):
        return done()
    seen = [str(p.content) for p in parts if isinstance(p, ToolReturnPart)]
    if prompt == "cmd":
        if not seen:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "run_command",
                        {"command": "echo probe-command"},
                        tool_call_id="cmd",
                    )
                ]
            )
        assert "mock-receipt" in seen[-1], seen[-1]
        return done()
    if prompt == "resume":
        if len(seen) == 6:
            assert "pear" in seen[-1], seen[-1]
            return done()
        return ModelResponse(
            parts=[ToolCallPart("read_file", {"path": "a.txt"}, tool_call_id="last")]
        )
    assert prompt == "tools"
    calls = [
        {"path": "a.txt", "content": "apple"},
        {"path": "a.txt", "old_text": "apple", "new_text": "pear"},
        {"path": "a.txt"},
        {"pattern": "*.txt"},
        {"pattern": "pear"},
    ]
    if len(seen) == 5:
        assert "pear" in seen[2] and "a.txt" in seen[3] and "a.txt" in seen[4], seen
        return done()
    i = len(seen)
    assert isinstance(parts[-1], (UserPromptPart, ToolReturnPart)), repr(parts[-1])
    return ModelResponse(parts=[ToolCallPart(names[i], calls[i], tool_call_id=f"f{i}")])


def agent(durable):
    return Agent(
        FunctionModel(model),
        name="ws_durable" if durable else "ws_plain",
        deps_type=str,
        capabilities=[
            Provider(),
            FileSystem(tools=names),
            *(
                [DBOSDurability(parallel_execution_mode="sequential")]
                if durable
                else []
            ),
        ],
    )


async def case(a, key, prompt, **kwargs):
    events.clear()
    r = await a.run(prompt, deps=key, **kwargs)
    assert r.output == "ok"
    print(a.name, key, prompt, events, flush=True)
    return r


@DBOS.workflow()
async def check():
    await case(bare_durable, "eager", "bare")
    assert events.index("allocate:vm-0") < events.index("model")
    await case(durable, "eager", "chat")
    assert events.index("allocate:vm-1") < events.index("model")
    await case(durable, "task-chat", "chat")
    assert "task-chat" not in disks
    result = await case(durable, "task-one", "tools")
    assert disks["task-one"] == {"/workspace/a.txt": b"pear"}
    assert events.count("allocate:task-one") == 1
    assert events.index("model") < events.index("allocate:task-one")
    second = await case(
        durable,
        "task-one",
        "resume",
        message_history=result.all_messages(),
        workspace=result.workspace.ref,
    )
    assert not any(e.startswith("allocate") for e in events)
    await case(
        durable,
        "task-two",
        "chat",
        message_history=second.all_messages(),
        workspace="new",
    )
    assert "task-two" not in disks
    await case(with_shell, "task-command", "cmd")
    assert events.count("mock_command") == 1
    assert events.index("model") < events.index("allocate:task-command")
    return "pass"


async def main():
    global durable, bare_durable, with_shell
    await case(
        Agent(
            FunctionModel(model), name="bare", deps_type=str, capabilities=[Provider()]
        ),
        "eager",
        "bare",
    )
    assert not disks
    await case(agent(False), "eager", "chat")
    assert events.index("allocate:vm-0") < events.index("model")
    disks.clear()
    with tempfile.TemporaryDirectory() as temp, database() as (box, pw):
        os.chdir(temp)
        dsn, conn = connect(box, pw)
        conn.close()
        DBOS(
            config={
                "name": "pa-workspace",
                "application_version": "ws-1",
                "system_database_url": dsn,
                "enable_otlp": False,
                "log_level": "ERROR",
            }
        )
        durable = agent(True)
        with_shell = Agent(
            FunctionModel(model),
            name="six_tools",
            deps_type=str,
            capabilities=[
                Provider(),
                FileSystem(tools=names),
                Shell(tools=["run_command"]),
                DBOSDurability(parallel_execution_mode="sequential"),
            ],
        )
        bare_durable = Agent(
            FunctionModel(model),
            name="bare_durable",
            deps_type=str,
            capabilities=[
                Provider(),
                DBOSDurability(parallel_execution_mode="sequential"),
            ],
        )
        DBOS.launch()
        try:
            print(await check())
        finally:
            await asyncio.to_thread(DBOS.destroy, workflow_completion_timeout_sec=0)


if __name__ == "__main__":
    logging.disable(logging.INFO)
    asyncio.run(main())
