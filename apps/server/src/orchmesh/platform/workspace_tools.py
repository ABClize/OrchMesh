"""The six workspace tools and immutable file delivery."""

import asyncio
import base64
import fnmatch
import json
from pathlib import PurePosixPath

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import CallDeferred, ModelRetry
from pydantic_ai.workspaces import Workspace, WorkspaceError
from pydantic_ai_harness.file_system import FileSystemToolset
from pydantic_core import SchemaError, SchemaValidator, core_schema

from ..logging import failure
from ..storage import Operation
from . import artifacts, workfiles
from .coordination import Claim, authorized
from .operations import acknowledged, check_receipt, intent, local_receipt, record
from .sandboxes import check_execution
from .skill_runtime import skill_runtime_guidance
from .skills import bound_packages
from .tool_errors import PlatformToolError

MUTATIONS = {"write", "edit", "run_command"}


class Params(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Read(Params):
    path: str = Field(min_length=1, max_length=4096)
    offset: int = Field(default=1, ge=1)
    limit: int = Field(default=500, ge=1, le=2000)


class Find(Params):
    pattern: str = Field(min_length=1, max_length=512)
    path: str = Field(default=".", max_length=4096)


class Search(Find):
    include_glob: str | None = Field(default=None, max_length=512)


class Write(Params):
    path: str = Field(min_length=1, max_length=4096)
    content: str = Field(max_length=512000)
    expected_hash: str | None = Field(default=None, max_length=128)


class Edit(Params):
    path: str = Field(min_length=1, max_length=4096)
    old_text: str = Field(min_length=1, max_length=256000)
    new_text: str = Field(max_length=256000)
    expected_hash: str | None = Field(default=None, max_length=128)


class Run(Params):
    command: str = Field(min_length=1, max_length=64000)
    timeout: int = Field(default=60, ge=1, le=300)


class Deliverable(Params):
    path: str = Field(min_length=1, max_length=4096)
    description: str | None = Field(default=None, max_length=1024)


class Present(Params):
    files: list[Deliverable] = Field(min_length=1, max_length=20)


READ_TOOLS = {
    "read": (
        Read,
        "Read from line offset (1-based), including /skills/name/SKILL.md.",
    ),
    "glob": (Find, "Find files by glob, optionally under path."),
    "grep": (
        Search,
        "Regex text search. Optionally narrow by path and include_glob.",
    ),
}

WRITE_TOOLS = {
    "write": (
        Write,
        "Write a text file in /workspace. Use expected_hash for replacement.",
    ),
    "edit": (
        Edit,
        "Replace one unique text fragment in /workspace. Use expected_hash from read.",
    ),
    "run_command": (
        Run,
        "Run a finite Bash command in this task's /workspace. "
        "Python, Node and build tools are installed. Network is restricted. "
        "No background services.",
    ),
    "present": (
        Present,
        "Deliver /workspace files as immutable downloads on success.",
    ),
}


def catalog(execution: bool, has_skills: bool) -> list[dict]:
    items = READ_TOOLS | WRITE_TOOLS if execution else READ_TOOLS if has_skills else {}
    return [
        {
            "name": name,
            "description": desc + ("" if execution else " Bound /skills only."),
            "schema": schema.model_json_schema(),
            "workspace": True,
        }
        for name, (schema, desc) in items.items()
    ]


def excerpt(text: str, args: dict) -> str:
    first = args.get("offset", 1)
    lines = text.splitlines()
    return "\n".join(
        f"{i}\t{line[:2000]}"
        for i, line in enumerate(
            lines[first - 1 : first - 1 + args.get("limit", 500)], first
        )
    )[:32000]


def inspect_resources(files: dict[str, str], name: str, path: str, args: dict) -> str:
    if name == "read":
        if path not in files:
            raise ValueError("Not found")
        return excerpt(base64.b64decode(files[path], validate=True).decode(), args)
    pattern = args["pattern"]
    match = (
        SchemaValidator(core_schema.str_schema(pattern=pattern))
        if name == "grep"
        else None
    )
    hits = []
    for filename, value in sorted(files.items()):
        if not PurePosixPath(filename).is_relative_to(path):
            continue
        if match is None:
            if fnmatch.fnmatchcase(filename, pattern):
                hits.append(filename)
        elif fnmatch.fnmatchcase(filename, args.get("include_glob") or "*"):
            text = base64.b64decode(value, validate=True).decode(errors="replace")
            for i, line in enumerate(text.splitlines(), 1):
                if match.isinstance_python(line):
                    hits.append(f"{filename}:{i}:{line[:500]}")
                    if len(hits) >= 100:
                        break
        if len(hits) >= 100:
            break
    return "\n".join(hits)[:32000] or "No matches"


async def inspect_skill(session, task, name, path, args):
    files = {}
    bindings = task.definition.get("skills", [])
    for rev in await bound_packages(session, bindings):
        prefix = "/skills/" + rev.definition["name"] + "/"
        files.update({prefix + k: v for k, v in rev.files.items()})
    text = inspect_resources(files, name, path, args)
    if name == "read" and args.get("offset", 1) == 1 and path.endswith("/SKILL.md"):
        # Send platform-specific notes only with the first page of this exact
        # built-in. Preserve the original bundle and its line numbering.
        for note in await skill_runtime_guidance(session, bindings):
            if path == note["resource_base"] + "/SKILL.md":
                return json.dumps(note, ensure_ascii=False) + "\n\n" + text
    return text


async def input_tool(ws: Workspace, name: str, args: dict):
    path = args["path"]
    if name == "read":
        # Resolve only the image-owned /inputs alias. The reader rejects all
        # other symlinks, including any below this canonical grant path.
        data = await workfiles.read_guest(ws, "/mnt/grants" + path, 20 * 1024**2)
        return excerpt(data.decode(), args)
    command = ["/usr/bin/rg", "--no-config", "--hidden"]
    if name == "glob":
        command += ["--files", "--glob", args["pattern"]]
    else:
        if args.get("include_glob"):
            command += ["--glob", args["include_glob"]]
        command += ["-n", "-m", "100", "-e", args["pattern"]]
    result = await ws.run([*command, "--", path], timeout=15)
    if result.exit_code not in (0, 1):
        raise ValueError("Invalid search path")
    return result.stdout[:32000] or "No matches"


async def file_tool(ws: Workspace, name: str, args: dict):
    if name == "run_command":
        result = await ws.run(
            ["/bin/bash", "--noprofile", "--norc", "-c", args["command"]],
            timeout=args.get("timeout", 60),
        )
        return {
            "exit_code": result.exit_code,
            "stdout": result.stdout[:32000],
            "stderr": result.stderr[:16000],
            "truncated": len(result.stdout) > 32000 or len(result.stderr) > 16000,
        }
    path = args.get("path", ".")
    if name in READ_TOOLS and (path == "/inputs" or path.startswith("/inputs/")):
        return await input_tool(ws, name, args)
    helper = FileSystemToolset(
        allowed_patterns=["**"],
        denied_patterns=[],
        max_read_lines=2000,
        max_read_chars=32000,
        max_list_results=200,
        max_search_results=100,
        max_find_results=100,
    )
    method = {
        "read": helper.read_file,
        "write": helper.write_file,
        "edit": helper.edit_file,
        "glob": helper.find_files,
        "grep": helper.search_files,
    }[name]
    relative = workfiles.workspace_path(path, directory=name in ("glob", "grep"))
    if name == "write" and "/" in relative:
        await helper.create_directory(relative.rsplit("/", 1)[0], workspace=ws.backend)
    result = await method(
        **{**args, "path": relative},
        workspace=ws.backend,
    )
    if isinstance(result, list):
        return [x for x in result if isinstance(x, str)] + [
            "Binary file. Use run_command to inspect."
        ]
    return result[:32000]


async def invoke(service, token: Claim, name: str, args: dict, key: str):
    path = args.get("path", ".")
    try:
        if ".." in PurePosixPath(path).parts or "\0" in path:
            raise ValueError("Invalid path")
        async with service.db.sessions.begin() as session:
            task = await authorized(session, token)
            if name in READ_TOOLS:
                if (
                    name in ("glob", "grep")
                    and "execution" not in task.definition.get("tools", [])
                    and path == "."
                ):
                    path = "/skills"
                if path == "/skills" or path.startswith("/skills/"):
                    return await inspect_skill(session, task, name, path, args)
            check_execution(task)
            if existing := await session.get(Operation, (token.task_id, key)):
                if saved := check_receipt(existing, name, args):
                    return saved["result"]
                raise CallDeferred(metadata={"operation_id": key})
            if name in MUTATIONS and (
                saved := await acknowledged(session, task.id, name, args)
            ):
                return saved["result"]
            if name in {"read", "write", "edit", "grep", "glob"} and not (
                name in READ_TOOLS
                and (path == "/inputs" or path.startswith("/inputs/"))
            ):
                workfiles.workspace_path(path, directory=name in ("glob", "grep"))
        async with service.sandboxes.workspace(token) as ws:
            if name == "present":
                result = await artifacts.capture(
                    service.settings.data_dir.resolve(),
                    ws,
                    token.task_id,
                    key,
                    args["files"],
                )
                async with service.db.sessions.begin() as session:
                    task = await authorized(session, token)
                    session.add(local_receipt(task, key, name, args, result))
                return result
            if name not in MUTATIONS:
                async with asyncio.timeout(60):
                    return await file_tool(ws, name, args)
            async with service.db.sessions.begin() as session:
                task = await authorized(session, token)
                saved = await intent(session, task, key, name, args)
                if saved is not None:
                    return saved["result"]
            try:
                async with asyncio.timeout(args.get("timeout", 60) + 15):
                    result = await file_tool(ws, name, args)
                    sync = await ws.run(["/usr/bin/sync"], timeout=8)
                    if sync.exit_code:
                        raise WorkspaceError("Cannot sync task disk")
            except ModelRetry as exc:
                result = {"error": "INVALID_EDIT", "message": str(exc)[:1000]}
            except Exception as exc:
                failure("workspace.unknown", exc, task_id=token.task_id)
                raise CallDeferred(metadata={"operation_id": key}) from None
            return await record(service, token, key, name, args, result)
    except PlatformToolError:
        raise
    except (ModelRetry, SchemaError, WorkspaceError, OSError, ValueError):
        raise PlatformToolError(
            "INVALID_FILE_REQUEST",
            "操作未完成。请核对路径、文件类型、内容、匹配模式和大小限制。",
        ) from None
