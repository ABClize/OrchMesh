"""Test the v1 drain gate, all-or-nothing migration and the v2 SQLAlchemy schema."""

import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

from postgres import connect, database

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "apps/server"


def isolated_settings(dsn, folder):
    isolated = {k: v for k, v in os.environ.items() if not k.startswith("ORCHMESH_")}
    return {
        **isolated,
        "ORCHMESH_DATABASE_URL": dsn.replace("postgresql://", "postgresql+psycopg://"),
        "ORCHMESH_DATA_DIR": str(folder),
        "ORCHMESH_BOOTSTRAP_ADMIN_EMAIL": "",
        "ORCHMESH_BOOTSTRAP_ADMIN_PASSWORD": "",
        "ORCHMESH_DB_PASSWORD": "",
        "ORCHMESH_MODEL_API_KEY": "",
        "ORCHMESH_SEARCH_API_KEY": "",
        "ORCHMESH_MODELS": "[]",
    }


def migrate(env, *args, expect=None, server=SERVER):
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        env=env,
        cwd=server,
        stderr=subprocess.STDOUT,
        stdout=subprocess.PIPE,
        text=True,
        timeout=90,
    )
    if expect:
        assert result.returncode and expect in result.stdout, result.stdout[-1800:]
    elif result.returncode:
        raise RuntimeError(result.stdout[-1800:])


def run():
    with database() as pg, tempfile.TemporaryDirectory() as folder:
        dsn, conn = connect(*pg)
        env = isolated_settings(dsn, folder)
        migrate(env, "upgrade", "q20261106_container")
        owner = uuid.uuid4()
        with conn:
            conn.execute(
                """INSERT INTO conversation
                (id, user_id, title, pinned, archived, legacy,
                 legacy_messages, creator, created_at, agent_id)
                VALUES ('one', %s, 'price', false, false, false, '[]', false,
                  now()::text, 'draft:old')""",
                (owner,),
            )
            conn.execute(
                """INSERT INTO task (
                id,owner_id,request_id,conversation_id,root_id,definition,prompt,
                context,model,status,messages,questions,sandbox,revision,created_at,
                agent_id)
                VALUES ('t',%s,'k','one','t','{}','quote','[]','{}','waiting',
                        '[{"text":"hello"}]','[]',false,1,now()::text,'draft:old')""",
                (owner,),
            )
            migrate(env, "upgrade", "head", expect="Drain v1 tasks")
            assert (
                conn.execute("select status from task").fetchone()["status"]
                == "waiting"
            )
            conn.execute("UPDATE task SET status='completed'")
            migrate(env, "upgrade", "t20261222_discovery")
            conn.execute(
                """INSERT INTO task_operation
                (task_id, operation_id, writer_epoch, tool, input_ref,
                 registered_at, receipt)
                VALUES
                ('t','ack',1,'run_command','a',now(),'{"acknowledged":true}'),
                ('t','saved',1,'mcp__x__post','b',now(),'{"result":{"acknowledged":true}}'),
                ('t','lost',1,'run_command','c',now(),NULL)"""
            )
            conn.execute(
                """INSERT INTO pending_action
                (task_id, pause_id, call_id, kind, payload, resolved_at, resolution)
                VALUES ('t','p','c','review','{"operation_id":"ack"}',
                        '2026-12-22T00:00Z','{"answer":{"acknowledge":true}}')"""
            )
            conn.execute(
                """INSERT INTO agent_definition
                (id, owner_id, name, description, draft, published_version,
                 archived, created_at)
                VALUES ('old', %s, 'Rates', '', '{"name":"Rates"}', 'v1',
                  false, now()::text)""",
                (owner,),
            )
            conn.execute(
                """INSERT INTO agent_version (id, agent_id, definition, created_at)
                VALUES ('v1','old','{"mcps":[{"id":"unknown"}]}',now()::text)"""
            )
            migrate(env, "upgrade", "aa20261229_background")
            conn.execute(
                """INSERT INTO task
                (id, owner_id, conversation_id, root_id, request_key, version_id,
                 created_at, writer_epoch, revision, started_at, finished_at,
                 outcome, resolution)
                VALUES ('preview', %s, 'preview', 'preview', 'preview', 'report-v1',
                        now(), 1, 1, now(), now(), 'succeeded', '{}')""",
                (uuid.uuid4(),),
            )
            migrate(env, "upgrade", "ac20261229_followups")
            conn.execute(
                """INSERT INTO agent_mcp_access
                (owner_id, agent_id, version_id, grant_id, bindings)
                VALUES (%s, 'stock', 'v3', 'trusted', '[]')""",
                (owner,),
            )
            migrate(env, "upgrade", "head")
            assert (
                conn.execute(
                    "SELECT grant_id FROM agent_mcp_access WHERE version_id='v3'"
                ).fetchone()["grant_id"]
                == "trusted"
            )
            conn.execute(
                """INSERT INTO agent_mcp_access
                (owner_id, agent_id, version_id, grant_id, bindings)
                VALUES (%s, 'stock', 'v4', 'another', '[]')""",
                (owner,),
            )
            migrate(
                env,
                "downgrade",
                "ac20261229_followups",
                expect="Cannot collapse versioned consent",
            )
            conn.execute("DELETE FROM agent_mcp_access WHERE version_id='v4'")
            conn.execute(
                """INSERT INTO workflow_mcp_access
                (owner_id, workflow_id, version_id, grant_id, bindings, tools)
                VALUES (%s, 'd', 'v1', 'g', '[]', '{}')""",
                (owner,),
            )
            migrate(
                env,
                "downgrade",
                "ae20261229_studio",
                expect="Cannot discard workflow tool grants",
            )
            conn.execute("DELETE FROM workflow_mcp_access WHERE grant_id='g'")
            conn.execute(
                """INSERT INTO workflow_draft
                (id,owner_id,graph,revision,candidate_id,updated_at,archived)
                VALUES ('d', %s, '{"nodes":[{"operation":"extract"}]}',
                        1,'v1',now(),true)""",
                (owner,),
            )
            migrate(
                env,
                "downgrade",
                "ae20261229_studio",
                expect="Cannot downgrade a workflow",
            )
            conn.execute(
                """UPDATE workflow_draft
                SET graph='{"nodes":[{"operation":"subflow"}]}' WHERE id='d'"""
            )
            migrate(
                env,
                "downgrade",
                "af20261229_workflow_mcp",
                expect="Cannot downgrade a workflow using subflows",
            )
            conn.execute("DELETE FROM workflow_draft WHERE id='d'")
            conn.execute(
                """INSERT INTO workflow_version
                (id,owner_id,workflow_id,definition,current,created_at)
                VALUES ('w', %s, 'shipping',
                    '{"graph":{"nodes":[{"operation":"input","tool":null}]}}',
                    true, now())""",
                (owner,),
            )
            migrate(
                env,
                "downgrade",
                "ae20261229_studio",
                expect="Cannot downgrade a workflow",
            )
            print("PASS downgrade protects grants, archived drafts and version graphs")
            conn.execute("UPDATE workflow_version SET definition='{}' WHERE id='w'")
            migrate(
                env,
                "downgrade",
                "ac20261229_followups",
                expect="Cannot discard workflow history",
            )
            conn.execute("DELETE FROM workflow_version WHERE id='w'")
            print(
                "PASS existing consent preserved and lossy workflow downgrade refused"
            )
            assert conn.execute(
                "SELECT id, version_id FROM task WHERE is_report"
            ).fetchall() == [{"id": "preview", "version_id": "report-v1"}]
            print("PASS automatic preview reports retain their original version")
            agent = conn.execute(
                """SELECT draft, published_version, candidate_version, revision
                FROM agent_definition WHERE id='old'"""
            ).fetchone()
            assert agent == {
                "draft": {"name": "Rates"},
                "published_version": None,
                "candidate_version": None,
                "revision": 1,
            }
            trial = conn.execute(
                """SELECT c.agent_id, c.trial_revision, i.execution_spec AS spec
                FROM conversation c JOIN task t ON t.conversation_id=c.id
                JOIN task_input i ON i.task_id=t.id WHERE c.id='one'"""
            ).fetchone()
            assert trial["agent_id"] == trial["spec"]["agent_id"] == "old"
            assert trial["trial_revision"] == 0 and trial["spec"]["trial"]
            print("PASS old trials stale, draft preserved and unverified MCP offline")
            effects = conn.execute(
                """SELECT operation_id, receipt, effect_ref, request_ref, lookup_tool,
                          acknowledged_at = '2026-12-22T00:00Z' AS acknowledged
                   FROM task_operation WHERE task_id='t' ORDER BY operation_id"""
            ).fetchall()
            assert [
                (r["operation_id"], r["receipt"], r["acknowledged"]) for r in effects
            ] == [
                ("ack", None, True),
                ("lost", None, None),
                ("saved", {"result": {"acknowledged": True}}, None),
            ]
            print("PASS separate acknowledgements, missing and genuine receipts")
            assert [(r["effect_ref"], r["request_ref"]) for r in effects] == [
                ("a", None),
                ("c", None),
                ("b", "b"),
            ]
            assert all(r["lookup_tool"] is None for r in effects)
            print("PASS old effects retained without inventing missing replay guards")
            row = conn.execute(
                """SELECT task.id, outcome, request_body, t.messages, c.legacy
                FROM task JOIN task_input i ON i.task_id=task.id
                JOIN task_v1_archive t ON t.id=task.id
                JOIN conversation c ON c.id=task.conversation_id
                WHERE task.owner_id=%s""",
                (owner,),
            ).fetchone()
            assert row == {
                "id": "t",
                "outcome": "succeeded",
                "request_body": {"prompt": "quote"},
                "messages": [{"text": "hello"}],
                "legacy": True,
            }, row
            migrate(env, "check")
            print("PASS migration, live-task guard, v1 archive and schema check")
            conn.execute("UPDATE task SET report_read_at=now() WHERE id='preview'")
            migrate(
                env,
                "downgrade",
                "ab20261229_report_kind",
                expect="Cannot discard follow-up history",
            )
            assert conn.execute(
                "SELECT report_read_at FROM task WHERE id='preview'"
            ).fetchone()["report_read_at"]
            print("PASS downgrade cannot discard follow-up history")
            conn.execute("UPDATE task SET report_read_at=NULL WHERE id='preview'")
            conn.execute(
                """INSERT INTO task
                (id, owner_id, conversation_id, root_id, request_key, version_id,
                 created_at, writer_epoch, revision, is_report)
                VALUES ('report', %s, 'chat', 'report', 'report', 'assistant-v1',
                        now(), 0, 0, true)""",
                (owner,),
            )
            migrate(
                env,
                "downgrade",
                "aa20261229_background",
                expect="Cannot discard automatic report identities",
            )
            print("PASS downgrade cannot silently change reports into user turns")


if __name__ == "__main__":
    run()
