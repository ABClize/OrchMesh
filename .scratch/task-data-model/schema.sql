-- Research only. Apply once to a disposable PostgreSQL 16 database.
-- No foreign keys between business tables. The service must check ownership.
CREATE SCHEMA study;

CREATE TABLE study.task (
    id text PRIMARY KEY,
    owner_id uuid NOT NULL,
    conversation_id text NOT NULL,
    root_id text NOT NULL,
    parent_id text,
    request_key text NOT NULL CHECK (length(request_key) BETWEEN 1 AND 128),
    version_id text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    started_at timestamptz,
    stop_requested_at timestamptz,
    finished_at timestamptz,
    outcome text CHECK (outcome IN ('succeeded','failed','expired','cancelled')),
    resolution jsonb,
    pause_id text,
    writer_epoch bigint NOT NULL DEFAULT 0 CHECK (writer_epoch >= 0),
    revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0),
    admin_hidden_at timestamptz,
    CHECK ((parent_id IS NULL) = (root_id = id)),
    CHECK (parent_id IS DISTINCT FROM id),
    CHECK ((outcome IS NULL) = (finished_at IS NULL)),
    CHECK ((outcome IS NULL) = (resolution IS NULL)),
    CHECK (resolution IS NULL OR jsonb_typeof(resolution) = 'object'),
    CHECK (pause_id IS NULL OR (started_at IS NOT NULL AND outcome IS NULL)),
    CHECK (outcome IS NULL OR (outcome = 'cancelled') = (stop_requested_at IS NOT NULL)),
    CHECK (outcome IS NULL OR outcome NOT IN ('succeeded','expired') OR started_at IS NOT NULL)
);

-- Root retries, work reuse and exclusive admission have different scopes.
CREATE UNIQUE INDEX root_request ON study.task (owner_id, request_key) WHERE parent_id IS NULL;
CREATE UNIQUE INDEX child_work ON study.task (owner_id, root_id, request_key) WHERE parent_id IS NOT NULL;
CREATE UNIQUE INDEX active_root ON study.task (owner_id, conversation_id)
    WHERE parent_id IS NULL AND outcome IS NULL;
CREATE INDEX by_parent ON study.task (owner_id, root_id, parent_id);

-- Immutable inputs. In the product, validate the JSON shape with a versioned Pydantic model.
CREATE TABLE study.task_input (
    task_id text PRIMARY KEY,
    request_body jsonb NOT NULL CHECK (jsonb_typeof(request_body) = 'object'),
    execution_spec jsonb NOT NULL CHECK (jsonb_typeof(execution_spec) = 'object'),
    session_key text NOT NULL,
    start_after_entry text,
    retry_of text
);

CREATE TABLE study.delegation (
    caller_id text NOT NULL,
    turn_id text NOT NULL,
    call_id text NOT NULL,
    target_id text NOT NULL,
    reused boolean NOT NULL,
    PRIMARY KEY (caller_id, turn_id, call_id),
    CHECK (target_id <> caller_id)
);

-- Each row represents one deferred tool call. A wait group owns its own frozen result.
CREATE TABLE study.pending_action (
    task_id text NOT NULL,
    pause_id text NOT NULL,
    call_id text NOT NULL,
    kind text NOT NULL CHECK (kind IN ('question','wait','review','join')),
    wait_mode text CHECK (wait_mode IN ('any','all')),
    depends_on text[],
    payload jsonb NOT NULL,
    deadline timestamptz,
    resolved_at timestamptz,
    resolution jsonb,
    PRIMARY KEY (task_id, pause_id, call_id),
    CHECK ((kind IN ('wait','join')) = (wait_mode IS NOT NULL)),
    CHECK ((kind IN ('wait','join')) = (depends_on IS NOT NULL)),
    CHECK (kind <> 'join' OR wait_mode = 'all'),
    CHECK (depends_on IS NULL OR
        (array_ndims(depends_on) = 1 AND cardinality(depends_on) > 0
         AND array_position(depends_on, NULL) IS NULL AND NOT (task_id = ANY(depends_on)))),
    CHECK ((resolved_at IS NULL) = (resolution IS NULL)),
    CHECK (resolution IS NULL OR jsonb_typeof(resolution) = 'object')
);
CREATE INDEX waiting_for ON study.pending_action USING gin (depends_on)
    WHERE resolved_at IS NULL;

-- A durable intent precedes dispatch. Receipt may remain unknown after a crash.
CREATE TABLE study.operation (
    task_id text NOT NULL,
    operation_id text NOT NULL,
    writer_epoch bigint NOT NULL,
    tool text NOT NULL,
    input_ref text NOT NULL,
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    receipt jsonb,
    PRIMARY KEY (task_id, operation_id)
);

CREATE TABLE study.sandbox_binding (
    task_id text NOT NULL,
    generation bigint NOT NULL,
    creation_key text NOT NULL UNIQUE,
    instance_id text,
    checkpoint_ref text,
    released_at timestamptz,
    PRIMARY KEY (task_id, generation)
);
CREATE UNIQUE INDEX one_binding ON study.sandbox_binding (task_id) WHERE released_at IS NULL;

-- Business phase is derived. A resolved pause stays active until a worker claims it.
CREATE VIEW study.task_phase AS
SELECT id, owner_id, root_id, revision,
    CASE WHEN outcome IS NOT NULL THEN outcome
         WHEN stop_requested_at IS NOT NULL THEN 'cancelling'
         WHEN pause_id IS NOT NULL THEN 'waiting'
         WHEN started_at IS NULL THEN 'accepted'
         ELSE 'running' END AS phase
FROM study.task;
