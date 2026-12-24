import json
import uuid
from contextlib import aclosing

import pytest
from conftest import authenticated
from pydantic import ValidationError
from scenarios import configure, execute_tool
from sqlalchemy import select
from test_model_settings import admin
from test_skill_installations import public_skill
from toolkit import toolset

from orchmesh.platform.coordination import Claim
from orchmesh.platform.turn import prepare
from orchmesh.prompt_settings import DEFAULTS, read_prompts
from orchmesh.storage import AgentDefinition, Knowledge, Task


async def test_author_tools_reject_implicit_casts_and_injected_parameters(app):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Check inputs", "invalid-authoring")
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
        for name, args in [
            ("find_skill", {"limit": 3.0}),
            ("find_skill", {"offset": False}),
            ("find_skill", {"limit": "3"}),
            ("find_skill", {"scope": "private"}),
            ("inspect_skill", {"request": {"id": "unknown"}}),
            ("list_mcp_servers", {"query": "x" * 201}),
            ("list_mcp_servers", {"limit": 21}),
            ("list_agent_drafts", {"limit": 0}),
            ("inspect_skill", {"file_offset": -1}),
            ("list_agent_drafts", {"owner_id": str(owner)}),
            ("save_agent_draft", {"id": None}),
            ("save_agent_draft", {"tools": None}),
            ("save_agent_draft", {"shareable": 1}),
            ("save_agent_draft", {"example": " "}),
            ("save_agent_draft", {"published_version": "fake"}),
            ("list_agent_drafts", {"action": "submit"}),
            ("list_agent_drafts", {"action": "trial", "example": "x" * 32001}),
            ("save_agent_draft", {"skills": [{"id": "s", "revision": "r", "x": 1}]}),
            ("save_agent_draft", {"mcps": [{"id": "m", "token": "forged"}]}),
            ("save_skill_draft", {"path": "draft", "id": "s", "version": True}),
        ]:
            with pytest.raises(ValidationError):
                await execute_tool(manager, task, name, args, "rejected")
        result = await execute_tool(manager, task, "list_agent_drafts", {}, "list")
        assert result["agents"] == [] and result["total"] == 0


async def test_author_lists_page_after_ownership_and_search_filters(app):
    from test_agent_mcp import connection

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Drafts", "paged")
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, tid)
            for name in ("hidden", "foreign", "second", "first"):
                session.add(
                    AgentDefinition(
                        id=name,
                        owner_id=uuid.uuid4() if name == "foreign" else owner,
                        archived=name == "hidden",
                        draft={
                            "name": name,
                            "description": "x" * 1000 + "核对订单",
                            "instructions": "private",
                        },
                    )
                )
        for name in ("hidden", "foreign"):
            excluded = await execute_tool(
                manager, task, "list_agent_drafts", {"id": name}, name
            )
            assert excluded["agents"] == []
        await connection(client, "order-b")
        await connection(client, "other")
        await connection(client, "order-a")
        for tool, field, query, expected in [
            ("list_agent_drafts", "agents", "核对", ["first", "second"]),
            ("list_mcp_servers", "mcps", "order", ["order-a", "order-b"]),
        ]:
            offset = 0
            for name in expected:
                page = await execute_tool(
                    manager,
                    task,
                    tool,
                    {"query": query, "limit": 1, "offset": offset},
                    tool + name,
                )
                assert page["total"] == 2
                assert [item["name"] for item in page[field]] == [name]
                assert "private" not in str(page) and len(str(page)) < 600
                offset = page["next_offset"]
            assert offset is None


async def test_skill_queries_keep_user_marketplace_and_task_scopes_separate(
    app, monkeypatch
):
    manager = configure(app)
    client, owner = await admin(app)
    async with aclosing(client):
        installed = await public_skill(client, "my-installed")
        catalog_only = await public_skill(client, "catalog-only")
        await client.put(f"/api/skill-installations/{installed['id']}")
        draft_response = await client.post(
            "/api/skill-authoring/drafts",
            json={
                "content": (
                    "---\nname: my-private\ndescription: Private proof\n"
                    "---\nPrivate body."
                ),
                "request_id": "my-private",
            },
        )
        assert draft_response.status_code == 200, draft_response.text
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "What skills do you have?", "my-skills")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        result = await execute_tool(
            manager, task, "find_skill", {"scope": "mine"}, "my-list"
        )
        assert {item["name"] for item in result["skills"]} == {
            "my-installed",
            "my-private",
        }
        assert result["scope"] == "mine" and "current_task_skills" not in result
        assert not any(item["available_in_current_task"] for item in result["skills"])
        private = draft_response.json()
        with pytest.raises(ValueError, match="SKILL_NOT_SELECTED"):
            await execute_tool(
                manager, task, "inspect_skill", {"id": private["id"]}, "my-preview"
            )
        selected = (await client.post("/api/conversations")).json()["id"]
        selection = await manager.admit(
            owner, selected, "/my-private inspect", "selected-draft"
        )
        async with app.state.db.sessions() as session:
            explicit = await session.get(Task, selection)
        preview = await execute_tool(
            manager,
            explicit,
            "inspect_skill",
            {"id": private["id"]},
            "selected-preview",
        )
        assert preview["definition"]["content"] == "Private body."
        with pytest.raises(ValueError, match="我的技能"):
            await execute_tool(
                manager, task, "inspect_skill", {"id": catalog_only["id"]}, "peek"
            )
        other = await authenticated(app, "two@example.com")
        async with aclosing(other):
            foreign = await other.post(
                "/api/skill-authoring/drafts",
                json={
                    "content": (
                        "---\nname: other-private\ndescription: Private\n"
                        "---\nOther body."
                    ),
                    "request_id": "other-private",
                },
            )
            assert foreign.status_code == 200, foreign.text
            for scope in ("mine", "catalog", "current"):
                with pytest.raises(ValueError, match="我的技能"):
                    await execute_tool(
                        manager,
                        task,
                        "inspect_skill",
                        {"id": foreign.json()["id"], "scope": scope},
                        "foreign:" + scope,
                    )
        catalog = await execute_tool(
            manager, task, "find_skill", {"scope": "catalog"}, "catalog"
        )
        assert {item["name"] for item in catalog["skills"]} == {
            "my-installed",
            "catalog-only",
        }
        catalog_preview = await execute_tool(
            manager,
            task,
            "inspect_skill",
            {"id": catalog_only["id"], "scope": "catalog"},
            "catalog-preview",
        )
        assert catalog_preview["preview_only"]
        assert not catalog_preview["available_in_current_task"]
        bound = await execute_tool(
            manager,
            task,
            "save_agent_draft",
            {
                "name": "Catalog skill helper",
                "description": "Uses a public catalog binding",
                "instructions": "Follow the bound skill",
                "skills": [
                    {"id": catalog_only["id"], "revision": catalog_only["revision"]}
                ],
            },
            "catalog-binding",
        )
        assert (
            bound.metadata["agent_card"]["definition"]["skills"][0]["id"]
            == catalog_only["id"]
        )
        current = await execute_tool(
            manager, task, "find_skill", {"scope": "current"}, "current"
        )
        assert current["skills"] == []
        async with app.state.db.sessions() as session:
            assert (await session.get(Task, tid)).definition["skills"] == []


async def test_current_skill_query_keeps_the_tasks_frozen_version(app, monkeypatch):
    manager = configure(app)
    client, owner = await admin(app)
    async with aclosing(client):
        skill = await public_skill(client, "frozen-query")
        await client.put(f"/api/skill-installations/{skill['id']}")
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "/frozen-query use it", "frozen-query")
        changed = await client.put(
            f"/api/skills/{skill['id']}/file",
            json={
                "path": "SKILL.md",
                "revision": skill["revision"],
                "content": (
                    "---\nname: frozen-query\ndescription: Updated\n---\nNew body."
                ),
            },
        )
        assert changed.status_code == 200, changed.text
        await client.delete(f"/api/skill-installations/{skill['id']}")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        mine = await execute_tool(
            manager, task, "find_skill", {"scope": "mine"}, "mine-after-removal"
        )
        assert mine["skills"] == []
        assert "current_task_skills" not in mine
        current = await execute_tool(
            manager, task, "find_skill", {"scope": "current"}, "frozen-list"
        )
        assert current["skills"][0]["available_in_current_task"]
        assert current["skills"][0]["revision"] == skill["revision"]
        preview = await execute_tool(
            manager,
            task,
            "inspect_skill",
            {"id": skill["id"], "scope": "current"},
            "frozen-preview",
        )
        assert preview["revision"] == skill["revision"]
        assert preview["definition"]["content"] == "Return SKILL_V1."
        (
            await client.put(
                f"/api/skills/{skill['id']}/state",
                json={"enabled": False, "revision": changed.json()["revision"]},
            )
        ).raise_for_status()
        for name, args in [
            ("inspect_skill", {"id": skill["id"], "scope": "current"}),
            ("read", {"path": "/skills/frozen-query/SKILL.md"}),
        ]:
            with pytest.raises(ValueError, match="SKILL_REVOKED"):
                await execute_tool(manager, task, name, args, "revoked-" + name)


@pytest.mark.parametrize(
    ("tools", "expected"),
    [(None, []), ([], []), (["collaboration"], ["collaboration"])],
)
async def test_authoring_defaults_and_edits_keep_explicit_tool_choices(
    app, monkeypatch, tools, expected
):
    manager = configure(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Create an agent", "author-defaults")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        args = dict(name="Helper", description="", instructions="Work")
        if tools is not None:
            args["tools"] = tools
        saved = await execute_tool(manager, task, "save_agent_draft", args, "create")
        assert saved.metadata["agent_card"]["definition"]["tools"] == expected
        updated = await execute_tool(
            manager,
            task,
            "save_agent_draft",
            dict(
                id=saved.return_value["draft_id"],
                expected_revision=saved.return_value["revision"],
                name="Helper",
                description="",
                instructions="Updated work",
            ),
            "edit",
        )
        assert updated.return_value["draft_id"] == saved.return_value["draft_id"]
        assert updated.metadata["agent_card"]["definition"]["tools"] == expected


async def test_default_orchmesh_saves_owned_drafts_without_publishing(app, monkeypatch):
    manager = configure(app)
    client = await authenticated(app)
    async with aclosing(client):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Create an agent", "author")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        assert task.definition["agent_authoring"]
        args = dict(
            name="Writing helper",
            description="Edit text",
            instructions="Edit faithfully",
            tools=[],
            skills=[],
            knowledge_ids=[],
        )
        saved = await execute_tool(manager, task, "save_agent_draft", args, "save")
        assert saved.return_value["kind"] == "orchmesh.agent-draft"
        assert (
            await execute_tool(manager, task, "save_agent_draft", args, "save") == saved
        )
        with pytest.raises(ValueError, match="identity conflict"):
            await execute_tool(manager, task, "save_agent_draft", {}, "save")
        listing = await execute_tool(manager, task, "list_agent_drafts", {}, "list")
        assert listing["agents"][0]["id"] == saved.return_value["draft_id"]
        assert "Edit faithfully" not in str(listing)
        full = await execute_tool(
            manager,
            task,
            "list_agent_drafts",
            {"id": saved.return_value["draft_id"]},
            "read",
        )
        assert full["agents"][0]["draft"] == saved.metadata["agent_card"]["definition"]
        updated = await execute_tool(
            manager,
            task,
            "save_agent_draft",
            {
                **args,
                "id": saved.return_value["draft_id"],
                "expected_revision": full["agents"][0]["revision"],
                "description": "Updated",
            },
            "update",
        )
        assert updated.metadata["agent_card"]["definition"]["description"] == "Updated"
        assert updated.return_value["revision"] == saved.return_value["revision"] + 1
        path = f"/api/agents/{saved.return_value['draft_id']}"
        edit = await client.put(
            path,
            json={
                **updated.metadata["agent_card"]["definition"],
                "instructions": "Changed on the web",
                "expected_revision": updated.return_value["revision"],
            },
        )
        edit.raise_for_status()
        with pytest.raises(ValueError, match="STALE_DRAFT"):
            await execute_tool(
                manager,
                task,
                "save_agent_draft",
                {
                    "id": saved.return_value["draft_id"],
                    "expected_revision": updated.return_value["revision"],
                    "instructions": "Stale chat edit",
                },
                "stale",
            )
        assert (await client.get(path)).json()["draft"] == edit.json()["draft"]
        async with app.state.db.sessions() as session:
            drafts = list(await session.scalars(select(AgentDefinition)))
            assert len(drafts) == 1
            assert drafts[0].owner_id == owner and drafts[0].published_version is None
            turn = await prepare(session, task, Claim.current(task))
        # The default assistant, even for an admin, never gains public Skill writes.
        exposed = toolset(turn).tools.keys()
        assert {"save_agent_draft", "find_skill", "inspect_skill"} <= exposed
        assert "list_skills" not in exposed
        assert not {"import_skill", "edit_skill_file"} & exposed


async def test_authoring_can_list_bind_and_preserve_shared_mcp_connections(
    app, monkeypatch
):
    manager = configure(app)
    client = await authenticated(app)
    async with aclosing(client):
        connection = (
            await client.post(
                "/api/mcp",
                json={
                    "name": "research",
                    "url": "https://private.example/mcp",
                    "token": "private-author-key",
                },
            )
        ).json()
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Create an MCP agent", "author-mcp")
        async with app.state.db.sessions() as session:
            task = await session.get(Task, tid)
        from orchmesh.storage import McpServer

        async with manager.db.sessions.begin() as session:
            row = await session.get(McpServer, connection["id"])
            row.last_probe = {
                "catalog_revision": "a" * 64,
                "ok": True,
                "tools": [
                    {"name": f"mcp__research__tool_{i}", "description": "a" * 1000}
                    for i in range(99)
                ]
                + [{"name": "mcp__research__proof", "description": "订单签收凭证"}],
            }
        available = await execute_tool(
            manager, task, "list_mcp_servers", {}, "list-mcps"
        )
        view = available["mcps"][0]
        assert view["tool_count"] == 100 and view["has_more"]
        assert 0 < len(view["tools"]) <= 5 and len(json.dumps(view)) < 2500
        found = await execute_tool(
            manager, task, "list_mcp_servers", {"query": "签收"}, "search-mcps"
        )
        result = found["mcps"][0]
        assert result["tools"] == [
            {"name": "mcp__research__proof", "description": "订单签收凭证"}
        ]
        assert (
            not result["has_more"]
            and len((await client.get("/api/mcp")).json()[0]["probe"]["tools"]) == 100
        )
        assert available["mcps"][0]["id"] == connection["id"]
        assert "private-author-key" not in json.dumps(available)
        assert "private.example" not in json.dumps(available)
        args = {
            "name": "MCP helper",
            "description": "Research",
            "instructions": "Use the research MCP",
            "mcps": [{"id": connection["id"]}],
        }
        saved = await execute_tool(
            manager, task, "save_agent_draft", args, "create-mcp"
        )
        assert saved.metadata["agent_card"]["definition"]["mcps"] == args["mcps"]
        changed = {
            **args,
            "id": saved.return_value["draft_id"],
            "expected_revision": saved.return_value["revision"],
            "instructions": "Updated",
        }
        changed.pop("mcps")
        updated = await execute_tool(
            manager, task, "save_agent_draft", changed, "edit-mcp"
        )
        assert updated.metadata["agent_card"]["definition"]["mcps"] == args["mcps"]
        cleared = await execute_tool(
            manager,
            task,
            "save_agent_draft",
            {
                **changed,
                "expected_revision": updated.return_value["revision"],
                "mcps": [],
            },
            "clear-mcp",
        )
        assert cleared.metadata["agent_card"]["definition"]["mcps"] == []


async def test_agent_authoring_checks_saved_task_and_resource_ownership(
    app, monkeypatch
):
    manager = configure(app)
    client = await authenticated(app)
    other = await authenticated(app, "two@example.com")
    async with aclosing(client), aclosing(other):
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        foreign = uuid.UUID((await other.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        tid = await manager.admit(owner, cid, "Create an agent", "author")
        args = dict(name="Own", description="", instructions="Work", tools=[])
        async with app.state.db.sessions.begin() as session:
            session.add(
                Knowledge(
                    id="foreign-knowledge",
                    owner_id=foreign,
                    title="Private",
                    content="Secret",
                )
            )
            session.add(
                AgentDefinition(
                    id="foreign-agent",
                    owner_id=foreign,
                    draft={**args, "name": "Other"},
                )
            )
            task = await session.get(Task, tid)
        with pytest.raises(ValueError, match="Knowledge"):
            await execute_tool(
                manager,
                task,
                "save_agent_draft",
                {**args, "knowledge_ids": ["foreign-knowledge"]},
                "foreign-k",
            )
        with pytest.raises(ValueError, match="ownership"):
            await execute_tool(
                manager,
                task,
                "save_agent_draft",
                {**args, "id": "foreign-agent"},
                "foreign-a",
            )
        await execute_tool(manager, task, "save_agent_draft", args, "saved")
        for field, value in (
            ("version_id", "custom-version"),
            ("agent_authoring", False),
            ("agent_id", "custom-agent"),
        ):
            async with app.state.db.sessions.begin() as session:
                row = await session.get(Task, tid)
                change_author(row, field, value)
            # The caller's old in-memory Task still claims it can author.
            # A prior receipt must not bypass the current authorization check.
            with pytest.raises(ValueError, match="authoring unavailable"):
                await execute_tool(manager, task, "save_agent_draft", args, "saved")
            with pytest.raises(ValueError, match="authoring unavailable"):
                await execute_tool(
                    manager, task, "save_agent_draft", args, "forged-" + field
                )
            with pytest.raises(ValueError, match="authoring unavailable"):
                await execute_tool(
                    manager, task, "list_agent_drafts", {}, "read-" + field
                )
            async with app.state.db.sessions.begin() as session:
                row = await session.get(Task, tid)
                change_author(
                    row,
                    field,
                    {"version_id": "assistant-v1", "agent_authoring": True}.get(field),
                )


def test_retired_builder_setting_does_not_replace_custom_assistant(tmp_path):
    from orchmesh.config import Settings

    path = tmp_path / "platform-prompts.json"
    values = {
        **DEFAULTS.model_dump(),
        "assistant": "My own assistant",
        "builder": "Legacy custom builder",
    }
    original = json.dumps(values)
    path.write_text(original)
    prompts = read_prompts(Settings(_env_file=None, data_dir=tmp_path))
    assert prompts.assistant == "My own assistant"
    assert "builder" not in prompts.model_dump()
    assert path.read_text() == original


def change_author(task, field, value):
    if field == "version_id":
        task.version_id = value
    else:
        spec = task.inputs.execution_spec
        if field == "agent_authoring":
            value = {**spec["definition"], field: value}
            field = "definition"
        task.inputs.execution_spec = {**spec, field: value}


async def test_draft_action_is_only_a_card_and_never_edits_or_runs(app):
    from scenarios import admit

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
        args = {"name": "核对", "instructions": "只报告差额", "shareable": True}
        saved = await execute_tool(manager, task, "save_agent_draft", args, "new")
        identifier = saved.return_value["draft_id"]
        ref = {"id": identifier}
        edit = {**ref, "expected_revision": 1}
        for i, bad in enumerate(
            [
                {"action": "trial"},
                {**ref, "example": "试试"},
                {**ref, "action": "publish", "example": "立即发布"},
            ]
        ):
            with pytest.raises(ValueError, match="INVALID_DRAFT_ACTION"):
                await execute_tool(manager, task, "list_agent_drafts", bad, str(i))
        with pytest.raises(ValueError, match="EMPTY_DRAFT_EDIT"):
            await execute_tool(
                manager, task, "save_agent_draft", {**edit, "example": "试试"}, "empty"
            )

        no_change = await execute_tool(
            manager, task, "save_agent_draft", {**edit, "tools": []}, "same"
        )
        assert no_change.return_value["revision"] == 1
        assert no_change.return_value["changed_fields"] == []
        action = await execute_tool(
            manager,
            task,
            "list_agent_drafts",
            {**ref, "action": "trial", "example": "订单样例"},
            "trial",
        )
        card = action.metadata["agent_card"]
        assert card["example"] == "订单样例"
        assert card["definition"]["shareable"]
        assert "订单样例" not in str(card["definition"])
        assert {"example", "definition", "card_id"}.isdisjoint(action.return_value)
        assert action.return_value["action"] == "trial"
        assert action.return_value["revision"] == 1
        assert len((await client.get("/api/conversations")).json()) == 1
        updated = await execute_tool(
            manager, task, "save_agent_draft", {**edit, "shareable": False}, "unshare"
        )
        assert updated.return_value["changed_fields"] == ["shareable"]
        assert updated.return_value["revision"] == 2


async def test_publication_audience_is_independent_of_reuse_and_requires_trial(app):
    from scenarios import admit

    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        _, _, tid = await admit(manager, client)
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
        for reuse in (False, True):
            saved = await execute_tool(
                manager,
                task,
                "save_agent_draft",
                {"name": "标注", "instructions": "标注", "shareable": reuse},
                f"save-{reuse}",
            )
            receipt = saved.return_value
            assert receipt["publication_scope"] == "所有平台用户"
            assert ("允许同一主任务内复用" in receipt["task_reuse"]) is reuse
            if not reuse:
                assert "仍可直接使用和接受普通委派" in receipt["task_reuse"]
            assert not receipt["has_successful_trial"]
            ref = {"id": receipt["draft_id"]}
            # Neither a missing candidate nor the mere presence of a candidate
            # proves the author has a successful trial to select.
            for candidate in (None, str(uuid.uuid4())):
                async with manager.db.sessions.begin() as session:
                    agent = await session.get(AgentDefinition, ref["id"])
                    agent.candidate_version = candidate
                action = await execute_tool(
                    manager,
                    task,
                    "list_agent_drafts",
                    {**ref, "action": "publish"},
                    f"review-{reuse}-{candidate}",
                )
                assert action.metadata["agent_card"]["action"] == "trial"
                assert "仅作者" in action.return_value["next_step"]
                assert not action.return_value["has_successful_trial"]
                assert action.return_value["published_version"] is None
                detail = await execute_tool(
                    manager, task, "list_agent_drafts", ref, "check"
                )
                for field in (
                    "publication_scope",
                    "task_reuse",
                    "has_successful_trial",
                ):
                    assert detail["agents"][0][field] == receipt[field]


@pytest.mark.parametrize("change", ["unchanged", "newer", "archived", "oversized"])
async def test_failed_task_keeps_only_a_scoped_committed_draft_hint(app, change):
    from scenarios import admit

    from orchmesh.platform.builtin_skills import ensure_builtins
    from orchmesh.platform.lifecycle import finish

    manager = configure(app)
    async with manager.db.sessions.begin() as session:
        await ensure_builtins(session)
    async with aclosing(await authenticated(app)) as client:
        owner, cid, tid = await admit(manager, client, text="Create private assistant")
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
        saved = await execute_tool(
            manager,
            task,
            "save_agent_draft",
            {
                "name": "Example",
                "instructions": "private rules",
                "example": "x" * 513 if change == "oversized" else "sample",
            },
            "save",
        )
        identifier = saved.return_value["draft_id"]
        async with manager.db.sessions.begin() as session:
            task = await session.get(Task, tid)
            await finish(
                session, manager, Claim.current(task), "failed", {"error": "timeout"}
            )
            row = await session.get(AgentDefinition, identifier)
            if change == "newer":
                row.revision += 1
            if change == "archived":
                row.archived = True
        next_id = await manager.admit(owner, cid, "Try again", "continue")
        _, _, other = await admit(manager, client, request_id="elsewhere")
        async with manager.db.sessions() as session:
            task = await session.get(Task, next_id)
            turn = await prepare(session, task, Claim.current(task))
            assert task.inputs.start_after_entry is None
            assert "private rules" not in turn.material
            expected = {"draft_id": identifier, "saved_revision": 1}
            if change == "unchanged":
                expected["example"] = "sample"
            hint = json.loads(turn.material or "{}").get("interrupted_draft")
            assert hint == (None if change == "archived" else expected)
            assert not (await session.get(Task, other)).inputs.execution_spec.get(
                "interrupted_draft"
            )


@pytest.mark.parametrize("custom", [None, "产线复核例会"])
async def test_new_draft_titles_the_creation_chat_unless_renamed(app, custom):
    manager = configure(app)
    async with aclosing(await authenticated(app)) as client:
        owner = uuid.UUID((await client.get("/api/me")).json()["id"])
        cid = (await client.post("/api/conversations")).json()["id"]
        prompt = (
            "/agent-creator 请创建并保存一个用于汽车零部件厂"
            "当月采购核算与质量复核的智能体，名字叫注塑质检员。"
        )
        tid = await manager.admit(owner, cid, prompt, "author-title")
        if custom:
            changed = await client.patch(
                f"/api/conversations/{cid}", json={"title": custom}
            )
            assert changed.status_code == 200
        async with manager.db.sessions() as session:
            task = await session.get(Task, tid)
        await execute_tool(
            manager,
            task,
            "save_agent_draft",
            {"name": "注塑质检员", "instructions": "复核一次合格率"},
            "save",
        )
        chats = (await client.get("/api/conversations")).json()
        assert next(row["title"] for row in chats if row["id"] == cid) == (
            custom or "创建 · 注塑质检员"
        )
