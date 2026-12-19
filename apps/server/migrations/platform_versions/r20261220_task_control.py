"""Archive DSH runs. Require an offline upgrade after all v1 workers drain."""

from alembic import op

revision = "r20261220_tasks"
down_revision = "q20261106_container"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("LOCK TABLE task IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        DECLARE idx record;
        BEGIN
            IF EXISTS (
                SELECT 1 FROM task WHERE status NOT IN
                    ('completed', 'failed', 'stopped', 'waiting_message')
            ) THEN
                RAISE EXCEPTION 'Drain v1 tasks before switching to v2';
            END IF;
            FOR idx IN SELECT indexname FROM pg_indexes
                WHERE schemaname = current_schema() AND tablename = 'task'
            LOOP
                EXECUTE format('ALTER INDEX %I RENAME TO %I',
                               idx.indexname, 'v1_' || idx.indexname);
            END LOOP;
        END $$
    """)
    op.rename_table("task", "task_v1_archive")
    op.execute("""
        CREATE TABLE task (
            id VARCHAR(64) NOT NULL,
            owner_id UUID NOT NULL,
            conversation_id VARCHAR(128) NOT NULL,
            root_id VARCHAR(64) NOT NULL,
            parent_id VARCHAR(64),
            request_key VARCHAR(128) NOT NULL,
            version_id VARCHAR(64),
            created_at TIMESTAMP WITH TIME ZONE NOT NULL,
            started_at TIMESTAMP WITH TIME ZONE,
            stop_requested_at TIMESTAMP WITH TIME ZONE,
            finished_at TIMESTAMP WITH TIME ZONE,
            outcome VARCHAR(16),
            resolution JSONB,
            pause_id VARCHAR(64),
            writer_epoch BIGINT NOT NULL,
            revision BIGINT NOT NULL,
            admin_hidden_at TIMESTAMP WITH TIME ZONE,
            PRIMARY KEY (id),
            CONSTRAINT task_root_identity CHECK ((parent_id IS NULL) = (root_id = id)),
            CONSTRAINT task_not_self CHECK (parent_id IS NULL OR parent_id <> id),
            CONSTRAINT task_key_length CHECK (length(request_key) BETWEEN 1 AND 128),
            CONSTRAINT task_counters CHECK (writer_epoch >= 0 AND revision >= 0),
            CONSTRAINT task_outcomes CHECK (outcome IN ('succeeded','failed','cancelled','expired')),
            CONSTRAINT task_complete_result CHECK ((outcome IS NULL) = (finished_at IS NULL) AND (outcome IS NULL) = (resolution IS NULL)),
            CONSTRAINT task_active_pause CHECK (pause_id IS NULL OR (started_at IS NOT NULL AND outcome IS NULL)),
            CONSTRAINT task_stop_confirmed CHECK (outcome IS NULL OR (outcome = 'cancelled') = (stop_requested_at IS NOT NULL)),
            CONSTRAINT task_started CHECK (outcome NOT IN ('succeeded','expired') OR started_at IS NOT NULL)
        )
    """)
    op.execute("""
        CREATE INDEX ix_task_conversation_id ON task (conversation_id)
    """)
    op.execute("""
        CREATE INDEX ix_task_owner_id ON task (owner_id)
    """)
    op.execute("""
        CREATE INDEX ix_task_parent_id ON task (parent_id)
    """)
    op.execute("""
        CREATE INDEX ix_task_root_id ON task (root_id)
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_task_active_root ON task (owner_id, conversation_id) WHERE parent_id IS NULL AND outcome IS NULL
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_task_request ON task (owner_id, request_key) WHERE parent_id IS NULL
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_task_work ON task (owner_id, root_id, request_key) WHERE parent_id IS NOT NULL
    """)
    op.execute("""
        CREATE TABLE task_input (
            task_id VARCHAR(64) NOT NULL,
            request_body JSONB NOT NULL,
            execution_spec JSONB NOT NULL,
            session_key VARCHAR(128) NOT NULL,
            start_after_entry VARCHAR(128),
            retry_of VARCHAR(64),
            PRIMARY KEY (task_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_task_input_session_key ON task_input (session_key)
    """)
    op.execute("""
        CREATE TABLE delegation (
            caller_id VARCHAR(64) NOT NULL,
            turn_id VARCHAR(128) NOT NULL,
            call_id VARCHAR(256) NOT NULL,
            target_id VARCHAR(64) NOT NULL,
            reused BOOLEAN NOT NULL,
            PRIMARY KEY (caller_id, turn_id, call_id),
            CONSTRAINT delegation_not_self CHECK (caller_id <> target_id)
        )
    """)
    op.execute("""
        CREATE INDEX ix_delegation_target_id ON delegation (target_id)
    """)
    op.execute("""
        CREATE TABLE pending_action (
            task_id VARCHAR(64) NOT NULL,
            pause_id VARCHAR(64) NOT NULL,
            call_id VARCHAR(256) NOT NULL,
            kind VARCHAR(16) NOT NULL,
            wait_mode VARCHAR(8),
            depends_on VARCHAR(64)[],
            payload JSONB NOT NULL,
            deadline TIMESTAMP WITH TIME ZONE,
            resolved_at TIMESTAMP WITH TIME ZONE,
            resolution JSONB,
            PRIMARY KEY (task_id, pause_id, call_id),
            CONSTRAINT action_kind CHECK (kind IN ('question','wait','review','join')),
            CONSTRAINT action_mode CHECK (wait_mode IN ('any','all')),
            CONSTRAINT action_dependencies CHECK ((kind IN ('wait','join')) = (depends_on IS NOT NULL) AND (depends_on IS NULL) = (wait_mode IS NULL)),
            CONSTRAINT join_all CHECK (kind <> 'join' OR wait_mode = 'all'),
            CONSTRAINT action_answer CHECK ((resolved_at IS NULL) = (resolution IS NULL))
        )
    """)
    op.execute("""
        CREATE INDEX ix_action_open_waits ON pending_action USING gin (depends_on) WHERE resolved_at IS NULL
    """)
    op.execute("""
        CREATE TABLE task_operation (
            task_id VARCHAR(64) NOT NULL,
            operation_id VARCHAR(128) NOT NULL,
            writer_epoch BIGINT NOT NULL,
            tool VARCHAR(256) NOT NULL,
            input_ref VARCHAR(64) NOT NULL,
            registered_at TIMESTAMP WITH TIME ZONE NOT NULL,
            receipt JSONB,
            PRIMARY KEY (task_id, operation_id)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_task_inflight ON task_operation (task_id) WHERE receipt IS NULL
    """)
    op.execute("""
        CREATE TABLE sandbox_binding (
            task_id VARCHAR(64) NOT NULL,
            generation BIGINT NOT NULL,
            creation_key VARCHAR(128) NOT NULL,
            instance_id VARCHAR(128),
            checkpoint_ref VARCHAR(128),
            evidence JSONB NOT NULL,
            released_at TIMESTAMP WITH TIME ZONE,
            PRIMARY KEY (task_id, generation),
            UNIQUE (creation_key)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX uq_task_active_sandbox ON sandbox_binding (task_id) WHERE released_at IS NULL
    """)
    # Task IDs, immutable references, artifacts, and owner bindings remain intact.
    # v1 "stopped" is a history label, never evidence to reattach a VM.
    op.execute("""
        INSERT INTO task (
            id, owner_id, conversation_id, root_id, parent_id, request_key, version_id,
            created_at, started_at, stop_requested_at, finished_at, outcome,
            resolution, writer_epoch, revision, admin_hidden_at
        )
        SELECT id, owner_id, conversation_id, root_id, parent_id,
            coalesce(nullif(request_id, ''), id), version_id,
            created_at::timestamptz, created_at::timestamptz,
            CASE WHEN status = 'stopped' THEN coalesce(finished_at, created_at)::timestamptz END,
            coalesce(finished_at, created_at)::timestamptz,
            CASE status WHEN 'completed' THEN 'succeeded' WHEN 'stopped' THEN 'cancelled'
                        WHEN 'waiting_message' THEN 'expired' ELSE 'failed' END,
            jsonb_build_object('error', error, 'legacy_status', status),
            0, greatest(1, revision), admin_deleted_at::timestamptz
        FROM task_v1_archive
    """)
    op.execute("""
        INSERT INTO task_input(task_id, request_body, execution_spec, session_key)
        SELECT id, jsonb_build_object('prompt', prompt),
            jsonb_build_object('legacy', true, 'agent_id', agent_id, 'model', model,
                'agent_name', coalesce(definition->>'name', 'Agent'),
                'definition', jsonb_build_object('name', coalesce(definition->>'name', 'Agent')),
                'sandbox', sandbox), coalesce(session_id,id)
        FROM task_v1_archive
    """)
    op.execute("""
        UPDATE conversation c SET legacy = true,
            history_notice = '旧版会话只读。创建分支可查看历史并继续使用已授权文件，新模型从空上下文开始。'
        WHERE legacy OR session_fork::jsonb IS NOT NULL AND session_fork::jsonb <> 'null'::jsonb
            OR EXISTS (SELECT FROM task_v1_archive t WHERE t.conversation_id=c.id AND t.owner_id=c.user_id)
    """)


def downgrade():
    raise RuntimeError("Restore the offline backup to return to v1")
