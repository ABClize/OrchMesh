"""Observe the official DSH request seam without a network model."""

import asyncio
import json
from pathlib import Path

import pytest

from orchmesh.config import Settings


@pytest.mark.parametrize(
    "scenario", ["ordered-input", "filtering", "latest", "write-failure"]
)
async def test_prompt_observation_preserves_dsh_request(tmp_path, scenario):
    runtime = Settings(_env_file=None).runtime_dir
    fixture = Path(__file__).parent / "fixtures" / "prompt_observation_probe.mjs"
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(fixture),
        str(runtime),
        str(tmp_path / "prompt-probe"),
        scenario,
        cwd=runtime,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        output, error = await asyncio.wait_for(proc.communicate(), 15)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    assert proc.returncode == 0, error.decode() + output.decode()
    assert json.loads(output) == {
        "scenario": scenario,
        "passed": True,
        "boundary": "dsh-llm-stream",
    }
    if scenario == "write-failure":
        assert error.decode().strip() == "Prompt observation unavailable"
    else:
        assert not error, error.decode()
