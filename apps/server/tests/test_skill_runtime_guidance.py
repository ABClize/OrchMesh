"""Runtime adaptations must never be selected by an untrusted Skill name alone."""

from sqlalchemy import select

from orchmesh.platform.builtin_skills import bundles, ensure_builtins
from orchmesh.platform.skill_runtime import trusted_creators
from orchmesh.storage import Skill


async def test_guidance_follows_exact_bound_builtin_with_retained_catalog_id(app):
    bundle = bundles()["skill-creator"]
    async with app.state.db.sessions.begin() as session:
        session.add(
            Skill(
                id="retained-catalog-id",
                name="skill-creator",
                description="Old catalog entry",
                source="upload",
                revision=bundle["revision"],
                enabled=True,
            )
        )
    async with app.state.db.sessions.begin() as session:
        await ensure_builtins(session)
        binding = {
            "name": "skill-creator",
            "id": "retained-catalog-id",
            "revision": bundle["revision"],
        }
        result = await trusted_creators(session, [binding])
    assert result == {"skill-creator": bundle["revision"]}


async def test_installed_but_unbound_builtin_does_not_add_guidance(app):
    async with app.state.db.sessions.begin() as session:
        await ensure_builtins(session)
        agent_creator = await session.scalar(
            select(Skill).where(Skill.name == "agent-creator")
        )
        assert await trusted_creators(session, []) == {}
        binding = {
            "name": "agent-creator",
            "id": agent_creator.id,
            "revision": agent_creator.revision,
        }
        assert "skill-creator" not in await trusted_creators(session, [binding])


async def test_same_name_marketplace_bundle_does_not_receive_builtin_adaptation(app):
    revision = bundles()["skill-creator"]["revision"]
    async with app.state.db.sessions.begin() as session:
        session.add(
            Skill(
                id="marketplace-copy",
                name="skill-creator",
                description="Same bytes and name, not a system builtin",
                source="upload",
                revision=revision,
                enabled=True,
                builtin=False,
            )
        )
    async with app.state.db.sessions() as session:
        binding = {
            "name": "skill-creator",
            "id": "marketplace-copy",
            "revision": revision,
        }
        assert await trusted_creators(session, [binding]) == {}


async def test_private_or_other_revision_never_uses_current_builtin_guidance(app):
    async with app.state.db.sessions.begin() as session:
        await ensure_builtins(session)
        skill = await session.scalar(select(Skill).where(Skill.name == "skill-creator"))
        for binding in (
            {"id": skill.id, "revision": skill.revision, "kind": "draft"},
            {"id": skill.id, "revision": "different-frozen-revision"},
            {"id": "missing-id", "revision": skill.revision},
        ):
            assert (
                await trusted_creators(session, [{"name": "skill-creator", **binding}])
                == {}
            )
