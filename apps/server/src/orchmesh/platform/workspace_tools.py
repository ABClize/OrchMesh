"""Typed file tools, bound Skill inspection and immutable task delivery."""

import asyncio
import base64
import fnmatch
import json
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import CallDeferred, ModelRetry, RunContext
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai.workspaces import Workspace, WorkspaceError
from pydantic_ai_harness.file_system import FileSystemToolset
from pydantic_core import SchemaError, SchemaValidator, core_schema

from ..logging import failure
from ..storage import Operation
from . import artifacts, workfiles
from .coordination import authorized
from .dependencies import RunDeps, operation_key
from .operations import acknowledged, check_receipt, intent, local_receipt, record
from .sandboxes import check_execution
from .skill_runtime import skill_runtime_guidance
from .skills import bound_packages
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

    async def skill(self, session, bindings, files, path):
        if path not in files:
            raise ValueError("Not found")
        text = self.excerpt(base64.b64decode(files[path], validate=True))
        if self.offset == 1 and path.endswith("/SKILL.md"):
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


@dataclass(frozen=True)
class _Search:
    pattern: str
    content: bool
    include_glob: str | None = None

    async def skill(self, session, bindings, files, path):
        match = (
            SchemaValidator(core_schema.str_schema(pattern=self.pattern))
            if self.content
            else None
        )
        hits = []
        for filename, value in sorted(files.items()):
            if not PurePosixPath(filename).is_relative_to(path):
                continue
            if match is None:
                if fnmatch.fnmatchcase(filename, self.pattern):
                    hits.append(filename)
            elif fnmatch.fnmatchcase(filename, self.include_glob or "*"):
                text = base64.b64decode(value, validate=True).decode(errors="replace")
                for i, line in enumerate(text.splitlines(), 1):
                    if match.isinstance_python(line):
                        hits.append(f"{filename}:{i}:{line[:500]}")
                        if len(hits) >= 100:
                            break
            if len(hits) >= 100:
                break
        return "\n".join(hits)[:32000] or "No matches"

    async def inputs(self, ws: Workspace, path: str):
        command = ["/usr/bin/rg", "--no-config", "--hidden"]
        if self.content:
            if self.include_glob:
                command += ["--glob", self.include_glob]
            command += ["-n", "-m", "100", "-e", self.pattern]
        else:
            command += ["--files", "--glob", self.pattern]
        result = await ws.run([*command, "--", path], timeout=15)
        if result.exit_code not in (0, 1):
            raise ValueError("Invalid search path")
        return result.stdout[:32000] or "No matches"

    async def local(self, ws: Workspace, path: str):
        helper = _filesystem()
        if self.content:
            result = await helper.search_files(
                self.pattern,
                path=path,
                include_glob=self.include_glob,
                workspace=ws.backend,
            )
        else:
            result = await helper.find_files(
                self.pattern, path=path, workspace=ws.backend
            )
        return result[:32000]


async def _inspect(ctx: RunContext[RunDeps], path: str, query: _Read | _Search):
    app, token = ctx.deps.app, ctx.deps.turn.token
    directory = isinstance(query, _Search)
    with _file_errors():
        if ".." in PurePosixPath(path).parts or "\0" in path:
            raise ValueError("Invalid path")
        async with app.db.sessions.begin() as session:
            task = await authorized(session, token)
            # Reads never write receipts, so an existing key belongs to a
            # different operation and cannot be accepted as this call.
            if await session.get(Operation, (task.id, operation_key(ctx))):
                raise ValueError("Operation identity conflict")
            bindings = task.definition.get("skills", [])
            if (
                directory
                and path == "."
                and "execution" not in task.definition.get("tools", [])
            ):
                path = "/skills"
            if bindings and (path == "/skills" or path.startswith("/skills/")):
                files = {}
                for rev in await bound_packages(session, bindings):
                    prefix = "/skills/" + rev.definition["name"] + "/"
                    files.update({prefix + k: v for k, v in rev.files.items()})
                return await query.skill(session, bindings, files, path)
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
    return await _inspect(ctx, path, _Search(pattern, content=False))


async def grep(
    ctx: RunContext[RunDeps],
    pattern: Pattern,
    path: FilePath = ".",
    include_glob: Annotated[str, Field(max_length=512)] | None = None,
):
    """Regex text search. Optionally narrow by path and include_glob."""
    return await _inspect(
        ctx, path, _Search(pattern, content=True, include_glob=include_glob)
    )


async def _prior(ctx: RunContext[RunDeps], key: str, name: str, args: dict):
    """Verify authority and reuse a receipt before opening a VM."""
    app, token = ctx.deps.app, ctx.deps.turn.token
    async with app.db.sessions.begin() as session:
        task = await authorized(session, token)
        check_execution(task)
        if existing := await session.get(Operation, (task.id, key)):
            saved = check_receipt(existing, name, args)
            if saved is None:
                raise CallDeferred(metadata={"operation_id": key})
            return saved
        return await acknowledged(session, task.id, name, args)


async def _mutate(
    ctx: RunContext[RunDeps],
    name: str,
    args: dict,
    apply: Callable[[Workspace], Awaitable],
):
    app, token = ctx.deps.app, ctx.deps.turn.token
    key = operation_key(ctx)
    with _file_errors():
        if saved := await _prior(ctx, key, name, args):
            return saved["result"]
        async with app.sandboxes.workspace(token) as ws:
            # Reserve the write only once the guest is available. After this
            # commit any missing result requires explicit review on replay.
            async with app.db.sessions.begin() as session:
                task = await authorized(session, token)
                check_execution(task)
                saved = await intent(session, task, key, name, args)
                if saved is not None:
                    return saved["result"]
            try:
                async with asyncio.timeout(args.get("timeout", 60) + 15):
                    result = await apply(ws)
                    sync = await ws.run(["/usr/bin/sync"], timeout=8)
                    if sync.exit_code:
                        raise WorkspaceError("Cannot sync task disk")
            except ModelRetry:
                result = {
                    "error": "INVALID_EDIT",
                    "message": "请用 read 核对路径、内容和 expected_hash 后修正。",
                }
            except Exception as exc:
                failure("workspace.unknown", exc, task_id=token.task_id)
                raise CallDeferred(metadata={"operation_id": key}) from None
            return await record(app, token, key, name, args, result)


async def write(
    ctx: RunContext[RunDeps],
    path: FilePath,
    content: Annotated[str, Field(max_length=512000)],
    expected_hash: ExpectedHash | None = None,
):
    """Write a text file in /workspace. Use expected_hash for replacement."""
    with _file_errors():
        relative = workfiles.workspace_path(path)

    async def apply(ws: Workspace):
        helper = _filesystem()
        if "/" in relative:
            await helper.create_directory(
                relative.rsplit("/", 1)[0], workspace=ws.backend
            )
        return (
            await helper.write_file(
                relative, content, expected_hash=expected_hash, workspace=ws.backend
            )
        )[:32000]

    return await _mutate(ctx, "write", {"path": relative, "content": content}, apply)


async def edit(
    ctx: RunContext[RunDeps],
    path: FilePath,
    old_text: Annotated[str, Field(min_length=1, max_length=256000)],
    new_text: Annotated[str, Field(max_length=256000)],
    expected_hash: ExpectedHash | None = None,
):
    """Replace one unique text fragment in /workspace. Use expected_hash from read."""
    with _file_errors():
        relative = workfiles.workspace_path(path)

    async def apply(ws: Workspace):
        return (
            await _filesystem().edit_file(
                relative,
                old_text,
                new_text,
                expected_hash=expected_hash,
                workspace=ws.backend,
            )
        )[:32000]

    return await _mutate(
        ctx,
        "edit",
        {"path": relative, "old_text": old_text, "new_text": new_text},
        apply,
    )


async def run_command(
    ctx: RunContext[RunDeps],
    command: Annotated[str, Field(min_length=1, max_length=64000)],
    timeout: Annotated[int, Field(strict=True, ge=1, le=300)] = 60,
):
    """Run a finite Bash command in this task's /workspace.

    Python, Node and build tools are installed. Network is restricted.
    No background services.
    """

    async def apply(ws: Workspace):
        result = await ws.run(
            ["/bin/bash", "--noprofile", "--norc", "-c", command], timeout=timeout
        )
        return {
            "exit_code": result.exit_code,
            "stdout": result.stdout[:32000],
            "stderr": result.stderr[:16000],
            "truncated": len(result.stdout) > 32000 or len(result.stderr) > 16000,
        }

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
                session.add(local_receipt(task, key, "present", args, result))
            return result
