"""Durable task orchestration; DBOS owns scheduling, recovery and waiting."""

import asyncio
import copy
import json
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from dbos import DBOS, DBOSClient
from fastapi import HTTPException
from sqlalchemy import delete, or_, select

from ..config import Settings
from ..dsh.events import Adapter, history
from ..dsh.messages import Messages
from ..logging import failure, logger
from ..prompt_settings import DEFAULTS, read_prompts
from ..storage import (
    AgentDefinition,
    AgentVersion,
    Answer,
    Artifact,
    Conversation,
    Database,
    Memory,
    Preference,
    Task,
    TaskWait,
    User,
    require_record,
)
from .sandbox import Sandboxes
from .sessions import binding
from .sessions import read as read_session
from .task_workspace import TaskWorkspaces
from .tool_errors import tool_error_message

if TYPE_CHECKING:
    from .protocol import Protocol

ACTIVE = ("queued", "running", "waiting")
SETTLED = ("completed", "failed", "stopped", "waiting_message")
_engine = None


def engine():
    if _engine is None:
        raise RuntimeError("Task engine is not initialized")
    return _engine


@DBOS.step(
    retries_allowed=True,
    max_attempts=3,
    interval_seconds=1,
    should_retry=lambda error: isinstance(error, ChildProcessError),
    preemptible=True,
)
async def run_session(task_id: str, continuation: bool, answer: dict | None) -> dict:
    return await engine().run(task_id, continuation, answer)


@DBOS.step()
async def publish(task_id: str, result: dict) -> dict:
    async with engine().db.sessions.begin() as session:
        task = await session.scalar(
            select(Task).where(Task.id == task_id).with_for_update()
        )
        if task is None:
            raise RuntimeError("Task not found")
        phase = result["phase"]
        resume_answer = None
        if task.status != "stopped":
            if phase == "waiting_message":
                # Serialize against answer admission. An answer committed before
                # the deadline wins even if its worker notification was delayed.
                for question in result.get("expiredQuestions", []):
                    accepted = await session.get(
                        Answer, f"{task_id}:{question['callId']}"
                    )
                    if accepted:
                        resume_answer = {
                            "call_id": accepted.call_id,
                            "answer": accepted.answer,
                        }
                        phase = "question"
                        break
            task.status = (
                phase
                if phase in ("failed", "completed", "waiting_message")
                else "waiting"
            )
            from .artifacts import capture

            if result["events"]:
                task.messages = await capture(
                    engine(), session, task, history(result["events"])[0]
                )
            questions = (
                result.get("expiredQuestions", [])
                if resume_answer
                else result.get("questions", [])
            )
            task.questions = [
                {
                    **q,
                    **(
                        {"deadline": result["questionDeadline"]}
                        if result.get("questionDeadline")
                        else {}
                    ),
                }
                for q in questions
            ]
            task.error = result.get("error") or (
                "DSH execution did not complete; saved session is retained."
                if task.status == "failed"
                else None
            )
            task.revision += 1
            if task.status in ("completed", "failed", "waiting_message"):
                if task.session_id is not None:
                    task.session_end_seq = result["endSeqExclusive"]
                task.finished_at = task.finished_at or datetime.now(UTC).isoformat()
                await session.execute(
                    delete(TaskWait).where(TaskWait.waiter_id == task.id)
                )
    await engine().workspaces.reclaim(task_id)
    protocol = engine().protocol
    if protocol is not None:
        await protocol.project(task_id)
    return {"phase": phase, "resumeAnswer": resume_answer}


@DBOS.step()
async def mark_failed(task_id: str, timed_out: bool = False):
    await engine().seal_terminal(task_id)
    async with engine().db.sessions.begin() as session:
        task = await require_record(session, Task, task_id)
        if task.status != "stopped":
            task.status = "failed"
            task.finished_at = task.finished_at or datetime.now(UTC).isoformat()
            task.error = (
                "平台操作取消尚未确认，已保留执行占用；请核对操作状态。"
                if task_id in engine().cleanup_pending
                else "执行超时，已保留会话与已交付产物；重试前请核对工具状态。"
                if timed_out
                else (
                    "Task execution failed. "
                    "Saved session and submitted artifacts are retained."
                )
            )
    await engine().workspaces.reclaim(task_id)
    protocol = engine().protocol
    if protocol is not None:
        await protocol.project(task_id)


@DBOS.workflow()
async def execute_task(task_id: str):
    continuation, answer = False, None
    while True:
        try:
            result = await run_session(task_id, continuation, answer)
            result.update(await publish(task_id, result) or {})
        except Exception as error:
            await mark_failed(task_id, timed_out=isinstance(error, TimeoutError))
            raise
        if result["phase"] in SETTLED:
            return
        if result["phase"] == "question":
            answer = result.get("resumeAnswer")
            while answer is None:
                deadline = result.get("questionDeadline")
                seconds = (
                    max(0, deadline / 1000 - datetime.now(UTC).timestamp())
                    if deadline
                    else 86400
                )
                answer = await DBOS.recv_async(topic="answer", timeout_seconds=seconds)
                if answer is None and deadline:
                    answer = {"timeout": True}
        else:
            answer = None
        continuation = True


class Engine:
    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings
        self.sandboxes = Sandboxes(settings)
        self.client: DBOSClient | None = None
        self.protocol: Protocol | None = None
        self.live = {}
        self.cleanup_pending: set[str] = set()
        self.workspaces = TaskWorkspaces(
            db,
            self.sandboxes,
            lambda task_id: task_id in self.live or task_id in self.cleanup_pending,
        )
        self.storage_finalizers: set[asyncio.Task[bool]] = set()

    async def start(self):
        global _engine
        _engine = self
        await self.workspaces.reclaim_terminal()
        DBOS(
            config={
                "name": "orchmesh",
                "system_database_url": self.settings.database_url,
                "application_version": "agent-platform-v1",
                "enable_otlp": False,
            }
        )
        DBOS.launch()
        await DBOS.register_queue_async("agent-tasks", polling_interval_sec=0.2)
        self.client = DBOSClient(
            system_database_url=self.settings.database_url, application_name="orchmesh"
        )

    async def close(self):
        await asyncio.to_thread(DBOS.destroy, workflow_completion_timeout_sec=0)
        if self.storage_finalizers:
            await asyncio.gather(*self.storage_finalizers, return_exceptions=True)
        if self.client:
            self.client.destroy()

    async def admit(
        self,
        owner: uuid.UUID,
        conversation_id: str,
        prompt: str,
        request_id: str,
        *,
        skills: list[dict] | None = None,
        quote: str | None = None,
        agent_id: str | None = None,
        parent: Task | None = None,
        a2a_id: str | None = None,
        a2a_context: str | None = None,
    ) -> str:
        from .capabilities import request_identity, select_capabilities

        reconciled: list[str] = []
        skills = skills or []
        capability_prompt = prompt
        if quote:
            prompt += "\n\n引用内容：\n" + "\n".join(
                "> " + line for line in quote.split("\n")
            )
        async with self.settings._model_lock, self.db.sessions.begin() as session:
            # Conversation row lock also serializes identical request
            # IDs and history heads.
            conversation = await session.scalar(
                select(Conversation)
                .where(
                    Conversation.id == conversation_id, Conversation.user_id == owner
                )
                .with_for_update()
            )
            if conversation is None:
                raise HTTPException(404, "Conversation not found")
            if conversation.archived or conversation.legacy:
                raise HTTPException(409, "Conversation is read-only")
            if parent:
                current_parent = await require_record(session, Task, parent.id)
                if (
                    current_parent.owner_id != owner
                    or current_parent.status not in ACTIVE
                ):
                    raise HTTPException(409, "Parent task is no longer active")
            existing = await session.scalar(
                select(Task).where(
                    Task.owner_id == owner, Task.request_id == request_id
                )
            )
            if existing:
                if (
                    existing.prompt != prompt
                    or existing.conversation_id != conversation_id
                    or existing.definition.get("input_capabilities", {"skills": []})
                    != request_identity(skills)
                ):
                    raise HTTPException(409, "Request identity conflict")
                return existing.id
            if not parent and await session.scalar(
                select(Task.id).where(
                    Task.conversation_id == conversation_id,
                    Task.parent_id.is_(None),
                    or_(Task.status.in_(ACTIVE), Task.id.in_(tuple(self.live))),
                )
            ):
                raise HTTPException(
                    409, "A task is already active in this conversation"
                )
            if not parent:
                # A failed stop/read must not make an unsealed Session reusable.
                # The Conversation lock excludes a new writer while we reconcile
                # terminal Tasks after cancellation or a service restart.
                unsealed = list(
                    await session.scalars(
                        select(Task).where(
                            Task.conversation_id == conversation_id,
                            Task.parent_id.is_(None),
                            Task.session_id.is_not(None),
                            Task.session_start_seq.is_not(None),
                            Task.session_end_seq.is_(None),
                            Task.status.not_in(ACTIVE),
                        )
                    )
                )
                for previous in unsealed:
                    try:
                        sealed: dict = {}
                        await self.final_events(previous.id, sealed)
                    except RuntimeError as error:
                        raise HTTPException(
                            503, "Previous task history is still being finalized"
                        ) from error
                    previous.session_end_seq = sealed["endSeqExclusive"]
                    if sealed["events"]:
                        from .artifacts import capture

                        previous.messages = await capture(
                            self, session, previous, history(sealed["events"])[0]
                        )
                    reconciled.append(previous.id)
            prompts = read_prompts(self.settings)
            definition: dict
            version_id, definition = (
                "assistant-v1",
                {"name": "OrchMesh", "instructions": prompts.assistant},
            )
            selected = agent_id or conversation.agent_id
            if selected:
                from .catalog import freeze_definition

                trial = selected.startswith("draft:")
                identifier = selected.removeprefix("draft:")
                agent = await session.get(AgentDefinition, identifier)
                if not agent or agent.archived:
                    raise HTTPException(404, "Agent not found")
                if trial:
                    if agent.owner_id != owner:
                        raise HTTPException(404, "Draft not found")
                    definition = await freeze_definition(session, agent)
                    version_id = str(uuid.uuid4())
                    session.add(
                        AgentVersion(
                            id=version_id, agent_id=agent.id, definition=definition
                        )
                    )
                else:
                    if not agent.published_version:
                        raise HTTPException(404, "Published agent not found")
                    version = await require_record(
                        session, AgentVersion, agent.published_version
                    )
                    version_id, definition = version.id, version.definition
                from .mcp import freeze_agent_mcps

                await freeze_agent_mcps(
                    session, agent.owner_id, definition.get("mcps", [])
                )
            if not selected:
                from .skills import default_assistant_skills

                try:
                    if conversation.skill_trial:
                        # Retain the frozen binding for conversations created
                        # before private skill trials were removed.
                        from ..storage import SkillDraft, SkillRevision

                        trial_binding = conversation.skill_trial
                        draft = await session.get(SkillDraft, trial_binding["draft_id"])
                        revision = await session.get(
                            SkillRevision, trial_binding["revision"]
                        )
                        if not draft or draft.owner_id != owner or not revision:
                            raise HTTPException(404, "Private skill trial unavailable")
                        definition["skills"] = [
                            {
                                "id": draft.id,
                                "revision": revision.id,
                                "name": revision.definition["name"],
                                "description": revision.definition["description"],
                            }
                        ]
                        definition["skill_trial"] = trial_binding
                    else:
                        definition["skills"] = await default_assistant_skills(
                            session, owner
                        )
                        definition["skill_authoring"] = True
                        definition["agent_authoring"] = True
                        definition["agent_authoring_instructions"] = (
                            "回答当前可用技能时，以原生会话技能目录和本任务注册范围为准。"
                            "预览已知技能时，inspect_skill 可用准确 name 查询。"
                            "创建或修改可复用智能体时，按需加载 agent-creator Skill，"
                            "用 list_agent_drafts 检查已有草稿，"
                            "用 find_skill 搜索公共技能市场，"
                            "用 inspect_skill 的 scope=catalog 预览绑定候选；"
                            "公共目录预览不代表当前任务已注册或加载这些技能。"
                            "通过 save_agent_draft 保存本人草稿并核对返回结果。"
                            "普通任务不需要创建智能体。试运行与发布由用户在界面发起。"
                        )
                        definition["skill_authoring_instructions"] = (
                            "本任务允许在 /workspace/ 创作新技能。"
                            "写好完整 SKILL.md 和所有资源后，"
                            "调用 save_skill_draft 自动保存本人私有草稿，"
                            "核对返回的草稿 ID。"
                            "这与管理公共技能库不同，不授予安装、编辑或发布公共技能的权限。"
                            "由用户在界面明确提交审核，管理员通过后才能发布。"
                        )
                except ValueError as error:
                    raise HTTPException(422, str(error)) from None
            definition = copy.deepcopy(definition)
            if not parent:
                await select_capabilities(
                    session,
                    owner,
                    capability_prompt,
                    definition,
                    skills,
                    pinned=bool(selected or conversation.skill_trial),
                )
            # Native user/tool/assistant history is restored by DSH itself.
            # SQL projections are display data, never model context.
            inherited_inputs = (conversation.session_fork or {}).get("input_ids", [])
            inputs = (
                await session.scalars(
                    select(Artifact).where(
                        Artifact.owner_id == owner,
                        or_(
                            Artifact.conversation_id == conversation_id,
                            Artifact.id.in_(inherited_inputs),
                        ),
                    )
                )
            ).all()
            context = [
                {
                    "id": item.id,
                    "name": item.name,
                    "path": f"/workspace/inputs/{item.id}/{item.name}",
                }
                for item in inputs
            ]
            try:
                if parent:
                    model_snapshot = dict(parent.model)
                else:
                    profile = self.settings.resolve_model(conversation.model_id)
                    if (
                        conversation.reasoning != "default"
                        and conversation.reasoning not in profile.effort_ids
                    ):
                        raise ValueError(
                            "Selected reasoning level is no longer supported"
                        )
                    model_snapshot = profile.snapshot(conversation.reasoning)
            except ValueError as error:
                raise HTTPException(422, str(error)) from error
            if (
                not parent
                and conversation.title == "新对话"
                and not await session.scalar(
                    select(Task.id)
                    .where(
                        Task.conversation_id == conversation_id,
                        Task.parent_id.is_(None),
                    )
                    .limit(1)
                )
            ):
                # Name only the first accepted user message, under the same row
                # lock and transaction as task admission and durable enqueue.
                title = " ".join(prompt.split())
                if title:
                    conversation.title = title if len(title) <= 40 else title[:39] + "…"
            task_id = str(uuid.uuid4())
            if not parent and conversation.session_id is None:
                conversation.session_id = str(uuid.uuid4())
            execution_enabled = False
            if not parent and "execution" in definition.get(
                "tools", ["execution", "collaboration"]
            ):
                # Native history and workspace continue across main Tasks. Keep
                # already-activated tools available while current permissions
                # allow them; a child, fork, or revoked capability cannot grant it.
                execution_enabled = bool(
                    await session.scalar(
                        select(Task.sandbox)
                        .where(
                            Task.owner_id == owner,
                            Task.conversation_id == conversation_id,
                            Task.session_id == conversation.session_id,
                            Task.parent_id.is_(None),
                        )
                        .order_by(Task.created_at.desc(), Task.id.desc())
                        .limit(1)
                    )
                )
            task = Task(
                id=task_id,
                owner_id=owner,
                request_id=request_id,
                conversation_id=conversation_id,
                session_id=str(uuid.uuid4()) if parent else conversation.session_id,
                root_id=parent.root_id if parent else task_id,
                parent_id=parent.id if parent else None,
                agent_id=selected,
                version_id=version_id,
                definition=definition,
                platform_prompt=prompts.platform,
                continuation_prompt=prompts.continuation,
                prompt=prompt,
                context=context,
                model=model_snapshot,
                sandbox=execution_enabled,
                a2a_id=a2a_id,
                a2a_context=a2a_context,
            )
            session.add(task)
            await session.flush()
            assert self.client is not None
            client = self.client
            connection = await session.connection()
            await connection.run_sync(
                lambda conn: client.enqueue_in_transaction(
                    conn,
                    {
                        "workflow_name": "execute_task",
                        "queue_name": "agent-tasks",
                        "workflow_id": task_id,
                    },
                    task_id,
                )
            )
        for previous_id in reconciled:
            await self.workspaces.reclaim(previous_id)
        return task_id

    async def run(self, task_id: str, continuation: bool, answer: dict | None) -> dict:
        # Retain exclusive admission ownership until the actual writer exits,
        # including setup, cancellation, sealing and sandbox cleanup.
        self.live[task_id] = Messages()
        try:
            # Bound the active worker segment, including setup. DBOS waits after
            # this segment exits consume no worker budget. Expiry is a failure,
            # never a replayable SIGKILL.
            async with asyncio.timeout(self.settings.run_timeout):
                result = await self._run(task_id, continuation, answer)
            if result["phase"] in ("completed", "failed", "waiting_message"):
                await self.final_events(task_id, result)
            return result
        finally:
            try:
                async with self.db.sessions() as session:
                    task = await require_record(session, Task, task_id)
                if task.status == "stopped":
                    await self.seal_terminal(task_id)
            finally:
                if task_id not in self.cleanup_pending:
                    self.live.pop(task_id, None)
                    await self.workspaces.reclaim(task_id)

    async def final_events(self, task_id: str, result: dict) -> None:
        """Read only this Task's physical suffix after its worker has exited."""
        async with self.db.sessions() as session:
            task = await require_record(session, Task, task_id)
        if task.session_id is None:
            return
        start = task.session_start_seq
        if start is None:
            result.update(events=[], endSeqExclusive=0)
            return
        root, session_id = binding(self.settings, task)
        length = (
            task.session_end_seq - start if task.session_end_seq is not None else None
        )
        log = await read_session(self.settings, root, session_id, start, length)
        if not log.available:
            raise RuntimeError("Admitted DSH Session log is unavailable")
        result.update(
            events=log.events,
            endSeqExclusive=log.events[-1]["seq"] + 1 if log.events else start,
        )

    async def seal_terminal(self, task_id: str) -> None:
        result: dict = {}
        await self.final_events(task_id, result)
        async with self.db.sessions.begin() as session:
            task = await require_record(session, Task, task_id)
            if task.session_id is not None and task.session_end_seq is None:
                task.session_end_seq = result["endSeqExclusive"]
                if result["events"]:
                    # Stopped and failed output remains visible on the next send.
                    from .artifacts import capture

                    task.messages = await capture(
                        self, session, task, history(result["events"])[0]
                    )
        await self.workspaces.reclaim(task_id)

    async def _run(self, task_id: str, continuation: bool, answer: dict | None) -> dict:
        from .tools import definitions, invoke

        async with self.db.sessions.begin() as session:
            task = await require_record(session, Task, task_id)
            if task.status == "stopped":
                return {"phase": "stopped", "events": []}
            task.status = "running"
            self.live[task_id].messages = copy.deepcopy(task.messages)
            conversation = await require_record(
                session, Conversation, task.conversation_id
            )
            memories = list(
                (
                    await session.scalars(
                        select(Memory).where(
                            Memory.owner_id == task.owner_id,
                            Memory.enabled.is_(True),
                            or_(
                                Memory.agent_id.is_(None),
                                Memory.agent_id == task.agent_id,
                            ),
                        )
                    )
                ).all()
            )
            preference = await session.get(Preference, task.owner_id)
            memory_enabled = preference.memory_enabled if preference else True
            if not memory_enabled:
                memories = []
            peers = list(
                (
                    await session.scalars(
                        select(Task).where(
                            Task.owner_id == task.owner_id,
                            Task.root_id == task.root_id,
                            Task.id != task.id,
                        )
                    )
                ).all()
            )
        recovered = (
            await self.protocol.recover_dependencies(task, include_children=False)
            if self.protocol
            else []
        )
        async with self.db.sessions() as session:
            current = await require_record(session, Task, task_id)
            if current.status == "stopped":
                return {"phase": "stopped", "events": []}
        root = self.sandboxes.root(task_id)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("ORCHMESH_")
        }
        if self.settings.http_proxy.get_secret_value():
            environment.update(
                {
                    "HTTP_PROXY": self.settings.http_proxy.get_secret_value(),
                    "HTTPS_PROXY": self.settings.http_proxy.get_secret_value(),
                    "NO_PROXY": self.settings.no_proxy,
                }
            )
        from .skill_runtime import skill_runtime_guidance
        from .skills import task_skills

        async with self.db.sessions() as session:
            skills = await task_skills(session, task.definition.get("skills", []), root)
            skill_guidance = await skill_runtime_guidance(
                session, task.definition.get("skills", [])
            )
            from .mcp import agent_task_mcps

            mcp_configs = await agent_task_mcps(session, self.settings, task)
            owner = await session.get(User, task.owner_id)
            skill_admin = bool(owner and owner.is_superuser)
        remote = None
        # The official skill consumer needs workingDirectory, which in turn
        # needs a real filesystem. Bind that task filesystem before the first
        # model request; execution tools still require explicit admission.
        if task.sandbox or skills:
            # Inputs are immutable, owner-authorized snapshots. Only workspace
            # copies are exposed to the official SSH tools.
            async with self.db.sessions() as session:
                inputs = (
                    await session.scalars(
                        select(Artifact).where(
                            Artifact.owner_id == task.owner_id,
                            Artifact.id.in_(
                                [item["id"] for item in task.context]
                                if task.session_id is not None
                                else select(Artifact.id).where(
                                    Artifact.conversation_id == task.conversation_id,
                                    Artifact.task_id == "input",
                                )
                            ),
                        )
                    )
                ).all()
            await self.workspaces.prepare(task)
            remote, overrides = await self.sandboxes.start(
                task,
                inputs=[
                    (Path(item.path), f"inputs/{item.id}/{item.name}")
                    for item in inputs
                ],
            )
            environment.update(overrides)
        system_data = {
            "definition": task.definition,
            "execution_environment": {
                "task_id": task.id,
                "workspace": "/workspace",
                "workspace_scope": "task" if task.parent_id else "conversation",
                "workspace_persistent": True,
                "filesystem_ready": remote is not None,
                "filesystem_read_tools_ready": remote is not None,
                "execution_tools_ready": task.sandbox,
                "container_scope": "task",
                "skills": {"path": "/skills", "writable": False},
                "guidance": (
                    "本任务拥有独立的持久工作目录，不与主智能体或其他委派任务共用。"
                    if task.parent_id
                    else "本对话的后续任务沿用同一个 /workspace，"
                    "已有工作文件可以直接继续使用。"
                )
                + "容器按任务回收；仅 /workspace 内的文件保留，"
                "系统安装和 /tmp 不保留。"
                "绑定 Skill 的完整资源位于只读 /skills；"
                "有文件服务时可直接用 read 查看技能参考文件和脚本，无需先启用执行。"
                "只读不妨碍解释器运行脚本；执行工具就绪后可直接运行原脚本，"
                "把输出写到 /workspace，无需为读取或运行而复制整个技能包。"
                "需要额外 Python 依赖时，在 /workspace 创建虚拟环境，"
                "用该环境的 python -m pip 安装并运行；不要修改系统 Python。"
                "新写的技能目录可留在 /workspace，"
                "文件保留不代表已加入技能库，正式文件交付仍需 present。",
            },
            "input_files"
            if task.session_id is not None
            else "conversation_history": task.context,
            "user_memory": [m.content for m in memories],
            "collaboration": [
                {
                    "id": t.id,
                    "parent": t.parent_id,
                    "agent": t.agent_id,
                    "task": t.prompt,
                    "status": t.status,
                }
                for t in peers
            ],
        }
        if skill_guidance:
            system_data["skill_runtime_guidance"] = skill_guidance
        if task.session_id is None:
            system_data["task_prompt"] = task.prompt
        prompt_parts = [
            {
                "name": "orchmesh-" + key,
                "text": json.dumps({key: value}, ensure_ascii=False),
            }
            for key, value in system_data.items()
        ]
        prompt_parts.append(
            {
                "name": "orchmesh-platform",
                "text": task.platform_prompt
                if task.platform_prompt is not None
                else DEFAULTS.platform,
            }
        )
        from .authoring import agent_author, legacy_builder

        specs = definitions(
            legacy_builder(task, conversation),
            skill_admin,
            skill_author=bool(task.definition.get("skill_authoring"))
            and task.version_id == "assistant-v1"
            and not task.agent_id
            and not task.parent_id
            and not conversation.skill_trial,
            agent_author=agent_author(task, conversation),
        )
        if not memory_enabled:
            specs = [spec for spec in specs if spec["name"] != "remember_preference"]
        permissions = task.definition.get("tools", ["execution", "collaboration"])
        specs = [
            spec
            for spec in specs
            if not (
                spec["name"] == "request_execution"
                and "execution" not in permissions
                or spec["name"]
                in (
                    "start_agent_task",
                    "wait_for_tasks",
                    "get_task_result",
                    "list_agent_tasks",
                )
                and "collaboration" not in permissions
            )
        ]
        available_tools = {spec["name"] for spec in specs}
        if "discover_agents" in available_tools:
            preload_catalog = (
                task.version_id in ("assistant-v1", "builder-v1")
                and not task.agent_id
                and not task.parent_id
                and not conversation.skill_trial
            )
            discovery_state = {
                "discovery_tool": "discover_agents",
                "delegation_enabled": "start_agent_task" in available_tools,
                "catalog_included": preload_catalog,
                "guidance": (
                    "本次提示词已包含当前已发布智能体的名称、用途和调用 ID。"
                    "可直接根据目录判断有哪些助手、是否适合委派；"
                    "执行中需要最新目录时用 discover_agents 刷新。"
                    if preload_catalog
                    else "需要了解可用智能体时，用 discover_agents 查询当前目录。"
                ),
                "catalog_notice": (
                    "目录条目只描述可用能力，按用户目标和本次工具权限决定是否调用。"
                    "目录只包含已发布版本；已有协作分工用 collaboration_status 查询。"
                ),
                "delegation_guidance": (
                    "发现合适助手后，在已授权范围内用 start_agent_task "
                    "委派，随后 wait_for_tasks 等待，用 get_task_result 取结果。"
                    if "start_agent_task" in available_tools
                    else "本次只有目录查询能力，没有发起智能体委派的工具。"
                ),
            }
            if preload_catalog:
                from .catalog import published_agent_catalog

                async with self.db.sessions() as session:
                    agents = await published_agent_catalog(session)
                discovery_state.update({"agents": agents, "total": len(agents)})
            prompt_parts.append(
                {
                    "name": "orchmesh-agent-discovery",
                    "text": json.dumps(discovery_state, ensure_ascii=False),
                }
            )
        config = {
            "task": task_id,
            "sessionId": task.session_id or task.id,
            "persistenceRoot": str(binding(self.settings, task)[0]),
            "outputRoot": str(self.settings.data_dir / "dsh" / "tool-outputs"),
            "startSeq": task.session_start_seq if task.session_id is not None else 0,
            "fork": conversation.session_fork
            if task.parent_id is None and (conversation.session_fork or {}).get("root")
            else None,
            "skills": skills,
            "mcps": mcp_configs,
            "root": str(root),
            "version": task.version_id,
            "promptParts": prompt_parts,
            "continuationPrompt": task.continuation_prompt
            if task.continuation_prompt is not None
            else DEFAULTS.continuation,
            "model": task.model,
            "key": self.settings.resolve_model(
                task.model.get("key")
            ).api_key.get_secret_value(),
            "web": "web" in task.definition.get("tools", ["web"]),
            "search": {
                "key": self.settings.search_api_key.get_secret_value(),
                "baseURL": self.settings.search_base_url,
                "model": self.settings.search_model,
            },
            "prompt": task.prompt,
            "reasoning": task.model.get("reasoning", conversation.reasoning),
            "tools": specs,
            "remote": remote,
            "execution": task.sandbox,
            "continue": continuation,
            "answer": answer,
            "recovered": recovered,
        }
        adapter, projection = Adapter(), self.live[task_id]
        scoped = False
        result = None
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            str(Path(__file__).with_name("launch_child.py")),
            str(self.settings.runtime_dir / "task-worker.mjs"),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=environment,
            limit=16 * 1024 * 1024,
        )

        async def drain_stderr():
            total = 0
            assert proc.stderr is not None
            while chunk := await proc.stderr.read(65536):
                total += len(chunk)
            return total

        stderr_task = asyncio.create_task(drain_stderr())
        handlers: dict[str, asyncio.Task] = {}

        async def handle_tool(packet):
            assert proc.stdin is not None
            try:
                if packet["name"] == "user_question":
                    response = await self.wait_question(task, packet, proc)
                    if response is None:
                        return
                else:
                    response = await invoke(
                        self, task, packet["name"], packet["args"], packet["id"]
                    )
                reply = {"id": packet["id"], "result": response}
            except Exception as error:
                failure("task.tool_failed", error, task_id=task.id, tool=packet["name"])
                reply = {
                    "id": packet["id"],
                    "error": tool_error_message(error),
                }
            if proc.returncode is None:
                try:
                    proc.stdin.write((json.dumps(reply) + "\n").encode())
                    await proc.stdin.drain()
                except (BrokenPipeError, ConnectionResetError):
                    pass

        assert proc.stdin is not None and proc.stdout is not None
        try:
            proc.stdin.write((json.dumps({"config": config}) + "\n").encode())
            await proc.stdin.drain()
            async for line in proc.stdout:
                packet = json.loads(line)
                kind = packet.get("type")
                if kind == "scope":
                    async with self.db.sessions.begin() as session:
                        saved = await require_record(session, Task, task_id)
                        if saved.status == "stopped":
                            raise asyncio.CancelledError()
                        if packet["sessionId"] != config["sessionId"]:
                            raise RuntimeError("DSH Session identity mismatch")
                        start = packet["startSeq"]
                        if not isinstance(start, int) or start < 0:
                            raise RuntimeError("Invalid DSH Task boundary")
                        if saved.session_start_seq is None:
                            saved.session_start_seq = start
                        elif saved.session_start_seq != start:
                            raise RuntimeError("DSH Task boundary changed")
                    # No original input/model work may begin before this commit.
                    proc.stdin.write(
                        (
                            json.dumps({"id": packet["id"], "result": True}) + "\n"
                        ).encode()
                    )
                    await proc.stdin.drain()
                    scoped = True
                elif kind == "tool":
                    handler = asyncio.create_task(handle_tool(packet))
                    handlers[packet["id"]] = handler
                    handler.add_done_callback(
                        lambda done, identifier=packet["id"]: (
                            handlers.pop(identifier, None)
                            if handlers.get(identifier) is done
                            else None
                        )
                    )
                elif kind == "tool_cancel":
                    handler = handlers.get(packet["id"])
                    if handler is not None:
                        handler.cancel()
                elif scoped and kind in ("stream", "event"):
                    notification = {
                        "method": "orchmesh.stream"
                        if kind == "stream"
                        else "session.event",
                        "params": {"frame": packet["frame"]}
                        if kind == "stream"
                        else {"event": packet["event"]},
                    }
                    for event in adapter.accept(notification):
                        projection.accept(event)
                elif kind == "result":
                    result = packet
                elif kind == "failure":
                    # Provider diagnostics can contain credentials or request
                    # bodies. Persist only a fixed, actionable failure summary.
                    result = {
                        "phase": "failed",
                        "events": [],
                        "error": "DSH execution failed; saved session is retained.",
                    }
            code = await proc.wait()
            if code == -9:
                raise ChildProcessError("DSH worker was interrupted")
            if result is None:
                raise RuntimeError(
                    "DSH worker failed; task log requires local inspection"
                )
            if result.get("reason") in ("error", "aborted", "max-tokens"):
                result["phase"] = "failed"
                result["error"] = (
                    "DSH execution did not complete; saved session is retained."
                )
            if result["phase"] in ("completed", "waiting_message"):
                async with self.db.sessions() as session:
                    pending = list(
                        await session.scalars(
                            select(Task.id).where(
                                Task.owner_id == task.owner_id,
                                Task.status.in_(ACTIVE),
                                or_(
                                    Task.parent_id == task.id,
                                    Task.id.in_(
                                        select(TaskWait.dependency_id).where(
                                            TaskWait.waiter_id == task.id
                                        )
                                    ),
                                ),
                            )
                        )
                    )
                if pending:
                    if self.protocol is None:
                        raise RuntimeError("A2A service unavailable")
                    await self.protocol.attach_waits(task, pending)
                    result["phase"] = "dependencies"
            return result
        finally:
            # Kill the isolated worker before waiting on handler cleanup. A
            # blocked Node event loop cannot prevent its process being stopped.
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            pending_handlers = list(handlers.values())
            for handler in pending_handlers:
                handler.cancel()
            if pending_handlers:
                done, pending = await asyncio.wait(pending_handlers, timeout=2)
                await asyncio.gather(*done, return_exceptions=True)
                if pending:
                    # An owned Python operation that ignores cancellation must
                    # not block worker teardown or allow a second Session writer.
                    # Retain existing admission ownership until it really ends.
                    self.cleanup_pending.add(task_id)

                    def settled(_done):
                        if all(handler.done() for handler in pending):
                            self.cleanup_pending.discard(task_id)
                            self.live.pop(task_id, None)
                            finalizer = asyncio.create_task(
                                self.workspaces.reclaim(task_id)
                            )
                            self.storage_finalizers.add(finalizer)
                            finalizer.add_done_callback(self.storage_finalizers.discard)

                    for handler in pending:
                        handler.add_done_callback(settled)
                    logger.error("task.cleanup_pending task_id=%s", task_id)
            stderr_bytes = await stderr_task
            logger.info(
                "task.worker_exit task_id=%s code=%s stderr_bytes=%s",
                task_id,
                proc.returncode,
                stderr_bytes,
            )

    async def wait_question(self, task, packet, process):
        async with self.db.sessions.begin() as session:
            saved = await require_record(session, Task, task.id)
            if saved.status == "stopped":
                raise asyncio.CancelledError()
            saved.questions = [
                q for q in saved.questions if q["callId"] != packet["id"]
            ] + [
                {
                    "callId": packet["id"],
                    "questions": packet["args"]["questions"],
                    **(
                        {"deadline": packet["args"]["deadline"]}
                        if "deadline" in packet["args"]
                        else {}
                    ),
                }
            ]
            saved.status = "waiting"
        while process.returncode is None:
            async with self.db.sessions() as session:
                answer = await session.get(Answer, f"{task.id}:{packet['id']}")
                if answer:
                    async with self.db.sessions.begin() as update:
                        saved = await require_record(update, Task, task.id)
                        if saved.status == "stopped":
                            raise asyncio.CancelledError()
                        saved.status = "running"
                        saved.questions = []
                    return answer.answer
                deadline = packet["args"].get("deadline")
                if deadline and datetime.now(UTC).timestamp() * 1000 >= deadline:
                    return None
            await asyncio.sleep(0.2)
        return {"answers": []}

    async def stop(self, owner: uuid.UUID, conversation_id: str):
        reserved = set()
        async with self.db.sessions.begin() as session:
            await session.scalar(
                select(Conversation)
                .where(
                    Conversation.id == conversation_id, Conversation.user_id == owner
                )
                .with_for_update()
            )
            tasks = list(
                (
                    await session.scalars(
                        select(Task).where(
                            Task.owner_id == owner,
                            Task.conversation_id == conversation_id,
                            Task.status.in_(ACTIVE),
                        )
                    )
                ).all()
            )
            for task in tasks:
                if task.id not in self.live:
                    self.live[task.id] = Messages()
                    reserved.add(task.id)
                task.status = "stopped"
                task.finished_at = task.finished_at or datetime.now(UTC).isoformat()
                task.questions = []
                task.error = None
                if task.id not in reserved:
                    task.messages = copy.deepcopy(self.live[task.id].messages)
        for task in tasks:
            try:
                await DBOS.cancel_workflow_async(task.id)
                if task.id in reserved:
                    await self.seal_terminal(task.id)
            finally:
                if task.id in reserved:
                    self.live.pop(task.id, None)
                await self.workspaces.reclaim(task.id)
