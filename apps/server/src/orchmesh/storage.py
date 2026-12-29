import uuid
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    Index,
    String,
    Text,
    UniqueConstraint,
    case,
    false,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, foreign, mapped_column, relationship

from .config import Settings


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "user"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(1024))
    is_active: Mapped[bool] = mapped_column(default=True)
    is_superuser: Mapped[bool] = mapped_column(default=False)
    is_verified: Mapped[bool] = mapped_column(default=False)


class Project(Base):
    __tablename__ = "project"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(index=True)
    native_id: Mapped[str | None] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(default="历史工作区")
    # Retained only as the immutable owner binding for legacy files.
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


class Conversation(Base):
    __tablename__ = "conversation"

    @staticmethod
    def suggested_title(text: str) -> str:
        title = " ".join(text.split())
        return title if len(title) <= 40 else title[:39] + "…"

    title: Mapped[str] = mapped_column(default="新对话")
    pinned: Mapped[bool] = mapped_column(default=False)
    archived: Mapped[bool] = mapped_column(default=False)
    legacy: Mapped[bool] = mapped_column(default=False)
    legacy_messages: Mapped[list] = mapped_column(JSON, default=list)
    # Harness holds model history. Fork metadata pins an authorized file snapshot.
    session_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    session_fork: Mapped[dict | None] = mapped_column(JSON)
    history_notice: Mapped[str | None] = mapped_column(Text)
    agent_id: Mapped[str | None] = mapped_column(String(64))
    # Consent for live history, or the exact candidate of a trial.
    agent_version: Mapped[str | None] = mapped_column(String(64))
    trial_revision: Mapped[int | None] = mapped_column(BigInteger)
    # Presentation link only. This never grants access to a trial or a draft.
    trial_card_id: Mapped[uuid.UUID | None] = mapped_column()
    workflow_draft_id: Mapped[str | None] = mapped_column(String(64), index=True)
    memory_enabled: Mapped[bool] = mapped_column(default=True)
    skill_trial: Mapped[dict | None] = mapped_column(JSON)

    id: Mapped[str] = mapped_column(String(128), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(index=True)
    directory_id: Mapped[uuid.UUID | None] = mapped_column()
    model_id: Mapped[str | None] = mapped_column(String(128))
    reasoning: Mapped[str] = mapped_column(
        String(32), default="default", server_default="default"
    )
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


class Run(Base):
    __tablename__ = "run"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    conversation_id: Mapped[str] = mapped_column(String(128), index=True)
    status: Mapped[str] = mapped_column(default="running")
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


class AgentDefinition(Base):
    __tablename__ = "agent_definition"
    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    draft: Mapped[dict] = mapped_column(JSON)
    revision: Mapped[int] = mapped_column(BigInteger, default=1)
    candidate_version: Mapped[str | None] = mapped_column(String(64))
    published_version: Mapped[str | None] = mapped_column(String(64))
    archived: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )

    @hybrid_property
    def name(self) -> str:
        return self.draft.get("name", "")

    @name.inplace.expression
    @classmethod
    def _name(cls):
        return cls.draft["name"].as_string()

    @property
    def description(self) -> str:
        return self.draft.get("description", "")

    def withdraw(self, *, archive: bool = False) -> None:
        if not self.archived:
            self.candidate_version = self.published_version = None
            self.archived = archive
            self.revision += 1


class AgentVersion(Base):
    __tablename__ = "agent_version"
    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    agent_id: Mapped[str] = mapped_column(String(64), index=True)
    definition: Mapped[dict] = mapped_column(JSON)
    accepted_trial_task_id: Mapped[str | None] = mapped_column(String(64))
    disabled: Mapped[bool] = mapped_column(server_default=false())
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


class Skill(Base):
    __tablename__ = "skill"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    description: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    revision: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(default=True)
    builtin: Mapped[bool] = mapped_column(default=False, server_default=false())
    author_id: Mapped[uuid.UUID | None] = mapped_column(index=True)


class SkillPublication(Base):
    """Only these bundles may be read or bound through the public catalog."""

    __tablename__ = "skill_publication"
    skill_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    revision: Mapped[str] = mapped_column(String(64), primary_key=True)


class SkillInstallation(Base):
    """A personal catalog entry; public bundles and agent bindings stay separate."""

    __tablename__ = "skill_installation"
    owner_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    skill_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


class SkillDraft(Base):
    __tablename__ = "skill_draft"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    revision: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(default=1)
    public_skill_id: Mapped[str | None] = mapped_column(String(64))
    pending_id: Mapped[str | None] = mapped_column(String(64))
    source_task_id: Mapped[str | None] = mapped_column(String(64))
    deleted_at: Mapped[str | None] = mapped_column()
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


class SkillSubmission(Base):
    __tablename__ = "skill_submission"
    __table_args__ = (UniqueConstraint("draft_id", "request_id"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    draft_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    request_id: Mapped[str] = mapped_column(String(128))
    revision: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column()
    public_skill_id: Mapped[str | None] = mapped_column(String(64))
    base_revision: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    reviewer_id: Mapped[uuid.UUID | None] = mapped_column()
    reviewed_at: Mapped[str | None] = mapped_column()
    published_skill_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


class SkillRevision(Base):
    __tablename__ = "skill_revision"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    definition: Mapped[dict] = mapped_column(JSON)
    files: Mapped[dict] = mapped_column(JSON)


class McpServer(Base):
    __tablename__ = "mcp_server"
    __table_args__ = (UniqueConstraint("owner_id", "name"),)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    name: Mapped[str] = mapped_column(String(32))
    # Only controls the default OrchMesh assistant; agent bindings are independent.
    enabled: Mapped[bool] = mapped_column(default=False)
    encrypted_config: Mapped[str] = mapped_column(Text)
    last_probe: Mapped[dict | None] = mapped_column(JSON)


class AgentMcpAccess(Base):
    """Consent belongs to the caller. Re-granting never revives old task inputs."""

    __tablename__ = "agent_mcp_access"
    owner_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    grant_id: Mapped[str] = mapped_column(String(64))
    bindings: Mapped[list[dict]] = mapped_column(JSON)


class AgentComment(Base):
    __tablename__ = "agent_comment"
    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    agent_id: Mapped[str] = mapped_column(String(64), index=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


# New execution rows never point at a DSH log. Alembic preserves old logs and
# the original task rows separately for historical reference.
ACTIVE = ("accepted", "running", "waiting", "cancelling")
SETTLED = ("succeeded", "failed", "cancelled", "expired")
JSON_VALUE = JSON(none_as_null=True).with_variant(
    JSONB(none_as_null=True), "postgresql"
)


def now_utc() -> datetime:
    return datetime.now(UTC)


def utc(value: datetime) -> datetime:
    # SQLite test databases don't round-trip timezone information.
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class WorkflowDraft(Base):
    """Mutable editor document. Trial inputs and outcomes belong to Tasks."""

    __tablename__ = "workflow_draft"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    graph: Mapped[dict] = mapped_column(JSON_VALUE)
    revision: Mapped[int] = mapped_column(BigInteger)
    candidate_id: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    archived: Mapped[bool] = mapped_column(default=False)


class WorkflowMcpAccess(Base):
    """Only the owner can grant a candidate its exact tools and server revisions."""

    __tablename__ = "workflow_mcp_access"
    owner_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    workflow_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    version_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    grant_id: Mapped[str] = mapped_column(String(64))
    bindings: Mapped[list[dict]] = mapped_column(JSON)
    tools: Mapped[dict] = mapped_column(JSON)


class WorkflowVersion(Base):
    """Private releases. The content is immutable, only the live pointer moves."""

    __tablename__ = "workflow_version"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column()
    workflow_id: Mapped[str] = mapped_column(String(64))
    definition: Mapped[dict] = mapped_column(JSON_VALUE)
    current: Mapped[bool] = mapped_column()
    proof_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    __table_args__ = (
        Index(
            "uq_workflow_current",
            owner_id,
            workflow_id,
            unique=True,
            postgresql_where=current.is_(True),
            sqlite_where=current.is_(True),
        ),
    )


class TaskInput(Base):
    """Frozen once on admission. Secrets are resolved by reference at dispatch."""

    __tablename__ = "task_input"
    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    request_body: Mapped[dict] = mapped_column(JSON_VALUE)
    execution_spec: Mapped[dict] = mapped_column(JSON_VALUE)
    session_key: Mapped[str] = mapped_column(String(128), index=True)
    start_after_entry: Mapped[str | None] = mapped_column(String(128))
    retry_of: Mapped[str | None] = mapped_column(String(64))


TaskKind = Literal["chat", "background", "report", "child"]


class Task(Base):
    __tablename__ = "task"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    conversation_id: Mapped[str] = mapped_column(String(128), index=True)
    root_id: Mapped[str] = mapped_column(String(64), index=True)
    parent_id: Mapped[str | None] = mapped_column(String(64), index=True)
    # An assignment is a separate root, never a join or cancellation edge.
    background_for: Mapped[str | None] = mapped_column(String(64))
    reported_by: Mapped[str | None] = mapped_column(String(64))
    workflow_version_id: Mapped[str | None] = mapped_column(String(64))
    workflow_steps: Mapped[dict | None] = mapped_column(JSON_VALUE)
    is_report: Mapped[bool] = mapped_column(server_default=false())
    supplements: Mapped[list[dict] | None] = mapped_column(JSON_VALUE)
    stopped_by_owner: Mapped[bool] = mapped_column(server_default=false())
    report_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    request_key: Mapped[str | None] = mapped_column(String(128))
    version_id: Mapped[str | None] = mapped_column(String(64), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stop_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sharing_closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[str | None] = mapped_column(String(16))
    resolution: Mapped[dict | None] = mapped_column(JSON_VALUE)
    pause_id: Mapped[str | None] = mapped_column(String(64))
    writer_epoch: Mapped[int] = mapped_column(BigInteger, default=0)
    revision: Mapped[int] = mapped_column(BigInteger, default=0)
    admin_hidden_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    inputs: Mapped[TaskInput] = relationship(
        primaryjoin=lambda: Task.id == foreign(TaskInput.task_id),
        lazy="selectin",
        uselist=False,
        cascade="save-update, merge",
    )
    version: Mapped[AgentVersion | None] = relationship(
        primaryjoin=lambda: foreign(Task.version_id) == AgentVersion.id,
        lazy="selectin",
        viewonly=True,
    )
    __table_args__ = (
        CheckConstraint(
            "(parent_id IS NULL) = (root_id = id)", name="task_root_identity"
        ),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="task_not_self"),
        CheckConstraint(
            "workflow_version_id IS NULL OR (version_id IS NULL AND NOT is_report)",
            name="task_workflow_executor",
        ),
        CheckConstraint(
            "NOT is_report OR (parent_id IS NULL AND background_for IS NULL)",
            name="task_report_foreground",
        ),
        CheckConstraint(
            "background_for IS NULL OR (parent_id IS NULL AND background_for <> id)",
            name="task_background_origin",
        ),
        CheckConstraint(
            "reported_by IS NULL OR "
            "(background_for IS NOT NULL AND outcome IS NOT NULL)",
            name="task_reported",
        ),
        CheckConstraint(
            "length(request_key) BETWEEN 1 AND 128", name="task_key_length"
        ),
        CheckConstraint(
            "parent_id IS NOT NULL OR request_key IS NOT NULL", name="task_root_request"
        ),
        CheckConstraint("writer_epoch >= 0 AND revision >= 0", name="task_counters"),
        CheckConstraint(
            "outcome IN ('succeeded','failed','cancelled','expired')",
            name="task_outcomes",
        ),
        CheckConstraint(
            "(outcome IS NULL) = (finished_at IS NULL) "
            "AND (outcome IS NULL) = (resolution IS NULL)",
            name="task_complete_result",
        ),
        CheckConstraint(
            "pause_id IS NULL OR (started_at IS NOT NULL AND outcome IS NULL)",
            name="task_active_pause",
        ),
        CheckConstraint(
            "outcome IS NULL OR (outcome = 'cancelled') "
            "= (stop_requested_at IS NOT NULL)",
            name="task_stop_confirmed",
        ),
        CheckConstraint(
            "outcome NOT IN ('succeeded','expired') OR started_at IS NOT NULL",
            name="task_started",
        ),
        Index(
            "uq_task_request",
            owner_id,
            request_key,
            unique=True,
            postgresql_where=parent_id.is_(None),
            sqlite_where=parent_id.is_(None),
        ),
        Index(
            "uq_task_active_root",
            owner_id,
            conversation_id,
            unique=True,
            postgresql_where=parent_id.is_(None)
            & background_for.is_(None)
            & outcome.is_(None),
            sqlite_where=parent_id.is_(None)
            & background_for.is_(None)
            & outcome.is_(None),
        ),
    )
    # SQLAlchemy also guards writes made by other ORM paths (e.g. admin hide).
    __mapper_args__ = {"version_id_col": revision}

    @hybrid_property
    def status(self) -> str:
        if self.outcome:
            return self.outcome
        if self.stop_requested_at:
            return "cancelling"
        if self.pause_id:
            return "waiting"
        return "running" if self.started_at else "accepted"

    @status.inplace.expression
    @classmethod
    def _phase(cls):
        return case(
            (cls.outcome.is_not(None), cls.outcome),
            (cls.stop_requested_at.is_not(None), "cancelling"),
            (cls.pause_id.is_not(None), "waiting"),
            (cls.started_at.is_(None), "accepted"),
            else_="running",
        )

    @property
    def definition(self) -> dict:
        local = self.inputs.execution_spec.get("definition", {})
        # A report identifies its reviewer but must never acquire the
        # reviewer's published tools, private connections or knowledge.
        if self.is_report or self.version is None:
            return dict(local)
        result = dict(self.version.definition)
        if "skills" in local:
            result["skills"] = local["skills"]
        return result

    @property
    def agent_id(self) -> str | None:
        return self.inputs.execution_spec.get("agent_id")

    @property
    def workflow_specs(self) -> list[dict]:
        """Include admitted descendants even before a child task is created."""
        specs = [self.inputs.execution_spec]
        for spec in specs:
            specs.extend(spec.get("subflows", {}).values())
        return specs

    @property
    def all_workflow_grants(self) -> list[dict]:
        return [
            grant
            for spec in self.workflow_specs
            for grant in spec.get("workflow_grants", {}).values()
        ]

    @property
    def workflow_grants(self) -> dict[str, dict]:
        return self.inputs.execution_spec.get("workflow_grants", {})

    @property
    def workflow_id(self) -> str | None:
        if self.workflow_version_id:
            return self.inputs.request_body["workflow_id"]
        return None

    @property
    def frozen_grants(self) -> dict[str, dict]:
        """Staging can consume this fresh index without mutating the frozen input."""
        spec = self.inputs.execution_spec
        grants = spec.get("grants", []) if self.legacy else spec["grants"]
        return {grant["id"]: grant.copy() for grant in grants}

    @hybrid_property
    def foreground(self) -> bool:
        return self.parent_id is None and self.background_for is None

    @foreground.inplace.expression
    @classmethod
    def _foreground(cls):
        return cls.parent_id.is_(None) & cls.background_for.is_(None)

    @property
    def kind(self) -> TaskKind:
        """Derive ownership from the actual edges, independent of agent version."""
        if self.parent_id is not None:
            return "child"
        if self.background_for is not None:
            return "background"
        return "report" if self.is_report else "chat"

    @classmethod
    def unfinished(cls):
        """Keep the chat available until all deliveries have a foreground owner."""
        return cls.outcome.is_(None) | (
            cls.background_for.is_not(None) & cls.reported_by.is_(None)
        )

    @property
    def delegable_input_ids(self) -> set[str]:
        """Only a root may forward its inputs. A child receives read access."""
        if self.kind != "chat" or "collaboration" not in self.definition.get(
            "tools", []
        ):
            return set()
        return set(self.inputs.request_body.get("input_ids", []))

    @property
    def trial(self) -> bool:
        return self.inputs.execution_spec.get("trial") is True

    @property
    def session_id(self) -> str:
        return self.inputs.session_key

    @property
    def legacy(self) -> bool:
        return bool(self.inputs.execution_spec.get("legacy"))

    @property
    def model(self) -> dict:
        return self.inputs.execution_spec["model"]

    @property
    def prompt(self) -> str:
        return self.inputs.request_body["prompt"]

    @property
    def error(self) -> str | None:
        return (self.resolution or {}).get("error")


class Delegation(Base):
    __tablename__ = "delegation"
    caller_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    turn_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    call_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    target_id: Mapped[str] = mapped_column(String(64), index=True)
    reused: Mapped[bool]
    collected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("caller_id <> target_id", name="delegation_not_self"),
    )


class PendingAction(Base):
    __tablename__ = "pending_action"
    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    pause_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    call_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))
    wait_mode: Mapped[str | None] = mapped_column(String(8))
    depends_on: Mapped[list[str] | None] = mapped_column(
        ARRAY(String(64)).with_variant(JSON(none_as_null=True), "sqlite")
    )
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution: Mapped[dict | None] = mapped_column(JSON_VALUE)
    __table_args__ = (
        CheckConstraint(
            "kind IN ('question','wait','review','join','approval')", name="action_kind"
        ),
        CheckConstraint("wait_mode IN ('any','all')", name="action_mode"),
        CheckConstraint(
            "(kind IN ('wait','join')) = (depends_on IS NOT NULL) "
            "AND (depends_on IS NULL) = (wait_mode IS NULL)",
            name="action_dependencies",
        ),
        CheckConstraint("kind <> 'join' OR wait_mode = 'all'", name="join_all"),
        CheckConstraint(
            "(resolved_at IS NULL) = (resolution IS NULL)", name="action_answer"
        ),
        Index(
            "ix_action_open_waits",
            depends_on,
            postgresql_using="gin",
            postgresql_where=resolved_at.is_(None),
        ).ddl_if(dialect="postgresql"),
    )


class Operation(Base):
    __tablename__ = "task_operation"
    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    operation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    writer_epoch: Mapped[int] = mapped_column(BigInteger)
    tool: Mapped[str] = mapped_column(String(256))
    # Older workspace operations did not persist version and timeout guards.
    request_ref: Mapped[str | None] = mapped_column(String(64))
    effect_ref: Mapped[str] = mapped_column(String(64))
    lookup_tool: Mapped[str | None] = mapped_column(String)
    registered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=now_utc
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    receipt: Mapped[dict | None] = mapped_column(JSON_VALUE)
    __table_args__ = (
        Index(
            "uq_task_inflight",
            task_id,
            unique=True,
            postgresql_where=receipt.is_(None) & acknowledged_at.is_(None),
            sqlite_where=receipt.is_(None) & acknowledged_at.is_(None),
        ),
    )


class SandboxBinding(Base):
    __tablename__ = "sandbox_binding"
    task_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    generation: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    creation_key: Mapped[str] = mapped_column(String(128), unique=True)
    instance_id: Mapped[str | None] = mapped_column(String(128))
    checkpoint_ref: Mapped[str | None] = mapped_column(String(128))
    evidence: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index(
            "uq_task_active_sandbox",
            task_id,
            unique=True,
            postgresql_where=released_at.is_(None),
            sqlite_where=released_at.is_(None),
        ),
    )


class Artifact(Base):
    __tablename__ = "artifact"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    conversation_id: Mapped[str] = mapped_column(String(128), index=True)
    name: Mapped[str] = mapped_column(String(255))
    path: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column()
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )

    @property
    def grant(self) -> dict[str, str]:
        """File identity frozen at admission, after ownership is checked."""
        return {"id": self.id, "name": self.name, "digest": self.digest}


class Memory(Base):
    __tablename__ = "memory"
    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    agent_id: Mapped[str | None] = mapped_column(String(64), index=True)
    content: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


class Preference(Base):
    __tablename__ = "preference"
    owner_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    memory_enabled: Mapped[bool] = mapped_column(default=True)


class Knowledge(Base):
    __tablename__ = "knowledge"
    id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    owner_id: Mapped[uuid.UUID] = mapped_column(index=True)
    agent_id: Mapped[str | None] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(255))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(
        default=lambda: datetime.now(UTC).isoformat()
    )


class Database:
    def __init__(self, settings: Settings):
        url = make_url(settings.database_url)
        if url.get_backend_name() == "postgresql":
            url = url.set(drivername="postgresql+asyncpg")
        self.engine = create_async_engine(url, hide_parameters=True, pool_pre_ping=True)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    async def session(self):
        async with self.sessions() as session:
            yield session


async def require_record(session, model, identifier):
    """Read a business invariant without treating missing rows as valid state."""
    record = await session.get(model, identifier)
    if record is None:
        raise ValueError(f"Missing {model.__tablename__} record")
    return record
