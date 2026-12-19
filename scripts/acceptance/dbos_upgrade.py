"""Cross a DBOS package upgrade at a pending workflow, keeping application code fixed."""

import asyncio
import os
import subprocess
import sys
import tempfile
from importlib.metadata import version
from pathlib import Path


async def worker(seed: bool) -> None:
    from dbos import DBOS, SetWorkflowID

    def visit():
        with Path("visits").open("a") as f:
            f.write("first\n")

    @DBOS.step()
    async def count_once():
        await asyncio.to_thread(visit)
        return "initial"

    @DBOS.workflow()
    async def await_user():
        start = await count_once()
        return start, await DBOS.recv_async(topic="region", timeout_seconds=240)

    DBOS(
        config={
            "name": "orchmesh-upgrade-probe",
            "system_database_url": os.environ["TEST_DSN"],
            "application_version": "fixed-probe",
            "log_level": "ERROR",
            "enable_otlp": False,
        }
    )
    print("DBOS", version("dbos"), flush=True)
    DBOS.launch()
    if seed:
        with SetWorkflowID("order"):
            await DBOS.start_workflow_async(await_user)
        while not Path("visits").exists():
            await asyncio.sleep(0.025)
        # Let the step commit before terminating during the durable receive.
        await asyncio.sleep(0.6)
        assert (await DBOS.get_workflow_status_async("order")).status == "PENDING"
        os._exit(77)
    try:
        await DBOS.send_async("order", "north", topic="region", idempotency_key="one")
        answer = await asyncio.wait_for(DBOS.get_result_async("order"), 30)
        assert tuple(answer) == ("initial", "north")
        assert Path("visits").read_text() == "first\n"
    finally:
        await asyncio.to_thread(DBOS.destroy)


def exercise():
    from postgres import connect, database, docker

    with tempfile.TemporaryDirectory() as folder, database() as (pg, password):
        for stage in ["seed", "recover"]:
            url, conn = connect(pg, password)
            conn.close()
            command = (
                [
                    "uv",
                    "run",
                    "--no-project",
                    "--isolated",
                    "--python",
                    sys.executable,
                    "--with",
                    "dbos==3.3.0",
                    "--with",
                    "psycopg[binary]==3.3.10",
                    "python",
                ]
                if stage == "seed"
                else [sys.executable]
            )
            result = subprocess.run(
                [*command, str(Path(__file__).resolve()), stage],
                cwd=folder,
                check=False,
                env={
                    "PATH": os.environ["PATH"],
                    "HOME": os.environ["HOME"],
                    "TEST_DSN": url,
                    "DBOS__VMID": "fixed-worker",
                    "PYTHONDONTWRITEBYTECODE": "1",
                },
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=140,
            )
            output = result.stdout.decode().replace(password, "***")
            if result.returncode != (77 if stage == "seed" else 0):
                raise RuntimeError(output[-2200:])
            print(output.strip())
            if stage == "seed":
                docker("kill", pg)
                docker("start", pg)
        print("DBOS upgrade: original receive completed, one recorded effect")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(worker(sys.argv[1] == "seed"))
    else:
        exercise()
