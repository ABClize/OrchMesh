"""Ownership, writing rights and the creation tree for internal collaborations."""

import uuid
from dataclasses import dataclass

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Artifact, Delegation, Task, User, now_utc
from .admission import (
    DelegatedSubmission,
    ShareTitle,
    create_task,
    delegable_files,
    owned_conversation,
)
from .artifacts import current_shares, revoked_root_files
from .delivery import Delivery, original, requirement
from .operations import (
    OperationConflict,
    apply_local,
    identity,
    outstanding,
    pending_result,
    require_mcp_access,
    unconfirmed_tasks,
)
from .result_pages import result_page
from .skills import require_skills
from .tool_errors import PlatformToolError
from .views import file_summary


class NoLongerActive(Exception):
    """This decision has lost its write authority. It must not publish a failure."""


class ResultUnavailable(PlatformToolError):
    """Unknown, private, revoked and unverifiable deliveries look identical."""

    def __init__(self):
        super().__init__(
            "TASK_UNAVAILABLE",
            "请用 list_agent_tasks 核对编号。仅可领取已委派或已复用且仍获授权的结果。",
        )
        self.args = ()  # DBOS replays this no-argument constructor.

    def as_result(self) -> dict[str, str]:
        return {"error": self.code, "message": self.public_message}


@dataclass(frozen=True)
class Claim:
    task_id: str
    root_id: str
    owner: uuid.UUID
    conversation_id: str
    epoch: int

    @property
    def turn_id(self) -> str:
        return f"{self.task_id}/{self.epoch}"

    def verify(self, task: Task) -> None:
        if (
            task.id != self.task_id
            or task.owner_id != self.owner
            or task.root_id != self.root_id
            or task.conversation_id != self.conversation_id
            or task.writer_epoch != self.epoch
            or task.status != "running"
        ):
            raise NoLongerActive

    @classmethod
    def current(cls, task: Task) -> "Claim":
        return cls(
            task.id,
            task.root_id,
            task.owner_id,
            task.conversation_id,
            task.writer_epoch,
        )


async def locked_task(
    session: AsyncSession, tid: str, owner: uuid.UUID | None = None
) -> Task:
    """All tree mutations lock the root first. Read again after waiting for it."""
    scope = await session.execute(
        select(Task.root_id, Task.owner_id, Task.conversation_id).where(Task.id == tid)
    )
    info = scope.one_or_none()
    if info is None or (owner is not None and owner != info.owner_id):
        raise HTTPException(404, "Task not found")
    base = (
        select(Task)
        .where(
            Task.owner_id == info.owner_id,
            Task.root_id == info.root_id,
            Task.conversation_id == info.conversation_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    root = await session.scalar(base.where(Task.id == info.root_id))
    if root is None or root.parent_id is not None:
        raise HTTPException(409, "任务归属不完整")
    if tid == root.id:
        return root
    task = await session.scalar(base.where(Task.id == tid))
    if task is None or task.parent_id is None:
        raise HTTPException(409, "任务归属不完整")
    return task


async def authorized(
    session: AsyncSession, token: Claim, *, collaboration: bool = False
) -> Task:
    task = await locked_task(session, token.task_id, token.owner)
    token.verify(task)
    user = await session.get(User, task.owner_id)
    if not user or not user.is_active:
        raise HTTPException(403, "Account unavailable")
    if collaboration and "collaboration" not in task.definition.get("tools", []):
        raise HTTPException(403, "此任务没有协作权限")
    return task


async def require_resources(session: AsyncSession, task: Task) -> None:
    """Recheck mandatory resources before sending context or publishing a result."""
    await require_mcp_access(session, task)
    await require_skills(session, task)
    if "collaboration" in task.definition.get("tools", []):
        # A resumed model request can already contain a borrowed report. Only
        # collected results depend on the share, never the creator's own copy.
        borrowed = set(
            await session.scalars(
                same_tree(task)
                .with_only_columns(Task.id)
                .join(Delegation, Delegation.target_id == Task.id)
                .where(
                    Delegation.caller_id == task.id,
                    Delegation.collected_at.is_not(None),
                    Task.parent_id != task.id,
                )
            )
        )
        if borrowed and borrowed != set(await current_shares(session, borrowed)):
            raise PlatformToolError("SHARE_REVOKED", "已领取的共享结果授权已失效。")
    expected = task.frozen_grants
    if not expected:
        return
    if not task.parent_id:
        if await revoked_root_files(session, task.owner_id, set(expected)):
            raise PlatformToolError("INPUT_REVOKED", "已借用的文件授权已失效。")
    else:
        # A borrowed delivery can be withdrawn after it was delegated.
        parent = await session.scalar(same_tree(task).where(Task.id == task.parent_id))
        if (
            not parent
            or await delegable_files(session, parent, set(expected)) != expected
        ):
            raise PlatformToolError("INPUT_REVOKED", "委派的文件已不可用。")


def same_tree(task: Task):
    return select(Task).where(
        Task.owner_id == task.owner_id,
        Task.root_id == task.root_id,
        Task.conversation_id == task.conversation_id,
    )


def ancestors(actor: Task, tree: dict[str, Task]) -> set[str]:
    ids: set[str] = set()
    while actor.parent_id and actor.parent_id not in ids:
        ids.add(actor.parent_id)
        actor = tree[actor.parent_id]
    return ids


async def claim(session: AsyncSession, tid: str) -> Claim:
    task = await locked_task(session, tid)
    if task.status != "accepted":
        raise NoLongerActive
    task.started_at = now_utc()
    task.writer_epoch += 1
    return Claim.current(task)


def status(task: Task) -> dict:
    data = {
        "task_id": task.id,
        "parent_id": task.parent_id,
        "agent_id": task.agent_id,
        "version_id": task.version_id,
        "name": task.inputs.execution_spec["agent_name"],
        "status": task.status,
        "delivery": requirement(task),
    }
    if data["delivery"] == "structured" and task.outcome in (
        "failed",
        "expired",
        "cancelled",
    ):
        data["unavailable"] = (
            "本次结构化交付已终止，没有可领取的数据或文件。"
            "停止依赖这份数据的计算，不要搜索工作区或补造数据。"
            "按用户指定的失败方式答复。"
        )
    return data


async def _tree(session: AsyncSession, actor: Task) -> dict[str, Task]:
    rows = await session.scalars(same_tree(actor).order_by(Task.created_at, Task.id))
    return {task.id: task for task in rows}


async def _shared(
    session: AsyncSession, actor: Task, targets: list[Task]
) -> dict[str, str]:
    """Only expose opted-in titles for current versions with identical input grants."""
    offered = {t.id: t for t in targets if t.inputs.request_body.get("share_as")}
    if not offered:
        return {}
    valid = await current_shares(session, offered.keys())
    tasks = [offered[tid] for tid in valid]
    available = await delegable_files(
        session,
        actor,
        {key for t in tasks for key in t.inputs.request_body["input_ids"]},
    )
    return {
        t.id: t.inputs.request_body["share_as"]
        for t in tasks
        if [available.get(key) for key in t.inputs.request_body["input_ids"]]
        == t.inputs.execution_spec["grants"]
    }


def _joinable(task: Task) -> bool:
    return not task.stop_requested_at and task.outcome in (None, "succeeded")


async def _offers(
    session: AsyncSession, actor: Task, tree: dict[str, Task]
) -> dict[str, str]:
    excluded = ancestors(actor, tree) | {actor.id}
    return await _shared(
        session, actor, [t for t in tree.values() if t.id not in excluded]
    )


async def task_statuses(service, token: Claim) -> list[dict]:
    async with service.db.sessions.begin() as session:
        actor = await authorized(session, token, collaboration=True)
        tree = await _tree(session, actor)
        offers = await _offers(session, actor, tree)
        shared = {tid: title for tid, title in offers.items() if _joinable(tree[tid])}
        rows = await session.scalars(
            select(Delegation).where(Delegation.caller_id == actor.id)
        )
        assigned = {row.target_id: row for row in rows}
        return [
            {
                **status(t),
                "is_self": t.id == actor.id,
                "created_by_me": t.parent_id == actor.id,
                "assigned": t.id in assigned,
                "collected": t.id in assigned
                and assigned[t.id].collected_at is not None,
                "can_reuse": t.id in shared and t.id not in assigned,
                **({"share_as": shared[t.id]} if t.id in shared else {}),
            }
            for t in tree.values()
        ]


def _match(tree, shared, request, retry_of, reviewed):
    """Only identical assignments auto-join. Titles are public hints, never keys."""
    candidates = []
    for tid, title in shared.items():
        t = tree[tid]
        body = t.inputs.request_body
        if (
            t.agent_id != request.agent_id
            or (request.version_id and request.version_id != t.version_id)
            or t.inputs.retry_of != retry_of
            or body["input_ids"] != request.input_ids
            or requirement(t) != request.delivery
            or identity(body.get("result_schema")) != identity(request.result_schema)
        ):
            continue
        if t.prompt == request.prompt:
            if not _joinable(t):
                raise HTTPException(
                    409,
                    "相同共享任务已停止或未成功。请由创建方核实后用 retry_of 重做。",
                )
            return tid, []
        if _joinable(t) and tid not in reviewed:
            candidates.append({"task_id": tid, "share_as": title, "status": t.status})
    return None, candidates


async def _create(session, service, conv, actor, tree, request, retry_of):
    root = tree[actor.root_id]
    if len(tree) >= root.inputs.execution_spec["max_tasks_per_root"]:
        raise HTTPException(
            409, "已达到本次协作的任务数上限。请复用已有任务或直接完成。"
        )
    for tid in await session.scalars(unconfirmed_tasks(actor)):
        previous = tree[tid]
        if tid == retry_of or (
            previous.agent_id == request.agent_id
            and previous.prompt.strip() == request.prompt.strip()
            and previous.inputs.request_body.get("input_ids", []) == request.input_ids
        ):
            raise HTTPException(409, "上次委派有操作未能核实，不能自动重做。")
    return await create_task(
        session,
        service.settings,
        service,
        conv,
        request,
        parent=actor,
        retry_of=retry_of,
    )


async def _assign(
    service,
    token: Claim,
    call_id: str,
    *,
    target_id: str | None = None,
    request: DelegatedSubmission | None = None,
    retry_of: str | None = None,
    reviewed: list[str] | None = None,
) -> dict:
    name = "start_agent_task" if request else "reuse_agent_task"
    args = (
        {
            **request.model_dump(mode="json"),
            "retry_of": retry_of,
            "reviewed_task_ids": reviewed,
        }
        if request
        else {"task_id": target_id}
    )

    async def assign(session: AsyncSession, actor: Task, data: dict) -> dict:
        selected = data.get("task_id")
        tree = await _tree(session, actor)
        root = tree[actor.root_id]
        if root.outcome or root.stop_requested_at:
            raise NoLongerActive
        if retry_of is not None:
            prior = tree.get(retry_of)
            if (
                not prior
                or prior.parent_id != actor.id
                or prior.outcome not in ("failed", "expired", "cancelled")
            ):
                raise HTTPException(409, "只能重做自己委派且未成功的已结束工作")
        if request is None:
            if (
                selected is None
                or selected not in await _offers(session, actor, tree)
                or not _joinable(tree[selected])
            ):
                raise HTTPException(404, "Shared task unavailable")
        elif request.share_as:
            if actor.sharing_closed_at is not None:
                raise HTTPException(409, "本任务包含私有答复，不能再发起共享委派。")
            shared = await _offers(session, actor, tree)
            selected, candidates = _match(
                tree, shared, request, retry_of, reviewed or []
            )
            if candidates:
                return {
                    "candidates": candidates,
                    "message": (
                        "尚未创建任务。合适时调用 reuse_agent_task，"
                        "否则将排除的编号放入 reviewed_task_ids 后再次委派。"
                    ),
                }

        if selected:
            target = tree[selected]
        else:
            target = await _create(
                session, service, conv, actor, tree, request, retry_of
            )
        if not selected or not await session.scalar(
            select(Delegation).where(
                Delegation.caller_id == actor.id, Delegation.target_id == target.id
            )
        ):
            session.add(
                Delegation(
                    caller_id=actor.id,
                    turn_id=token.turn_id,
                    call_id=call_id,
                    target_id=target.id,
                    reused=selected is not None,
                )
            )
        return {
            "task_id": target.id,
            "parent_id": target.parent_id,
            "version_id": target.version_id,
            "reused": selected is not None,
            "delivery": requirement(target),
        }

    # Conversation, root and caller stay locked through enqueue and receipt.
    # A candidates-only response must replay even when the offers change.
    async with service.db.sessions.begin() as session:
        conv = await owned_conversation(session, token.owner, token.conversation_id)
        actor = await authorized(session, token, collaboration=True)
        try:
            return await apply_local(session, actor, call_id, name, args, assign)
        except OperationConflict:
            raise HTTPException(409, "原调用已用于另一项工作") from None


async def reuse(service, token: Claim, call_id: str, task_id: str) -> dict:
    return await _assign(service, token, call_id, target_id=task_id)


async def delegate(
    service,
    token: Claim,
    call_id: str,
    agent_id: str,
    task: str,
    *,
    delivery: Delivery,
    result_schema: dict | None = None,
    input_ids: list[str] | None = None,
    version_id: str | None = None,
    retry_of: str | None = None,
    share_as: ShareTitle | None = None,
    reviewed_task_ids: list[str] | None = None,
) -> dict:
    if not task.strip() or len(task) > 32000:
        raise HTTPException(422, "任务内容无效")
    if not agent_id:
        raise HTTPException(422, "只能委派给已发布的智能体")
    request = DelegatedSubmission(
        delivery=delivery,
        result_schema=result_schema,
        agent_id=agent_id,
        prompt=task,
        input_ids=sorted(set(input_ids or [])),
        version_id=version_id,
        share_as=share_as,
    )
    return await _assign(
        service,
        token,
        call_id,
        request=request,
        retry_of=retry_of,
        reviewed=sorted(set(reviewed_task_ids or [])),
    )


async def task_result(service, token: Claim, task_id: str, **selectors) -> dict:
    async with service.db.sessions.begin() as session:
        actor = await authorized(session, token, collaboration=True)
        return await collect_result(session, service, actor, task_id, **selectors)


async def collect_result(
    session: AsyncSession,
    service,
    actor: Task,
    task_id: str,
    *,
    line: int | None = None,
    query: str | None = None,
    json_path: list[str | int] | None = None,
    offset: int | None = None,
    limit: int | None = None,
    file_offset: int = 0,
    file_limit: int = 5,
) -> dict:
    task = await session.scalar(same_tree(actor).where(Task.id == task_id))
    assignment = await session.scalar(
        select(Delegation)
        .where(Delegation.caller_id == actor.id, Delegation.target_id == task_id)
        .order_by(
            Delegation.collected_at.is_(None),
            Delegation.turn_id,
            Delegation.call_id,
        )
        .limit(1)
    )
    if not task or not assignment:
        raise ResultUnavailable
    borrowed = task.parent_id != actor.id
    if borrowed and task.id not in await _shared(session, actor, [task]):
        raise ResultUnavailable
    # First collection grants access to the attached files. Already granted
    # reads and progress checks stay available during an unresolved write.
    if (
        task.outcome == "succeeded"
        and assignment.collected_at is None
        and await outstanding(session, actor.id)
    ):
        return pending_result()
    data = status(task)
    if task.outcome:
        if task.sharing_closed_at:
            data["private_to_caller"] = True
        resolution = task.resolution or {}
        text = resolution.get("summary") if task.outcome == "succeeded" else None
        source = resolution.get("delivery") if task.outcome == "succeeded" else None
        if task.outcome == "succeeded" and data["delivery"] == "structured":
            schema = task.inputs.request_body.get("result_schema")
            if (
                not schema
                or not source
                or source.get("format") != "json"
                or source.get("schema_digest") != identity(schema)
            ):
                raise ResultUnavailable
        if source:
            try:
                text = await original(
                    session,
                    service.settings.data_dir.resolve(),
                    actor.owner_id,
                    task.id,
                    actor.conversation_id,
                    source,
                )
            except ValueError:
                raise ResultUnavailable from None
            data["original"] = source
        data.update(
            result_page(
                text,
                offset,
                limit,
                line=line,
                query=query,
                json_path=json_path,
                prompt=actor.prompt,
                source=source,
            )
        )
        if source and (data.get("found") or data.get("preview")):
            data["verified"] = (
                "已核验原件及委派时声明的字段和规则。"
                if data["delivery"] == "structured"
                else "已按摘要校验交付原件，result 直接取自原件。"
            )
        data["error"] = None if borrowed else task.error
        if await session.scalar(unconfirmed_tasks(actor).where(Task.id == task.id)):
            data["unconfirmed_operations"] = True
            data["warning"] = "存在结果未知的外部操作。请先核实，不能自动重做。"
        data["artifacts"] = []
    if task.outcome == "succeeded":
        if not assignment.collected_at:
            assignment.collected_at = now_utc()
        files = await session.scalars(
            select(Artifact)
            .where(
                Artifact.task_id == task.id,
                Artifact.owner_id == actor.owner_id,
                Artifact.conversation_id == actor.conversation_id,
            )
            .order_by(Artifact.id)
            .offset(file_offset)
            .limit(file_limit + 1)
        )
        rows = files.all()
        if file_offset or len(rows) > file_limit:
            data["next_file_offset"] = (
                file_offset + file_limit if len(rows) > file_limit else None
            )
        for row in rows[:file_limit]:
            info = file_summary(row)
            info["can_delegate"] = task.sharing_closed_at is None
            if "execution" in actor.definition.get("tools", []):
                info["input_path"] = f"/inputs/{row.id}/{row.name}"
            data["artifacts"].append(info)
    return data
