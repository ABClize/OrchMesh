"""Prototype a DSH Turn boundary while PostgreSQL and DBOS own the long wait.

This adapts a temporary copy of the project's deterministic Session fixture.
Uses the official timed question, conclusion, resume and answer interfaces.
"""

import asyncio
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / "apps/runtime"
FIXTURE = ROOT / "apps/server/tests/fixtures/native_session_probe.mjs"
WRAPPER = """
      const base = ctx.tools.get("ask_user_question");
      policy = {
        install(scope) {
          scope.tools.register({
            ...base,
            async execute(args, exec) {
              const result = await base.execute({...args,timeout:1}, exec);
              if (result.pending === true) exec.concludeTurn();
              return result;
            },
          });
        },
      };
"""
TRIAL = """
const answer = JSON.parse(process.env.PROBE_REPLY);
const config = configuration("answer");
const model = new Model(answer ? "complete" : "question");
if (answer) {
  config.startSeq=Number(process.env.PROBE_START);
  config.continue=true;
  config.answer=answer;
}
const {result, messages} = await run(config, model);
const replies = messages.filter(m => m.source?.kind === "user-question-reply");
const inputs = messages.filter(m=>m.id === inputId("answer"));
assert.equal(inputs.length,1);
assert.equal(model.requests.length,1);
assert.equal(result.reason,"completed");
if (answer) {
  assert.equal(result.phase,"completed");
  assert.equal(replies.length,1);
  assert.equal(result.questions.length,0);
  assert.ok(JSON.stringify(model.requests[0]).includes("Markdown"));
} else {
  assert.equal(replies.length,0);
  assert.equal(result.phase,"question");
  assert.equal(result.questions[0].callId,"question-call");
}
console.log(JSON.stringify({pid:process.pid,phase:result.phase,reason:result.reason,
  questions:result.questions,calls:model.requests.length,startSeq:result.startSeq,
  endSeqExclusive:result.endSeqExclusive,sessionId:result.sessionId,replies:replies.length}));
"""


async def segment(home, answer, start=None):
    source = FIXTURE.read_text()
    # No foreground UI client. Let the native one-second wait return pending.
    start_hook = source.index('      ctx.on(\n        "user-questions/request",')
    end_hook = source.index("    }\n    ctx.llm.registerAdapter", start_hook)
    program = (
        source[:start_hook]
        + WRAPPER
        + source[end_hook : source.index("async function events(")]
        + TRIAL
    )
    probe = home / "dsh-handoff.mjs"
    probe.write_text(program)
    proc = await asyncio.create_subprocess_exec(
        "node",
        str(probe),
        str(RUNTIME),
        str(home / "sessions"),
        "handoff",
        cwd=RUNTIME,
        env={
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "PROBE_REPLY": json.dumps(answer),
            "PROBE_START": str(start),
        },
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), 12)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    assert proc.returncode == 0, stderr.decode()[-1200:]
    output = json.loads(stdout)
    print(
        "DSH segment", {k: v for k, v in output.items() if k != "questions"}, flush=True
    )
    return output
