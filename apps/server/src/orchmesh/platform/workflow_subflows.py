"""Resolve published subflows at admission. A client supplies ports, never a plan."""

from typing import TYPE_CHECKING

from fastapi import HTTPException
from sqlalchemy import select

from ..storage import WorkflowVersion
from . import workflow_tools
from .workflow_dependencies import resolve
from .workflow_graph import Subflow, output_types

if TYPE_CHECKING:
    from .workflow_catalog import Release


def interface(release: "Release") -> Subflow:
    graph = release.graph
    if graph:
        inputs = next(n.inputs for n in graph.nodes if n.operation == "input")
        outputs = output_types(graph, release.target)
    else:
        inputs = {"cups": "quantity", "capacity": "quantity"}
        outputs = {
            name: "integer" for name in ("boxes", "last_box_cups", "empty_slots")
        }
        if release.workflow_id == "shipping":
            inputs["warehouse"] = "text"
            outputs.update(
                available_boxes="integer", sufficient="boolean", advice="text"
            )
    return Subflow.model_validate(
        dict(
            workflow_id=release.workflow_id,
            version_id=release.version_id,
            name=release.name,
            inputs=inputs,
            outputs=outputs,
        )
    )


async def _published(session, owner, ref: Subflow) -> "Release":
    from .workflow_catalog import PACKING, Release, current_version

    if ref.workflow_id == PACKING.workflow_id:
        child = PACKING
    else:
        live = await current_version(session, owner, ref.workflow_id)
        if not live:
            raise HTTPException(409, "子流程已下架或不可用。")
        row = (
            live
            if live.id == ref.version_id
            else await session.scalar(
                select(WorkflowVersion).where(
                    WorkflowVersion.owner_id == owner,
                    WorkflowVersion.workflow_id == ref.workflow_id,
                    WorkflowVersion.id == ref.version_id,
                )
            )
        )
        if not row:
            raise HTTPException(409, "找不到该子流程的发布版本。")
        child = Release.model_validate(row.definition)
    if child.scope != "whole" or interface(child) != ref:
        raise HTTPException(409, "子流程版本或字段不匹配，请重新选择。")
    return child


async def snapshot(
    session, owner, release: "Release", *, exclude: str | None = None
) -> dict:
    """All descendants share one node budget, including repeated references."""
    # A picker candidate must leave room for its parent input, call and output.
    remaining = 61 if exclude else 64

    async def visit(flow: "Release", path: tuple[str, ...]) -> dict:
        nonlocal remaining
        remaining -= len(flow.nodes)
        if remaining < 0 or len(path) >= 4:
            raise HTTPException(422, "包含子流程在内，最多 4 层、64 个执行节点。")
        if flow.workflow_id in path:
            raise HTTPException(422, "子流程不能直接或间接引用自身。")
        result = {}
        for node in flow.nodes:
            if node.operation != "subflow":
                continue
            ref = flow.graph.get(node.id).subflow if flow.graph else None
            if not ref:
                raise HTTPException(422, "子流程未绑定。")
            child = await _published(session, owner, ref)
            descendants = await visit(child, (*path, flow.workflow_id))
            grants = {}
            try:
                for inner in child.nodes:
                    if inner.binding:
                        _, _, grants[inner.id] = await resolve(
                            session, owner, inner.binding.model_dump(), admitted=False
                        )
                direct = await workflow_tools.snapshot(session, owner, child)
            except (ValueError, HTTPException):
                raise HTTPException(
                    409, f"子流程「{child.name}」的助手、技能或 MCP 授权不可用。"
                ) from None
            result[node.id] = {
                "workflow": child.model_dump(mode="json"),
                "workflow_grants": grants,
                "subflows": descendants,
                **direct,
            }
        return result

    return await visit(release, (exclude,) if exclude else ())


def needs_model(children: dict) -> bool:
    return any(
        c["workflow_grants"] or needs_model(c["subflows"]) for c in children.values()
    )


async def recheck(session, owner, spec: dict) -> None:
    """A new grant cannot replace the one recorded for an admitted child."""
    from .workflow_catalog import Release

    if spec.get("workflow_mcp_id"):
        child = Release.model_validate(spec["workflow"])
        direct = await workflow_tools.snapshot(session, owner, child)
        if (
            direct.get("workflow_mcp_id") != spec["workflow_mcp_id"]
            or direct.get("mcps") != spec["mcps"]
        ):
            raise HTTPException(409, "子流程授权已变化。")
    for grant in spec["workflow_grants"].values():
        await resolve(session, owner, grant, admitted=True)
    for nested in spec["subflows"].values():
        await recheck(session, owner, nested)


async def reusable(session, owner, key: str) -> list[Subflow]:
    from .workflow_catalog import PACKING, Release, published, workflow_info

    choices = [interface(PACKING)]
    for row in await published(session, owner):
        if row.workflow_id == key:
            continue
        release = Release.model_validate(row.definition)
        status = await workflow_info(session, owner, release, exclude=key)
        if status.available:
            choices.append(interface(release))
    return choices
