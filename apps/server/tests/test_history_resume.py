"""Exercise the stored Task boundary with Pydantic AI and a local Harness store."""

from contextlib import aclosing
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from conftest import authenticated
from pydantic_ai import Agent, DeferredToolRequests
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai_harness import AskUser
from pydantic_ai_harness.conversation_store import SqliteConversationStore
from scenarios import admit, configure, start
from test_task_coordination import answer_for, question

from orchmesh.platform import agent, history, lifecycle, tools, transcript
from orchmesh.platform.dependencies import RunDeps
from orchmesh.platform.turn import prepare_input
from orchmesh.storage import Task


async def test_continue_after_mixed_tool_and_question_batches(
    app, monkeypatch, tmp_path
):
    service = configure(app)
    log = SqliteConversationStore(database=tmp_path / "history.sqlite")
    monkeypatch.setattr(history, "store", AsyncMock(return_value=log))
    requests = []

    async def model(messages, info):
        requests.append(messages)
        if len(requests) <= 2:
            group = "collaboration" if len(requests) == 1 else "workspace"
            return ModelResponse(
                [
                    ToolCallPart("load_capability", {"id": group}, group),
                    ToolCallPart("ask_user_question", question().payload, "ask"),
                ]
            )
        return ModelResponse([TextPart("done")])

    runtime = Agent(
        FunctionModel(model),
        deps_type=RunDeps,
        capabilities=[
            AskUser(answerer=None),
            *tools.capabilities(),
            agent.InspectRequest(),
        ],
        output_type=[str, DeferredToolRequests],
    )

    async def run(token, answers=None, *, narrow=False):
        turn, packed = await prepare_input(service, token, resuming=answers is not None)
        if narrow:
            # Constrain the model attempt after the durable snapshot has been built.
            turn = replace(turn, model={"context_window": 8192})
        result = await agent.run(
            runtime, service, turn, history.unpack(packed), answers
        )
        current = history.window(result.conversation, turn.offset)
        summary = result.output if isinstance(result.output, str) else None
        async with service.db.sessions.begin() as session:
            return await lifecycle.publish_turn(
                session, service, token, current, summary, {}
            )

    async with aclosing(await authenticated(app)) as client:
        owner, cid, tid = await admit(service, client, text="旧" * 5800)
        pause = await run(await start(service, tid))
        for answer in ("华东", "华南"):
            response = await client.post(
                f"/api/tasks/{tid}/answers", json=answer_for(pause, answer)
            )
            assert response.status_code == 200
            async with service.db.sessions.begin() as session:
                resume = await lifecycle.advance(session, service, tid, pause)
            pause = await run(resume.token, resume.results)
        assert pause is None

    async def follow(prompt):
        next_id = await service.admit(owner, cid, prompt, prompt)
        token = await start(service, next_id)
        async with service.db.sessions.begin() as session:
            task = await session.get(Task, next_id)
            await history.open_branch(session, task)
        return token, task

    token, second = await follow("continue")
    before = await log.load_entries(second.session_id, scope=str(owner))
    assert await run(token) is None
    after = await log.load_entries(second.session_id, scope=str(owner))
    assert after[:-2] == before
    assert after[-2].message.parts[0].content == "continue"
    assert after[-1].message.parts[0].content == "done"
    assert [
        part.content
        for msg in requests[-1]
        for part in msg.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == "ask_user_question"
    ] == [{"地区": ["华东"]}, {"地区": ["华南"]}]

    # The next request drops only the first Task. Its two pairs of adjacent
    # results count as four stored entries even though the model saw two.
    token, third = await follow("latest")
    assert await run(token, narrow=True) is None
    assert requests[-1][0].parts[0].content == "continue"
    monkeypatch.setattr(transcript, "store", AsyncMock(return_value=log))
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    )
    prompt = await transcript.effective_prompt(session, third)
    assert prompt["input"]["omitted_messages"] == len(before)
    assert [row["content"][0]["text"] for row in prompt["input"]["messages"]] == [
        "continue",
        "done",
        "latest",
    ]
