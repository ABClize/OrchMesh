"""Typed file tools, bound Skill inspection and immutable task delivery."""

import asyncio
import base64
import fnmatch
import json
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import islice
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import CallDeferred, ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.workspaces import Workspace, WorkspaceError
from pydantic_ai_harness.file_system import FileSystemToolset
from pydantic_core import SchemaError, SchemaValidator, core_schema
from sqlalchemy.ext.asyncio import AsyncSession

from ..logging import failure
from ..storage import Conversation, Operation, Task
from . import artifacts, workfiles
from .authoring import agent_author
from .coordination import authorized
from .dependencies import RunDeps, operation_key
from .operations import (
    OperationConflict,
    apply_local,
    before_write,
    begin_effect,
    record_evidence,
)
from .sandboxes import check_execution
from .skill_runtime import skill_runtime_guidance
from .skills import bound_packages, require_skills
from .tool_errors import PlatformToolError

FilePath = Annotated[str, Field(min_length=1, max_length=4096)]
Pattern = Annotated[str, Field(min_length=1, max_length=512)]
ExpectedHash = Annotated[str, Field(max_length=128)]


class Deliverable(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    path: FilePath
    description: Annotated[str, Field(max_length=1024)] | None = None


def register(group: FunctionToolset[RunDeps], *, execution: bool) -> None:
    for search in (glob, grep):
        description = None if execution else f"{search.__doc__} Bound /skills only."
        group.add_function(search, description=description)
    if execution:
        group.add_function(write)
        group.add_function(edit)
        group.add_function(run_command)
        group.add_function(present)


@contextmanager
def _file_errors() -> Iterator[None]:
    try:
        yield
    except PlatformToolError:
        raise
    except (ModelRetry, SchemaError, WorkspaceError, OSError, ValueError):
        raise PlatformToolError(
            "INVALID_FILE_REQUEST",
            "操作未完成。请核对路径、文件类型、内容、匹配模式和大小限制。",
        ) from None


def _filesystem() -> FileSystemToolset:
    # Harness caches resolved paths per backend. Scope them to this operation.
    return FileSystemToolset(
        allowed_patterns=["**"],
        denied_patterns=[],
        max_read_lines=2000,
        max_read_chars=32000,
        max_list_results=200,
        max_search_results=100,
        max_find_results=100,
    )


@dataclass(frozen=True)
class _Read:
    offset: int
    limit: int

    def excerpt(self, data: bytes) -> str:
        start = self.offset - 1
        lines = data.decode().splitlines()[start : start + self.limit]
        return "\n".join(
            f"{i}\t{line[:2000]}" for i, line in enumerate(lines, self.offset)
        )[:32000]

    async def skill(
        self, session: AsyncSession, task: Task, files: dict[str, str], path: str
    ) -> str:
        if path not in files:
            raise ValueError("Not found")
        text = self.excerpt(base64.b64decode(files[path], validate=True))
        if self.offset == 1 and path.endswith("/SKILL.md"):
            conversation = await session.get(Conversation, task.conversation_id)
            if not agent_author(task, conversation):
                return text
            bindings = task.definition.get("skills", [])
            for note in await skill_runtime_guidance(session, bindings):
                if path == note["resource_base"] + "/SKILL.md":
                    return json.dumps(note, ensure_ascii=False) + "\n\n" + text
        return text

    async def inputs(self, ws: Workspace, path: str):
        # Resolve only the image-owned /inputs alias. The reader rejects all
        # other symlinks, including any below this canonical grant path.
        data = await workfiles.read_guest(ws, "/mnt/grants" + path, 20 * 1024**2)
        return self.excerpt(data)

    async def local(self, ws: Workspace, path: str):
        result = await _filesystem().read_file(
            path, offset=self.offset, limit=self.limit, workspace=ws.backend
        )
        if isinstance(result, list):
            return [x for x in result if isinstance(x, str)] + [
                "Binary file. Use run_command to inspect."
            ]
        return result[:32000]


async def _search_inputs(ws: Workspace, path: str, *flags: str) -> str:
    command = ["/usr/bin/rg", "--no-config", "--hidden", *flags, "--", path]
    result = await ws.run(command, timeout=15)
    if result.exit_code not in (0, 1):
        raise ValueError("Invalid search path")
    return result.stdout[:32000] or "No matches"


@dataclass(frozen=True)
class _Glob:
    pattern: str

    def matches(self, files: Iterator[tuple[str, str]]) -> Iterator[str]:
        for filename, _ in files:
            if fnmatch.fnmatchcase(filename, self.pattern):
                yield filename

    async def inputs(self, ws: Workspace, path: str) -> str:
        return await _search_inputs(ws, path, "--files", "--glob", self.pattern)

    async def local(self, ws: Workspace, path: str) -> str:
        result = await _filesystem().find_files(
            self.pattern, path=path, workspace=ws.backend
        )
        return result[:32000]


@dataclass(frozen=True)
class _Grep:
    pattern: str
    include_glob: str | None

    def matches(self, files: Iterator[tuple[str, str]]) -> Iterator[str]:
        match = SchemaValidator(core_schema.str_schema(pattern=self.pattern))
        for filename, value in files:
            if not fnmatch.fnmatchcase(filename, self.include_glob or "*"):
                continue
            text = base64.b64decode(value, validate=True).decode(errors="replace")
            for i, line in enumerate(text.splitlines(), 1):
                if match.isinstance_python(line):
                    yield f"{filename}:{i}:{line[:500]}"

    async def inputs(self, ws: Workspace, path: str) -> str:
        flags = ["--glob", self.include_glob] if self.include_glob else []
        return await _search_inputs(
            ws, path, *flags, "-n", "-m", "100", "-e", self.pattern
        )

    async def local(self, ws: Workspace, path: str) -> str:
        result = await _filesystem().search_files(
            self.pattern,
            path=path,
            include_glob=self.include_glob,
            workspace=ws.backend,
        )
        return result[:32000]


async def _inspect(ctx: RunContext[RunDeps], path: str, query: _Read | _Glob | _Grep):
    app, token = ctx.deps.app, ctx.deps.turn.token
    directory = not isinstance(query, _Read)
    with _file_errors():
        if ".." in PurePosixPath(path).parts or "\0" in path:
            raise ValueError("Invalid path")
        async with app.db.sessions.begin() as session:
            task = await authorized(session, token)
            # Reads never write receipts, so an existing key belongs to a
            # different operation and cannot be accepted as this call.
            if await session.get(Operation, (task.id, operation_key(ctx))):
                raise OperationConflict()
            bindings = task.definition.get("skills", [])
            if (
                directory
                and path == "."
                and "execution" not in task.definition.get("tools", [])
            ):
                path = "/skills"
            if bindings and (path == "/skills" or path.startswith("/skills/")):
                await require_skills(session, task)
                files: dict[str, str] = {}
                for rev in await bound_packages(session, bindings):
                    prefix = "/skills/" + rev.definition["name"] + "/"
                    files.update({prefix + k: v for k, v in rev.files.items()})
                if isinstance(query, _Read):
                    return await query.skill(session, task, files, path)
                hits = query.matches(
                    (name, value)
                    for name, value in sorted(files.items())
                    if PurePosixPath(name).is_relative_to(path)
                )
                return "\n".join(islice(hits, 100))[:32000] or "No matches"
            check_execution(task)
        inputs = path == "/inputs" or path.startswith("/inputs/")
        if not inputs:
            path = workfiles.workspace_path(path, directory=directory)
        async with app.sandboxes.workspace(token) as ws, asyncio.timeout(60):
            return (
                await query.inputs(ws, path) if inputs else await query.local(ws, path)
            )


async def read(
    ctx: RunContext[RunDeps],
    path: FilePath,
    offset: Annotated[int, Field(strict=True, ge=1)] = 1,
    limit: Annotated[int, Field(strict=True, ge=1, le=2000)] = 500,
):
    """Read from line offset (1-based), including /skills/name/SKILL.md."""
    return await _inspect(ctx, path, _Read(offset, limit))


async def glob(ctx: RunContext[RunDeps], pattern: Pattern, path: FilePath = "."):
    """Find files by glob, optionally under path."""
    return await _inspect(ctx, path, _Glob(pattern))


async def grep(
    ctx: RunContext[RunDeps],
    pattern: Pattern,
    path: FilePath = ".",
    include_glob: Annotated[str, Field(max_length=512)] | None = None,
):
    """Regex text search. Optionally narrow by path and include_glob."""
    return await _inspect(ctx, path, _Grep(pattern, include_glob))


async def _prior(ctx: RunContext[RunDeps], key: str, name: str, args: dict):
    """Verify authority and reuse a receipt before opening a guest."""
    app, token = ctx.deps.app, ctx.deps.turn.token
    async with app.db.sessions.begin() as session:
        task = await authorized(session, token)
        check_execution(task)
        return await before_write(session, task.id, key, name, args)


async def _mutate(
    ctx: RunContext[RunDeps],
    name: str,
    args: dict,
    apply: Callable[[Workspace], Awaitable],
):
    app, token = ctx.deps.app, ctx.deps.turn.token
    key = operation_key(ctx)
    if saved := await _prior(ctx, key, name, args):
        return saved["result"]
    async with app.sandboxes.workspace(token) as ws:
        # Reserve only after opening the guest. After commit, a missing
        # result requires review, including a failure during sync.
        async with app.db.sessions.begin() as session:
            task = await authorized(session, token)
            check_execution(task)
            saved = await begin_effect(session, task, key, name, args)
            if saved is not None:
                return saved["result"]
        try:
            async with asyncio.timeout(args.get("timeout", 60) + 15):
                result = await apply(ws)
                sync = await ws.run(["/usr/bin/sync"], timeout=8)
                if sync.exit_code:
                    raise WorkspaceError("Cannot sync task disk")
        except Exception as exc:
            failure("workspace.unknown", exc, task_id=token.task_id)
            raise CallDeferred(metadata={"operation_id": key}) from None
        return await record_evidence(app, token, key, name, args, result)


async def _change_text(
    ctx: RunContext[RunDeps], name: Literal["write", "edit"], path: str, **fields
):
    with _file_errors():
        relative = workfiles.workspace_path(path)
    # Feed the same full request, including the file version, to the
    # receipt check and the Harness tool that enforces the precondition.
    args = {"path": relative, **fields}

    async def apply(ws: Workspace):
        helper = _filesystem()
        try:
            if name == "write":
                # Harness checks the hash of existing files only. A guarded
                # replacement must not recreate a deleted target.
                if args["expected_hash"] is not None:
                    if not await ws.exists(relative):
                        raise ModelRetry("Missing target")
                elif "/" in relative:
                    await helper.create_directory(
                        relative.rsplit("/", 1)[0], workspace=ws.backend
                    )
                result = await helper.write_file(workspace=ws.backend, **args)
            else:
                result = await helper.edit_file(workspace=ws.backend, **args)
        except ModelRetry:
            # Only Harness file validation can yield a correctable refusal.
            return {
                "error": "INVALID_EDIT",
                "message": "文件未写入。请用 read 核对路径、内容和 expected_hash。",
            }
        return result[:32000]

    return await _mutate(ctx, name, args, apply)


async def write(
    ctx: RunContext[RunDeps],
    path: FilePath,
    content: Annotated[str, Field(max_length=512000)],
    expected_hash: ExpectedHash | None = None,
):
    """Write a text file in /workspace. Use expected_hash for replacement."""
    return await _change_text(
        ctx, "write", path, content=content, expected_hash=expected_hash
    )


async def edit(
    ctx: RunContext[RunDeps],
    path: FilePath,
    old_text: Annotated[str, Field(min_length=1, max_length=256000)],
    new_text: Annotated[str, Field(max_length=256000)],
    expected_hash: ExpectedHash | None = None,
):
    """Replace one unique text fragment in /workspace. Use expected_hash from read."""
    return await _change_text(
        ctx,
        "edit",
        path,
        old_text=old_text,
        new_text=new_text,
        expected_hash=expected_hash,
    )


async def run_command(
    ctx: RunContext[RunDeps],
    command: Annotated[str, Field(min_length=1, max_length=64000)],
    timeout: Annotated[int, Field(strict=True, ge=1, le=300)] = 60,
):
    """Run a finite Bash command in this task's /workspace.

    Python, Node and build tools are installed. Network is restricted.
    No background services. A non-zero exit may still have changed files.
    """
    if "\0" in command:
        raise PlatformToolError("INVALID_COMMAND", "命令含空字符，本次未执行。")

    async def apply(ws: Workspace):
        result = await ws.run(
            ["/bin/bash", "--noprofile", "--norc", "-c", command], timeout=timeout
        )
        stdout, stderr = result.stdout[:32000], result.stderr[:16000]
        receipt = {
            "exit_code": result.exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "truncated": len(result.stdout) > 32000 or len(result.stderr) > 16000,
        }
        if result.exit_code:
            receipt["message"] = (
                "命令已执行，文件可能已经改变。先检查实际结果，不要自动重跑。"
            )
        # PostgreSQL JSONB cannot represent NUL. Preserve the exit receipt even
        # when a program writes binary data to a text stream.
        if "\0" in stdout or "\0" in stderr:
            receipt.update(
                stdout=stdout.replace("\0", "␀"),
                stderr=stderr.replace("\0", "␀"),
                nul_escaped=True,
            )
        return receipt

    return await _mutate(
        ctx, "run_command", {"command": command, "timeout": timeout}, apply
    )


async def present(
    ctx: RunContext[RunDeps],
    files: Annotated[list[Deliverable], Field(min_length=1, max_length=20)],
):
    """Deliver /workspace files as immutable downloads on success."""
    app, token = ctx.deps.app, ctx.deps.turn.token
    key = operation_key(ctx)
    with _file_errors():
        # Validate every path before a guest can be reserved or any file staged.
        items = [
            {
                **item.model_dump(exclude_none=True),
                "path": workfiles.workspace_path(item.path),
            }
            for item in files
        ]
        args = {"files": items}
        if saved := await _prior(ctx, key, "present", args):
            return saved["result"]
        async with app.sandboxes.workspace(token) as ws:
            result = await artifacts.capture(
                app.settings.data_dir.resolve(), ws, token.task_id, key, items
            )
            async with app.db.sessions.begin() as session:
                task = await authorized(session, token)
                check_execution(task)

                async def staged(_session, _task, _args):
                    return result

                return await apply_local(session, task, key, "present", args, staged)
