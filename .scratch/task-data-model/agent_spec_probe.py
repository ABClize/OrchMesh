"""Run this probe from the repository root with apps/server/.venv/bin/python -B.

Only synthetic fixtures and FunctionModel. No DB, workspace or MCP connection.
"""

import asyncio
import json
import os
import socket
import warnings
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

from jsonschema import Draft202012Validator
from orchmesh.platform.catalog import Definition, freeze_definition
from orchmesh.storage import AgentDefinition, Knowledge, McpServer, Skill, SkillRevision
from pydantic import ValidationError
from pydantic_ai import (
    Agent,
    AgentSpec,
    CapabilityNamespace,
    DeferredToolRequests,
    models,
)
from pydantic_ai.agent.spec import get_capability_registry
from pydantic_ai.exceptions import UserError
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai_harness import AskUser
from pytest import raises

ASK = {"AskUser": {"answerer": None}}
SCHEMA = Draft202012Validator(
    AgentSpec.model_json_schema_with_capabilities(custom_capability_types=[AskUser])
)


async def publication() -> None:
    owner = UUID(int=1)
    draft = Definition.model_validate(
        {
            "name": "报价助手",
            "description": "报价",
            "instructions": "按手册报价。",
            "tools": ["web", "execution"],
            "knowledge_ids": ["manual"],
            "skills": [{"id": "template", "revision": "r1"}],
            "mcps": [{"id": "stock"}],
        }
    )
    with raises(ValidationError):
        Definition.model_validate({**draft.model_dump(), "model": "test"})
    agent = AgentDefinition(owner_id=owner, draft=draft.model_dump())
    manual = Knowledge(owner_id=owner, title="手册", content="第一版")
    rows = {
        (Knowledge, "manual"): manual,
        (McpServer, "stock"): McpServer(id="stock", owner_id=owner, name="stock"),
        (Skill, "template"): Skill(
            id="template", name="template", revision="r1", enabled=True
        ),
        (SkillRevision, "r1"): SkillRevision(
            id="r1", definition={"name": "template", "description": "报价单"}
        ),
    }

    class Session:
        async def get(self, table: type, key: str, **kwargs: object) -> object:
            return rows[table, key]

    before = await freeze_definition(Session(), agent)
    manual.content = "第二版"
    after = await freeze_definition(Session(), agent)
    assert before != after and before["knowledge"][0]["content"] == "第一版"
    assert AgentSpec.from_dict(before) == AgentSpec.from_dict(after)
    kept = AgentSpec.from_dict(before).model_dump(exclude_defaults=True)
    assert set(kept) == {"name", "description", "instructions"}
    assert not SCHEMA.is_valid(before) and SCHEMA.is_valid({})
    with raises(ValidationError):
        AgentSpec.model_validate(before, extra="forbid")
    print(
        "different publications, equal AgentSpec. dropped",
        sorted(before.keys() - kept.keys()),
    )
    extra = draft.model_dump()
    extra["skills"][0]["unexpected"] = True
    extra["mcps"][0]["unexpected"] = True
    assert Definition.model_validate(extra) == draft
    with raises(ValidationError) as exc:
        Definition.model_validate(extra, extra="forbid")
    assert len(exc.value.errors()) == 2


def round_trip() -> None:
    data = {"instructions": "报价", "capabilities": [ASK]}
    spec = AgentSpec.from_dict(data)
    assert SCHEMA.is_valid(data)
    long_form = spec.model_dump(mode="json", exclude_defaults=True)
    assert AgentSpec.from_dict(long_form) == spec and not SCHEMA.is_valid(long_form)
    assert not hasattr(Agent, "to_spec") and not hasattr(Agent, "to_file")
    with TemporaryDirectory() as folder:
        for suffix in ("yaml", "json"):
            path = Path(folder) / f"agent.{suffix}"
            spec.to_file(path, custom_capability_types=[AskUser])
            loaded = AgentSpec.from_file(path)
            assert loaded.json_schema_path == (
                "agent_schema.json" if suffix == "json" else None
            )
            assert loaded.model_copy(update={"json_schema_path": None}) == spec
            spec.to_file(path, schema_path=None)
            assert AgentSpec.from_file(path) == spec
            if suffix == "json":
                assert json.loads(path.read_text()) == data
    print("file round trip OK. default JSON adds $schema, YAML uses comment")


async def tools_and_model() -> None:
    invalid = {"capabilities": [{"AskUser": {"answerer": "invalid"}}]}
    assert not SCHEMA.is_valid(invalid)
    Agent.from_spec(invalid, custom_capability_types=[AskUser])  # construction only
    unknown = AgentSpec.from_dict({"capabilities": ["Unregistered"]})
    with raises(ValueError, match="Unregistered"):
        Agent.from_spec(unknown)
    with raises(ValueError, match="AskUser"):
        Agent.from_spec({"capabilities": [ASK]})
    with raises(ValueError, match="answerer"):
        Agent.from_spec(
            {"capabilities": ["AskUser"]}, custom_capability_types=[AskUser]
        )

    namespace = CapabilityNamespace(
        names={"AskUser": "pydantic_ai_harness.ask_user:AskUser"}
    )
    assert {"AskUser", "LocalWorkspace", "MCP"} <= get_capability_registry(
        namespace=namespace
    ).keys()
    mcp = {
        "capabilities": [
            {
                "MCP": {
                    "url": "https://example.invalid/",
                    "authorization_token": "synthetic-marker",
                }
            }
        ]
    }
    assert SCHEMA.is_valid(mcp)
    assert "synthetic-marker" in AgentSpec.from_dict(mcp).model_dump_json()
    assert SCHEMA.is_valid({"capabilities": [{"LocalWorkspace": {"working_dir": "."}}]})

    missing = "ORCHMESH_SPEC_PROBE_UNSET"
    provider = {
        "name": "test",
        "base_url": "https://example.invalid/",
        "api_key": {"env": missing},
    }
    model = {"name": "openai-chat:probe", "provider": {"OpenAICompatible": provider}}
    assert SCHEMA.is_valid({"model": model})
    with patch.dict(os.environ):
        os.environ.pop(missing, None)
        with raises(UserError, match=missing):
            Agent.from_spec({"model": model}, defer_model_check=True)
    literal = {"OpenAICompatible": {**provider, "api_key": "synthetic-marker"}}
    with raises(UserError, match="secret"):
        Agent.from_spec({"model": {**model, "provider": literal}})
    with raises(UserError, match="Unknown model"):
        Agent.from_spec({"model": "fiction:unknown"})

    def python_tool() -> str:
        raise AssertionError("This tool should only be listed")

    def inspect_request(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert info.instructions and info.instructions.startswith("SPEC\n\nPYTHON")
        assert {t.name for t in info.function_tools} == {
            "probe_ask_user_question",
            "python_tool",
        }
        settings = dict(info.model_settings or {})
        assert settings.get("max_tokens") == 40
        assert settings.get("probe_option") == "kept"
        return ModelResponse(parts=[TextPart("done")])

    data = {
        "model": model,
        "model_settings": {"max_tokens": 20, "probe_option": "kept"},
        "instructions": "SPEC",
        "capabilities": [{"PrefixTools": {"prefix": "probe", "capability": ASK}}],
    }
    assert SCHEMA.is_valid(data)
    agent = Agent.from_spec(
        data,
        capability_namespace=namespace,
        model=FunctionModel(inspect_request),
        model_settings={"max_tokens": 40},
        output_type=[str, DeferredToolRequests],
        tools=[python_tool],
        instructions="PYTHON",
        capabilities=[],
    )
    assert (await agent.run("probe")).output == "done"
    with raises(ValueError, match="AskUser"):
        await agent.run("probe", spec={"capabilities": [ASK]})
    print("nested AskUser + Python tool visible. model replaced, settings merged")


async def run_fields() -> None:
    def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if info.output_tools:
            call = ToolCallPart(info.output_tools[0].name, {"other": True})
            return ModelResponse(parts=[call])
        return ModelResponse(parts=[TextPart(info.instructions or "plain")])

    output = {
        "type": "object",
        "properties": {"sku": {"type": "string"}},
        "required": ["sku"],
        "additionalProperties": False,
    }
    spec = {"output_schema": output}
    agent = Agent.from_spec(spec, model=FunctionModel(reply))
    result = (await agent.run("probe")).output
    assert result == {"other": True} and not Draft202012Validator(output).is_valid(
        result
    )

    plain = Agent(FunctionModel(reply))
    run_spec = {
        **spec,
        "deps_schema": {"type": "object"},
        "tool_timeout": 1,
        "end_strategy": "exhaustive",
        "description": "demo",
    }
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert (await plain.run("probe", spec=run_spec)).output == "plain"
    assert all(any(f"field '{k}'" in str(w.message) for w in caught) for k in run_spec)
    print("invalid output accepted. ignored at run time", sorted(run_spec))
    text = "literal {{example}}"
    assert (await plain.run("probe", instructions=text)).output == text
    if find_spec("pydantic_handlebars") is None:
        with raises(ImportError, match="pydantic-handlebars"):
            AgentSpec.from_dict({"instructions": text})
        print("literal braces OK via run instructions. spec needs pydantic-handlebars")


async def main() -> None:
    for package, expected in (
        ("pydantic-ai-slim", "2.83.0"),
        ("pydantic-ai-harness", "0.83.0"),
    ):
        assert version(package) == expected
        print(package, expected)
    await publication()
    round_trip()
    await tools_and_model()
    await run_fields()


if __name__ == "__main__":
    with (
        models.override_allow_model_requests(False),
        patch.object(
            socket.socket, "connect", side_effect=AssertionError("no network")
        ),
    ):
        asyncio.run(main())
