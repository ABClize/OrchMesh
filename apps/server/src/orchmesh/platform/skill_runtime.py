"""Trusted host guidance for the exact built-in Skill bundles admitted to a task."""

from functools import cache

from pydantic_ai_harness.skills import SkillDefinition
from sqlalchemy.ext.asyncio import AsyncSession

from ..storage import Skill
from .builtin_skills import packaged_definition


async def _trusted(session: AsyncSession, binding: dict) -> bool:
    """A matching name or a copied draft never promotes user text to instructions."""
    if binding.get("kind", "published") != "published":
        return False
    name = binding["name"]
    source = packaged_definition(name, binding["revision"])
    if not source or not source.get("content", "").strip():
        return False
    row = await session.get(Skill, binding["id"])
    return bool(row and row.builtin and row.enabled and row.name == name)


async def trusted_creators(
    session: AsyncSession, bindings: list[dict]
) -> dict[str, str]:
    return {b["name"]: b["revision"] for b in bindings if await _trusted(session, b)}


@cache
def creator_guide(revision: str) -> str:
    # Parsed by Skills.load when packaging (see skills.parse_bundle). Use the
    # application copy, never a mutable directory, draft or conversation text.
    source = packaged_definition("agent-creator", revision)
    if source is None:
        raise ValueError("Missing creator revision")
    return SkillDefinition(
        name=source["name"],
        description=source["description"],
        body=source["content"],
        ignored_behavioral_fields=(),
        path="/skills/agent-creator/SKILL.md",
    ).render()
