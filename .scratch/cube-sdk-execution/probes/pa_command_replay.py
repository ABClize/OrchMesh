"""Test DBOS recovery of one interrupted run_command in Pydantic AI's BoxLite.

Docker is used only for a temporary PostgreSQL. No host commands from the agent.
The driver does not access any existing BoxLite home. Run as a non-root user
on Linux with KVM access. The first run pulls a public Alpine image.
"""

import asyncio
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "apps/server/src"))
sys.path.insert(0, str(ROOT / "scripts/acceptance"))
sys.path.append(str(ROOT / "apps/server/.venv/lib/python3.12/site-packages"))
from platform_recovery import connect, database


async def worker():
    import boxlite
    from dbos import DBOS, SetWorkflowID
    from pydantic_ai import Agent
    from pydantic_ai.durable_exec.dbos import DBOSDurability
    from pydantic_ai.messages import (
        ModelResponse,
        TextPart,
        ToolCallPart,
        ToolReturnPart,
    )
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.workspaces import WorkspaceRef
    from pydantic_ai_harness import Shell
    from pydantic_ai_harness.boxlite_sandbox import BoxLiteSandbox

    assert Path(os.environ["BOXLITE_HOME"]) == Path.cwd() / "boxes"
    stage = os.environ["STAGE"]
    if stage == "cleanup":
        boxes = boxlite.Boxlite.default()
        for info in await boxes.list_info():
            assert info.name.startswith("pydantic-ai-")
            await BoxLiteSandbox().destroy(
                WorkspaceRef(provider="boxlite", id=info.name)
            )
        assert not await boxes.list_info()
        print("no boxes left")
        return

    cap = BoxLiteSandbox(
        image="alpine:3.22",
        cpus=1,
        memory_mb=512,
        box_options={
            "user": f"{os.getuid()}:{os.getgid()}",
            "volumes": [
                (str(Path.cwd() / "draft"), "/workspace", False),
                (str(Path.cwd() / "skill"), "/skills", True),
            ],
        },
    )

    def choose(messages, info):
        result = next(
            (
                p.content
                for m in messages
                for p in m.parts
                if isinstance(p, ToolReturnPart)
            ),
            None,
        )
        if result is not None:
            assert "verified" in result, result
            return ModelResponse(parts=[TextPart("done")])
        # Only fixed test commands in a guest; all files are synthetic.
        assert {t.name for t in info.function_tools} == {"run_command"}
        with Path("choices").open("a") as out:
            print(stage, file=out)
        command = (
            'set -e; test "$(id -u)" != 0; test "$(cat /skills/note)" = original; '
            "if (echo write > /skills/note) 2>/dev/null; then exit 1; fi; "
            "echo issued >> journal; sleep 5; echo verified"
        )
        return ModelResponse(
            parts=[
                ToolCallPart("run_command", {"command": command}, tool_call_id="once")
            ]
        )

    DBOS(
        config={
            "name": "replay-command",
            "application_version": "same-1",
            "system_database_url": os.environ["DB_URL"],
            "enable_otlp": False,
            "log_level": "ERROR",
        }
    )
    runner = Agent(
        FunctionModel(choose),
        name="writer",
        capabilities=[
            cap,
            Shell(tools=["run_command"]),
            DBOSDurability(parallel_execution_mode="sequential"),
        ],
    )

    @DBOS.workflow()
    async def write_report():
        result = await runner.run("synthetic")
        assert result.output == "done"
        return result.workspace.ref.id

    DBOS.launch()
    try:
        if stage == "start":
            with SetWorkflowID("writer"):
                handle = await DBOS.start_workflow_async(write_report)
            await handle.get_result()
            raise AssertionError("worker should have been interrupted")
        name = await DBOS.get_result_async("writer")
        assert name.startswith("pydantic-ai-")
        print("recovered", name, flush=True)
    finally:
        await asyncio.to_thread(DBOS.destroy)


def run(home, dsn, stage):
    with (home / (stage + ".log")).open("wb") as output:
        env = {
            "HOME": str(home),
            "BOXLITE_HOME": str(home / "boxes"),
            "PATH": os.environ["PATH"],
            "DB_URL": dsn,
            "STAGE": stage,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYDANTIC_AI_NO_BANNER": "1",
            "PYDANTIC_AI_NO_VERSION_CHECK": "1",
        }
        with subprocess.Popen(
            [sys.executable, "-u", str(Path(__file__).resolve()), "--worker"],
            cwd=home,
            env=env,
            stdout=output,
            stderr=subprocess.STDOUT,
        ) as p:
            try:
                deadline = time.monotonic() + 100
                while p.poll() is None and time.monotonic() < deadline:
                    journal = home / "draft/journal"
                    if (
                        stage == "start"
                        and journal.exists()
                        and journal.read_text() == "issued\n"
                    ):
                        p.kill()
                        p.wait(timeout=5)
                        break
                    time.sleep(0.03)
                if p.returncode != (-9 if stage == "start" else 0):
                    msg = (home / (stage + ".log")).read_text().replace(dsn, "***")
                    raise RuntimeError(msg[-2600:])
            finally:
                if p.poll() is None:
                    p.kill()
        print(
            stage,
            (home / (stage + ".log")).read_text().replace(dsn, "***")[-145:],
            flush=True,
        )


def main():
    assert os.getuid() != 0 and os.access("/dev/kvm", os.R_OK | os.W_OK)
    with (
        tempfile.TemporaryDirectory(prefix="om-command-") as tmp,
        database() as (box, password),
    ):
        home = Path(tmp)
        (home / "draft").mkdir()
        (home / "skill").mkdir()
        (home / "skill/note").write_text("original")
        dsn, db = connect(box, password)
        try:
            with db:
                run(home, dsn, "start")
                assert (
                    db.execute(
                        "select status from dbos.workflow_status where workflow_uuid='writer'"
                    ).fetchone()["status"]
                    == "PENDING"
                )
                time.sleep(1)
                run(home, dsn, "resume")
                assert (
                    db.execute(
                        "select status from dbos.workflow_status where workflow_uuid='writer'"
                    ).fetchone()["status"]
                    == "SUCCESS"
                )
                assert (home / "skill/note").read_text() == "original"
                choices = (home / "choices").read_text().splitlines()
                issued = (home / "draft/journal").read_text().splitlines()
                print("model decisions", choices, "writes", issued)
                assert choices == ["start"] and issued == ["issued", "issued"]
        finally:
            run(home, dsn, "cleanup")


if __name__ == "__main__":
    logging.disable(logging.WARNING)
    if "--worker" in sys.argv:
        asyncio.run(worker())
    else:
        main()
