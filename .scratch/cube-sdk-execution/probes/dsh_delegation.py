"""Run a deterministic two-wait scenario using the installed DSH and real JSONL.
The temporary fixture supplies stub tools, not DBOS or A2A. It reuses the real
OrchMesh session driver or changes only its dependency continuation key.
"""

import json
import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / "apps/runtime"
FIXTURE = ROOT / "apps/server/tests/fixtures/native_session_probe.mjs"

# Both messages refer to the same pair. Only registration is concluded as a
# tool result. Delivery of actual data is a fresh, read-only tool invocation.
TOOLS = """
    for (const tool of ["wait_for_tasks", "get_task_result"]) {
      ctx.tools.register(defineTool({
        name: tool, description:"Probe orchestration",
        parameters:tool==="wait_for_tasks" ? {
          task_ids:{type:"array",items:{type:"string"},required:true},
          mode:{type:"string",enum:["any","all"]},
        } : {task_id:{type:"string",required:true}},
        output:{schema:{type:"string"}, render:(_,v)=>[{type:"text",text:v}]},
        async execute(args,exec) {
          if (tool==="wait_for_tasks") {
            assert.deepEqual(args.task_ids,["A","B"]);
            assert.equal(args.mode,exec.callId==="w1-any"?"any":"all");
            exec.concludeTurn();
            return JSON.stringify({state:"registered",...args,wait:exec.callId});
          }
          assert.equal(args.task_id,"B");
          return "READ_B_RESULT";
        }
      }));
    }
"""

TRIAL = """
const round=Number(process.env.ROUND);
const cfg = configuration("multi");
cfg.startSeq = Number(process.env.START ?? 0);
if (round > 0) {
  cfg.continue = true;
  cfg.waitId = round===1 ? "w1-any" : "w2-all";
  cfg.recovered = [{task_id:"A",status:"completed"},
                   {task_id:"B",status:round===1?"running":"completed"}];
  cfg.continuationPrompt = "Wait satisfied: " + cfg.waitId;
}
class Trial extends Model {
  async *stream(options) {
    this.requests.push(structuredClone(options.messages));
    const n = this.requests.length;
    if (n===2 && round===2) {
      assert.ok(JSON.stringify(options.messages).includes("READ_B_RESULT"));
      yield* text("NATIVE_FINAL");
      return;
    }
    assert.equal(n,1);
    if (round>0) assert.ok(JSON.stringify(options.messages).includes("Wait satisfied: "+cfg.waitId));
    const id = ["w1-any","w2-all","read-results"][round];
    assert.ok(id);
    const name = round===2 ? "get_task_result":"wait_for_tasks";
    const args = round===2 ? {task_id:"B"} : {task_ids:["A","B"], mode:round?"all":"any"};
    yield {type:"block-start",index:0,blockType:"tool-call"};
    yield {type:"block-end",index:0,block:{type:"tool-call",id,name,arguments:JSON.stringify(args)}};
    yield {type:"finish",reason:{kind:"tool-calls"}};
  }
}
const model = new Trial();
const {result,messages}=await run(cfg,model);
assert.equal(result.reason,"completed");
assert.ok(messages.filter(m=>m.role==="tool" && m.source.callId.startsWith("w"))
  .every(m=>JSON.stringify(m).includes("registered")));
assert.equal(messages.filter(m=>m.id===inputId("multi")).length,1);
const completed = messages.filter(m=>m.role==="tool").map(m=>m.source.callId);
const continuations = messages.filter(m=>m.source?.kind==="orchmesh-continuation");
console.log(JSON.stringify({pid:process.pid,start:result.startSeq,round,
  session:result.sessionId,calls:model.requests.length,completed,continued:continuations.length}));
"""


def run(home, revised):
    fixture = FIXTURE.read_text().split("async function events(")[0]
    anchor = '    ctx.llm.registerAdapter(["deterministic"], model);'
    assert fixture.count(anchor) == 1
    fixture = fixture.replace(anchor, anchor + TOOLS)
    if revised:
        local = (RUNTIME / "task-session.mjs").read_text()
        tag = "dependencies:${dependencyKey(config.recovered)}"
        assert local.count(tag) == 1
        local = local.replace(tag, "dependencies:${config.waitId}")
        (home / "task-session.mjs").write_text(local)
        (home / "node_modules").symlink_to(
            RUNTIME / "node_modules", target_is_directory=True
        )
        (home / "task-questions.mjs").symlink_to(RUNTIME / "task-questions.mjs")
        fixture = fixture.replace(
            "pathToFileURL(`${runtime}/task-session.mjs`)",
            'new URL("./task-session.mjs",import.meta.url)',
        )
    probe = home / "trial.mjs"
    probe.write_text(fixture + TRIAL)
    rows = []
    for i in range(4):
        output = subprocess.run(
            ["node", str(probe), str(RUNTIME), str(home / "sessions"), "test"],
            check=False,
            cwd=home,
            env={
                "HOME": str(home),
                "PATH": os.environ["PATH"],
                "ROUND": str(i),
                "START": str(rows[0]["start"] if rows else 0),
            },
            text=True,
            capture_output=True,
            timeout=18,
        )
        assert output.returncode == 0, output.stderr[-1200:]
        rows.append(json.loads(output.stdout))
        print("wait-id" if revised else "ids-only", rows[-1], flush=True)
    assert len({r["session"] for r in rows}) == 1
    assert [r["calls"] for r in rows] == [1, 1, 2 if revised else 0, 0]
    assert rows[-1]["continued"] == (2 if revised else 1)
    assert rows[-1]["completed"] == ["w1-any", "w2-all"] + (
        ["read-results"] if revised else []
    )


if __name__ == "__main__":
    for variant in (False, True):
        with tempfile.TemporaryDirectory(prefix="om-join-dsh-") as folder:
            run(Path(folder), variant)
