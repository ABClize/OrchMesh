"""Owner-scoped MCP configuration and read-only connection tests."""

import base64
import hashlib
import json
import re
import uuid
from typing import Annotated, Literal
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..storage import AgentMcpAccess, McpServer, User
from .mcp_grants import connection_grant, owned_servers, reviewed_servers

ConnectionId = Annotated[str, Field(min_length=1, max_length=64)]


class McpBinding(BaseModel, extra="forbid", strict=True):
    id: ConnectionId


class FrozenMcpBinding(BaseModel, extra="forbid", strict=True, frozen=True):
    id: ConnectionId
    name: str
    revision: str
    catalog_revision: str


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


def revoke_personal_access(access: AgentMcpAccess) -> None:
    # Invalidate even an outstanding confirmation for a different version.
    access.grant_id = str(uuid.uuid4())
    access.bindings = []


async def reset_restored_connections(session: AsyncSession, settings: Settings) -> None:
    """Only for a drained offline restore. Keep secrets, renew every revision."""
    for grant in await session.scalars(select(AgentMcpAccess).with_for_update()):
        revoke_personal_access(grant)
    # Revision is the digest of the ciphertext. Fresh Fernet encryption also
    # invalidates previews with no grant row and previously tested author bindings.
    codec = cipher(settings)
    for server in await session.scalars(select(McpServer).with_for_update()):
        payload = codec.decrypt(server.encrypted_config.encode())
        server.encrypted_config = codec.encrypt(payload).decode()
        server.enabled = False
        server.last_probe = None


async def owner_server(session, owner, identifier, *, lock=False):
    item = await session.get(
        McpServer, identifier, with_for_update=lock, populate_existing=True
    )
    if not item or item.owner_id != owner:
        raise HTTPException(404, "MCP 连接不存在")
    return item


def _public_tools(tools: list[dict]) -> list[dict]:
    return [{"name": t["name"], "description": t.get("description", "")} for t in tools]


def _public_probe(probe: dict) -> dict:
    # The stored probe doubles as a private catalog. Only summaries leave MCP.
    result = {"ok": probe["ok"], "tools": _public_tools(probe["tools"])}
    if not probe["ok"]:
        result["error"] = probe["error"]
    return result


async def read_server(session, settings, item):
    config = decrypt(settings, item)
    probe = item.last_probe
    if probe and probe["ok"] and not probe.get("catalog_revision"):
        # A summary-only probe cannot supply tools to a new task.
        probe = None
    return {
        "id": item.id,
        "name": item.name,
        "url": config["url"],
        "transport": config["transport"],
        "tool_loading": config["toolLoading"],
        "enabled": item.enabled,
        "has_credentials": bool(config.get("headers")),
        "probe": _public_probe(probe) if probe else None,
    }


async def probe_connection(settings, config):
    from .operations import identity
    from .remote_tools import list_tools

    try:
        tools = await list_tools(config, settings)
        tools.sort(key=lambda t: t["name"])
        return {"tools": tools, "catalog_revision": identity(tools)}
    except Exception:
        raise ValueError("MCP 连接失败，请检查地址和鉴权设置") from None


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
            "tools": _public_tools(item.last_probe["tools"])
            if item.last_probe and item.last_probe.get("catalog_revision")
            else [],
        }
        for item in rows
    ]


async def freeze_agent_mcps(
    session: AsyncSession, owner: uuid.UUID, bindings: list[dict], *, lock: bool = False
) -> list[dict]:
    """Bind reviewed tools and connection revisions. Never copy credentials."""
    identifiers = [binding["id"] for binding in bindings]
    if len(identifiers) != len(set(identifiers)):
        raise HTTPException(422, "不能重复绑定同一个 MCP 连接。")
    servers = await owned_servers(session, owner, identifiers, lock=lock)
    result = []
    for identifier in identifiers:
        item = servers.get(identifier)
        if not item:
            raise HTTPException(
                422, "智能体绑定的 MCP 不存在或已删除，请由作者检查并重新选择。"
            )
        probe = item.last_probe or {}
        if not (
            probe.get("ok") and probe.get("tools") and probe.get("catalog_revision")
        ):
            raise HTTPException(
                422, "请先检测 MCP 连接并确认有可用工具，再绑定智能体。"
            )
        result.append(connection_grant(item))
    return result


class McpConsent(BaseModel, extra="forbid"):
    version_id: ConnectionId
    confirmation: str = Field(pattern=r"^[a-f0-9]{64}$")


async def personal_access(
    session, settings, agent, version, owner, confirm: McpConsent | None = None
):
    """Preview and commit compare the same locked connections."""
    from .operations import identity

    templates = version.definition.get("mcps", [])
    if not templates or agent.owner_id == owner:
        raise HTTPException(409, "此智能体无需另行授权。")
    access = await session.get(
        AgentMcpAccess, (owner, agent.id), with_for_update=bool(confirm)
    )
    try:
        originals = await reviewed_servers(session, agent.owner_id, templates)
    except HTTPException:
        originals = []  # Still allow revocation when the author connection is gone.
    rows = await session.scalars(
        select(McpServer)
        .where(
            McpServer.owner_id == owner,
            McpServer.name.in_([t["name"] for t in templates]),
        )
        .order_by(McpServer.id)
        .with_for_update(read=True)
    )
    personal = {row.name: row for row in rows}
    bindings, items = [], []
    for original in originals:
        row = personal.get(original.name)
        tools = []
        if (
            row
            and connection_grant(row)["catalog_revision"]
            == connection_grant(original)["catalog_revision"]
        ):
            left, right = decrypt(settings, original), decrypt(settings, row)
            if all(left[k] == right[k] for k in ("url", "transport", "toolLoading")):
                bindings.append(connection_grant(row))
                tools = [spec["remote"] for spec in (row.last_probe or {})["tools"]]
        items.append({"name": original.name, "tools": tools})
    granted = bool(
        access
        and access.bindings
        and access.version_id == version.id
        and access.bindings == bindings
        and len(bindings) == len(templates)
    )
    stamp = None
    if len(bindings) == len(templates) and not granted:
        stamp = identity(
            str(owner),
            agent.id,
            version.id,
            bindings,
            access.grant_id if access else None,
        )
    if confirm:
        if stamp != confirm.confirmation:
            raise HTTPException(409, "连接或授权状态已变化，请刷新后重新确认。")
        access = AgentMcpAccess(
            owner_id=owner,
            agent_id=agent.id,
            version_id=version.id,
            grant_id=str(uuid.uuid4()),
            bindings=bindings,
        )
        await session.merge(access)
        granted, stamp = True, None
    return {
        "version_id": version.id,
        "connections": items,
        "confirmation": stamp,
        "granted": granted,
        "grant_id": access.grant_id if access and access.bindings else None,
    }


def router(auth, manager):
    from .revocation import stop_affected

    settings, db = manager.settings, manager.db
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
                if "tool_loading" not in body.model_fields_set:
                    loading = existing.get("toolLoading", "eager")
                headers = (
                    {}
                    if body.clear_credentials or existing.get("url") != body.url
                    else dict(existing.get("headers", {}))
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
                config = {
                    "serverName": name,
                    "transport": transport,
                    "toolLoading": loading,
                    "url": body.url,
                    "headers": headers,
                    "toolCallTimeoutMs": 60000,
                }
                # The ciphertext is also the revision bound to active tasks.
                # Re-encrypting an unchanged connection would revoke those grants.
                if config != existing:
                    item.encrypted_config = encrypt(settings, config)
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
        emergency: bool = False,
    ) -> dict:
        async with db.sessions.begin() as session:
            item = await owner_server(session, user.id, identifier, lock=True)
            await session.delete(item)
            stopping = 0
            if emergency:
                stopping = await stop_affected(
                    session,
                    manager,
                    lambda task: any(
                        g["id"] == identifier
                        for g in task.inputs.execution_spec.get("mcps", [])
                    ),
                    owner=user.id,
                )
        return {"id": identifier, "status": "deleted", "stopping": stopping}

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
            original_probe = item.last_probe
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
            if item.last_probe != original_probe and item.last_probe != result:
                raise HTTPException(409, "另一项检测已更新目录，请重新检测")
            item.last_probe = result
        return _public_probe(result)

    return api
