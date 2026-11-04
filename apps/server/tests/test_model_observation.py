"""Model timing uses the pinned SDK and its packed delta representation."""

import asyncio
import json

from orchmesh.config import Settings
from orchmesh.platform import sessions
from orchmesh.platform.observation import public_event


async def test_native_packed_stream_timing_without_private_envelope(tmp_path):
    settings = Settings(_env_file=None)
    script = """
import { Context } from '@deepseek-ai/cordis';
import * as Jsonl from '@deepseek-ai/dsh-session-persistence-jsonl';
import { AssistantStreamAccumulator,
  createAssistantMessage } from '@deepseek-ai/dsh-llm';
const ctx = new Context();
await ctx.plugin(Jsonl, {root:process.argv[1], compression:'none'}).await();
const handle = await ctx.sessionPersistence.create({version:4,id:'timing-test',
  createdAt:1000,isSeeded:false});
const stream = new AssistantStreamAccumulator();
stream.push({time:1100,chunk:{type:'reasoning-delta',index:0,text:''}});
stream.push({time:1200,chunk:{type:'reasoning-delta',index:0,text:'secret reasoning'}});
stream.push({time:1300,chunk:{type:'reasoning-delta',index:0,text:'continued'}});
stream.push({time:1400,chunk:{type:'finish',reason:{kind:'stop'}}});
await handle.append([
  {seq:0,time:900,type:'turn/start',data:{turn:1}},
  {seq:1,time:1000,type:'step/start',data:{turn:1,step:1}},
  {seq:2,time:1500,type:'assistant/message',surfaceOp:'append',data:{turn:1,step:1,
    message:createAssistantMessage({content:[{type:'text',text:'OK'}],
      source:{provider:'test',model:'test'}}),
    stream:stream.snapshot(),usage:{inputTokens:3,outputTokens:2}}},
]);
await handle.flush(); await handle.close(); await ctx.fiber.dispose();
"""
    proc = await asyncio.create_subprocess_exec(
        "node",
        "--input-type=module",
        "-e",
        script,
        str(tmp_path),
        cwd=settings.runtime_dir,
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
    # Extraction works when the reader begins on the settlement page.
    log = await sessions.read(settings, tmp_path, "timing-test", 2, 1)
    projected = public_event("task", log.events[0])
    assert projected is not None
    assert projected.data["timing"] == {"firstTokenTime": 1200, "finishReason": "stop"}
    assert projected.data["usage"] == {"inputTokens": 3, "outputTokens": 2}
    assert "stream" not in projected.data
    assert "secret reasoning" not in json.dumps(projected.model_dump())


def test_timing_projection_rejects_diagnostic_and_nonfinite_fields():
    for value in (True, "123", float("nan"), float("inf"), None):
        event = public_event(
            "task",
            {
                "seq": 1,
                "time": 1,
                "type": "assistant/attempt",
                "data": {
                    "timing": {"firstTokenTime": value, "secret": "credential"},
                    "stream": [{"private": "credential"}],
                },
            },
        )
        assert event is not None
        assert event.data == {"timing": {"firstTokenTime": None}}
    projected = public_event(
        "task",
        {
            "seq": 1,
            "time": 1,
            "type": "assistant/attempt",
            "data": {
                "timing": {
                    "firstTokenTime": None,
                    "finishReason": "aborted",
                    "failure": {"message": "credential"},
                }
            },
        },
    )
    assert projected is not None
    assert projected.data == {
        "timing": {"firstTokenTime": None, "finishReason": "aborted"}
    }
