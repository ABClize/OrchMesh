"""Select an existing child result in PA. Only settlement can publish it."""

import asyncio
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, Field, TypeAdapter
from pydantic_ai import ModelRetry, RunContext, ToolReturn
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Artifact, Operation, Task
from . import artifacts
from .dependencies import RunDeps
from .mcp_grants import bound_connection, connections
from .operations import UNKNOWN_RECEIPT, identity
from .result_pages import structured_document
from .result_schema import validate_result

Delivery = Literal["original", "structured", "report"]
_DELIVERY = TypeAdapter(Delivery)


class DeliveryFailure(BaseModel, extra="forbid"):
    """End the assignment as FAILED when no authorized source meets the request.

    Do not manufacture data, repeat an external action or deliver a substitute.
    """

    reason: Literal["unavailable", "wrong_format", "permission_denied"]

    @property
    def message(self) -> str:
        return {
            "unavailable": "未取得可交付的原件。",
            "wrong_format": "原件不符合委派要求的数据格式。",
            "permission_denied": "缺少交付原件所需的授权。",
        }[self.reason]


class InvalidDelivery(ValueError):
    """A result cannot satisfy the contract frozen at delegation."""


def available_deliveries(tools, mcps) -> list[Delivery]:
    if "execution" in (tools or []) or mcps:
        return ["report", "original", "structured"]
    return ["report"]


def requirement(task: Task) -> Delivery | None:
    if not task.parent_id:
        return None
    return _DELIVERY.validate_python(task.inputs.request_body.get("delivery"))


def report(text: str) -> str:
    if not text.strip():
        raise ModelRetry("请提交非空的分析报告。")
    return text


def check_success(task: Task, result: dict) -> None:
    """Check the durable candidate again, including delayed joins."""
    mode = requirement(task)
    if "delivery" in result:
        raise InvalidDelivery("Only settlement may issue an artifact")
    if mode in ("original", "structured"):
        if not result.get("selection") or "summary" in result:
            raise InvalidDelivery("Expected a source reference")
    elif "selection" in result:
        raise InvalidDelivery("Unexpected source reference")
    elif mode == "report":
        body = result.get("summary")
        if not isinstance(body, str) or not body.strip():
            raise InvalidDelivery("Missing report")


@dataclass(frozen=True)
class Selection:
    kind: Literal["mcp", "input", "present"]
    key: str


def usable(value: object) -> bool:
    return value is not None and not (
        isinstance(value, dict)
        and ("error" in value or value.get("kind") == UNKNOWN_RECEIPT)
    )


def mcp_response(mode: Delivery | None, key: str, value):
    """Immediate and deferred MCP results must carry the same trusted reference."""
    if mode in ("original", "structured") and usable(value):
        return ToolReturn(value, metadata={"delivery_operation": key})
    return value


def receipt_key(part: ToolReturnPart) -> str | None:
    if (
        part.tool_name.startswith("mcp__")
        and part.outcome == "success"
        and isinstance(part.metadata, dict)
        and usable(part.content)
    ):
        return part.metadata.get("delivery_operation")
    return None


def deliver_result(
    ctx: RunContext[RunDeps],
    ref: Annotated[str, Field(min_length=1, max_length=64)],
) -> Selection:
    """Finish this assignment by delivering ONE original, without rewriting it.

    Use the ref of the successful MCP response (even if
    previewed), or the id of a granted input or a file submitted by present.
    The platform supplies the entire file or structured JSON, even for a
    preview. Do not page through it or transcribe its contents.
    """
    # Output functions can replay. No I/O, no publication, no trust in tool
    # arguments or text inside a receipt. Only application metadata identifies it.
    turn = ctx.deps.turn
    if (
        turn.delivery in ("original", "structured")
        and turn.token.task_id != turn.token.root_id
    ):
        if ref in turn.delivery_inputs:
            return Selection("input", ref)
        for message in reversed(ctx.messages[turn.offset :]):
            if not isinstance(message, ModelRequest):
                continue
            for part in message.parts:
                if type(part) is not ToolReturnPart or part.outcome != "success":
                    continue
                if (key := receipt_key(part)) and ref == key[:24]:
                    if turn.delivery == "structured":
                        try:
                            structured_document(part.content)
                        except ValueError:
                            raise ModelRetry(
                                "这条回执不是 JSON 对象或数组，请选用符合要求的引用。"
                            ) from None
                    return Selection("mcp", key)
                if (
                    part.tool_name == "present"
                    and isinstance(part.content, dict)
                    and part.content.get("kind") == "orchmesh.files.v1"
                    and any(f["id"] == ref for f in part.content["files"])
                ):
                    return Selection("present", ref)
    raise ModelRetry("仅可交付本任务已获得的文件 id 或成功回执的 ref，请核对。")


def matches(row: Artifact, grant: dict) -> bool:
    return (row.id, row.name, row.digest) == (
        grant["id"],
        grant["name"],
        grant["digest"],
    )


def _validate_document(schema: object, data: bytes) -> str:
    try:
        document = structured_document(data.decode())
    except ValueError:
        raise InvalidDelivery("Expected a JSON object or array") from None
    validate_result(schema, document)
    return identity(schema)


async def publish_selection(
    session: AsyncSession, directory: Path, task: Task, selected: Selection
) -> dict:
    """Publish a child-owned artifact. Nothing becomes visible until commit."""
    if not task.parent_id or task.outcome != "succeeded":
        raise ValueError("Only a successful child can deliver a source")
    mode = requirement(task)
    if mode not in ("original", "structured"):
        raise InvalidDelivery("Not a file delivery")
    item = None
    key = selected.key
    if selected.kind == "mcp":
        operation = await session.get(Operation, (task.id, key))
        receipt = operation.receipt if operation else None
        if (
            not operation
            or not receipt
            or operation.acknowledged_at is not None
            or not usable(receipt.get("result"))
            or not bound_connection(
                operation.tool,
                task.inputs.execution_spec["mcps"],
                await connections(session, task, lock=True),
            )
        ):
            raise ValueError("Missing or revoked delivery receipt")
        value = receipt["result"]
        if mode == "structured" and receipt.get("result_digest") != identity(value):
            raise InvalidDelivery("The stored MCP value differs from its receipt")
        if receipt.get("mcp_wrapped"):
            value = value["mcp_result"]
        if isinstance(value, str):
            name = "result.json" if mode == "structured" else "result.txt"
            data = value.encode()
        else:
            name = "result.json"
            data = json.dumps(
                value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode()
    else:
        if "execution" not in task.definition.get("tools", []):
            raise ValueError("Missing file permission")
        row = await session.scalar(
            select(Artifact)
            .where(Artifact.id == key, Artifact.owner_id == task.owner_id)
            .with_for_update(read=True)
        )
        if not row:
            raise ValueError("Unavailable delivery")
        if selected.kind == "present":
            if row.task_id != task.id or row.conversation_id != task.conversation_id:
                raise ValueError("Invalid published file")
            item = {
                "id": row.id,
                "name": row.name,
                "digest": row.digest,
                "size": row.size,
            }
        elif selected.kind != "input" or not any(
            matches(row, g) for g in task.inputs.execution_spec["grants"]
        ):
            raise ValueError("Input was not granted")
        name = row.name
        data = await artifacts.verified_bytes(directory, row)

    checked = {}
    if mode == "structured":
        # Always check the exact, unwrapped bytes, including confirmed late
        # receipts and the candidate restored after waiting for children.
        digest = await asyncio.to_thread(
            _validate_document, task.inputs.request_body.get("result_schema"), data
        )
        checked = {"format": "json", "schema_digest": digest}
    if item is None:
        item = await artifacts.store(
            directory, task.id, identity("delivery", selected.kind, key), 0, name, data
        )
        artifacts.publish_item(session, directory, task, item)
    return {
        **{k: item[k] for k in ("id", "name", "digest", "size")},
        "kind": selected.kind,
        **checked,
    }


async def original(
    session: AsyncSession,
    directory: Path,
    owner,
    task_id: str,
    conversation_id: str,
    source: dict,
) -> str | None:
    """Read only a delivery selected in a successful child's resolution."""
    row = await session.scalar(
        select(Artifact).where(
            Artifact.id == source["id"],
            Artifact.task_id == task_id,
            Artifact.owner_id == owner,
            Artifact.conversation_id == conversation_id,
        )
    )
    if not row or not matches(row, source) or row.size != source["size"]:
        raise ValueError("Missing original")
    data = await artifacts.verified_bytes(directory, row)
    if b"\0" in data:
        return None
    try:
        return data.decode()
    except UnicodeDecodeError:
        return None
