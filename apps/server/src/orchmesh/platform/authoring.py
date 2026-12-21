"""Authoring capabilities come from admitted platform tasks, never Skill text."""

from ..storage import Conversation, Task


def legacy_builder(task: Task, conversation: Conversation | None) -> bool:
    return bool(
        conversation
        and conversation.user_id == task.owner_id
        and conversation.creator
        and task.version_id == "builder-v1"
        and not task.agent_id
        and not task.parent_id
    )


def agent_author(task: Task, conversation: Conversation | None) -> bool:
    return legacy_builder(task, conversation) or bool(
        conversation
        and conversation.user_id == task.owner_id
        and not conversation.skill_trial
        and task.version_id == "assistant-v1"
        and task.definition.get("agent_authoring")
        and not task.agent_id
        and not task.parent_id
    )


def skill_author(task: Task, conversation: Conversation | None) -> bool:
    """Saving a Skill draft also requires access to the task's workspace."""
    return (
        agent_author(task, conversation)
        and bool(task.definition.get("skill_authoring"))
        and "execution" in task.definition.get("tools", [])
    )
