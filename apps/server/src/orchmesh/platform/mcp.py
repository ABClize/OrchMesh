"""Private remote MCP catalog; DSH owns protocol and execution."""

import asyncio
import base64
import hashlib
import json
import os
import re
import signal
import uuid
from typing import Annotated, Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..storage import AgentDefinition, AgentVersion, McpServer, User


class McpBinding(BaseModel):
    id: str = Field(min_length=1, max_length=64)


class McpWrite(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    name: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,31}$")
    url: str = Field(min_length=1, max_length=4000)
    transport: Literal["streamable-http", "sse"] = "streamable-http"
    tool_loading: Literal["eager", "on-demand"] = "eager"
    token: SecretStr | None = None
    headers: dict[str, SecretStr] | None = None
    clear_credentials: bool = False

    @field_validator("url")
    @classmethod
    def remote_url(cls, value):
        try:
            parsed = urlsplit(value.strip())
            valid = (
                parsed.scheme in ("http", "https")
                and parsed.hostname
                and not parsed.username
                and not parsed.password
                and not parsed.fragment
                and parsed.port != 0
            )
        except ValueError:
            valid = False
        if not valid:
            raise ValueError("请输入有效的 HTTP(S) MCP 地址，凭据请填写在鉴权设置中")
        return value.strip()


class McpState(McpBinding):
    enabled: bool


def cipher(settings):
    key = hashlib.sha256((settings.secret() + ":mcp-config-v1").encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(settings, config):
    return cipher(settings).encrypt(json.dumps(config).encode()).decode()


def decrypt(settings, item):
    config = json.loads(cipher(settings).decrypt(item.encrypted_config.encode()))
    config.setdefault("transport", "streamable-http")
    config.setdefault("toolLoading", "eager")
    return config


async def owner_server(session, owner, identifier, *, lock=False):
    item = await session.get(
        McpServer, identifier, with_for_update=lock, populate_existing=True
    )
    if not item or item.owner_id != owner:
        raise HTTPException(404, "MCP 连接不存在")
    return item


async def read_server(session, settings, item):
    config = decrypt(settings, item)
    return {
        "id": item.id,
        "name": item.name,
        "url": config["url"],
        "transport": config["transport"],
        "tool_loading": config["toolLoading"],
        "enabled": item.enabled,
        "has_credentials": bool(config.get("headers")),
        "probe": item.last_probe,
    }


async def probe_connection(settings, config):
    process = await asyncio.create_subprocess_exec(
        "node",
        str(settings.runtime_dir / "mcp-probe.mjs"),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
        env={**os.environ, "DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1"},
    )
    try:
        output, _ = await asyncio.wait_for(
            process.communicate(json.dumps(config).encode()), 30
        )
    except BaseException:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await process.wait()
        raise
    if process.returncode:
        raise ValueError("MCP 连接失败，请检查地址和鉴权设置")
    return json.loads(output)


async def agent_mcp_choices(session, owner):
    """Configuration metadata is safe to show to the agent's editors and model."""
    rows = await session.scalars(
        select(McpServer).where(McpServer.owner_id == owner).order_by(McpServer.name)
    )
    return [
        {
            "id": item.id,
            "name": item.name,
            "orchmesh_enabled": item.enabled,
            "tools": [
                {"name": tool["name"], "description": tool.get("description", "")}
                for tool in (item.last_probe or {}).get("tools", [])
            ],
        }
        for item in rows
    ]


async def bound_servers(session, owner, bindings):
    identifiers = [binding["id"] for binding in bindings]
    if len(identifiers) != len(set(identifiers)):
        raise HTTPException(422, "不能重复绑定同一个 MCP 连接。")
    result = []
    for identifier in identifiers:
        item = await session.get(McpServer, identifier, populate_existing=True)
        if not item or item.owner_id != owner:
            raise HTTPException(
                422, "智能体绑定的 MCP 不存在或已删除，请由作者检查并重新选择。"
            )
        result.append(item)
    return result


async def freeze_agent_mcps(session, owner, bindings):
    return [
        {"id": item.id, "name": item.name}
        for item in await bound_servers(session, owner, bindings)
    ]


async def task_mcps(session, settings, owner, bindings=None):
    if bindings is not None:
        rows = await bound_servers(session, owner, bindings)
        return [
            {**decrypt(settings, item), "serverName": binding.get("name", item.name)}
            for item, binding in zip(rows, bindings, strict=True)
        ]
    rows = await session.scalars(
        select(McpServer)
        .where(
            McpServer.owner_id == owner,
            McpServer.enabled.is_(True),
        )
        .order_by(McpServer.name)
    )
    return [decrypt(settings, item) for item in rows]


async def agent_task_mcps(session, settings, task):
    if not task.agent_id:
        return await task_mcps(session, settings, task.owner_id)
    bindings = task.definition.get("mcps", [])
    if not bindings:
        return []
    # Only a trusted immutable agent version grants cross-user connection use.
    # A Task owner or a matching connection name never grants access by itself.
    version = await session.get(AgentVersion, task.version_id)
    if (
        not version
        or version.agent_id != task.agent_id.removeprefix("draft:")
        or version.definition.get("mcps", []) != bindings
    ):
        raise HTTPException(422, "MCP 绑定与智能体的执行版本不一致。")
    agent = await session.get(AgentDefinition, version.agent_id)
    if not agent:
        raise HTTPException(422, "MCP 连接所属智能体不存在。")
    return await task_mcps(session, settings, agent.owner_id, bindings)


def router(settings, auth, db):
    api = APIRouter(prefix="/api/mcp", tags=["mcp"])

    @api.get("")
    async def listing(user: Annotated[User, Depends(auth.current_user)]) -> list[dict]:
        async with db.sessions() as session:
            rows = await session.scalars(
                select(McpServer)
                .where(McpServer.owner_id == user.id)
                .order_by(McpServer.name)
            )
            return [await read_server(session, settings, row) for row in rows]

    async def write(body, user, identifier=None):
        try:
            async with db.sessions.begin() as session:
                item = (
                    await owner_server(session, user.id, identifier, lock=True)
                    if identifier
                    else None
                )
                existing = decrypt(settings, item) if item else {}
                transport = (
                    body.transport
                    if "transport" in body.model_fields_set
                    else existing.get("transport", "streamable-http")
                )
                loading = body.tool_loading
                if (
                    transport == "streamable-http"
                    and "tool_loading" not in body.model_fields_set
                ):
                    loading = existing.get("toolLoading", "eager")
                if transport == "sse" and loading != "eager":
                    raise HTTPException(422, "SSE 连接仅支持全部加载工具")
                headers = (
                    {} if body.clear_credentials else dict(existing.get("headers", {}))
                )
                if body.headers is not None:
                    headers = {
                        key: value.get_secret_value()
                        for key, value in body.headers.items()
                    }
                if body.token and body.token.get_secret_value().strip():
                    headers["Authorization"] = (
                        "Bearer " + body.token.get_secret_value().strip()
                    )
                for key, value in headers.items():
                    if (
                        not key
                        or not all(
                            c.isascii() and (c.isalnum() or c in "-_") for c in key
                        )
                        or key.lower()
                        in ("host", "content-length", "transfer-encoding", "connection")
                        or "\r" in value
                        or "\n" in value
                        or len(value) > 16000
                    ):
                        raise HTTPException(422, "无效的鉴权请求头")
                if len(headers) > 30:
                    raise HTTPException(422, "请求头过多")
                name = body.name or (item.name if item else None)
                if not name:
                    host = re.sub(
                        r"[^a-z0-9]+",
                        "-",
                        (urlsplit(body.url).hostname or "mcp").lower(),
                    ).strip("-")
                    host = host if host[:1].isalpha() else "mcp-" + host
                    name = host[:32] or "mcp"
                    if await session.scalar(
                        select(McpServer.id).where(
                            McpServer.owner_id == user.id, McpServer.name == name
                        )
                    ):
                        name = name[:24] + "-" + uuid.uuid4().hex[:6]
                if not item:
                    item = McpServer(
                        id=str(uuid.uuid4()), owner_id=user.id, name=name, enabled=False
                    )
                    session.add(item)
                item.name = name
                item.encrypted_config = encrypt(
                    settings,
                    {
                        "serverName": name,
                        "transport": transport,
                        "toolLoading": loading,
                        "url": body.url,
                        "headers": headers,
                        "toolCallTimeoutMs": 60000,
                    },
                )
                item.last_probe = None
                await session.flush()
                return await read_server(session, settings, item)
        except IntegrityError:
            raise HTTPException(409, "已存在同名 MCP 连接") from None

    @api.post("")
    async def create(
        body: McpWrite, user: Annotated[User, Depends(auth.current_user)]
    ) -> dict:
        return await write(body, user)

    @api.put("/{identifier}")
    async def update(
        identifier: str,
        body: McpWrite,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        return await write(body, user, identifier)

    @api.put("/{identifier}/state")
    async def state(
        identifier: str,
        body: McpState,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            item = await owner_server(session, user.id, identifier, lock=True)
            if body.id != identifier:
                raise HTTPException(422, "MCP 连接标识不一致")
            item.enabled = body.enabled
            return await read_server(session, settings, item)

    @api.delete("/{identifier}")
    async def delete(
        identifier: str,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions.begin() as session:
            item = await owner_server(session, user.id, identifier, lock=True)
            await session.delete(item)
        return {"id": identifier, "status": "deleted"}

    @api.post("/{identifier}/probe")
    async def probe(
        identifier: str,
        body: McpBinding,
        user: Annotated[User, Depends(auth.current_user)],
    ) -> dict:
        async with db.sessions() as session:
            item = await owner_server(session, user.id, identifier)
            if body.id != identifier:
                raise HTTPException(422, "MCP 连接标识不一致")
            original_config = item.encrypted_config
            config = decrypt(settings, item)
        try:
            result = {"ok": True, **await probe_connection(settings, config)}
        except (ValueError, TimeoutError):
            result = {
                "ok": False,
                "error": "连接失败，请检查地址、鉴权和服务状态",
                "tools": [],
            }
        async with db.sessions.begin() as session:
            item = await owner_server(session, user.id, identifier, lock=True)
            if item.encrypted_config != original_config:
                raise HTTPException(409, "检测期间连接配置已改变，请重新检测")
            item.last_probe = result
        return result

    return api
