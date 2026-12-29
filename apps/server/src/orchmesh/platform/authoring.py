"""Authoring capabilities come from admitted platform tasks, never Skill text."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import AgentDefinition, Conversation, Operation, Task


def agent_author(task: Task, conversation: Conversation | None) -> bool:
    return bool(
        conversation
        and conversation.user_id == task.owner_id
        and not conversation.skill_trial
        and conversation.agent_id is None
        and not task.trial
        and task.version_id == "assistant-v1"
        and task.definition.get("agent_authoring")
        and not task.agent_id
        and task.kind == "chat"
    )


def skill_author(task: Task, conversation: Conversation | None) -> bool:
    """Saving a Skill draft also requires access to the task's workspace."""
    return (
        agent_author(task, conversation)
        and bool(task.definition.get("skill_authoring"))
        and "execution" in task.definition.get("tools", [])
    )


async def interrupted_draft(
    session: AsyncSession, previous: Task, conversation: Conversation
) -> dict | None:
    """Recover a committed edit, never inherit the failed model exchange."""
    if previous.is_report:
        # Reports advance model history but are not user editing attempts.
        latest = await session.scalar(
            select(Task)
            .where(
                Task.owner_id == conversation.user_id,
                Task.conversation_id == conversation.id,
                Task.foreground,
                ~Task.is_report,
            )
            .order_by(Task.created_at.desc(), Task.id.desc())
            .limit(1)
        )
        if latest is None:
            return None
        previous = latest
    if (
        previous.outcome != "failed"
        or previous.owner_id != conversation.user_id
        or previous.conversation_id != conversation.id
        or not agent_author(previous, conversation)
    ):
        return None
    receipt = await session.scalar(
        select(Operation.receipt)
        .where(Operation.task_id == previous.id, Operation.tool == "save_agent_draft")
        .order_by(Operation.registered_at.desc(), Operation.operation_id.desc())
        .limit(1)
    )
    card = (receipt or {}).get("result", {})
    if card.get("kind") != "orchmesh.agent-draft":
        return None
    agent = await session.get(AgentDefinition, card["draft_id"])
    if not agent or agent.archived or agent.owner_id != conversation.user_id:
        return None
    hint = {"draft_id": agent.id, "saved_revision": card["revision"]}
    example = card.get("example")
    if agent.revision == card["revision"] and example and len(example) <= 512:
        hint["example"] = example
    return hint
